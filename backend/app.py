import os
import re
import hashlib
import json
import secrets
import smtplib
import ssl
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage
from functools import wraps
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from bson import ObjectId
from bson.errors import InvalidId
from dotenv import load_dotenv
from flask import Flask, jsonify, redirect, request, session
from flask_cors import CORS
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from pymongo import ASCENDING, DESCENDING, MongoClient, UpdateOne
from pymongo.errors import (
    ConfigurationError,
    ConnectionFailure,
    DuplicateKeyError,
    OperationFailure,
    PyMongoError,
)
from werkzeug.security import check_password_hash, generate_password_hash

load_dotenv()


def required_env(name):
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"{name} is required. Configure it in the environment or backend/.env.")
    return value


session_secret = required_env("SESSION_SECRET").strip()
if len(session_secret) < 32:
    raise RuntimeError("SESSION_SECRET must contain at least 32 non-whitespace characters.")

app_environment = os.environ.get("APP_ENV", "development").lower()
if app_environment not in {"development", "production"}:
    raise RuntimeError("APP_ENV must be either 'development' or 'production'.")

mongodb_uri = required_env("MONGODB_URI")
rate_limit_storage_uri = os.environ.get("RATELIMIT_STORAGE_URI", "").strip()
if app_environment == "production" and not rate_limit_storage_uri:
    raise RuntimeError("RATELIMIT_STORAGE_URI must be configured in production.")
backend_base_url = os.environ.get("BACKEND_BASE_URL", "http://localhost:5001").rstrip("/")
try:
    parsed_backend_url = urlsplit(backend_base_url)
except ValueError:
    raise RuntimeError("BACKEND_BASE_URL must be a valid HTTP(S) origin.") from None
if (
    parsed_backend_url.scheme not in {"http", "https"}
    or not parsed_backend_url.hostname
    or parsed_backend_url.username
    or parsed_backend_url.password
    or parsed_backend_url.path
    or parsed_backend_url.query
    or parsed_backend_url.fragment
):
    raise RuntimeError("BACKEND_BASE_URL must be an HTTP(S) origin without a path.")
try:
    parsed_backend_url.port
except ValueError:
    raise RuntimeError("BACKEND_BASE_URL must contain a valid port.") from None

smtp_host = os.environ.get("SMTP_HOST", "").strip()
smtp_from = os.environ.get("SMTP_FROM", "").strip()
smtp_username = os.environ.get("SMTP_USERNAME", "").strip()
smtp_password = os.environ.get("SMTP_PASSWORD", "")
if bool(smtp_host) != bool(smtp_from):
    raise RuntimeError("SMTP_HOST and SMTP_FROM must both be configured to enable password recovery.")
if bool(smtp_username) != bool(smtp_password):
    raise RuntimeError("SMTP_USERNAME and SMTP_PASSWORD must both be configured, or both be empty.")
try:
    smtp_port = int(os.environ.get("SMTP_PORT", "587"))
except ValueError:
    raise RuntimeError("SMTP_PORT must be an integer between 1 and 65535.") from None
if not 1 <= smtp_port <= 65535:
    raise RuntimeError("SMTP_PORT must be an integer between 1 and 65535.")
smtp_tls_value = os.environ.get("SMTP_USE_TLS", "true").lower()
if smtp_tls_value not in {"true", "false"}:
    raise RuntimeError("SMTP_USE_TLS must be either 'true' or 'false'.")
smtp_use_tls = smtp_tls_value == "true"
smtp_enabled = bool(smtp_host and smtp_from)
if smtp_username and not smtp_use_tls:
    raise RuntimeError("SMTP_USE_TLS must be true when SMTP authentication is enabled.")
if app_environment == "production" and smtp_enabled and not smtp_use_tls:
    raise RuntimeError("SMTP_USE_TLS must be true for password recovery in production.")

oauth_clients = {}
for provider in ("google", "github"):
    client_id = os.environ.get(f"{provider.upper()}_CLIENT_ID", "").strip()
    client_secret = os.environ.get(f"{provider.upper()}_CLIENT_SECRET", "")
    if bool(client_id) != bool(client_secret):
        raise RuntimeError(
            f"{provider.upper()}_CLIENT_ID and {provider.upper()}_CLIENT_SECRET must both be configured."
        )
    if client_id:
        oauth_clients[provider] = {"client_id": client_id, "client_secret": client_secret}

cookie_secure_value = os.environ.get("COOKIE_SECURE", "false").lower()
if cookie_secure_value not in {"true", "false"}:
    raise RuntimeError("COOKIE_SECURE must be either 'true' or 'false'.")
cookie_secure = cookie_secure_value == "true"

cookie_samesite_value = os.environ.get("SESSION_COOKIE_SAMESITE", "Lax").lower()
cookie_samesite_values = {"lax": "Lax", "strict": "Strict", "none": "None"}
if cookie_samesite_value not in cookie_samesite_values:
    raise RuntimeError("SESSION_COOKIE_SAMESITE must be Lax, Strict, or None.")
cookie_samesite = cookie_samesite_values[cookie_samesite_value]
if cookie_samesite == "None" and not cookie_secure:
    raise RuntimeError("COOKIE_SECURE must be true when SESSION_COOKIE_SAMESITE is None.")

origins = [
    origin.strip()
    for origin in os.environ.get("FRONTEND_ORIGINS", "http://localhost:3000").split(",")
    if origin.strip()
]
if not origins:
    raise RuntimeError("FRONTEND_ORIGINS must contain at least one allowed frontend origin.")
