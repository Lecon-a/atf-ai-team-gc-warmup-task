import os
import re
from datetime import datetime, timedelta, timezone
from functools import wraps
from threading import Lock
from urllib.parse import urlsplit

from bson import ObjectId
from bson.errors import InvalidId
from dotenv import load_dotenv
from flask import Flask, jsonify, request, session
from flask_cors import CORS
from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.errors import ConfigurationError, DuplicateKeyError, PyMongoError
from werkzeug.security import check_password_hash, generate_password_hash

load_dotenv()


def required_env(name):
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"{name} is required. Configure it in the environment or backend/.env.")
    return value


session_secret = required_env("SESSION_SECRET")
if len(session_secret) < 32 or not session_secret.strip():
    raise RuntimeError("SESSION_SECRET must contain at least 32 non-whitespace characters.")

app_environment = os.environ.get("APP_ENV", "development").lower()
if app_environment not in {"development", "production"}:
    raise RuntimeError("APP_ENV must be either 'development' or 'production'.")

mongodb_uri = required_env("MONGODB_URI")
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
    parsed_origin = urlsplit(origin)
    if parsed_origin.scheme not in {"http", "https"} or not parsed_origin.netloc or parsed_origin.path:
        raise RuntimeError("FRONTEND_ORIGINS must contain comma-separated origins without paths.")
if app_environment == "production":
    if "FRONTEND_ORIGINS" not in os.environ:
        raise RuntimeError("FRONTEND_ORIGINS must be configured in production.")
    if not cookie_secure:
        raise RuntimeError("COOKIE_SECURE must be true in production.")
    if any(not origin.startswith("https://") for origin in origins):
        raise RuntimeError("Production FRONTEND_ORIGINS must use HTTPS.")

try:
    mongo = MongoClient(mongodb_uri, serverSelectionTimeoutMS=5001)
except ConfigurationError:
    raise RuntimeError("MONGODB_URI is invalid. Use the connection string provided by MongoDB Atlas.") from None

db = mongo[os.environ.get("MONGODB_DB", "donezo")]
users, lists, items = db.users, db.lists, db.items
_database_indexes_ready = False
_database_index_lock = Lock()

app = Flask(__name__)
app.config.update(
    SECRET_KEY=session_secret,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=cookie_secure,
    SESSION_COOKIE_SAMESITE=cookie_samesite,
    PERMANENT_SESSION_LIFETIME=timedelta(days=7),
    MAX_CONTENT_LENGTH=1 * 1024 * 1024,
)
CORS(app, resources={r"/api/*": {"origins": origins}}, supports_credentials=True)


def ensure_database_indexes():
    global _database_indexes_ready
    if _database_indexes_ready:
        return
    with _database_index_lock:
        if _database_indexes_ready:
            return
        users.create_index([("email", ASCENDING)], unique=True)
        lists.create_index([("user_id", ASCENDING), ("created_at", DESCENDING)])
        items.create_index([("list_id", ASCENDING), ("created_at", ASCENDING)])
        _database_indexes_ready = True


def json_error(message, status):
    return jsonify({"error": message}), status


def request_object():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else None


def valid_object_id(value):
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        return None


def current_user_id():
    value = session.get("user_id")
    return valid_object_id(value) if isinstance(value, str) else None


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not current_user_id():
            return json_error("Please sign in to continue.", 401)
        ensure_database_indexes()
        return fn(*args, **kwargs)

    return wrapper


@app.before_request
def protect_mutating_requests():
    if request.method not in {"POST", "PATCH", "PUT", "DELETE"}:
        return None
    origin = request.headers.get("Origin")
    if origin and origin not in origins:
        return json_error("Request origin is not allowed.", 403)
    if not origin and request.headers.get("Sec-Fetch-Site") == "cross-site":
        return json_error("Request origin is not allowed.", 403)
    return None


def list_json(doc):
    open_count = items.count_documents(
        {"list_id": doc["_id"], "user_id": doc["user_id"], "done": False}
    )
    return {"id": str(doc["_id"]), "name": doc["name"], "openCount": open_count}


def item_json(doc):
    return {"id": str(doc["_id"]), "text": doc["text"], "done": bool(doc.get("done", False))}


def owned_list(list_id, user_id):
    oid = valid_object_id(list_id)
    if oid is None:
        return None
    return lists.find_one({"_id": oid, "user_id": user_id})


@app.get("/api/health")
def health():
    mongo.admin.command("ping")
    return jsonify({"status": "ok", "service": "donezo-api"})


