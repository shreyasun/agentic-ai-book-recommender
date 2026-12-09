import os
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from server import auth, models
from server.agents import librarian
from server.main import app
from server.services import get_db


class TestPasswordAndJwtHelpers(unittest.TestCase):
    def test_scrypt_password_hashing_and_verification(self):
        hashed = auth.hash_password("super-secret-pw")
        self.assertTrue(hashed.startswith("scrypt$"))
        self.assertTrue(auth.verify_password("super-secret-pw", hashed))
        self.assertFalse(auth.verify_password("wrong-password", hashed))
        self.assertFalse(auth.verify_password("anything", "malformed-hash"))

    def test_create_and_decode_access_token(self):
        with patch.dict(os.environ, {"AUTH_SECRET_KEY": "unit-test-secret"}, clear=False):
            token = auth.create_access_token("user-42", "reader@example.com", ttl_seconds=60)
            claims = auth.decode_access_token(token)
            self.assertEqual(claims["sub"], "user-42")
            self.assertEqual(claims["email"], "reader@example.com")

            tampered = token[:-4] + "AAAA"
            with self.assertRaises(Exception):
                auth.decode_access_token(tampered)

            expired = auth.create_access_token("user-42", "reader@example.com", ttl_seconds=-10)
            with self.assertRaises(Exception):
                auth.decode_access_token(expired)


class TestAuthRoutesAndEndpointProtection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()

    def test_protected_endpoints_reject_unauthenticated_requests(self):
        app.dependency_overrides.clear()
        self.assertEqual(self.client.get("/api/v1/auth/me").status_code, 401)
        self.assertEqual(self.client.get("/api/v1/books/upload/status").status_code, 401)
        self.assertEqual(
            self.client.post(
                "/api/v1/books/upload",
                files={"file": ("lib.csv", b"Title,Author\n", "text/csv")},
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.post("/api/v1/books/search", params={"query": "dune"}).status_code,
            401,
        )
        self.assertEqual(
            self.client.post("/api/v1/books/discover", params={"query": "dune"}).status_code,
            401,
        )
        self.assertEqual(
            self.client.post("/api/v1/books/like", json={"title": "Dune"}).status_code,
            401,
        )
        self.assertEqual(
            self.client.post("/api/v1/agent/chat", json={"prompt": "hi"}).status_code,
            401,
        )
        self.assertEqual(
            self.client.post("/api/v1/agent/chat/stream", json={"prompt": "hi"}).status_code,
            401,
        )

    def test_register_validates_email_password_and_conflict(self):
        mock_db = MagicMock()
        app.dependency_overrides[get_db] = lambda: mock_db

        res_bad_email = self.client.post(
            "/api/v1/auth/register",
            json={"email": "not-an-email", "password": "password123"},
        )
        self.assertEqual(res_bad_email.status_code, 400)

        res_short_pw = self.client.post(
            "/api/v1/auth/register",
            json={"email": "a@example.com", "password": "short"},
        )
        self.assertEqual(res_short_pw.status_code, 400)

        mock_db.query.return_value.filter.return_value.first.return_value = models.UserRecord(
            id="existing-id",
            email="a@example.com",
            password_hash="scrypt$00$00",
        )
        res_conflict = self.client.post(
            "/api/v1/auth/register",
            json={"email": "A@example.com", "password": "password123"},
        )
        self.assertEqual(res_conflict.status_code, 409)

    def test_register_login_me_and_logout_flow(self):
        stored_users: dict[str, models.UserRecord] = {}
        mock_db = MagicMock()

        def add_user(user_obj):
            if not user_obj.id:
                user_obj.id = "user-uuid-1"
            stored_users[user_obj.email] = user_obj

        mock_db.add.side_effect = add_user

        # Handle both email lookup (register/login) and id lookup (/me)
        def query_filter(*_args, **_kwargs):
            # Inspect last filter by checking which keys exist in stored_users
            chain = MagicMock()

            def first_user():
                # Return the single user if present (covers register miss on first call, then hits)
                return next(iter(stored_users.values()), None)

            chain.first.side_effect = first_user
            return chain

        mock_db.query.return_value.filter.side_effect = query_filter
        app.dependency_overrides[get_db] = lambda: mock_db

        with patch.dict(os.environ, {"AUTH_SECRET_KEY": "flow-secret"}, clear=False):
            reg_res = self.client.post(
                "/api/v1/auth/register",
                json={"email": "Reader@Example.com", "password": "password123", "name": "Shreya"},
            )
            self.assertEqual(reg_res.status_code, 201)
            reg_body = reg_res.json()
            self.assertEqual(reg_body["user"]["email"], "reader@example.com")
            self.assertEqual(reg_body["user"]["name"], "Shreya")
            self.assertIn("access_token", reg_body)
            self.assertIn(auth.COOKIE_NAME, reg_res.cookies)

            # Authenticate /me with Bearer token
            me_bearer = self.client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {reg_body['access_token']}"},
            )
            self.assertEqual(me_bearer.status_code, 200)
            self.assertEqual(me_bearer.json()["user"]["email"], "reader@example.com")

            # Login with wrong password fails
            bad_login = self.client.post(
                "/api/v1/auth/login",
                json={"email": "reader@example.com", "password": "wrong-password"},
            )
            self.assertEqual(bad_login.status_code, 401)

            # Login with valid credentials succeeds
            good_login = self.client.post(
                "/api/v1/auth/login",
                json={"email": "reader@example.com", "password": "password123"},
            )
            self.assertEqual(good_login.status_code, 200)
            self.assertIn(auth.COOKIE_NAME, good_login.cookies)

            # Logout clears cookie
            logout_res = self.client.post("/api/v1/auth/logout")
            self.assertEqual(logout_res.status_code, 200)
            self.assertEqual(logout_res.json(), {"status": "logged_out"})


class TestLibrarianToolUserIsolation(unittest.TestCase):
    def test_resolve_user_id_prefers_session_context_over_fallback(self):
        ctx_state = SimpleNamespace(state={"user_id": "auth-user-1"})
        self.assertEqual(librarian._resolve_user_id(ctx_state, "spoofed"), "auth-user-1")

        ctx_inv = SimpleNamespace(
            state={},
            _invocation_context=SimpleNamespace(user_id="auth-user-2"),
        )
        self.assertEqual(librarian._resolve_user_id(ctx_inv, "spoofed"), "auth-user-2")
        self.assertEqual(librarian._resolve_user_id(None, "fallback-user"), "fallback-user")


if __name__ == "__main__":
    unittest.main()