for origin in origins:
    try:
        parsed_origin = urlsplit(origin)
        parsed_origin.port
    except ValueError:
        raise RuntimeError(
            "FRONTEND_ORIGINS must contain valid comma-separated HTTP(S) origins."
        ) from None
    if (
        parsed_origin.scheme not in {"http", "https"}
        or not parsed_origin.hostname
        or parsed_origin.username
        or parsed_origin.password
        or parsed_origin.path
        or parsed_origin.query
        or parsed_origin.fragment
    ):
        raise RuntimeError("FRONTEND_ORIGINS must contain comma-separated origins without paths.")
if app_environment == "production":
    if "FRONTEND_ORIGINS" not in os.environ:
        raise RuntimeError("FRONTEND_ORIGINS must be configured in production.")
    if "BACKEND_BASE_URL" not in os.environ:
        raise RuntimeError("BACKEND_BASE_URL must be configured in production.")
    if not cookie_secure:
        raise RuntimeError("COOKIE_SECURE must be true in production.")
    if cookie_samesite != "None":
        raise RuntimeError("SESSION_COOKIE_SAMESITE must be None for production browser sessions.")
    if any(not origin.startswith("https://") for origin in origins):
        raise RuntimeError("Production FRONTEND_ORIGINS must use HTTPS.")
    if parsed_backend_url.scheme != "https":
        raise RuntimeError("BACKEND_BASE_URL must use HTTPS in production.")

mongo_options = {
    "serverSelectionTimeoutMS": 5000,
    "connectTimeoutMS": 5000,
    "socketTimeoutMS": 10000,
    "waitQueueTimeoutMS": 5000,
    "maxPoolSize": 50,
    "retryReads": True,
    "retryWrites": True,
    "tlsAllowInvalidCertificates": False,
    "tlsAllowInvalidHostnames": False,
}
if app_environment == "production":
    mongo_options["tls"] = True
try:
    mongo = MongoClient(mongodb_uri, **mongo_options)
except ConfigurationError:
    raise RuntimeError(
        "MongoDB URI parsing or initial SRV DNS discovery failed. Verify the URI syntax and Atlas DNS/network settings."
    ) from None

db = mongo[os.environ.get("MONGODB_DB", "donezo")]
users, lists, items, invitations = db.users, db.lists, db.items, db.invitations
_database_indexes_ready = False
_database_index_lock = Lock()

app = Flask(__name__)
app.config.update(
    SECRET_KEY=session_secret,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=cookie_secure,
    SESSION_COOKIE_SAMESITE=cookie_samesite,
    PERMANENT_SESSION_LIFETIME=timedelta(hours=24),
    SESSION_REFRESH_EACH_REQUEST=False,
    MAX_CONTENT_LENGTH=1 * 1024 * 1024,
)
CORS(app, resources={r"/api/*": {"origins": origins}}, supports_credentials=True)
limiter = Limiter(
    key_func=get_remote_address,
    app=app,
    storage_uri=rate_limit_storage_uri or "memory://",
    strategy="fixed-window",
    headers_enabled=True,
    swallow_errors=False,
    in_memory_fallback_enabled=False,
)


@app.errorhandler(429)
def too_many_requests(_error):
    return json_error("Too many requests. Please wait and try again.", 429)


def ensure_database_indexes():
    global _database_indexes_ready
    if _database_indexes_ready:
        return
    with _database_index_lock:
        if _database_indexes_ready:
            return
        users.create_index([("email", ASCENDING)], unique=True)
        users.create_index("google_id", unique=True, sparse=True)
        users.create_index("github_id", unique=True, sparse=True)
        users.create_index("password_reset_hash", unique=True, sparse=True)
        lists.create_index([("user_id", ASCENDING), ("created_at", DESCENDING)])
        lists.create_index([("members.user_id", ASCENDING)])
        items.create_index([("list_id", ASCENDING), ("created_at", ASCENDING)])
        invitations.create_index("token_hash", unique=True)
        invitations.create_index([("list_id", ASCENDING), ("expires_at", ASCENDING)])
        invitations.create_index("expires_at", expireAfterSeconds=0)
        _database_indexes_ready = True


def json_error(message, status):
    return jsonify({"error": message}), status


def database_error_response(code, message, status):
    return (
        jsonify({"success": False, "error": {"code": code, "message": message}}),
        status,
    )


def request_object():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else None


def valid_object_id(value):
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        return None


def valid_due_date(value):
    if value is None:
        return True
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


class OAuthProviderError(Exception):
    pass


def oauth_callback_url(provider):
    return f"{backend_base_url}/api/auth/oauth/{provider}/callback"


