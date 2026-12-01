import unittest
from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest


class DashboardDocumentUITests(unittest.TestCase):
    @staticmethod
    def _login(app):
        app.text_input[0].set_value("demo-staff")
        app.text_input[1].set_value("temporary-password").run()
        next(button for button in app.button if button.label == "Sign in").click().run()

    def test_requests_page_renders_status_styling_with_current_pandas(self):
        request_row = {
            "request_id": 987323,
            "request_type": "book_appointment",
            "status": "waiting_patient",
            "channel": "web_form",
            "created_at": "2026-11-25T10:00:00+00:00",
            "urgent": False,
            "department": None,
            "preferred_time": None,
            "phone": "XXXXXX1234",
            "email": "a***@example.org",
        }
        timeline = {
            "request": {
                "request_id": 987323,
                "channel": "web_form",
                "request_type": "book_appointment",
                "status": "waiting_patient",
                "urgent": False,
                "urgent_reason": None,
                "created_at": "2026-11-25T10:00:00+00:00",
                "raw_text": "Please book an appointment.",
                "phone": "XXXXXX1234",
                "email": "a***@example.org",
                "department": None,
                "preferred_time": None,
            },
            "events": [],
            "agent_steps": [],
            "notifications": [],
            "automations": [],
            "appointment": None,
        }

        def fake_request(method, path, **kwargs):
            if path == "/auth/login":
                return {
                    "access_token": "test-staff-token",
                    "user": {"id": 8, "name": "Arjun Desai", "role": "approver"},
                }
            if path == "/auth/me":
                return {"id": 8, "name": "Arjun Desai", "role": "approver"}
            if path == "/staff/summary":
                return {
                    "pending_approvals": 0,
                    "unacknowledged_urgent": 0,
                    "failed_sends_24h": 0,
                    "waiting_patient": 0,
                    "needs_attention": [],
                }
            if path == "/staff/requests":
                return [request_row]
            if path == "/staff/requests/987323/timeline":
                return timeline
            return {}

        app_path = Path(__file__).resolve().parents[1] / "dashboard" / "app.py"
        with patch("common.api_client.request", side_effect=fake_request):
            app = AppTest.from_file(str(app_path), default_timeout=30).run()
            self._login(app)
            app.radio[0].set_value("Requests").run()

        self.assertFalse(app.exception)

    def test_allowed_staff_can_acknowledge_urgent_request(self):
        urgent_request = {
            "request_id": 987324,
            "request_type": "unclear",
            "urgent_reason": "Chest pain mentioned.",
            "created_at": "2026-11-25T10:00:00+00:00",
            "re_alert_count": 1,
        }
        calls = []

        def fake_request(method, path, **kwargs):
            calls.append((method, path, kwargs))
            if path == "/auth/login":
                return {
                    "access_token": "test-staff-token",
                    "user": {
                        "id": 5,
                        "name": "Dr. Meera Shah",
                        "role": "clinical_staff",
                    },
                }
            if path == "/auth/me":
                return {
                    "id": 5,
                    "name": "Dr. Meera Shah",
                    "role": "clinical_staff",
                }
            if path == "/staff/summary":
                return {
                    "pending_approvals": 0,
                    "unacknowledged_urgent": 1,
                    "failed_sends_24h": 0,
                    "waiting_patient": 0,
                    "needs_attention": [],
                }
            if path == "/staff/urgent":
                return [urgent_request]
            if method == "POST" and path == "/requests/987324/acknowledge":
                return {"status": "acknowledged", "request_id": 987324}
            return {}

        app_path = Path(__file__).resolve().parents[1] / "dashboard" / "app.py"
        with patch("common.api_client.request", side_effect=fake_request):
            app = AppTest.from_file(str(app_path), default_timeout=30).run()
            self._login(app)
            app.radio[0].set_value("Urgent").run()
            next(
                button for button in app.button if button.label == "Acknowledge"
            ).click().run()

        self.assertFalse(app.exception)
        acknowledge_call = next(
            call for call in calls
            if call[0] == "POST" and call[1] == "/requests/987324/acknowledge"
        )
        self.assertEqual(acknowledge_call[2]["staff_token"], "test-staff-token")
        self.assertEqual(acknowledge_call[2]["payload"], {})

    def test_allowed_staff_can_submit_confirmed_document_review(self):
        document = {
            "document_id": 987123,
            "request_id": 987321,
            "requirement_id": 3,
            "document_name": "Photo ID proof",
            "is_mandatory": True,
            "status": "submitted",
            "submitted_at": "2026-11-25T10:00:00+00:00",
        }
        calls = []

        def fake_request(method, path, **kwargs):
            calls.append((method, path, kwargs))
            if path == "/auth/login":
                return {
                    "access_token": "test-staff-token",
                    "user": {"id": 4, "name": "Karan Joshi", "role": "receptionist"},
                }
            if path == "/auth/me":
                return {"id": 4, "name": "Karan Joshi", "role": "receptionist"}
            if path == "/staff/summary":
                return {
                    "pending_approvals": 0,
                    "unacknowledged_urgent": 0,
                    "failed_sends_24h": 0,
                    "waiting_patient": 0,
                    "needs_attention": [],
                }
            if path == "/staff/document-submissions":
                return [document]
            if method == "POST" and path == "/documents/987123/review":
                return {"status": "reviewed"}
            return {}

        app_path = Path(__file__).resolve().parents[1] / "dashboard" / "app.py"
        with patch("common.api_client.request", side_effect=fake_request):
            app = AppTest.from_file(str(app_path), default_timeout=30).run()
            self._login(app)
            app.radio[0].set_value("Documents").run()

            save = next(button for button in app.button if button.label == "Save review")
            self.assertFalse(save.disabled)
            checkbox = next(
                item for item in app.checkbox
                if item.label == "I have reviewed this document submission."
            )
            checkbox.check().run()
            next(
                button for button in app.button if button.label == "Save review"
            ).click().run()

        self.assertFalse(app.exception)
        self.assertTrue(any(
            method == "POST" and path == "/documents/987123/review"
            for method, path, _ in calls
        ))
        review_call = next(
            call for call in calls
            if call[0] == "POST" and call[1] == "/documents/987123/review"
        )
        self.assertEqual(review_call[2]["staff_token"], "test-staff-token")
        self.assertNotIn("reviewer_id", review_call[2]["payload"])

    def test_allowed_staff_can_submit_confirmed_approval_decision(self):
        approval = {
            "approval_id": 987124,
            "request_id": 987322,
            "reason": "unclear_request",
            "level": 1,
            "decision": "pending",
            "request_type": "new_registration",
            "request_status": "awaiting_approval",
            "created_at": "2026-11-25T10:00:00+00:00",
            "escalated_at": None,
            "patient_wrote": {
                "message": "I want to register.",
                "name": "Amit Example",
                "date_of_birth": "2000-01-01",
                "phone": None,
                "email": None,
                "department": None,
                "preferred_time": None,
            },
            "candidates": [],
            "allowed_decisions": ["reject"],
        }
        calls = []

        def fake_request(method, path, **kwargs):
            calls.append((method, path, kwargs))
            if path == "/auth/login":
                return {
                    "access_token": "test-staff-token",
                    "user": {"id": 8, "name": "Arjun Desai", "role": "approver"},
                }
            if path == "/auth/me":
                return {"id": 8, "name": "Arjun Desai", "role": "approver"}
            if path == "/staff/summary":
                return {
                    "pending_approvals": 0,
                    "unacknowledged_urgent": 0,
                    "failed_sends_24h": 0,
                    "waiting_patient": 0,
                    "needs_attention": [],
                }
            if path == "/approvals/pending":
                return [{
                    "id": 987124,
                    "request_id": 987322,
                    "reason_for_review": "unclear_request",
                    "level": 1,
                    "created_at": "2026-11-25T10:00:00+00:00",
                    "escalated_at": None,
                }]
            if path == "/approvals/987124":
                return approval
            if path == "/dashboard/reference-data":
                return {"departments": [], "reviewers": []}
            if method == "POST" and path == "/approvals/987124/decide":
                return {
                    "request_id": 987322,
                    "request_status": "rejected",
                }
            return {}

        app_path = Path(__file__).resolve().parents[1] / "dashboard" / "app.py"
        with patch("common.api_client.request", side_effect=fake_request):
            app = AppTest.from_file(str(app_path), default_timeout=30).run()
            self._login(app)
            app.radio[0].set_value("Approval Center").run()

            submit = next(button for button in app.button if button.label == "Submit decision")
            self.assertFalse(submit.disabled)
            checkbox = next(
                item for item in app.checkbox
                if item.label == "I have reviewed the evidence and confirm this decision."
            )
            checkbox.check().run()
            next(
                button for button in app.button if button.label == "Submit decision"
            ).click().run()

        self.assertFalse(app.exception)
        self.assertTrue(any(
            method == "POST" and path == "/approvals/987124/decide"
            for method, path, _ in calls
        ))
        decision_call = next(
            call for call in calls
            if call[0] == "POST" and call[1] == "/approvals/987124/decide"
        )
        self.assertEqual(decision_call[2]["staff_token"], "test-staff-token")
        self.assertNotIn("reviewer_id", decision_call[2]["payload"])


if __name__ == "__main__":
    unittest.main()
