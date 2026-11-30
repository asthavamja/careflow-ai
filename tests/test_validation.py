import unittest
from datetime import date
from unittest.mock import patch

from agents.validation import validate_patient


class _Cursor:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows


class _Connection:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def execute(self, query, params):
        self.calls.append((query, params))
        return _Cursor(self.rows)


def _patient_row():
    return {
        "id": 501,
        "patient_code": "CF-501",
        "first_name": "Asha",
        "last_name": "Patel",
        "date_of_birth": date(1990, 1, 2),
        "phone_normalized": "9876543210",
        "email": "asha@example.org",
    }


class ValidationTests(unittest.TestCase):
    def test_patient_match_uses_normalized_phone_and_name(self):
        connection = _Connection([_patient_row()])
        details = {
            "first_name": "Asha",
            "last_name": "Patel",
            "phone": "+91 98765 43210",
        }

        with patch("agents.validation.get_connection", return_value=connection):
            result = validate_patient("book_appointment", details)

        self.assertEqual(result["match_result"], "found")
        self.assertEqual(result["patient_id"], 501)
        self.assertTrue(result["candidates"][0]["phone"])
        self.assertEqual(connection.calls[0][1][0], "9876543210")

    def test_registration_match_is_flagged_as_possible_duplicate(self):
        connection = _Connection([_patient_row()])

        with patch("agents.validation.get_connection", return_value=connection):
            result = validate_patient(
                "new_registration",
                {
                    "first_name": "Asha",
                    "last_name": "Patel",
                    "email": "ASHA@example.org",
                },
            )

        self.assertEqual(result["match_result"], "possible_duplicate")
        self.assertEqual(result["candidates"][0]["id"], 501)

    def test_matching_name_and_phone_with_different_dob_is_conflict(self):
        connection = _Connection([_patient_row()])

        with patch("agents.validation.get_connection", return_value=connection):
            result = validate_patient(
                "book_appointment",
                {
                    "first_name": "Asha",
                    "last_name": "Patel",
                    "phone": "9876543210",
                    "date_of_birth": "03/01/1990",
                },
            )

        self.assertEqual(result["match_result"], "conflict")
        self.assertEqual(result["candidates"][0]["id"], 501)

    def test_incomplete_identity_does_not_query_patients(self):
        with patch("agents.validation.get_connection") as get_connection:
            result = validate_patient(
                "book_appointment",
                {"first_name": "Asha"},
            )

        self.assertEqual(result["match_result"], "insufficient_info")
        get_connection.assert_not_called()


if __name__ == "__main__":
    unittest.main()