def request_oauth_json(provider, url, form=None, headers=None):
    body = urlencode(form).encode() if form is not None else None
    outgoing = Request(
        url,
        data=body,
        headers=headers or {},
        method="POST" if body is not None else "GET",
    )
    try:
        with urlopen(outgoing, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (HTTPError, URLError, TimeoutError, UnicodeDecodeError, json.JSONDecodeError) as error:
        app.logger.warning(
            "OAuth provider request failed (%s, %s)",
            provider,
            type(error).__name__,
        )
        raise OAuthProviderError from None
    if not isinstance(payload, (dict, list)):
        raise OAuthProviderError
    return payload


def oauth_identity(provider, code):
    config = oauth_clients[provider]
    callback_url = oauth_callback_url(provider)
    if provider == "google":
        token_data = request_oauth_json(
            provider,
            "https://oauth2.googleapis.com/token",
            {
                "client_id": config["client_id"],
                "client_secret": config["client_secret"],
                "code": code,
                "grant_type": "authorization_code",
                "redirect_uri": callback_url,
            },
            {"Accept": "application/json"},
        )
        access_token = token_data.get("access_token") if isinstance(token_data, dict) else None
        if not isinstance(access_token, str) or not access_token:
            raise OAuthProviderError
        profile = request_oauth_json(
            provider,
            "https://openidconnect.googleapis.com/v1/userinfo",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if not isinstance(profile, dict) or profile.get("email_verified") is not True:
            raise OAuthProviderError
        provider_id, email = profile.get("sub"), profile.get("email")
    else:
        token_data = request_oauth_json(
            provider,
            "https://github.com/login/oauth/access_token",
            {
                "client_id": config["client_id"],
                "client_secret": config["client_secret"],
                "code": code,
                "redirect_uri": callback_url,
            },
            {"Accept": "application/json"},
        )
        access_token = token_data.get("access_token") if isinstance(token_data, dict) else None
        if not isinstance(access_token, str) or not access_token:
            raise OAuthProviderError
        auth_headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {access_token}",
            "User-Agent": "Donezo",
        }
        profile = request_oauth_json(provider, "https://api.github.com/user", headers=auth_headers)
        email_records = request_oauth_json(
            provider,
            "https://api.github.com/user/emails",
            headers=auth_headers,
        )
        if not isinstance(profile, dict) or not isinstance(email_records, list):
            raise OAuthProviderError
        verified_email = next(
            (
                record
                for record in email_records
                if isinstance(record, dict)
                and record.get("verified") is True
                and record.get("primary") is True
            ),
            None,
        )
        provider_id = profile.get("id")
        email = verified_email.get("email") if verified_email else None
    if not isinstance(provider_id, (str, int)) or not isinstance(email, str):
        raise OAuthProviderError
    normalized_email = email.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", normalized_email):
        raise OAuthProviderError
    return str(provider_id), normalized_email


def user_for_oauth(provider, provider_id, email):
    provider_field = f"{provider}_id"
    user = users.find_one({provider_field: provider_id})
    if user:
        return user
    user = users.find_one({"email": email})
    if user:
        if user.get(provider_field) not in (None, provider_id):
            raise OAuthProviderError
        if user.get(provider_field) != provider_id:
            result = users.update_one(
                {
                    "_id": user["_id"],
                    "$or": [{provider_field: {"$exists": False}}, {provider_field: None}],
                },
                {"$set": {provider_field: provider_id}},
            )
            if result.matched_count != 1:
                raise OAuthProviderError
            user[provider_field] = provider_id
        return user

    user = {
        "email": email,
        "password_hash": None,
        "auth_version": 0,
        provider_field: provider_id,
        "created_at": datetime.now(timezone.utc),
    }
    try:
        result = users.insert_one(user)
    except DuplicateKeyError:
        raise OAuthProviderError from None
    user["_id"] = result.inserted_id
    return user


def send_password_reset_email(email, token):
    reset_url = f"{origins[0].rstrip('/')}/reset-password?token={token}"
    message = EmailMessage()
    message["Subject"] = "Reset your Donezo password"
    message["From"] = smtp_from
    message["To"] = email
    message.set_content(
        f"Use this one-time link to reset your Donezo password. It expires in 30 minutes:\n\n"
        f"{reset_url}\n\nIf you did not request this, you can ignore this email."
    )
    with smtplib.SMTP(smtp_host, smtp_port, timeout=10) as server:
        if smtp_use_tls:
            server.starttls(context=ssl.create_default_context())
        if smtp_username:
            server.login(smtp_username, smtp_password)
        server.send_message(message)


def current_user_id():
    value = session.get("user_id")
    return valid_object_id(value) if isinstance(value, str) else None


def user_auth_version(user):
    version = user.get("auth_version")
    return version if type(version) is int and version >= 0 else 0


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        uid = current_user_id()
        if not uid:
            return json_error("Please sign in to continue.", 401)
        ensure_database_indexes()
        user = users.find_one({"_id": uid}, {"auth_version": 1})
        session_version = session.get("auth_version", 0)
        if (
            not user
            or type(session_version) is not int
            or session_version != user_auth_version(user)
        ):
            session.clear()
            return json_error("Please sign in to continue.", 401)
        return fn(*args, **kwargs)

    return wrapper


@app.before_request
def protect_mutating_requests():
    if request.method not in {"POST", "PATCH", "PUT", "DELETE"}:
        return None
    origin = request.headers.get("Origin")
    if origin:
        if origin not in origins:
            return json_error("Request origin is not allowed.", 403)
        return None
    referer = request.headers.get("Referer")
    if referer:
        try:
            parsed_referer = urlsplit(referer)
        except ValueError:
            return json_error("Request origin is not allowed.", 403)
        referer_origin = (
            f"{parsed_referer.scheme}://{parsed_referer.netloc}"
            if parsed_referer.scheme in {"http", "https"}
            and parsed_referer.netloc
            and not parsed_referer.username
            and not parsed_referer.password
            else ""
        )
        if referer_origin in origins:
            return None
    return json_error("A trusted request origin is required.", 403)


def list_role(doc, user_id):
    if doc["user_id"] == user_id:
        return "owner"
    member = next(
        (entry for entry in doc.get("members", []) if entry.get("user_id") == user_id),
        None,
    )
    return member.get("role") if member else None


def list_json(doc, user_id):
    open_count = items.count_documents(
        {"list_id": doc["_id"], "user_id": doc["user_id"], "done": False}
    )
    return {
        "id": str(doc["_id"]),
        "name": doc["name"],
        "openCount": open_count,
        "role": list_role(doc, user_id),
    }


def utc_isoformat(value):
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def item_json(doc):
    return {
        "id": str(doc["_id"]),
        "text": doc["text"],
        "done": bool(doc.get("done", False)),
        "dueDate": doc.get("due_date"),
    }


def accessible_list(list_id, user_id):
    oid = valid_object_id(list_id)
    if oid is None:
        return None
    return lists.find_one(
        {
            "_id": oid,
            "$or": [{"user_id": user_id}, {"members.user_id": user_id}],
        }
    )


def can_edit_tasks(doc, user_id):
    return list_role(doc, user_id) in {"owner", "editor"}


def owner_list_or_error(list_id, user_id):
    doc = accessible_list(list_id, user_id)
    if not doc:
        return None, json_error("List not found.", 404)
    if doc["user_id"] != user_id:
        return None, json_error("Only the list owner can manage sharing and list settings.", 403)
    return doc, None


@app.get("/api/health")
def health():
    mongo.admin.command("ping")
    return jsonify({"status": "ok", "service": "donezo-api"})


@app.post("/api/auth/signup")
@limiter.limit("5 per hour")
def signup():
    data = request_object()
    if data is None:
        return json_error("A JSON object is required.", 400)
    email = data.get("email")
    password = data.get("password")
    if not isinstance(email, str) or not isinstance(password, str):
        return json_error("Email and password are required.", 400)
    email = email.strip().lower()
    if not email or not password:
        return json_error("Email and password are required.", 400)
    if len(email) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        return json_error("Enter a valid email address.", 400)
    if len(password) < 8 or len(password) > 128:
        return json_error("Password must be between 8 and 128 characters.", 400)
    ensure_database_indexes()
    try:
        result = users.insert_one(
            {
                "email": email,
                "password_hash": generate_password_hash(password),
                "auth_version": 0,
                "created_at": datetime.now(timezone.utc),
            }
        )
    except DuplicateKeyError:
        return database_error_response(
            "DATABASE_CONFLICT", "This request conflicts with existing data.", 409
        )
    session.clear()
    session.permanent = True
    session["user_id"] = str(result.inserted_id)
    session["auth_version"] = 0
    return jsonify({"user": {"id": str(result.inserted_id), "email": email}}), 201


@app.post("/api/auth/login")
@limiter.limit("10 per minute; 50 per hour")
def login():
    data = request_object()
    if data is None:
        return json_error("A JSON object is required.", 400)
    email = data.get("email")
    password = data.get("password")
    if not isinstance(email, str) or not isinstance(password, str):
        return json_error("Email and password are required.", 400)
    email = email.strip().lower()
    if not email or not password:
        return json_error("Email and password are required.", 400)
    ensure_database_indexes()
    user = users.find_one({"email": email})
    if (
        not user
        or not isinstance(user.get("password_hash"), str)
        or not check_password_hash(user["password_hash"], password)
    ):
        return json_error("Incorrect email or password.", 401)
    session.clear()
    session.permanent = True
    session["user_id"] = str(user["_id"])
    session["auth_version"] = user_auth_version(user)
    return jsonify({"user": {"id": str(user["_id"]), "email": email}})


@app.post("/api/auth/logout")
@limiter.limit("30 per minute")
def logout():
    uid = current_user_id()
    auth_version = session.get("auth_version", 0)
    session.clear()
    if uid:
        query = {"_id": uid}
        if type(auth_version) is int and auth_version > 0:
            query["auth_version"] = auth_version
        else:
            query["$or"] = [
                {"auth_version": 0},
                {"auth_version": {"$exists": False}},
            ]
        result = users.update_one(query, {"$inc": {"auth_version": 1}})
        if result.matched_count != 1:
            return json_error("Please sign in to continue.", 401)
    return jsonify({"message": "Signed out successfully."})


@app.get("/api/auth/providers")
def auth_providers():
    return jsonify({"providers": sorted(oauth_clients)})


@app.get("/api/auth/oauth/<provider>")
@limiter.limit("10 per minute")
def oauth_start(provider):
    config = oauth_clients.get(provider)
    if not config:
        return json_error("This sign-in provider is not configured.", 503)
    state = secrets.token_urlsafe(32)
    session["oauth_state"] = state
    session["oauth_provider"] = provider
    callback_url = oauth_callback_url(provider)
    if provider == "google":
        authorization_url = "https://accounts.google.com/o/oauth2/v2/auth"
        params = {
            "client_id": config["client_id"],
            "redirect_uri": callback_url,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
        }
    else:
        authorization_url = "https://github.com/login/oauth/authorize"
        params = {
            "client_id": config["client_id"],
            "redirect_uri": callback_url,
            "scope": "read:user user:email",
            "state": state,
        }
    return redirect(f"{authorization_url}?{urlencode(params)}")


@app.get("/api/auth/oauth/<provider>/callback")
@limiter.limit("30 per minute")
def oauth_callback(provider):
    expected_state = session.pop("oauth_state", None)
    expected_provider = session.pop("oauth_provider", None)
    received_state = request.args.get("state", "")
    login_url = f"{origins[0].rstrip('/')}/login"
    if (
        provider not in oauth_clients
        or expected_provider != provider
        or not isinstance(expected_state, str)
        or not secrets.compare_digest(expected_state, received_state)
    ):
        return redirect(f"{login_url}?error=oauth_state")
    if request.args.get("error") or not request.args.get("code"):
        return redirect(f"{login_url}?error=oauth_failed")
    try:
        provider_id, email = oauth_identity(provider, request.args["code"])
        ensure_database_indexes()
        user = user_for_oauth(provider, provider_id, email)
    except OAuthProviderError:
        app.logger.warning("OAuth sign-in failed for provider %s", provider)
        return redirect(f"{login_url}?error=oauth_failed")
    session.clear()
    session.permanent = True
    session["user_id"] = str(user["_id"])
    session["auth_version"] = user_auth_version(user)
    return redirect(origins[0].rstrip("/"))


@app.post("/api/auth/forgot-password")
@limiter.limit("5 per hour")
def forgot_password():
    data = request_object()
    if data is None or not isinstance(data.get("email"), str):
        return json_error("A valid email address is required.", 400)
    email = data["email"].strip().lower()
    if len(email) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        return json_error("A valid email address is required.", 400)
    if not smtp_enabled:
        return json_error("Password recovery is not configured on this server.", 503)
    user = users.find_one({"email": email})
    if user:
        token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        users.update_one(
            {"_id": user["_id"]},
            {
                "$set": {
                    "password_reset_hash": token_hash,
                    "password_reset_expires_at": datetime.now(timezone.utc) + timedelta(minutes=30),
                }
            },
        )
        try:
            send_password_reset_email(email, token)
        except (OSError, smtplib.SMTPException) as error:
            app.logger.error("Password reset email delivery failed (%s)", type(error).__name__)
    return (
        jsonify({"message": "If an account exists for this email, reset instructions will be sent."}),
        202,
    )


@app.post("/api/auth/reset-password")
@limiter.limit("10 per hour")
def reset_password():
    data = request_object()
    if data is None:
        return json_error("A JSON object is required.", 400)
    token = data.get("token")
    password = data.get("password")
    if not isinstance(token, str) or not token or len(token) > 256:
        return json_error("This password reset link is invalid or expired.", 400)
    if not isinstance(password, str) or len(password) < 8 or len(password) > 128:
        return json_error("Password must be between 8 and 128 characters.", 400)
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc)
    user = users.find_one(
        {
            "password_reset_hash": token_hash,
            "password_reset_expires_at": {"$gt": now},
        }
    )
    if not user:
        return json_error("This password reset link is invalid or expired.", 400)
    new_auth_version = user_auth_version(user) + 1
    result = users.update_one(
        {
            "_id": user["_id"],
            "password_reset_hash": token_hash,
            "password_reset_expires_at": {"$gt": now},
        },
        {
            "$set": {
                "password_hash": generate_password_hash(password),
                "auth_version": new_auth_version,
            },
            "$unset": {
                "password_reset_hash": "",
                "password_reset_expires_at": "",
            },
        },
    )
    if result.matched_count != 1:
        return json_error("This password reset link is invalid or expired.", 400)
    session.clear()
    session.permanent = True
    session["user_id"] = str(user["_id"])
    session["auth_version"] = new_auth_version
    return jsonify({"message": "Password updated successfully."})


