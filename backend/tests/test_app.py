import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from bson import ObjectId
from pymongo.errors import DuplicateKeyError, ServerSelectionTimeoutError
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
        self.client = backend.app.test_client()
        self.previous_indexes_ready = backend._database_indexes_ready
        backend._database_indexes_ready = True
        self.addCleanup(self.restore_index_state)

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

    def test_cross_origin_logout_is_rejected(self):
        response = self.client.post(
            "/api/auth/logout",
            headers={"Origin": "https://untrusted.example"},
        )
        self.assertEqual(response.status_code, 403)

    def test_logout_clears_session_without_database(self):
        self.authenticate()
        response = self.client.post(
            "/api/auth/logout",
            headers={"Origin": "http://localhost:3000"},
        )
        self.assertEqual(response.status_code, 200)
        with self.client.session_transaction() as flask_session:
            self.assertNotIn("user_id", flask_session)

    def test_unavailable_database_returns_safe_service_error(self):
        unavailable_mongo = SimpleNamespace(
            admin=SimpleNamespace(
                command=Mock(
                    side_effect=ServerSelectionTimeoutError("private connection detail")
                )
            )
        )
        with patch.object(backend, "mongo", unavailable_mongo):
            response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.json["error"],
            "The database is temporarily unavailable. Please try again.",
        )
        self.assertNotIn("private connection detail", response.get_data(as_text=True))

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

    def test_duplicate_registration_returns_conflict(self):
        with patch.object(backend.users, "insert_one", side_effect=DuplicateKeyError("duplicate")):
            response = self.client.post(
                "/api/auth/signup",
                json={"email": "person@example.com", "password": "test-password"},
            )
        self.assertEqual(response.status_code, 409)

    def test_login_verifies_hash_and_sets_persistent_session(self):
        user_id = ObjectId()
        user = {
            "_id": user_id,
            "email": "person@example.com",
            "password_hash": backend.generate_password_hash("test-password"),
        }
        with patch.object(backend.users, "find_one", return_value=user):
            response = self.client.post(
                "/api/auth/login",
                json={"email": "PERSON@example.com", "password": "test-password"},
            )
        self.assertEqual(response.status_code, 200)
        with self.client.session_transaction() as flask_session:
            self.assertEqual(flask_session["user_id"], str(user_id))
            self.assertTrue(flask_session.permanent)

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
        self.assertEqual(find_one.call_args.args[0]["user_id"], user_id)
        self.assertEqual(update_one.call_args.args[0]["user_id"], user_id)

        with (
            patch.object(backend.lists, "find_one", return_value=list_doc),
            patch.object(backend.items, "delete_many") as delete_many,
            patch.object(backend.lists, "delete_one") as delete_one,
        ):
            response = self.client.delete(f"/api/lists/{list_id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(delete_many.call_args.args[0]["user_id"], user_id)
        self.assertEqual(delete_one.call_args.args[0]["user_id"], user_id)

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
        ):
            response = self.client.post(f"/api/lists/{list_id}/items", json={"text": "  Initial task  "})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json["item"]["text"], "Initial task")
        self.assertEqual(insert_one.call_args.args[0]["user_id"], user_id)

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
        self.assertEqual(find_one.call_args.args[0]["user_id"], user_id)


if __name__ == "__main__":
    unittest.main()
