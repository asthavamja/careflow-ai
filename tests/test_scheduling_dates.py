import unittest
from datetime import date

from agents.scheduling import Timing, _resolve_window


class SchedulingDateTests(unittest.TestCase):
    def test_tomorrow_and_this_week_resolve_from_fixed_today(self):
        today = date(2026, 11, 26)

        self.assertEqual(
            _resolve_window(
                Timing(kind="tomorrow", weekday=None, date=None, part_of_day="any"),
                today,
            ),
            (date(2026, 11, 27), date(2026, 11, 27)),
        )
        self.assertEqual(
            _resolve_window(
                Timing(kind="this_week", weekday=None, date=None, part_of_day="any"),
                today,
            ),
            (date(2026, 11, 27), date(2026, 11, 29)),
        )

    def test_next_week_and_weekday_resolve_to_future_dates(self):
        today = date(2026, 11, 26)

        self.assertEqual(
            _resolve_window(
                Timing(kind="next_week", weekday=None, date=None, part_of_day="any"),
                today,
            ),
            (date(2026, 11, 30), date(2026, 12, 6)),
        )
        self.assertEqual(
            _resolve_window(
                Timing(kind="weekday", weekday="thursday", date=None, part_of_day="any"),
                today,
            ),
            (date(2026, 12, 3), date(2026, 12, 3)),
        )

    def test_date_resolver_rejects_past_invalid_and_out_of_range_dates(self):
        today = date(2026, 11, 26)

        def resolve(value):
            return _resolve_window(
                Timing(kind="date", weekday=None, date=value, part_of_day="any"),
                today,
            )

        self.assertEqual(
            resolve("2026-12-24"),
            (date(2026, 12, 24), date(2026, 12, 24)),
        )
        self.assertIsNone(resolve("2026-11-25"))
        self.assertIsNone(resolve("not-a-date"))
        self.assertIsNone(resolve("2026-12-25"))

    def test_unspecified_timing_has_no_date_window(self):
        self.assertIsNone(
            _resolve_window(
                Timing(kind="none", weekday=None, date=None, part_of_day="any"),
                date(2026, 11, 26),
            )
        )


if __name__ == "__main__":
    unittest.main()