@app.get("/api/lists")
@login_required
def get_lists():
    uid = current_user_id()
    found = lists.find(
        {"$or": [{"user_id": uid}, {"members.user_id": uid}]}
    ).sort("created_at", DESCENDING)
    return jsonify({"lists": [list_json(doc, uid) for doc in found]})


@app.post("/api/lists")
@login_required
def create_list():
    data = request_object()
    if data is None:
        return json_error("A JSON object is required.", 400)
    name = data.get("name")
    if not isinstance(name, str):
        return json_error("List name must be between 1 and 80 characters.", 400)
    name = name.strip()
    if not name or len(name) > 80:
        return json_error("List name must be between 1 and 80 characters.", 400)
    doc = {
        "user_id": current_user_id(),
        "name": name,
        "members": [],
        "created_at": datetime.now(timezone.utc),
    }
    result = lists.insert_one(doc)
    doc["_id"] = result.inserted_id
    return jsonify({"list": list_json(doc, doc["user_id"])}), 201


@app.route("/api/lists/<list_id>", methods=["PATCH", "DELETE"])
@login_required
def update_delete_list(list_id):
    uid = current_user_id()
    doc, error = owner_list_or_error(list_id, uid)
    if error:
        return error
    if request.method == "PATCH":
        data = request_object()
        if data is None:
            return json_error("A JSON object is required.", 400)
        name = data.get("name")
        if not isinstance(name, str):
            return json_error("List name must be between 1 and 80 characters.", 400)
        name = name.strip()
        if not name or len(name) > 80:
            return json_error("List name must be between 1 and 80 characters.", 400)
        lists.update_one({"_id": doc["_id"], "user_id": uid}, {"$set": {"name": name}})
        doc["name"] = name
        return jsonify({"list": list_json(doc, uid)})
    items.delete_many({"list_id": doc["_id"], "user_id": uid})
    lists.delete_one({"_id": doc["_id"], "user_id": uid})
    invitations.delete_many({"list_id": doc["_id"]})
    return jsonify({"message": "List deleted."})


