import hashlib
import unittest
from datetime import date
from unittest.mock import patch

from fastapi import BackgroundTasks, HTTPException
from starlette.requests import Request

from agents.review import mask_patient_text
from api.routes_dashboard import (
    staff_document_submissions,
    staff_requests,
    staff_urgent,
)
from api.routes_request import (
    _process_new_request,
    _patient_message,
    _request_token_hash,
    create_request,
    get_patient_request,
)
from api.schemas import RequestIn
from api.security import require_secret


class _Result:
    def __init__(self, *, row=None, rows=None):
        self.row = row
        self.rows = rows or []

    def fetchone(self):
        return self.row

    def fetchall(self):
        return self.rows


class _Connection:
    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def execute(self, query, params=()):
        self.calls.append((query, params))
        return self.results.pop(0)


def _request(method, path):
    return Request({
        "type": "http",
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": [],
        "server": ("testserver", 80),
        "client": ("testclient", 50000),
    })


class DemoAPITests(unittest.TestCase):
    def test_patient_text_masks_phone_and_email(self):
        masked = mask_patient_text(
            "Please email patient@example.org or call 9001011234."
        )

        self.assertIn("p***@example.org", masked)
        self.assertIn("XXXXXX1234", masked)
        self.assertNotIn("patient@example.org", masked)
        self.assertNotIn("9001011234", masked)

    def test_only_clarification_requests_show_a_reply_prompt(self):
        clarification = _patient_message(
            "waiting_patient", [], None, "More information needed"
        )
        other_wait = _patient_message(
            "waiting_patient", [], None, "Staff asked the patient for more information"
        )

        self.assertIn("reply below", clarification)
        self.assertNotIn("reply below", other_wait)
        self.assertIn("Contact the hospital", other_wait)

    def test_document_submission_status_is_explained_as_staff_review(self):
        message = _patient_message(
            "waiting_patient",
            [],
            None,
            "Document requirement 3 submitted for staff review",
        )

        self.assertIn("waiting for hospital staff review", message)
        self.assertNotIn("reply below", message)

    def test_registration_document_request_shows_document_instructions(self):
        message = _patient_message(
            "waiting_patient",
            [],
            None,
            "Waiting for required registration documents",
        )

        self.assertIn("required registration documents", message)

    def test_create_request_hashes_token_and_queues_processing_once(self):
        connection = _Connection([
            _Result(row={"id": 41, "status": "received"}),
            _Result(),
        ])
        background = BackgroundTasks()
        with patch("api.routes_request.get_connection", return_value=connection):
            result = create_request(
                RequestIn(
                    channel="web_form",
                    raw_text="Please book an appointment.",
                ),
                background,
            )

        self.assertEqual(len(background.tasks), 1)
        self.assertIs(background.tasks[0].func, _process_new_request)
        self.assertEqual(background.tasks[0].args, (41,))
        self.assertEqual(
            connection.calls[0][1][3],
            hashlib.sha256(result.access_token.encode("utf-8")).hexdigest(),
        )
        self.assertNotEqual(connection.calls[0][1][3], result.access_token)

    def test_patient_request_requires_valid_token_and_returns_safe_fields(self):
        token = "private-demo-token"
        token_connection = _Connection([
            _Result(row={"access_token_hash": _request_token_hash(token)})
        ])
        request_connection = _Connection([
            _Result(row={
                "id": 41,
                "status": "waiting_patient",
                "offered_slots": [],
            }),
            _Result(row=None),
            _Result(row={"note": "No appointment slots available"}),
        ])
        with patch(
            "api.routes_request.get_connection",
            side_effect=[token_connection, request_connection],
        ):
            result = get_patient_request(41, token)

        self.assertEqual(
            set(result),
            {"request_id", "status", "message", "offered_slots", "appointment_code"},
        )
        self.assertIn("waitlist", result["message"])
        self.assertEqual(result["offered_slots"], [])
        self.assertIsNone(result["appointment_code"])

        bad_token_connection = _Connection([
            _Result(row={"access_token_hash": _request_token_hash(token)})
        ])
        with patch(
            "api.routes_request.get_connection",
            return_value=bad_token_connection,
        ):
            with self.assertRaises(HTTPException) as error:
                get_patient_request(41, "incorrect-token")
        self.assertEqual(error.exception.status_code, 401)

    def test_patient_request_returns_offered_slots(self):
        token = "private-demo-token"
        token_connection = _Connection([
            _Result(row={"access_token_hash": _request_token_hash(token)})
        ])
        request_connection = _Connection([
            _Result(row={
                "id": 41,
                "status": "waiting_patient",
                "offered_slots": [{"slot_id": 7, "label": "Monday at 9:00 AM"}],
            }),
            _Result(row=None),
            _Result(row={"note": "Appointment times offered"}),
        ])
        with patch(
            "api.routes_request.get_connection",
            side_effect=[token_connection, request_connection],
        ):
            result = get_patient_request(41, token)

        self.assertEqual(result["offered_slots"], [
            {"slot_id": 7, "label": "Monday at 9:00 AM"}
        ])
        self.assertIn("choose", result["message"])

    def test_patient_token_bypass_is_limited_to_expected_routes(self):
        with patch("api.security.valid_secret", return_value=False):
            self.assertIsNone(
                require_secret(
                    _request("GET", "/requests/41"),
                    key=None,
                    patient_token="patient-token",
                )
            )
            self.assertIsNone(
                require_secret(
                    _request("GET", "/requests/41/documents"),
                    key=None,
                    patient_token="patient-token",
                )
            )
            self.assertIsNone(
                require_secret(
                    _request("POST", "/requests/41/documents"),
                    key=None,
                    patient_token="patient-token",
                )
            )
            with self.assertRaises(HTTPException) as error:
                require_secret(
                    _request("GET", "/staff/summary"),
                    key=None,
                    patient_token="patient-token",
                )
            with self.assertRaises(HTTPException) as file_error:
                require_secret(
                    _request("GET", "/documents/12/file"),
                    key=None,
                    patient_token="patient-token",
                )
        self.assertEqual(error.exception.status_code, 401)
        self.assertEqual(file_error.exception.status_code, 401)

    def test_staff_request_filters_and_masks_contacts(self):
        row = {
            "id": 41,
            "channel": "web_form",
            "request_type": "book_appointment",
            "status": "waiting_patient",
            "urgent_flag": False,
            "created_at": "2026-11-25T10:00:00+00:00",
            "contact_email": "patient@example.org",
            "phone": "9001011234",
            "email": "patient@example.org",
            "department": "Dermatology",
            "preferred_time": "next week",
        }
        connection = _Connection([_Result(rows=[row])])
        with patch(
            "api.routes_dashboard.get_connection",
            return_value=connection,
        ):
            result = staff_requests(
                status="waiting_patient",
                request_type="book_appointment",
                start_date=date(2026, 11, 1),
                end_date=date(2026, 11, 30),
                limit=200,
            )

        self.assertEqual(result[0]["phone"], "XXXXXX1234")
        self.assertEqual(result[0]["email"], "p***@example.org")
        self.assertNotIn("raw_text", result[0])
        self.assertEqual(
            connection.calls[0][1],
            (
                "waiting_patient",
                "book_appointment",
                date(2026, 11, 1),
                date(2026, 12, 1),
                200,
            ),
        )

    def test_urgent_endpoint_counts_only_repeat_alerts(self):
        row = {
            "request_id": 41,
            "created_at": "2026-11-25T10:00:00+00:00",
            "urgent_reason": "Urgent wording detected",
            "request_type": "urgent",
            "channel": "web_form",
            "re_alert_count": 1,
        }
        connection = _Connection([_Result(rows=[row])])
        with patch(
            "api.routes_dashboard.get_connection",
            return_value=connection,
        ):
            result = staff_urgent()

        self.assertEqual(result[0]["re_alert_count"], 1)
        query = connection.calls[0][0]
        self.assertIn("request_payload ->> 'repeat' = 'true'", query)

    def test_staff_document_queue_returns_only_pending_safe_metadata(self):
        row = {
            "document_id": 19,
            "request_id": 41,
            "requirement_id": 3,
            "document_name": "Photo ID",
            "is_mandatory": True,
            "status": "submitted",
            "submitted_at": "2026-11-25T10:00:00+00:00",
        }
        connection = _Connection([_Result(rows=[row])])
        with patch(
            "api.routes_dashboard.get_connection",
            return_value=connection,
        ):
            result = staff_document_submissions()

        self.assertEqual(result, [row])
        query = connection.calls[0][0]
        self.assertIn("d.status = 'submitted'", query)
        self.assertNotIn("raw_text", query)
        self.assertNotIn("payload", query)


if __name__ == "__main__":
    unittest.main()
