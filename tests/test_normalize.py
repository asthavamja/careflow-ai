import unittest
from datetime import date

from agents.normalize import normalize_phone, parse_dob


class NormalizeTests(unittest.TestCase):
    def test_normalize_phone_keeps_last_ten_digits(self):
        self.assertEqual(
            normalize_phone("+91 (98765) 43210"),
            "9876543210",
        )
        self.assertEqual(normalize_phone("1234567890123"), "4567890123")

    def test_normalize_phone_returns_none_when_missing_or_too_short(self):
        self.assertIsNone(normalize_phone(None))
        self.assertIsNone(normalize_phone(""))
        self.assertIsNone(normalize_phone("123-4567"))

    def test_parse_dob_accepts_iso_and_day_first_dates(self):
        expected = date(1990, 1, 2)
        self.assertEqual(parse_dob("1990-01-02"), expected)
        self.assertEqual(parse_dob("02/01/1990"), expected)

    def test_parse_dob_rejects_invalid_dates(self):
        self.assertIsNone(parse_dob("31/02/1990"))
        self.assertIsNone(parse_dob(None))


if __name__ == "__main__":
    unittest.main()