@app.get("/api/lists/<list_id>/items")
@login_required
def get_items(list_id):
    uid = current_user_id()
    doc = accessible_list(list_id, uid)
    if not doc:
        return json_error("List not found.", 404)
    found = items.find({"list_id": doc["_id"], "user_id": doc["user_id"]}).sort(
        [("done", ASCENDING), ("position", ASCENDING), ("created_at", ASCENDING)]
    )
    return jsonify({"items": [item_json(item) for item in found]})


@app.post("/api/lists/<list_id>/items")
@login_required
def create_item(list_id):
    uid = current_user_id()
    doc = accessible_list(list_id, uid)
    if not doc:
        return json_error("List not found.", 404)
    if not can_edit_tasks(doc, uid):
        return json_error("You can view this list but cannot edit its tasks.", 403)
    data = request_object()
    if data is None:
        return json_error("A JSON object is required.", 400)
    text = data.get("text")
    if not isinstance(text, str):
        return json_error("Task text must be between 1 and 240 characters.", 400)
    text = text.strip()
    if not text or len(text) > 240:
        return json_error("Task text must be between 1 and 240 characters.", 400)
    due_date = data.get("dueDate")
    if not valid_due_date(due_date):
        return json_error("Due date must be a valid YYYY-MM-DD date or null.", 400)
    latest = items.find_one(
        {
            "list_id": doc["_id"],
            "user_id": doc["user_id"],
            "position": {"$exists": True},
        },
        {"position": 1},
        sort=[("position", DESCENDING)],
    )
    item = {
        "list_id": doc["_id"],
        "user_id": doc["user_id"],
        "text": text,
        "done": False,
        "due_date": due_date,
        "position": (latest or {}).get("position", -1) + 1,
        "created_at": datetime.now(timezone.utc),
    }
    result = items.insert_one(item)
    item["_id"] = result.inserted_id
    return jsonify({"item": item_json(item)}), 201


