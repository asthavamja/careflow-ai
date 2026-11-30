import unittest
from unittest.mock import patch

from agents.booking import BookingError, book_choice


class _Cursor:
    def __init__(self, row=None):
        self.row = row

    def fetchone(self):
        return self.row


class _Connection:
    def __init__(self, responses):
        self.responses = list(responses)
        self.statements = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def execute(self, query, params=None):
        normalized = " ".join(query.lower().split())
        self.statements.append((normalized, params))
        return _Cursor(self.responses.pop(0))


class BookingRaceTests(unittest.TestCase):
    def test_lost_atomic_slot_claim_does_not_create_appointment(self):
        request_lookup = _Connection([{"request_type": "book_appointment"}])
        request = {
            "id": 55,
            "status": "waiting_patient",
            "patient_id": 501,
            "offered_slots": [{"slot_id": 701, "label": "Friday at 9 AM"}],
        }
        transaction = _Connection([
            request,
            None,
            {"department_id": 3},
        ])
        fresh_offers = [{"slot_id": 702, "label": "Friday at 10 AM"}]

        with (
            patch(
                "agents.booking.get_connection",
                side_effect=[request_lookup, transaction],
            ),
            patch("agents.booking.find_offers", return_value={"offers": fresh_offers}),
            patch("agents.booking.save_offers") as save_offers,
        ):
            with self.assertRaises(BookingError) as raised:
                book_choice(55, 1)

        self.assertEqual(raised.exception.code, "slot_unavailable")
        self.assertEqual(raised.exception.new_offers, fresh_offers)
        claim_query = next(
            query
            for query, _ in transaction.statements
            if "update careflow.time_slots" in query
        )
        self.assertIn("and (status = 'free'", claim_query)
        self.assertIn("returning id", claim_query)
        self.assertFalse(any(
            "insert into careflow.appointments" in query
            for query, _ in transaction.statements
        ))
        save_offers.assert_called_once_with(55, fresh_offers)


if __name__ == "__main__":
    unittest.main()