@app.post("/api/auth/signup")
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
                "created_at": datetime.now(timezone.utc),
            }
        )
    except DuplicateKeyError:
        return json_error("An account with this email already exists.", 409)
    session.clear()
    session.permanent = True
    session["user_id"] = str(result.inserted_id)
    return jsonify({"user": {"id": str(result.inserted_id), "email": email}}), 201


@app.post("/api/auth/login")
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
    if not user or not check_password_hash(user["password_hash"], password):
        return json_error("Incorrect email or password.", 401)
    session.clear()
    session.permanent = True
    session["user_id"] = str(user["_id"])
    return jsonify({"user": {"id": str(user["_id"]), "email": email}})


@app.post("/api/auth/logout")
def logout():
    session.clear()
    return jsonify({"message": "Signed out successfully."})


@app.get("/api/lists")
@login_required
def get_lists():
    uid = current_user_id()
    found = lists.find({"user_id": uid}).sort("created_at", DESCENDING)
    return jsonify({"lists": [list_json(doc) for doc in found]})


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
        "created_at": datetime.now(timezone.utc),
    }
    result = lists.insert_one(doc)
    doc["_id"] = result.inserted_id
    return jsonify({"list": list_json(doc)}), 201


@app.route("/api/lists/<list_id>", methods=["PATCH", "DELETE"])
@login_required
def update_delete_list(list_id):
    uid = current_user_id()
    doc = owned_list(list_id, uid)
    if not doc:
        return json_error("List not found.", 404)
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
        return jsonify({"list": list_json(doc)})
    items.delete_many({"list_id": doc["_id"], "user_id": uid})
    lists.delete_one({"_id": doc["_id"], "user_id": uid})
    return jsonify({"message": "List deleted."})


@app.get("/api/lists/<list_id>/items")
@login_required
def get_items(list_id):
    uid = current_user_id()
    doc = owned_list(list_id, uid)
    if not doc:
        return json_error("List not found.", 404)
    found = items.find({"list_id": doc["_id"], "user_id": uid}).sort(
        [("done", ASCENDING), ("created_at", ASCENDING)]
    )
    return jsonify({"items": [item_json(item) for item in found]})


@app.post("/api/lists/<list_id>/items")
@login_required
def create_item(list_id):
    uid = current_user_id()
    doc = owned_list(list_id, uid)
    if not doc:
        return json_error("List not found.", 404)
    data = request_object()
    if data is None:
        return json_error("A JSON object is required.", 400)
    text = data.get("text")
    if not isinstance(text, str):
        return json_error("Task text must be between 1 and 240 characters.", 400)
    text = text.strip()
    if not text or len(text) > 240:
        return json_error("Task text must be between 1 and 240 characters.", 400)
    item = {
        "list_id": doc["_id"],
        "user_id": uid,
        "text": text,
        "done": False,
        "created_at": datetime.now(timezone.utc),
    }
    result = items.insert_one(item)
    item["_id"] = result.inserted_id
    return jsonify({"item": item_json(item)}), 201


@app.route("/api/lists/<list_id>/items/<item_id>", methods=["PATCH", "DELETE"])
@login_required
def update_delete_item(list_id, item_id):
    uid = current_user_id()
    parent = owned_list(list_id, uid)
    iid = valid_object_id(item_id)
    if not parent or iid is None:
        return json_error("Item not found.", 404)
    query = {"_id": iid, "list_id": parent["_id"], "user_id": uid}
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
        if not changes:
            return json_error("No valid changes supplied.", 400)
        items.update_one(query, {"$set": changes})
        item.update(changes)
        return jsonify({"item": item_json(item)})
    items.delete_one(query)
    return jsonify({"message": "Item deleted."})


@app.errorhandler(413)
def too_large(_error):
    return json_error("Request body is too large.", 413)


@app.errorhandler(404)
def not_found(_error):
    return json_error("The requested resource was not found.", 404)


@app.errorhandler(405)
def method_not_allowed(_error):
    return json_error("The request method is not allowed.", 405)


@app.errorhandler(PyMongoError)
def database_unavailable(error):
    app.logger.error("MongoDB request failed (%s)", type(error).__name__, exc_info=True)
    return json_error("The database is temporarily unavailable. Please try again.", 503)


@app.errorhandler(500)
def internal_error(_error):
    return json_error("An unexpected server error occurred.", 500)


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 5001)),
        debug=os.environ.get("FLASK_DEBUG") == "1",
    )