@app.route("/api/lists/<list_id>/items/<item_id>", methods=["PATCH", "DELETE"])
@login_required
def update_delete_item(list_id, item_id):
    uid = current_user_id()
    parent = accessible_list(list_id, uid)
    iid = valid_object_id(item_id)
    if not parent or iid is None:
        return json_error("Item not found.", 404)
    if not can_edit_tasks(parent, uid):
        return json_error("You can view this list but cannot edit its tasks.", 403)
    query = {"_id": iid, "list_id": parent["_id"], "user_id": parent["user_id"]}
    item = items.find_one(query)
    if not item:
        return json_error("Item not found.", 404)
    if request.method == "PATCH":
        data = request_object()
        if data is None:
            return json_error("A JSON object is required.", 400)
        changes = {}
        if "text" in data:
            text = data["text"]
            if not isinstance(text, str):
                return json_error("Task text must be between 1 and 240 characters.", 400)
            text = text.strip()
            if not text or len(text) > 240:
                return json_error("Task text must be between 1 and 240 characters.", 400)
            changes["text"] = text
        if "done" in data:
            if not isinstance(data["done"], bool):
                return json_error("Done must be true or false.", 400)
            changes["done"] = data["done"]
        if "dueDate" in data:
            if not valid_due_date(data["dueDate"]):
                return json_error("Due date must be a valid YYYY-MM-DD date or null.", 400)
            changes["due_date"] = data["dueDate"]
        if not changes:
            return json_error("No valid changes supplied.", 400)
        items.update_one(query, {"$set": changes})
        item.update(changes)
        return jsonify({"item": item_json(item)})
    items.delete_one(query)
    return jsonify({"message": "Item deleted."})


@app.put("/api/lists/<list_id>/items/order")
@login_required
def reorder_items(list_id):
    uid = current_user_id()
    parent = accessible_list(list_id, uid)
    if not parent:
        return json_error("List not found.", 404)
    if not can_edit_tasks(parent, uid):
        return json_error("You can view this list but cannot edit its tasks.", 403)
    data = request_object()
    if data is None or not isinstance(data.get("itemIds"), list):
        return json_error("A complete ordered itemIds array is required.", 400)
    item_ids = data["itemIds"]
    item_oids = [valid_object_id(item_id) for item_id in item_ids]
    if any(item_id is None for item_id in item_oids) or len(set(item_oids)) != len(item_oids):
        return json_error("Item IDs must be valid and unique.", 400)
    existing_ids = {
        item["_id"]
        for item in items.find(
            {"list_id": parent["_id"], "user_id": parent["user_id"]},
            {"_id": 1},
        )
    }
    if set(item_oids) != existing_ids:
        return json_error("The ordered item IDs must match this list's tasks.", 400)
    if item_oids:
        items.bulk_write(
            [
                UpdateOne(
                    {
                        "_id": item_id,
                        "list_id": parent["_id"],
                        "user_id": parent["user_id"],
                    },
                    {"$set": {"position": position}},
                )
                for position, item_id in enumerate(item_oids)
            ]
        )
    return jsonify({"message": "Task order saved."})


@app.delete("/api/lists/<list_id>/items/completed")
@login_required
def clear_completed_items(list_id):
    uid = current_user_id()
    parent = accessible_list(list_id, uid)
    if not parent:
        return json_error("List not found.", 404)
    if not can_edit_tasks(parent, uid):
        return json_error("You can view this list but cannot edit its tasks.", 403)
    result = items.delete_many(
        {"list_id": parent["_id"], "user_id": parent["user_id"], "done": True}
    )
    return jsonify({"deletedCount": result.deleted_count})


