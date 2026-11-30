import unittest
from unittest.mock import patch

from fastapi import HTTPException
from pydantic import ValidationError
from starlette.requests import Request

from agents.communication import (
    check_wrapper,
    clarification_labels,
    fallback_clarification_question,
    registration_guidance_email,
)
from agents.graph import REQUIRED, ask_patient_node
from api.routes_request import provide_more_info
from api.schemas import MoreInfoIn, RequestIn


class _Cursor:
    def __init__(self, row):
        self.row = row

    def fetchone(self):
        return self.row


class _Connection:
    def __init__(self, row):
        self.row = row

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def execute(self, query, params):
        return _Cursor(self.row)


class _SequenceConnection(_Connection):
    def __init__(self, rows):
        self.rows = list(rows)
        self.calls = []

    def execute(self, query, params):
        self.calls.append((query, params))
        return _Cursor(self.rows.pop(0))


def _request():
    path = "/requests/14/more-info"
    return Request({
        "type": "http",
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": [],
        "server": ("testserver", 80),
        "client": ("testclient", 50000),
    })


class ClarificationTests(unittest.TestCase):
    def test_request_models_accept_contact_email_and_nonempty_reply(self):
        request = RequestIn(
            channel="api",
            raw_text="Hello!!",
            contact_email="patient@example.org",
        )
        self.assertEqual(request.contact_email, "patient@example.org")
        self.assertEqual(MoreInfoIn(text="My reply").text, "My reply")

    def test_request_models_reject_invalid_email_and_blank_reply(self):
        with self.assertRaises(ValidationError):
            RequestIn(
                channel="api",
                raw_text="Hello!!",
                contact_email="not-an-email",
            )
        with self.assertRaises(ValidationError):
            MoreInfoIn(text="   ")

    def test_clarification_fallback_is_field_limited_and_digit_free(self):
        labels = clarification_labels(["first_name", "phone"])
        question = fallback_clarification_question(labels)

        self.assertIn("first name", question)
        self.assertIn("phone number", question)
        self.assertIsNone(check_wrapper(question))
        self.assertEqual(
            clarification_labels([]),
            ["what you need help with"],
        )

    def test_wrapper_rejects_unsafe_or_invalid_model_text(self):
        cases = (
            ("", "empty"),
            (None, "empty"),
            ("x" * 301, "too long"),
            ("Your visit is at 9 AM.", "contains digits"),
            ("Visit https://example.org", "contains a link or address"),
            ("Contact me at patient@example.org", "contains a link or address"),
            ("Take this medicine", "contains 'medicine'"),
        )
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(check_wrapper(text), expected)

    def test_registration_guidance_uses_only_required_fields_and_avoids_guessing_documents(self):
        body = registration_guidance_email(
            "there",
            REQUIRED["new_registration"],
            ["first_name", "last_name", "date_of_birth", "phone"],
        )

        self.assertIn("- First name", body)
        self.assertIn("- Last name", body)
        self.assertIn("- Date of birth", body)
        self.assertIn("- Phone number", body)
        self.assertIn("- Email address (already received)", body)
        self.assertIn("configured document checklist", body)
        self.assertIn("cannot confirm an exact document list", body)
        self.assertNotIn("Photo ID", body)

    def test_initial_clarification_sends_one_question(self):
        row = {
            "contact_email": "patient@example.org",
            "patient_id": None,
            "extracted_data": {},
            "clarification_count": 0,
        }
        drafted = {
            "question": "Could you tell us what you need help with?",
            "fallback_used": False,
            "attempts": 1,
            "error": None,
            "latency_ms": 10,
            "input_tokens": 5,
            "output_tokens": 7,
        }
        state = {
            "request_id": 12,
            "request_type": "unclear",
            "missing_fields": [],
        }

        with (
            patch("agents.graph.get_connection", return_value=_Connection(row)),
            patch("agents.graph.write_clarification", return_value=drafted) as write,
            patch("agents.graph.send_via_n8n", return_value={"status": "sent"}) as send,
            patch("agents.graph.change_status") as change_status,
            patch("agents.graph.log_step") as log_step,
        ):
            result = ask_patient_node(state)

        self.assertEqual(result["next_status"], "waiting_patient")
        write.assert_called_once_with(["request_type"])
        send.assert_called_once()
        self.assertEqual(send.call_args.kwargs["to_email"], "patient@example.org")
        self.assertEqual(
            send.call_args.kwargs["subject"],
            "[CF-12] A quick question about your request",
        )
        self.assertEqual(send.call_args.kwargs["template"], "patient_clarification_v1")
        change_status.assert_called_once_with(
            12, "waiting_patient", "system", "More information needed",
        )
        log_step.assert_called_once()

    def test_unresolved_request_after_one_reply_goes_to_staff_approval(self):
        row = {
            "contact_email": "patient@example.org",
            "patient_id": None,
            "extracted_data": {},
            "clarification_count": 1,
        }
        state = {"request_id": 13, "request_type": "unclear", "missing_fields": []}

        with (
            patch("agents.graph.get_connection", return_value=_Connection(row)),
            patch("agents.graph.create_approval", return_value=27) as create_approval,
            patch("agents.graph.change_status") as change_status,
            patch("agents.graph.log_step") as log_step,
            patch("agents.graph.send_via_n8n") as send,
        ):
            result = ask_patient_node(state)

        self.assertEqual(result["next_status"], "awaiting_approval")
        self.assertEqual(result["approval_id"], 27)
        create_approval.assert_called_once_with(13, "unclear_request")
        change_status.assert_called_once()
        log_step.assert_called_once()
        send.assert_not_called()

    def test_registration_after_first_reply_sends_guidance_then_goes_to_staff(self):
        row = {
            "contact_email": "patient@example.org",
            "patient_id": None,
            "extracted_data": {},
            "clarification_count": 1,
        }
        state = {
            "request_id": 14,
            "request_type": "new_registration",
            "details": {},
            "missing_fields": ["first_name", "last_name", "date_of_birth", "phone"],
        }

        with (
            patch("agents.graph.get_connection", return_value=_Connection(row)),
            patch("agents.graph.write_clarification") as write,
            patch("agents.graph.create_approval", return_value=29) as create_approval,
            patch("agents.graph.send_via_n8n", return_value={"status": "sent"}) as send,
            patch("agents.graph.change_status") as change_status,
            patch("agents.graph.log_step") as log_step,
        ):
            result = ask_patient_node(state)

        self.assertEqual(result["next_status"], "awaiting_approval")
        self.assertEqual(result["approval_id"], 29)
        write.assert_not_called()
        self.assertEqual(
            send.call_args.kwargs["key"],
            "request-14-registration-guidance-after-clarification",
        )
        self.assertIn("new patient registration", send.call_args.kwargs["body"])
        self.assertIn("- Date of birth", send.call_args.kwargs["body"])
        self.assertEqual(
            send.call_args.kwargs["subject"],
            "[CF-14] New patient registration information",
        )
        create_approval.assert_called_once_with(14, "unclear_request")
        change_status.assert_called_once()
        self.assertEqual(log_step.call_count, 2)

    def test_clarification_limit_rejects_an_additional_patient_reply(self):
        connection = _SequenceConnection([{
            "raw_text": "I want to register.",
            "status": "waiting_patient",
            "clarification_count": 1,
        }])

        with (
            patch("api.routes_request._authorize_patient_action"),
            patch("api.routes_request.get_connection", return_value=connection),
            patch("api.routes_request.run_request") as run_request,
        ):
            with self.assertRaises(HTTPException) as error:
                provide_more_info(
                    14, MoreInfoIn(text="My name is Alex"), _request(),
                )

        self.assertEqual(error.exception.status_code, 409)
        run_request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
