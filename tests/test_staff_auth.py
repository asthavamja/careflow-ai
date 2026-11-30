import unittest
from unittest.mock import patch

from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.requests import Request

from api.auth import hash_password, hash_session_token, verify_password
from api.security import require_secret, require_staff
from api.schemas import AckIn, DecideIn, DocumentReviewIn, LoginIn
from api.routes_auth import login


class _Cursor:
    def __init__(self, row=None):
        self.row = row

    def fetchone(self):
        return self.row


class _Connection:
    def __init__(self, rows):
        self.rows = list(rows)
        self.statements = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def execute(self, query, params=()):
        self.statements.append((query, params))
        return _Cursor(self.rows.pop(0))


def _request(path, method="GET", headers=()):
    return Request({
        "type": "http",
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": list(headers),
        "server": ("testserver", 80),
        "client": ("testclient", 50000),
    })


class StaffAuthTests(unittest.TestCase):
    def test_password_hashes_are_salted_and_verified(self):
        first = hash_password("a-long-demo-password")
        second = hash_password("a-long-demo-password")

        self.assertNotEqual(first, second)
        self.assertTrue(verify_password("a-long-demo-password", first))
        self.assertFalse(verify_password("wrong-password", first))
        self.assertFalse(verify_password("anything", "invalid-hash"))

    def test_staff_session_lookup_uses_hash_and_active_user(self):
        from api.auth import staff_from_token

        connection = _Connection([{
            "id": 5,
            "name": "Demo Staff",
            "role": "approver",
        }])
        token = "random-opaque-session-token"

        with patch("api.auth.get_connection", return_value=connection):
            user = staff_from_token(token)

        self.assertEqual(user["id"], 5)
        query, params = connection.statements[0]
        self.assertIn("u.is_active", query)
        self.assertEqual(params, (hash_session_token(token),))
        self.assertNotIn(token, params[0])

    def test_staff_paths_reject_webhook_secret_without_staff_session(self):
        paths = (
            "/staff-users",
            "/staff/summary",
            "/approvals/pending",
            "/dashboard/overview",
            "/reports/weekly",
            "/documents/12/review",
            "/requests/41/acknowledge",
            "/auth/me",
            "/auth/logout",
        )
        for path in paths:
            with self.subTest(path=path):
                request = _request(path)
                with (
                    patch("api.security.valid_secret", return_value=True),
                    patch("api.security.staff_from_token", return_value=None),
                ):
                    with self.assertRaises(HTTPException) as error:
                        require_secret(request, key="valid-webhook-secret")
                self.assertEqual(error.exception.status_code, 401)

    def test_staff_path_stores_identity_from_valid_bearer_session(self):
        request = _request("/staff/summary")
        user = {"id": 5, "name": "Demo Staff", "role": "approver"}
        with patch("api.security.staff_from_token", return_value=user) as lookup:
            require_secret(request, authorization="Bearer opaque-token")

        lookup.assert_called_once_with("opaque-token")
        self.assertEqual(require_staff(request), user)

    def test_staff_route_requires_bearer_session_at_fastapi_boundary(self):
        app = FastAPI(dependencies=[Depends(require_secret)])

        @app.get("/staff/summary", dependencies=[Depends(require_staff)])
        def staff_summary(staff: dict = Depends(require_staff)):
            return staff

        user = {"id": 5, "name": "Demo Staff", "role": "approver"}
        client = TestClient(app)
        with (
            patch("api.security.valid_secret", return_value=True),
            patch("api.security.staff_from_token", return_value=None),
        ):
            denied = client.get(
                "/staff/summary",
                headers={"X-Webhook-Secret": "valid-webhook-secret"},
            )
        self.assertEqual(denied.status_code, 401)

        with patch("api.security.staff_from_token", return_value=user):
            accepted = client.get(
                "/staff/summary",
                headers={"Authorization": "Bearer opaque-token"},
            )
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(accepted.json(), user)

    def test_login_route_requires_server_side_webhook_auth(self):
        request = _request("/auth/login", method="POST")
        with patch("api.security.valid_secret", return_value=False):
            with self.assertRaises(HTTPException) as error:
                require_secret(request, key=None)
        self.assertEqual(error.exception.status_code, 401)

        with patch("api.security.valid_secret", return_value=True):
            self.assertIsNone(
                require_secret(request, key="valid-webhook-secret")
            )

    def test_login_schema_requires_username_and_password(self):
        login = LoginIn(username="demo-staff", password="sample-password")
        self.assertEqual(login.username, "demo-staff")

    def test_staff_action_schemas_reject_caller_supplied_reviewer_ids(self):
        with self.assertRaises(ValidationError):
            DecideIn(decision="reject", reviewer_id=5)
        with self.assertRaises(ValidationError):
            AckIn(reviewer_id=5)
        with self.assertRaises(ValidationError):
            DocumentReviewIn(decision="accepted", reviewer_id=5)

    def test_login_returns_opaque_token_and_stores_only_its_hash(self):
        stored_hash = hash_password("a-long-demo-password")
        lookup = _Connection([{
            "id": 5,
            "name": "Demo Staff",
            "role": "approver",
            "password_hash": stored_hash,
        }])
        session = _Connection([None, {"user_id": 5}])
        with patch(
            "api.routes_auth.get_connection",
            side_effect=[lookup, session],
        ):
            result = login(LoginIn(
                username="demo-staff",
                password="a-long-demo-password",
            ))

        self.assertEqual(result["user"], {
            "id": 5,
            "name": "Demo Staff",
            "role": "approver",
        })
        self.assertEqual(result["expires_in"], 8 * 60 * 60)
        inserted_token_hash = session.statements[1][1][0]
        self.assertEqual(inserted_token_hash, hash_session_token(result["access_token"]))
        self.assertNotEqual(inserted_token_hash, result["access_token"])

    def test_login_rejects_bad_password_with_generic_error(self):
        connection = _Connection([{
            "id": 5,
            "name": "Demo Staff",
            "role": "approver",
            "password_hash": hash_password("a-long-demo-password"),
        }])
        with patch("api.routes_auth.get_connection", return_value=connection):
            with self.assertRaises(HTTPException) as error:
                login(LoginIn(username="demo-staff", password="wrong-password"))

        self.assertEqual(error.exception.status_code, 401)
        self.assertEqual(error.exception.detail, "Invalid username or password")
        self.assertEqual(len(connection.statements), 1)


if __name__ == "__main__":
    unittest.main()