@app.get("/api/lists/<list_id>/members")
@login_required
def get_list_members(list_id):
    uid = current_user_id()
    parent, error = owner_list_or_error(list_id, uid)
    if error:
        return error
    members = []
    owner = users.find_one({"_id": parent["user_id"]}, {"email": 1})
    members.append(
        {
            "userId": str(parent["user_id"]),
            "email": owner.get("email", "") if owner else "",
            "role": "owner",
        }
    )
    for member in parent.get("members", []):
        user = users.find_one({"_id": member["user_id"]}, {"email": 1})
        members.append(
            {
                "userId": str(member["user_id"]),
                "email": user.get("email", "") if user else "",
                "role": member["role"],
            }
        )
    now = datetime.now(timezone.utc)
    pending = invitations.find(
        {"list_id": parent["_id"], "expires_at": {"$gt": now}},
        {"email": 1, "role": 1, "expires_at": 1},
    )
    return jsonify(
        {
            "members": members,
            "invitations": [
                {
                    "id": str(invitation["_id"]),
                    "email": invitation["email"],
                    "role": invitation["role"],
                    "expiresAt": utc_isoformat(invitation["expires_at"]),
                }
                for invitation in pending
            ],
        }
    )


@app.post("/api/lists/<list_id>/invitations")
@login_required
def create_list_invitation(list_id):
    uid = current_user_id()
    parent, error = owner_list_or_error(list_id, uid)
    if error:
        return error
    data = request_object()
    if data is None:
        return json_error("A JSON object is required.", 400)
    email = data.get("email")
    role = data.get("role")
    expires_in_hours = data.get("expiresInHours", 72)
    if not isinstance(email, str):
        return json_error("Enter a valid invitation email address.", 400)
    email = email.strip().lower()
    if len(email) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        return json_error("Enter a valid invitation email address.", 400)
    if not isinstance(role, str) or role not in {"editor", "viewer"}:
        return json_error("Role must be editor or viewer.", 400)
    if type(expires_in_hours) is not int or not 1 <= expires_in_hours <= 168:
        return json_error("Invitation expiry must be between 1 and 168 hours.", 400)
    owner = users.find_one({"_id": uid}, {"email": 1})
    if owner and owner.get("email") == email:
        return json_error("You already own this list.", 409)
    invited_user = users.find_one({"email": email}, {"_id": 1})
    if invited_user and (
        invited_user["_id"] == parent["user_id"]
        or any(
            member.get("user_id") == invited_user["_id"]
            for member in parent.get("members", [])
        )
    ):
        return json_error("This account already has access to the list.", 409)

    invitations.delete_many({"list_id": parent["_id"], "email": email})
    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(timezone.utc) + timedelta(hours=expires_in_hours)
    invitation = {
        "list_id": parent["_id"],
        "email": email,
        "role": role,
        "inviter_id": uid,
        "token_hash": hashlib.sha256(token.encode("utf-8")).hexdigest(),
        "created_at": datetime.now(timezone.utc),
        "expires_at": expires_at,
    }
    result = invitations.insert_one(invitation)
    invitation_url = f"{origins[0].rstrip('/')}/accept-invitation?token={token}"
    return (
        jsonify(
            {
                "invitation": {
                    "id": str(result.inserted_id),
                    "email": email,
                    "role": role,
                    "expiresAt": expires_at.isoformat(),
                    "acceptUrl": invitation_url,
                }
            }
        ),
        201,
    )


@app.patch("/api/lists/<list_id>/members/<member_id>")
@login_required
def update_list_member(list_id, member_id):
    uid = current_user_id()
    parent, error = owner_list_or_error(list_id, uid)
    if error:
        return error
    member_oid = valid_object_id(member_id)
    if member_oid is None or member_oid == parent["user_id"]:
        return json_error("Member not found.", 404)
    data = request_object()
    role = data.get("role") if data else None
    if not isinstance(role, str) or role not in {"editor", "viewer"}:
        return json_error("Role must be editor or viewer.", 400)
    result = lists.update_one(
        {"_id": parent["_id"], "members.user_id": member_oid},
        {"$set": {"members.$.role": role}},
    )
    if result.matched_count != 1:
        return json_error("Member not found.", 404)
    return jsonify({"message": "Member role updated."})


@app.delete("/api/lists/<list_id>/members/<member_id>")
@login_required
def remove_list_member(list_id, member_id):
    uid = current_user_id()
    parent, error = owner_list_or_error(list_id, uid)
    if error:
        return error
    member_oid = valid_object_id(member_id)
    if member_oid is None or member_oid == parent["user_id"]:
        return json_error("Member not found.", 404)
    result = lists.update_one(
        {"_id": parent["_id"], "members.user_id": member_oid},
        {"$pull": {"members": {"user_id": member_oid}}},
    )
    if result.matched_count != 1:
        return json_error("Member not found.", 404)
    return jsonify({"message": "Member removed."})


@app.delete("/api/lists/<list_id>/invitations/<invitation_id>")
@login_required
def cancel_list_invitation(list_id, invitation_id):
    uid = current_user_id()
    parent, error = owner_list_or_error(list_id, uid)
    if error:
        return error
    invitation_oid = valid_object_id(invitation_id)
    if invitation_oid is None:
        return json_error("Invitation not found.", 404)
    result = invitations.delete_one(
        {"_id": invitation_oid, "list_id": parent["_id"]}
    )
    if result.deleted_count != 1:
        return json_error("Invitation not found.", 404)
    return jsonify({"message": "Invitation cancelled."})


@app.get("/api/invitations/<token>")
def get_invitation(token):
    if not token or len(token) > 256:
        return json_error("Invitation not found or expired.", 404)
    now = datetime.now(timezone.utc)
    invitation = invitations.find_one(
        {
            "token_hash": hashlib.sha256(token.encode("utf-8")).hexdigest(),
            "expires_at": {"$gt": now},
        }
    )
    if not invitation:
        return json_error("Invitation not found or expired.", 404)
    parent = lists.find_one({"_id": invitation["list_id"]}, {"name": 1})
    if not parent:
        return json_error("Invitation not found or expired.", 404)
    return jsonify(
        {
            "invitation": {
                "listName": parent["name"],
                "email": invitation["email"],
                "role": invitation["role"],
                "expiresAt": utc_isoformat(invitation["expires_at"]),
            }
        }
    )


