import os
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch
from urllib.parse import parse_qs, urlsplit

from bson import ObjectId
from pymongo.errors import DuplicateKeyError, OperationFailure, ServerSelectionTimeoutError
from werkzeug.security import check_password_hash

os.environ.setdefault("SESSION_SECRET", "unit-test-secret-value-at-least-32-characters")
os.environ.setdefault("MONGODB_URI", "mongodb://localhost:27017/donezo-test")
os.environ.setdefault("COOKIE_SECURE", "false")
os.environ.setdefault("SESSION_COOKIE_SAMESITE", "Lax")
os.environ.setdefault("FRONTEND_ORIGINS", "http://localhost:3000")

import app as backend


class BackendApiTests(unittest.TestCase):
    def setUp(self):
        backend.app.config.update(TESTING=True)
        backend.limiter.reset()
        self.client = backend.app.test_client()
        self.client.environ_base["HTTP_ORIGIN"] = "http://localhost:3000"
        self.previous_indexes_ready = backend._database_indexes_ready
        backend._database_indexes_ready = True
        self.addCleanup(self.restore_index_state)
        user_lookup = patch.object(backend.users, "find_one", return_value={"auth_version": 0})
        user_lookup.start()
        self.addCleanup(user_lookup.stop)

    def restore_index_state(self):
        backend._database_indexes_ready = self.previous_indexes_ready
        backend.app.config.update(TESTING=False)

    def authenticate(self, user_id=None):
        with self.client.session_transaction() as flask_session:
            flask_session["user_id"] = str(user_id or ObjectId())

    def test_protected_route_requires_authentication(self):
        response = self.client.get("/api/lists")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json["error"], "Please sign in to continue.")

    def test_protected_route_rejects_revoked_session(self):
        self.authenticate()
        with patch.object(backend.users, "find_one", return_value={"auth_version": 1}):
            response = self.client.get("/api/lists")
        self.assertEqual(response.status_code, 401)
        with self.client.session_transaction() as flask_session:
            self.assertNotIn("user_id", flask_session)

    def test_cross_origin_logout_is_rejected(self):
        response = self.client.post(
            "/api/auth/logout",
            headers={"Origin": "https://untrusted.example"},
        )
        self.assertEqual(response.status_code, 403)

    def test_mutations_require_a_trusted_origin_or_referer(self):
        no_origin_client = backend.app.test_client()
        response = no_origin_client.post("/api/auth/logout")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json["error"], "A trusted request origin is required.")

        referer_client = backend.app.test_client()
        response = referer_client.post(
            "/api/auth/logout",
            headers={"Referer": "http://localhost:3000/settings"},
        )
        self.assertEqual(response.status_code, 200)

    def test_invalid_origin_is_rejected_even_with_trusted_referer(self):
        response = self.client.post(
            "/api/auth/logout",
            headers={
                "Origin": "https://untrusted.example",
                "Referer": "http://localhost:3000/settings",
            },
        )
        self.assertEqual(response.status_code, 403)

    def test_login_rate_limit_returns_safe_429_across_requests(self):
        with patch.object(backend.users, "find_one", return_value=None):
            responses = [
                self.client.post(
                    "/api/auth/login",
                    json={"email": "missing@example.com", "password": "wrong-password"},
                )
                for _ in range(11)
            ]
        self.assertTrue(all(response.status_code == 401 for response in responses[:10]))
        self.assertEqual(responses[10].status_code, 429)
        self.assertEqual(
            responses[10].json,
            {"error": "Too many requests. Please wait and try again."},
        )

    def test_cors_allows_credentials_only_for_configured_origins(self):
        response = self.client.post(
            "/api/auth/logout",
            headers={"Origin": "http://localhost:3000"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.headers.get("Access-Control-Allow-Origin"),
            "http://localhost:3000",
        )
        self.assertEqual(response.headers.get("Access-Control-Allow-Credentials"), "true")

    def test_production_environment_requires_secure_origin_and_cookie_settings(self):
        backend_dir = Path(__file__).resolve().parents[1]
        safe_env = {
            "PATH": os.environ.get("PATH", ""),
            "PYTHONPATH": str(backend_dir),
            "PYTHON_DOTENV_DISABLED": "1",
            "SESSION_SECRET": "production-test-secret-value-at-least-32-chars",
            "MONGODB_URI": "mongodb://localhost:27017/donezo-config-test",
            "RATELIMIT_STORAGE_URI": "redis://localhost:6379/0",
            "APP_ENV": "production",
            "FRONTEND_ORIGINS": "https://app.example.test",
            "BACKEND_BASE_URL": "https://api.example.test",
            "COOKIE_SECURE": "true",
            "SESSION_COOKIE_SAMESITE": "None",
        }

        def import_with(overrides):
            environment = {**safe_env, **overrides}
            return subprocess.run(
                [sys.executable, "-c", "import app"],
                cwd=backend_dir,
                env=environment,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )

        valid_config = import_with({})
        self.assertEqual(valid_config.returncode, 0, valid_config.stderr)
        insecure_cookie = import_with({"SESSION_COOKIE_SAMESITE": "Lax"})
        self.assertNotEqual(insecure_cookie.returncode, 0)
        self.assertIn("SESSION_COOKIE_SAMESITE", insecure_cookie.stderr)
        missing_api_origin = import_with({"BACKEND_BASE_URL": ""})
        self.assertNotEqual(missing_api_origin.returncode, 0)
        self.assertIn("BACKEND_BASE_URL", missing_api_origin.stderr)
        missing_rate_limit_storage = import_with({"RATELIMIT_STORAGE_URI": ""})
        self.assertNotEqual(missing_rate_limit_storage.returncode, 0)
        self.assertIn("RATELIMIT_STORAGE_URI", missing_rate_limit_storage.stderr)
        for result in (insecure_cookie, missing_api_origin, missing_rate_limit_storage):
            self.assertNotIn(safe_env["SESSION_SECRET"], result.stderr)
            self.assertNotIn(safe_env["MONGODB_URI"], result.stderr)

    def test_logout_clears_cookie_and_revokes_legacy_auth_version(self):
        user_id = ObjectId()
        self.authenticate(user_id)
        with patch.object(
            backend.users,
            "update_one",
            return_value=SimpleNamespace(matched_count=1),
        ) as update_user:
            response = self.client.post("/api/auth/logout")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            update_user.call_args.args[0],
            {
                "_id": user_id,
                "$or": [
                    {"auth_version": 0},
                    {"auth_version": {"$exists": False}},
                ],
            },
        )
        self.assertEqual(update_user.call_args.args[1], {"$inc": {"auth_version": 1}})
        with self.client.session_transaction() as flask_session:
            self.assertNotIn("user_id", flask_session)

    def test_logout_without_session_does_not_require_database(self):
        with patch.object(backend.users, "update_one") as update_user:
            response = self.client.post("/api/auth/logout")
        self.assertEqual(response.status_code, 200)
        update_user.assert_not_called()

    def test_unavailable_database_returns_safe_service_error(self):
        unavailable_mongo = SimpleNamespace(
            admin=SimpleNamespace(
                command=Mock(
                    side_effect=ServerSelectionTimeoutError(
                        "TLS handshake timed out; private connection detail"
                    )
                )
            )
        )
        with (
            patch.object(backend, "mongo", unavailable_mongo),
            self.assertLogs(backend.app.logger, level="ERROR") as logs,
        ):
            response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.json,
            {
                "success": False,
                "error": {
                    "code": "DATABASE_UNAVAILABLE",
                    "message": "We're having trouble connecting to our database. Please try again shortly.",
                },
            },
        )
        self.assertNotIn("private connection detail", response.get_data(as_text=True))
        self.assertNotIn("private connection detail", "\n".join(logs.output))
        self.assertIn("ServerSelectionTimeoutError", "\n".join(logs.output))
        self.assertIn("category=connection_unavailable", "\n".join(logs.output))
        self.assertIn("detail=tls_handshake_timeout", "\n".join(logs.output))

    def test_health_check_recovers_after_temporary_connection_failure(self):
        command = Mock(
            side_effect=[ServerSelectionTimeoutError("timeout"), {"ok": 1}]
        )
        available_mongo = SimpleNamespace(admin=SimpleNamespace(command=command))
        with patch.object(backend, "mongo", available_mongo):
            failed = self.client.get("/api/health")
            recovered = self.client.get("/api/health")
        self.assertEqual(failed.status_code, 503)
        self.assertEqual(recovered.status_code, 200)
        self.assertEqual(recovered.json["status"], "ok")
        self.assertEqual(command.call_count, 2)

    def test_session_validation_returns_database_error_without_clearing_session(self):
        user_id = ObjectId()
        self.authenticate(user_id)
        with patch.object(
            backend.users,
            "find_one",
            side_effect=ServerSelectionTimeoutError("timeout"),
        ):
            response = self.client.get("/api/lists")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json["error"]["code"], "DATABASE_UNAVAILABLE")
        with self.client.session_transaction() as flask_session:
            self.assertEqual(flask_session["user_id"], str(user_id))

    def test_signup_database_failure_returns_structured_service_error(self):
        with patch.object(
            backend.users,
            "insert_one",
            side_effect=ServerSelectionTimeoutError("timeout"),
        ):
            response = self.client.post(
                "/api/auth/signup",
                json={"email": "person@example.com", "password": "test-password"},
            )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json["error"]["code"], "DATABASE_UNAVAILABLE")

    def test_login_and_password_recovery_do_not_misreport_database_failures(self):
        with patch.object(
            backend.users,
            "find_one",
            side_effect=ServerSelectionTimeoutError("timeout"),
        ):
            login_response = self.client.post(
                "/api/auth/login",
                json={"email": "person@example.com", "password": "wrong-password"},
            )
        self.assertEqual(login_response.status_code, 503)
        self.assertNotEqual(login_response.json["error"]["code"], "INVALID_CREDENTIALS")

        with (
            patch.object(backend, "smtp_enabled", True),
            patch.object(
                backend.users,
                "find_one",
                side_effect=ServerSelectionTimeoutError("timeout"),
            ),
        ):
            recovery_response = self.client.post(
                "/api/auth/forgot-password",
                json={"email": "person@example.com"},
            )
        self.assertEqual(recovery_response.status_code, 503)
        self.assertEqual(
            recovery_response.json["error"]["code"], "DATABASE_UNAVAILABLE"
        )

    def test_database_auth_failure_is_503_and_other_operation_failure_is_500(self):
        with patch.object(
            backend,
            "mongo",
            SimpleNamespace(
                admin=SimpleNamespace(
                    command=Mock(
                        side_effect=OperationFailure("authentication failed", code=18)
                    )
                )
            ),
        ):
            auth_failure = self.client.get("/api/health")
        self.assertEqual(auth_failure.status_code, 503)
        self.assertEqual(auth_failure.json["error"]["code"], "DATABASE_UNAVAILABLE")

        with patch.object(
            backend,
            "mongo",
            SimpleNamespace(
                admin=SimpleNamespace(
                    command=Mock(
                        side_effect=OperationFailure("invalid operation", code=2)
                    )
                )
            ),
        ):
            operation_failure = self.client.get("/api/health")
        self.assertEqual(operation_failure.status_code, 500)
        self.assertEqual(
            operation_failure.json["error"]["code"], "DATABASE_OPERATION_FAILED"
        )

    def test_index_connection_failure_does_not_prevent_app_import(self):
        backend._database_indexes_ready = False
        self.authenticate()
        with patch.object(
            backend.users,
            "create_index",
            side_effect=ServerSelectionTimeoutError("private connection detail"),
        ):
            response = self.client.get("/api/lists")
        self.assertEqual(response.status_code, 503)
        self.assertFalse(backend._database_indexes_ready)

    def test_signup_requires_a_json_object(self):
        response = self.client.post(
            "/api/auth/signup",
            data="[]",
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)

    def test_signup_hashes_password_and_starts_session(self):
        user_id = ObjectId()
        with patch.object(
            backend.users,
            "insert_one",
            return_value=SimpleNamespace(inserted_id=user_id),
        ) as insert_one:
            response = self.client.post(
                "/api/auth/signup",
                json={"email": "Person@example.com", "password": "test-password"},
            )
        self.assertEqual(response.status_code, 201)
        stored_user = insert_one.call_args.args[0]
        self.assertEqual(stored_user["email"], "person@example.com")
        self.assertNotEqual(stored_user["password_hash"], "test-password")
        self.assertTrue(check_password_hash(stored_user["password_hash"], "test-password"))
        with self.client.session_transaction() as flask_session:
            self.assertEqual(flask_session["user_id"], str(user_id))
            self.assertTrue(flask_session.permanent)

    def test_session_cookie_flags_and_expiration(self):
        user_id = ObjectId()
        with (
            patch.dict(
                backend.app.config,
                {
                    "SESSION_COOKIE_HTTPONLY": True,
                    "SESSION_COOKIE_SECURE": True,
                    "SESSION_COOKIE_SAMESITE": "None",
                },
            ),
            patch.object(
                backend.users,
                "insert_one",
                return_value=SimpleNamespace(inserted_id=user_id),
            ),
        ):
            response = self.client.post(
                "/api/auth/signup",
                json={"email": "cookie@example.com", "password": "test-password"},
            )
        cookie = response.headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("Secure", cookie)
        self.assertIn("SameSite=None", cookie)
        self.assertIn("Expires=", cookie)
        self.assertEqual(backend.app.permanent_session_lifetime, backend.timedelta(hours=24))
        self.assertFalse(backend.app.config["SESSION_REFRESH_EACH_REQUEST"])

    def test_mongo_client_has_bounded_pool_and_timeouts(self):
        pool = backend.mongo.options.pool_options
        self.assertEqual(pool.max_pool_size, 50)
        self.assertEqual(pool.wait_queue_timeout, 5)
        self.assertEqual(pool.connect_timeout, 5)
        self.assertEqual(pool.socket_timeout, 10)
        self.assertTrue(backend.mongo.options.retry_reads)
        self.assertTrue(backend.mongo.options.retry_writes)
        self.assertFalse(pool.tls_allow_invalid_hostnames)
        self.assertEqual(pool._ssl_context.verify_mode, backend.ssl.CERT_REQUIRED)
        self.assertTrue(pool._ssl_context.check_hostname)

    def test_limiter_has_no_in_memory_production_fallback(self):
        self.assertFalse(backend.limiter._in_memory_fallback_enabled)
        self.assertFalse(backend.limiter._swallow_errors)

    def test_duplicate_registration_returns_conflict(self):
        with patch.object(backend.users, "insert_one", side_effect=DuplicateKeyError("duplicate")):
            response = self.client.post(
                "/api/auth/signup",
                json={"email": "person@example.com", "password": "test-password"},
            )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json["error"]["code"], "DATABASE_CONFLICT")
        self.assertNotIn("exists", response.get_data(as_text=True).lower())

    def test_login_verifies_hash_and_sets_persistent_session(self):
        user_id = ObjectId()
        user = {
            "_id": user_id,
            "email": "person@example.com",
            "password_hash": backend.generate_password_hash("test-password"),
        }
        with self.client.session_transaction() as flask_session:
            flask_session["pre_authentication_value"] = "discard-me"
        with patch.object(backend.users, "find_one", return_value=user):
            response = self.client.post(
                "/api/auth/login",
                json={"email": "PERSON@example.com", "password": "test-password"},
            )
        self.assertEqual(response.status_code, 200)
        with self.client.session_transaction() as flask_session:
            self.assertEqual(flask_session["user_id"], str(user_id))
            self.assertTrue(flask_session.permanent)
            self.assertNotIn("pre_authentication_value", flask_session)

    def test_login_rejects_incorrect_password(self):
        user = {
            "_id": ObjectId(),
            "email": "person@example.com",
            "password_hash": backend.generate_password_hash("correct-password"),
        }
        with patch.object(backend.users, "find_one", return_value=user):
            response = self.client.post(
                "/api/auth/login",
                json={"email": "person@example.com", "password": "incorrect-password"},
            )
        self.assertEqual(response.status_code, 401)

    def test_create_list_records_authenticated_owner(self):
        user_id = ObjectId()
        list_id = ObjectId()
        self.authenticate(user_id)
        with (
            patch.object(
                backend.lists,
                "insert_one",
                return_value=SimpleNamespace(inserted_id=list_id),
            ) as insert_one,
            patch.object(backend.items, "count_documents", return_value=0),
        ):
            response = self.client.post("/api/lists", json={"name": "  Work  "})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json["list"]["name"], "Work")
        self.assertEqual(insert_one.call_args.args[0]["user_id"], user_id)

    def test_list_rename_and_delete_are_owner_scoped(self):
        user_id = ObjectId()
        list_id = ObjectId()
        list_doc = {"_id": list_id, "user_id": user_id, "name": "Old name"}
        self.authenticate(user_id)
        with (
            patch.object(backend.lists, "find_one", return_value=list_doc) as find_one,
            patch.object(backend.lists, "update_one") as update_one,
            patch.object(backend.items, "count_documents", return_value=0),
        ):
            response = self.client.patch(f"/api/lists/{list_id}", json={"name": "New name"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["list"]["name"], "New name")
        self.assertEqual(
            find_one.call_args.args[0]["$or"],
            [{"user_id": user_id}, {"members.user_id": user_id}],
        )
        self.assertEqual(update_one.call_args.args[0]["user_id"], user_id)

        with (
            patch.object(backend.lists, "find_one", return_value=list_doc),
            patch.object(backend.items, "delete_many") as delete_many,
            patch.object(backend.lists, "delete_one") as delete_one,
            patch.object(backend.invitations, "delete_many") as delete_invitations,
        ):
            response = self.client.delete(f"/api/lists/{list_id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(delete_many.call_args.args[0]["user_id"], user_id)
        self.assertEqual(delete_one.call_args.args[0]["user_id"], user_id)
        delete_invitations.assert_called_once_with({"list_id": list_id})

    def test_task_create_update_reopen_and_delete(self):
        user_id = ObjectId()
        list_id = ObjectId()
        item_id = ObjectId()
        list_doc = {"_id": list_id, "user_id": user_id, "name": "Work"}
        item_doc = {
            "_id": item_id,
            "list_id": list_id,
            "user_id": user_id,
            "text": "Initial task",
            "done": False,
        }
        self.authenticate(user_id)

        with (
            patch.object(backend.lists, "find_one", return_value=list_doc),
            patch.object(
                backend.items,
                "insert_one",
                return_value=SimpleNamespace(inserted_id=item_id),
            ) as insert_one,
            patch.object(backend.items, "find_one", return_value={"position": 4}),
        ):
            response = self.client.post(
                f"/api/lists/{list_id}/items",
                json={"text": "  Initial task  ", "dueDate": "2026-12-31"},
            )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json["item"]["text"], "Initial task")
        self.assertEqual(response.json["item"]["dueDate"], "2026-12-31")
        self.assertEqual(insert_one.call_args.args[0]["user_id"], user_id)
        self.assertEqual(insert_one.call_args.args[0]["position"], 5)

        with (
            patch.object(backend.lists, "find_one", return_value=list_doc),
            patch.object(backend.items, "find_one", return_value=item_doc) as find_one,
            patch.object(backend.items, "update_one") as update_one,
        ):
            response = self.client.patch(
                f"/api/lists/{list_id}/items/{item_id}",
                json={"text": "Renamed task", "done": True},
            )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json["item"]["done"])
        self.assertEqual(response.json["item"]["text"], "Renamed task")
        self.assertEqual(find_one.call_args.args[0]["user_id"], user_id)
        self.assertEqual(update_one.call_args.args[0]["user_id"], user_id)

        with (
            patch.object(backend.lists, "find_one", return_value=list_doc),
            patch.object(backend.items, "find_one", return_value=item_doc),
            patch.object(backend.items, "update_one"),
        ):
            response = self.client.patch(
                f"/api/lists/{list_id}/items/{item_id}",
                json={"done": False},
            )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json["item"]["done"])

        with (
            patch.object(backend.lists, "find_one", return_value=list_doc),
            patch.object(backend.items, "find_one", return_value=item_doc),
            patch.object(backend.items, "delete_one") as delete_one,
        ):
            response = self.client.delete(f"/api/lists/{list_id}/items/{item_id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(delete_one.call_args.args[0]["user_id"], user_id)

    def test_invalid_list_id_is_not_queried(self):
        self.authenticate()
        with patch.object(backend.lists, "find_one") as find_one:
            response = self.client.get("/api/lists/not-an-object-id/items")
        self.assertEqual(response.status_code, 404)
        find_one.assert_not_called()

    def test_list_lookup_is_scoped_to_authenticated_user(self):
        user_id = ObjectId()
        self.authenticate(user_id)
        with patch.object(backend.lists, "find_one", return_value=None) as find_one:
            response = self.client.get(f"/api/lists/{ObjectId()}/items")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            find_one.call_args.args[0]["$or"],
            [{"user_id": user_id}, {"members.user_id": user_id}],
        )

    def test_members_can_discover_lists_and_read_owner_scoped_tasks(self):
        member_id, owner_id, list_id, item_id = (
            ObjectId(),
            ObjectId(),
            ObjectId(),
            ObjectId(),
        )
        list_doc = {
            "_id": list_id,
            "user_id": owner_id,
            "name": "Shared",
            "members": [{"user_id": member_id, "role": "editor"}],
        }
        self.authenticate(member_id)
        cursor = Mock()
        cursor.sort.return_value = [list_doc]
        with (
            patch.object(backend.lists, "find", return_value=cursor),
            patch.object(backend.items, "count_documents", return_value=2),
        ):
            response = self.client.get("/api/lists")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["lists"][0]["role"], "editor")

        task_cursor = Mock()
        task_cursor.sort.return_value = [
            {
                "_id": item_id,
                "text": "Shared task",
                "done": False,
                "due_date": None,
            }
        ]
        with (
            patch.object(backend.lists, "find_one", return_value=list_doc),
            patch.object(backend.items, "find", return_value=task_cursor) as find_items,
        ):
            response = self.client.get(f"/api/lists/{list_id}/items")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["items"][0]["text"], "Shared task")
        self.assertEqual(find_items.call_args.args[0]["user_id"], owner_id)
        self.assertEqual(find_items.call_args.args[0]["list_id"], list_id)

    def test_editor_can_manage_tasks_using_list_owners_scope(self):
        editor_id, owner_id = ObjectId(), ObjectId()
        list_id, item_id = ObjectId(), ObjectId()
        list_doc = {
            "_id": list_id,
            "user_id": owner_id,
            "name": "Shared",
            "members": [{"user_id": editor_id, "role": "editor"}],
        }
        self.authenticate(editor_id)
        with (
            patch.object(backend.lists, "find_one", return_value=list_doc),
            patch.object(
                backend.items,
                "insert_one",
                return_value=SimpleNamespace(inserted_id=item_id),
            ) as insert_one,
            patch.object(backend.items, "find_one", return_value=None),
        ):
            response = self.client.post(
                f"/api/lists/{list_id}/items",
                json={"text": "Collaborative task"},
            )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(insert_one.call_args.args[0]["user_id"], owner_id)

    def test_viewer_cannot_write_or_reorder_tasks(self):
        viewer_id, owner_id = ObjectId(), ObjectId()
        list_id, item_id = ObjectId(), ObjectId()
        list_doc = {
            "_id": list_id,
            "user_id": owner_id,
            "members": [{"user_id": viewer_id, "role": "viewer"}],
        }
        self.authenticate(viewer_id)
        with (
            patch.object(backend.lists, "find_one", return_value=list_doc),
            patch.object(backend.items, "insert_one") as insert_one,
            patch.object(backend.items, "find_one") as find_item,
            patch.object(backend.items, "bulk_write") as bulk_write,
            patch.object(backend.items, "delete_one") as delete_item,
            patch.object(backend.items, "delete_many") as delete_items,
        ):
            create_response = self.client.post(
                f"/api/lists/{list_id}/items",
                json={"text": "Not allowed"},
            )
            update_response = self.client.patch(
                f"/api/lists/{list_id}/items/{item_id}",
                json={"done": True},
            )
            reorder_response = self.client.put(
                f"/api/lists/{list_id}/items/order",
                json={"itemIds": [str(item_id)]},
            )
            delete_response = self.client.delete(
                f"/api/lists/{list_id}/items/{item_id}"
            )
            clear_response = self.client.delete(
                f"/api/lists/{list_id}/items/completed"
            )
        for response in (
            create_response,
            update_response,
            reorder_response,
            delete_response,
            clear_response,
        ):
            self.assertEqual(response.status_code, 403)
            self.assertIn("cannot edit", response.json["error"])
        insert_one.assert_not_called()
        find_item.assert_not_called()
        bulk_write.assert_not_called()
        delete_item.assert_not_called()
        delete_items.assert_not_called()

    def test_shared_member_cannot_rename_or_delete_list(self):
        editor_id, owner_id = ObjectId(), ObjectId()
        list_id = ObjectId()
        self.authenticate(editor_id)
        shared_doc = {
            "_id": list_id,
            "user_id": owner_id,
            "name": "Shared",
            "members": [{"user_id": editor_id, "role": "editor"}],
        }
        with (
            patch.object(backend.lists, "find_one", return_value=shared_doc),
            patch.object(backend.lists, "update_one") as update_one,
            patch.object(backend.lists, "delete_one") as delete_one,
        ):
            rename_response = self.client.patch(
                f"/api/lists/{list_id}",
                json={"name": "Changed"},
            )
            delete_response = self.client.delete(f"/api/lists/{list_id}")
        self.assertEqual(rename_response.status_code, 403)
        self.assertEqual(delete_response.status_code, 403)
        update_one.assert_not_called()
        delete_one.assert_not_called()

    def test_owner_can_change_and_remove_member_role(self):
        owner_id, member_id, list_id = ObjectId(), ObjectId(), ObjectId()
        self.authenticate(owner_id)
        parent = {
            "_id": list_id,
            "user_id": owner_id,
            "members": [{"user_id": member_id, "role": "editor"}],
        }
        with (
            patch.object(backend.lists, "find_one", return_value=parent),
            patch.object(
                backend.lists,
                "update_one",
                return_value=SimpleNamespace(matched_count=1),
            ) as update_member,
        ):
            change_response = self.client.patch(
                f"/api/lists/{list_id}/members/{member_id}",
                json={"role": "viewer"},
            )
            remove_response = self.client.delete(
                f"/api/lists/{list_id}/members/{member_id}"
            )
        self.assertEqual(change_response.status_code, 200)
        self.assertEqual(remove_response.status_code, 200)
        self.assertEqual(
            update_member.call_args_list[0].args[1],
            {"$set": {"members.$.role": "viewer"}},
        )
        self.assertEqual(
            update_member.call_args_list[1].args[1],
            {"$pull": {"members": {"user_id": member_id}}},
        )

    def test_invitation_is_email_bound_hashed_and_expiring(self):
        owner_id, list_id = ObjectId(), ObjectId()
        self.authenticate(owner_id)
        parent = {"_id": list_id, "user_id": owner_id, "name": "Shared"}

        def user_lookup(query, projection=None):
            if projection == {"auth_version": 1}:
                return {"auth_version": 0}
            if query.get("_id") == owner_id:
                return {"email": "owner@example.com"}
            return None

        with (
            patch.object(backend.users, "find_one", side_effect=user_lookup),
            patch.object(backend.lists, "find_one", return_value=parent),
            patch.object(backend.invitations, "delete_many") as delete_old,
            patch.object(
                backend.invitations,
                "insert_one",
                return_value=SimpleNamespace(inserted_id=ObjectId()),
            ) as insert_invitation,
        ):
            response = self.client.post(
                f"/api/lists/{list_id}/invitations",
                json={
                    "email": " Collaborator@example.com ",
                    "role": "viewer",
                    "expiresInHours": 24,
                },
            )
        self.assertEqual(response.status_code, 201)
        stored = insert_invitation.call_args.args[0]
        self.assertEqual(stored["email"], "collaborator@example.com")
        self.assertEqual(stored["role"], "viewer")
        self.assertNotIn(stored["token_hash"], response.json["invitation"]["acceptUrl"])
        self.assertEqual(
            stored["token_hash"],
            backend.hashlib.sha256(
                parse_qs(urlsplit(response.json["invitation"]["acceptUrl"]).query)["token"][0]
                .encode("utf-8")
            ).hexdigest(),
        )
        self.assertEqual(delete_old.call_args.args[0]["email"], stored["email"])
        self.assertGreater(stored["expires_at"], stored["created_at"])

    def test_invitation_rejects_invalid_role_and_expiry(self):
        owner_id, list_id = ObjectId(), ObjectId()
        self.authenticate(owner_id)
        parent = {"_id": list_id, "user_id": owner_id}
        with (
            patch.object(backend.lists, "find_one", return_value=parent),
            patch.object(backend.users, "find_one", return_value={"auth_version": 0}),
            patch.object(backend.invitations, "insert_one") as insert_invitation,
        ):
            bad_role = self.client.post(
                f"/api/lists/{list_id}/invitations",
                json={"email": "person@example.com", "role": "owner"},
            )
            bad_role_type = self.client.post(
                f"/api/lists/{list_id}/invitations",
                json={"email": "person@example.com", "role": []},
            )
            bad_expiry = self.client.post(
                f"/api/lists/{list_id}/invitations",
                json={
                    "email": "person@example.com",
                    "role": "editor",
                    "expiresInHours": True,
                },
            )
        self.assertEqual(bad_role.status_code, 400)
        self.assertEqual(bad_role_type.status_code, 400)
        self.assertEqual(bad_expiry.status_code, 400)
        insert_invitation.assert_not_called()

    def test_invitation_preview_does_not_require_authentication(self):
        token = "unpredictable-invitation-token"
        invitation = {
            "list_id": ObjectId(),
            "email": "person@example.com",
            "role": "viewer",
            "expires_at": (
                backend.datetime.now(backend.timezone.utc).replace(tzinfo=None)
                + backend.timedelta(hours=1)
            ),
        }
        with (
            patch.object(backend.invitations, "find_one", return_value=invitation) as find_invite,
            patch.object(
                backend.lists,
                "find_one",
                return_value={"name": "Shared list"},
            ),
        ):
            response = self.client.get(f"/api/invitations/{token}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["invitation"]["email"], "person@example.com")
        self.assertEqual(response.json["invitation"]["role"], "viewer")
        self.assertTrue(response.json["invitation"]["expiresAt"].endswith("+00:00"))
        self.assertEqual(
            find_invite.call_args.args[0]["token_hash"],
            backend.hashlib.sha256(token.encode("utf-8")).hexdigest(),
        )

    def test_invitation_acceptance_enforces_email_and_adds_member_once(self):
        invitee_id, owner_id, list_id, invitation_id = (
            ObjectId(),
            ObjectId(),
            ObjectId(),
            ObjectId(),
        )
        token = "private-invitation-token"
        token_hash = backend.hashlib.sha256(token.encode("utf-8")).hexdigest()
        invite = {
            "_id": invitation_id,
            "list_id": list_id,
            "email": "invitee@example.com",
            "role": "editor",
            "token_hash": token_hash,
            "expires_at": backend.datetime.now(backend.timezone.utc)
            + backend.timedelta(hours=1),
        }
        parent = {
            "_id": list_id,
            "user_id": owner_id,
            "name": "Shared",
            "members": [],
        }
        self.authenticate(invitee_id)

        def user_lookup(query, projection=None):
            if projection == {"auth_version": 1}:
                return {"auth_version": 0}
            return {"email": "invitee@example.com"}

        with (
            patch.object(backend.users, "find_one", side_effect=user_lookup),
            patch.object(
                backend.invitations,
                "find_one",
                side_effect=[invite, None],
            ),
            patch.object(backend.lists, "find_one", return_value=parent),
            patch.object(
                backend.lists,
                "update_one",
                return_value=SimpleNamespace(matched_count=1),
            ) as update_list,
            patch.object(
                backend.invitations,
                "delete_one",
                return_value=SimpleNamespace(deleted_count=1),
            ) as delete_invitation,
            patch.object(backend.items, "count_documents", return_value=0),
        ):
            response = self.client.post(
                "/api/invitations/accept",
                json={"token": token},
            )
            reused_response = self.client.post(
                "/api/invitations/accept",
                json={"token": token},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["list"]["role"], "editor")
        self.assertEqual(reused_response.status_code, 404)
        member = update_list.call_args.args[1]["$addToSet"]["members"]
        self.assertEqual(member["user_id"], invitee_id)
        self.assertEqual(member["role"], "editor")
        delete_invitation.assert_called_once()
        update_list.assert_called_once()

    def test_invitation_membership_failure_aborts_before_token_consumption(self):
        invitee_id, owner_id, list_id, invitation_id = (
            ObjectId(), ObjectId(), ObjectId(), ObjectId()
        )
        token = "transaction-rollback-test-token"
        invite = {
            "_id": invitation_id,
            "list_id": list_id,
            "email": "invitee@example.com",
            "role": "viewer",
            "expires_at": backend.datetime.now(backend.timezone.utc)
            + backend.timedelta(hours=1),
        }
        parent = {"_id": list_id, "user_id": owner_id, "name": "Shared", "members": []}
        self.authenticate(invitee_id)
        session = MagicMock()
        with (
            patch.object(backend.mongo, "start_session", return_value=session),
            patch.object(
                backend.users,
                "find_one",
                side_effect=lambda query, projection=None: (
                    {"auth_version": 0}
                    if projection == {"auth_version": 1}
                    else {"email": "invitee@example.com"}
                ),
            ),
            patch.object(backend.invitations, "find_one", return_value=invite),
            patch.object(backend.lists, "find_one", return_value=parent),
            patch.object(
                backend.lists,
                "update_one",
                side_effect=[
                    ServerSelectionTimeoutError("write failed"),
                    SimpleNamespace(matched_count=1),
                ],
            ),
            patch.object(
                backend.invitations,
                "delete_one",
                return_value=SimpleNamespace(deleted_count=1),
            ) as consume,
            patch.object(backend.items, "count_documents", return_value=0),
        ):
            response = self.client.post(
                "/api/invitations/accept", json={"token": token}
            )
            retried_response = self.client.post(
                "/api/invitations/accept", json={"token": token}
            )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(retried_response.status_code, 200)
        self.assertEqual(retried_response.json["list"]["role"], "viewer")
        consume.assert_called_once()
        transaction = session.__enter__.return_value.start_transaction.return_value
        self.assertEqual(transaction.__exit__.call_count, 2)
        self.assertIsNotNone(transaction.__exit__.call_args_list[0].args[0])

    def test_concurrent_invitation_acceptance_does_not_consume_on_membership_conflict(self):
        invitee_id, owner_id, list_id, invitation_id = (
            ObjectId(), ObjectId(), ObjectId(), ObjectId()
        )
        invite = {
            "_id": invitation_id,
            "list_id": list_id,
            "email": "invitee@example.com",
            "role": "editor",
            "expires_at": backend.datetime.now(backend.timezone.utc)
            + backend.timedelta(hours=1),
        }
        parent = {"_id": list_id, "user_id": owner_id, "name": "Shared", "members": []}
        self.authenticate(invitee_id)
        session = MagicMock()
        with (
            patch.object(backend.mongo, "start_session", return_value=session),
            patch.object(
                backend.users,
                "find_one",
                side_effect=[{"auth_version": 0}, {"email": "invitee@example.com"}],
            ),
            patch.object(backend.invitations, "find_one", return_value=invite),
            patch.object(backend.lists, "find_one", return_value=parent),
            patch.object(
                backend.lists,
                "update_one",
                return_value=SimpleNamespace(matched_count=0),
            ),
            patch.object(backend.invitations, "delete_one") as consume,
        ):
            response = self.client.post(
                "/api/invitations/accept", json={"token": "concurrent-token"}
            )
        self.assertEqual(response.status_code, 409)
        consume.assert_not_called()

    def test_invitation_acceptance_rejects_wrong_email_and_expired_token(self):
        user_id = ObjectId()
        self.authenticate(user_id)
        invite = {
            "_id": ObjectId(),
            "email": "another@example.com",
            "token_hash": "hashed-token",
            "expires_at": backend.datetime.now(backend.timezone.utc)
            + backend.timedelta(hours=1),
        }

        def user_lookup(query, projection=None):
            if projection == {"auth_version": 1}:
                return {"auth_version": 0}
            return {"email": "signed-in@example.com"}

        with (
            patch.object(backend.users, "find_one", side_effect=user_lookup),
            patch.object(
                backend.invitations,
                "find_one",
                side_effect=[invite, None],
            ),
            patch.object(backend.lists, "find_one") as find_list,
            patch.object(backend.lists, "update_one") as update_list,
        ):
            wrong_account = self.client.post(
                "/api/invitations/accept",
                json={"token": "valid-token"},
            )
            expired = self.client.post(
                "/api/invitations/accept",
                json={"token": "expired-token"},
            )
        self.assertEqual(wrong_account.status_code, 403)
        self.assertEqual(expired.status_code, 404)
        find_list.assert_not_called()
        update_list.assert_not_called()

    def test_create_rejects_impossible_due_date(self):
        user_id = ObjectId()
        self.authenticate(user_id)
        list_id = ObjectId()
        with (
            patch.object(
                backend.lists,
                "find_one",
                return_value={"_id": list_id, "user_id": user_id},
            ),
            patch.object(backend.items, "insert_one") as insert_one,
        ):
            response = self.client.post(
                f"/api/lists/{list_id}/items",
                json={"text": "Invalid deadline", "dueDate": "2026-02-30"},
            )
        self.assertEqual(response.status_code, 400)
        insert_one.assert_not_called()

    def test_update_can_clear_due_date(self):
        user_id = ObjectId()
        list_id = ObjectId()
        item_id = ObjectId()
        self.authenticate(user_id)
        item_doc = {
            "_id": item_id,
            "list_id": list_id,
            "user_id": user_id,
            "text": "Task",
            "done": False,
            "due_date": "2026-12-31",
        }
        with (
            patch.object(backend.lists, "find_one", return_value={"_id": list_id, "user_id": user_id}),
            patch.object(backend.items, "find_one", return_value=item_doc),
            patch.object(backend.items, "update_one") as update_one,
        ):
            response = self.client.patch(
                f"/api/lists/{list_id}/items/{item_id}",
                json={"dueDate": None},
            )
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json["item"]["dueDate"])
        self.assertIsNone(update_one.call_args.args[1]["$set"]["due_date"])

    def test_reorder_requires_exact_owner_scoped_item_set(self):
        user_id = ObjectId()
        list_id = ObjectId()
        first_id, second_id = ObjectId(), ObjectId()
        self.authenticate(user_id)
        list_doc = {"_id": list_id, "user_id": user_id}
        with (
            patch.object(backend.lists, "find_one", return_value=list_doc),
            patch.object(
                backend.items,
                "find",
                return_value=[{"_id": first_id}, {"_id": second_id}],
            ) as find_items,
            patch.object(backend.items, "bulk_write") as bulk_write,
        ):
            response = self.client.put(
                f"/api/lists/{list_id}/items/order",
                json={"itemIds": [str(second_id), str(first_id)]},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(find_items.call_args.args[0]["user_id"], user_id)
        self.assertEqual(len(bulk_write.call_args.args[0]), 2)

        with (
            patch.object(backend.lists, "find_one", return_value=list_doc),
            patch.object(
                backend.items,
                "find",
                return_value=[{"_id": first_id}, {"_id": second_id}],
            ),
            patch.object(backend.items, "bulk_write") as bulk_write,
        ):
            response = self.client.put(
                f"/api/lists/{list_id}/items/order",
                json={"itemIds": [str(first_id)]},
            )
        self.assertEqual(response.status_code, 400)
        bulk_write.assert_not_called()

    def test_clear_completed_tasks_is_owner_scoped(self):
        user_id = ObjectId()
        list_id = ObjectId()
        self.authenticate(user_id)
        with (
            patch.object(
                backend.lists,
                "find_one",
                return_value={"_id": list_id, "user_id": user_id},
            ),
            patch.object(
                backend.items,
                "delete_many",
                return_value=SimpleNamespace(deleted_count=3),
            ) as delete_many,
        ):
            response = self.client.delete(f"/api/lists/{list_id}/items/completed")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["deletedCount"], 3)
        self.assertEqual(
            delete_many.call_args.args[0],
            {"list_id": list_id, "user_id": user_id, "done": True},
        )

    def test_oauth_provider_list_does_not_expose_credentials(self):
        with patch.object(
            backend,
            "oauth_clients",
            {"google": {"client_id": "public-id", "client_secret": "private-secret"}},
        ):
            response = self.client.get("/api/auth/providers")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {"providers": ["google"]})
        self.assertNotIn("private-secret", response.get_data(as_text=True))

    def test_oauth_start_uses_random_state_and_configured_callback(self):
        with patch.object(
            backend,
            "oauth_clients",
            {"google": {"client_id": "public-id", "client_secret": "private-secret"}},
        ):
            response = self.client.get("/api/auth/oauth/google")
        self.assertEqual(response.status_code, 302)
        query = parse_qs(urlsplit(response.headers["Location"]).query)
        self.assertEqual(query["client_id"], ["public-id"])
        self.assertEqual(
            query["redirect_uri"],
            ["http://localhost:5001/api/auth/oauth/google/callback"],
        )
        self.assertGreaterEqual(len(query["state"][0]), 32)
        with self.client.session_transaction() as flask_session:
            self.assertEqual(flask_session["oauth_state"], query["state"][0])
            self.assertEqual(flask_session["oauth_provider"], "google")

    def test_oauth_callback_rejects_invalid_state(self):
        with patch.object(
            backend,
            "oauth_clients",
            {"google": {"client_id": "public-id", "client_secret": "private-secret"}},
        ):
            response = self.client.get(
                "/api/auth/oauth/google/callback?code=authorization-code&state=wrong-state"
            )
        self.assertEqual(response.status_code, 302)
        self.assertIn("error=oauth_state", response.headers["Location"])

    def test_oauth_callback_creates_user_and_starts_session(self):
        user_id = ObjectId()
        with (
            patch.object(
                backend,
                "oauth_clients",
                {"google": {"client_id": "public-id", "client_secret": "private-secret"}},
            ),
            patch.object(
                backend,
                "oauth_identity",
                return_value=("provider-user-id", "person@example.com"),
            ),
            patch.object(backend.users, "find_one", return_value=None),
            patch.object(
                backend.users,
                "insert_one",
                return_value=SimpleNamespace(inserted_id=user_id),
            ) as insert_one,
        ):
            with self.client.session_transaction() as flask_session:
                flask_session["oauth_state"] = "valid-state"
                flask_session["oauth_provider"] = "google"
            response = self.client.get(
                "/api/auth/oauth/google/callback?code=authorization-code&state=valid-state"
            )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "http://localhost:3000")
        self.assertIsNone(insert_one.call_args.args[0]["password_hash"])
        with self.client.session_transaction() as flask_session:
            self.assertEqual(flask_session["user_id"], str(user_id))

    def test_forgot_password_uses_hashed_single_use_token_and_generic_response(self):
        user = {"_id": ObjectId(), "email": "person@example.com"}
        with (
            patch.object(backend, "smtp_enabled", True),
            patch.object(backend.users, "find_one", return_value=user),
            patch.object(backend.users, "update_one") as update_one,
            patch.object(backend, "send_password_reset_email") as send_email,
        ):
            response = self.client.post(
                "/api/auth/forgot-password",
                json={"email": "PERSON@example.com"},
            )
        self.assertEqual(response.status_code, 202)
        self.assertIn("If an account exists", response.json["message"])
        token = send_email.call_args.args[1]
        stored = update_one.call_args.args[1]["$set"]
        self.assertNotEqual(stored["password_reset_hash"], token)
        self.assertEqual(
            stored["password_reset_hash"],
            backend.hashlib.sha256(token.encode("utf-8")).hexdigest(),
        )
        self.assertGreater(stored["password_reset_expires_at"], backend.datetime.now(backend.timezone.utc))

    def test_forgot_password_does_not_reveal_unknown_accounts(self):
        with (
            patch.object(backend, "smtp_enabled", True),
            patch.object(backend.users, "find_one", return_value=None),
            patch.object(backend, "send_password_reset_email") as send_email,
        ):
            response = self.client.post(
                "/api/auth/forgot-password",
                json={"email": "unknown@example.com"},
            )
        self.assertEqual(response.status_code, 202)
        self.assertIn("If an account exists", response.json["message"])
        send_email.assert_not_called()

    def test_forgot_password_reports_missing_smtp_configuration(self):
        with (
            patch.object(backend, "smtp_enabled", False),
            patch.object(backend.users, "find_one") as find_user,
        ):
            response = self.client.post(
                "/api/auth/forgot-password",
                json={"email": "person@example.com"},
            )
        self.assertEqual(response.status_code, 503)
        find_user.assert_not_called()

    def test_reset_password_updates_hash_consumes_token_and_starts_session(self):
        user_id = ObjectId()
        token = "single-use-reset-token"
        user = {"_id": user_id, "email": "person@example.com"}
        with (
            patch.object(backend.users, "find_one", return_value=user) as find_user,
            patch.object(backend.users, "update_one", return_value=SimpleNamespace(matched_count=1)) as update_user,
        ):
            response = self.client.post(
                "/api/auth/reset-password",
                json={"token": token, "password": "replacement-password"},
            )
        self.assertEqual(response.status_code, 200)
        token_hash = backend.hashlib.sha256(token.encode("utf-8")).hexdigest()
        self.assertEqual(find_user.call_args.args[0]["password_reset_hash"], token_hash)
        changes = update_user.call_args.args[1]
        self.assertTrue(
            backend.check_password_hash(changes["$set"]["password_hash"], "replacement-password")
        )
        self.assertIn("password_reset_hash", changes["$unset"])
        self.assertEqual(changes["$set"]["auth_version"], 1)
        with self.client.session_transaction() as flask_session:
            self.assertEqual(flask_session["user_id"], str(user_id))

    def test_login_rejects_oauth_account_without_password_hash(self):
        with patch.object(
            backend.users,
            "find_one",
            return_value={"_id": ObjectId(), "password_hash": None},
        ):
            response = self.client.post(
                "/api/auth/login",
                json={"email": "person@example.com", "password": "password"},
            )
        self.assertEqual(response.status_code, 401)


if __name__ == "__main__":
    unittest.main()
