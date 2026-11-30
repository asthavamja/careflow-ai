import re
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from api.routes_dashboard import (
    dashboard_overview,
    dashboard_monitoring,
    dashboard_request_detail,
    dashboard_requests,
    list_departments,
)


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

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def execute(self, query, params=()):
        if "request_events" in query:
            return _Result(rows=[{
                "from_status": "received",
                "to_status": "validated",
                "actor": "system",
                "created_at": "2026-11-25T10:00:00+00:00",
            }])
        return self.results.pop(0)


class DashboardAPITests(unittest.TestCase):
    def test_department_list_returns_only_active_department_display_fields(self):
        departments = [
            {"name": "Cardiology", "requires_referral": True},
            {"name": "Dermatology", "requires_referral": False},
        ]
        with patch(
            "api.routes_dashboard.get_connection",
            return_value=_Connection([_Result(rows=departments)]),
        ):
            result = list_departments()

        self.assertEqual(result, departments)
        self.assertNotIn("reviewers", result)

    def test_overview_includes_upcoming_booked_slots_without_patient_details(self):
        slot = {
            "start_time": "2026-11-27T09:30:00+00:00",
            "doctor": "Dr. Example",
            "department": "Dermatology",
        }
        with patch(
            "api.routes_dashboard.get_connection",
            return_value=_Connection([
                _Result(rows=[{"status": "confirmed", "count": 2}]),
                _Result(row={"count": 1}),
                _Result(row={"count": 3}),
                _Result(rows=[slot]),
            ]),
        ):
            result = dashboard_overview()

        self.assertEqual(result["upcoming_booked_slots"], [slot])
        self.assertNotIn("patient", result["upcoming_booked_slots"][0])

    def test_request_list_returns_masked_contacts_only(self):
        row = {
            "id": 8,
            "channel": "api",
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
        with patch(
            "api.routes_dashboard.get_connection",
            return_value=_Connection([_Result(rows=[row])]),
        ):
            result = dashboard_requests()

        self.assertEqual(result[0]["phone"], "XXXXXX1234")
        self.assertEqual(result[0]["email"], "p***@example.org")
        self.assertNotIn("raw_text", result[0])
        self.assertNotIn("name", result[0])

    def test_request_detail_includes_safe_event_history_and_returns_404(self):
        row = {
            "id": 8,
            "channel": "api",
            "request_type": "book_appointment",
            "status": "waiting_patient",
            "urgent_flag": False,
            "created_at": "2026-11-25T10:00:00+00:00",
            "contact_email": None,
            "phone": None,
            "email": None,
            "department": "Dermatology",
            "preferred_time": None,
        }
        with patch(
            "api.routes_dashboard.get_connection",
            return_value=_Connection([
                _Result(row=row),
                _Result(row={
                    "appointment_code": "APT-2048",
                    "start_time": "2026-11-27T09:30:00+00:00",
                    "doctor": "Dr. Example",
                    "department": "Dermatology",
                }),
            ]),
        ):
            result = dashboard_request_detail(8)
        self.assertEqual(result["events"][0]["to_status"], "validated")
        self.assertNotIn("note", result["events"][0])
        self.assertEqual(result["booked_slot"]["appointment_code"], "APT-2048")
        self.assertEqual(result["booked_slot"]["doctor"], "Dr. Example")

        with patch(
            "api.routes_dashboard.get_connection",
            return_value=_Connection([
                _Result(row=row),
                _Result(row=None),
            ]),
        ):
            result = dashboard_request_detail(8)
        self.assertIsNone(result["booked_slot"])

        with patch(
            "api.routes_dashboard.get_connection",
            return_value=_Connection([_Result(row=None)]),
        ):
            with self.assertRaises(HTTPException) as error:
                dashboard_request_detail(999)
        self.assertEqual(error.exception.status_code, 404)

    def test_monitoring_excludes_payload_and_error_text(self):
        class MonitoringConnection(_Connection):
            def execute(self, query, params=()):
                self.assert_safe_query(query)
                return _Result(rows=[])

            @staticmethod
            def assert_safe_query(query):
                for private_field in (
                    "raw_text", "input_summary", "output", "error_message",
                    "request_payload", "response_payload",
                ):
                    if re.search(rf"\b{private_field}\b", query):
                        raise AssertionError(f"Sensitive column selected: {private_field}")

        with patch(
            "api.routes_dashboard.get_connection",
            return_value=MonitoringConnection([]),
        ):
            result = dashboard_monitoring()
        self.assertEqual(result, {"agent_steps": [], "automations": []})


if __name__ == "__main__":
    unittest.main()