@app.post("/api/invitations/accept")
@login_required
@limiter.limit("10 per minute")
def accept_invitation():
    data = request_object()
    token = data.get("token") if data else None
    if not isinstance(token, str) or not token or len(token) > 256:
        return json_error("Invitation not found or expired.", 404)
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc)
    uid = current_user_id()
    user = users.find_one({"_id": uid}, {"email": 1})
    if not user:
        return json_error("Please sign in to continue.", 401)
    try:
        with mongo.start_session() as mongo_session:
            with mongo_session.start_transaction():
                invitation = invitations.find_one(
                    {"token_hash": token_hash, "expires_at": {"$gt": now}},
                    session=mongo_session,
                )
                if not invitation:
                    return json_error("Invitation not found or expired.", 404)
                if user.get("email") != invitation["email"]:
                    return json_error(
                        "Sign in with the email address this invitation was sent to.", 403
                    )
                parent = lists.find_one(
                    {"_id": invitation["list_id"]}, session=mongo_session
                )
                if not parent:
                    return json_error("The shared list no longer exists.", 410)
                if parent["user_id"] == uid or list_role(parent, uid):
                    return json_error("This account already has access to the list.", 409)
                result = lists.update_one(
                    {
                        "_id": parent["_id"],
                        "user_id": {"$ne": uid},
                        "members.user_id": {"$ne": uid},
                    },
                    {
                        "$addToSet": {
                            "members": {
                                "user_id": uid,
                                "role": invitation["role"],
                                "joined_at": now,
                            }
                        }
                    },
                    session=mongo_session,
                )
                if result.matched_count != 1:
                    return json_error("This account already has access to the list.", 409)
                consumed = invitations.delete_one(
                    {
                        "_id": invitation["_id"],
                        "token_hash": token_hash,
                        "expires_at": {"$gt": now},
                    },
                    session=mongo_session,
                )
                if consumed.deleted_count != 1:
                    raise RuntimeError("Invitation was concurrently consumed")
    except RuntimeError as error:
        if str(error) == "Invitation was concurrently consumed":
            return json_error("Invitation not found or expired.", 404)
        raise
    parent.setdefault("members", []).append(
        {"user_id": uid, "role": invitation["role"], "joined_at": now}
    )
    return jsonify({"list": list_json(parent, uid)})


@app.errorhandler(413)
def too_large(_error):
    return json_error("Request body is too large.", 413)


@app.errorhandler(404)
def not_found(_error):
    return json_error("The requested resource was not found.", 404)


@app.errorhandler(405)
def method_not_allowed(_error):
    return json_error("The request method is not allowed.", 405)


def log_database_error(error, category):
    error_code = getattr(error, "code", None)
    message = str(error).lower()
    if "certificate verify failed" in message or "certificateverifyfailed" in message:
        detail = "tls_certificate_verification"
    elif "hostname" in message and "match" in message:
        detail = "tls_hostname_verification"
    elif ("ssl" in message or "tls" in message) and (
        "timed out" in message or "timeout" in message
    ):
        detail = "tls_handshake_timeout"
    elif "ssl" in message or "tls" in message:
        detail = "tls_negotiation"
    elif any(marker in message for marker in ("nameserver", "dns", "srv", "name resolution")):
        detail = "dns_srv_resolution"
    elif "timed out" in message or "timeout" in message:
        detail = "connection_timeout"
    else:
        detail = "unclassified"
    app.logger.error(
        "MongoDB request failed: category=%s endpoint=%s method=%s type=%s code=%s detail=%s",
        category,
        request.endpoint or "unknown",
        request.method,
        type(error).__name__,
        error_code if type(error_code) is int else "none",
        detail,
    )


@app.errorhandler(DuplicateKeyError)
def duplicate_database_record(error):
    log_database_error(error, "duplicate_record")
    return database_error_response(
        "DATABASE_CONFLICT", "This request conflicts with existing data.", 409
    )


@app.errorhandler(ConnectionFailure)
def database_connection_unavailable(error):
    log_database_error(error, "connection_unavailable")
    return database_error_response(
        "DATABASE_UNAVAILABLE",
        "We're having trouble connecting to our database. Please try again shortly.",
        503,
    )


@app.errorhandler(OperationFailure)
def database_operation_failed(error):
    if error.code in {13, 18}:
        log_database_error(error, "authentication_or_authorization_failure")
        return database_error_response(
            "DATABASE_UNAVAILABLE",
            "We're having trouble connecting to our database. Please try again shortly.",
            503,
        )
    log_database_error(error, "operation_failure")
    return database_error_response(
        "DATABASE_OPERATION_FAILED",
        "The request could not be completed. Please try again.",
        500,
    )


@app.errorhandler(PyMongoError)
def database_operation_error(error):
    log_database_error(error, "driver_failure")
    return database_error_response(
        "DATABASE_OPERATION_FAILED",
        "The request could not be completed. Please try again.",
        500,
    )


@app.errorhandler(500)
def internal_error(error):
    cause = getattr(error, "original_exception", None)
    app.logger.error("Unhandled request failed (%s)", type(cause or error).__name__)
    return json_error("An unexpected server error occurred.", 500)


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 5001)),
        debug=app_environment == "development" and os.environ.get("FLASK_DEBUG") == "1",
    )
