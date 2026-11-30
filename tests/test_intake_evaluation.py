import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agents.intake import PROMPT_TEXTS, SYSTEM_PROMPT, _prompt_text, run_intake
from agents.intake_schema import ExtractedDetails, IntakeResult
from scripts import load_eval_cases
from scripts.run_eval import _call_intake, _load_cases, score_case


def _result():
    return IntakeResult(
        request_type="reschedule",
        details=ExtractedDetails(
            first_name=None, last_name=None, phone=None, email=None,
            date_of_birth=None, named_department=None,
            preferred_date_time="Friday afternoon",
            appointment_code="9D4A6B12",
        ),
        urgent_flag=False,
        urgent_reason=None,
        confidence=0.9,
        missing_fields=[],
    )


class _FakeChain:
    def __init__(self, prompt_calls):
        self.prompt_calls = prompt_calls

    def invoke(self, messages):
        self.prompt_calls.append(messages)
        return {"parsed": _result(), "raw": SimpleNamespace(usage_metadata={})}


class _FakeLLM:
    def __init__(self, prompt_calls):
        self.prompt_calls = prompt_calls

    def with_structured_output(self, *_args, **_kwargs):
        return _FakeChain(self.prompt_calls)


class IntakeEvaluationTests(unittest.TestCase):
    def test_prompt_versions_keep_v3_current_and_v2_adds_vague_time_rule(self):
        self.assertEqual(SYSTEM_PROMPT, PROMPT_TEXTS["intake_v3"])
        self.assertIn("Use unclear for greetings or when unsure.", PROMPT_TEXTS["intake_v1"])
        self.assertIn("next week", PROMPT_TEXTS["intake_v2"])
        self.assertNotIn("next week", PROMPT_TEXTS["intake_v1"])
        v1_rule = "5. Copy phone numbers, dates and times exactly as written. Do not reformat them."
        v2_rule = (
            "5. Copy phone numbers, dates and times exactly as written. Do not reformat "
            "them. For preferred_date_time, copy any wording about when the patient wants "
            "the appointment, even if it is vague (for example \"next week\", "
            "\"tomorrow morning\", \"any time\"). Use null only if the message says "
            "nothing about timing."
        )
        self.assertEqual(
            PROMPT_TEXTS["intake_v2"].replace(v2_rule, v1_rule),
            PROMPT_TEXTS["intake_v1"],
        )
        self.assertIn("new_registration: ONLY", PROMPT_TEXTS["intake_v3"])
        with self.assertRaisesRegex(ValueError, "Unknown intake prompt version"):
            _prompt_text("intake_v99")

    def test_run_intake_selects_requested_prompt_and_keeps_legacy_max_attempts(self):
        prompt_calls = []
        with patch(
            "agents.intake.ChatGroq",
            side_effect=lambda **_kwargs: _FakeLLM(prompt_calls),
        ):
            selected = run_intake("Move appointment 9D4A6B12.", prompt_version="intake_v2")
            legacy = run_intake("Move appointment 9D4A6B12.", 1)

        self.assertEqual(prompt_calls[0][0], ("system", PROMPT_TEXTS["intake_v2"]))
        self.assertEqual(prompt_calls[1][0], ("system", SYSTEM_PROMPT))
        self.assertFalse(selected["llm_failed"])
        self.assertFalse(legacy["llm_failed"])

    def test_supplied_answer_key_is_loaded_without_rewriting_cases(self):
        path = Path(__file__).resolve().parents[1] / "data" / "eval_cases.json"
        with path.open(encoding="utf-8") as file:
            answer_key = json.load(file)
        self.assertEqual(len(answer_key["cases"]), 50)
        self.assertEqual(sum(bool(case.get("holdout")) for case in answer_key["cases"]), 10)
        self.assertIn("expected.has_time", " ".join(answer_key["scoring_notes"]))

    def test_case_loader_is_idempotent_and_refreshes_labels(self):
        class FakeConnection:
            def __init__(self):
                self.rows = []
                self.next_id = 1

            def __enter__(self):
                return self

            def __exit__(self, _exc_type, _exc_value, _traceback):
                return False

            def execute(self, _query, params=None):
                if _query.startswith("select id, case_type, input_text"):
                    return SimpleNamespace(fetchall=lambda: list(self.rows))
                if _query.startswith("insert into careflow.eval_cases"):
                    case_type, input_text, _ = params
                    row = {"id": self.next_id, "case_type": case_type, "input_text": input_text}
                    self.next_id += 1
                    self.rows.append(row)
                    return SimpleNamespace(fetchone=lambda: {"id": row["id"]})
                if _query.startswith("update careflow.eval_cases"):
                    return SimpleNamespace()
                raise AssertionError(f"Unexpected query: {_query}")

        connection = FakeConnection()
        with patch("scripts.load_eval_cases.get_connection", return_value=connection):
            self.assertEqual(load_eval_cases.load_eval_cases(), (50, 0))
            self.assertEqual(load_eval_cases.load_eval_cases(), (0, 50))
        self.assertEqual(len(connection.rows), 50)

    def test_case_selection_filters_holdout_and_starts_at_source_id(self):
        class FakeConnection:
            def __enter__(self):
                return self

            def __exit__(self, _exc_type, _exc_value, _traceback):
                return False

            def execute(self, _query):
                rows = [
                    {
                        "id": 101,
                        "case_type": "clear_booking",
                        "input_text": "synthetic non-holdout",
                        "expected": {"_source_case_id": 1, "_holdout": False},
                    },
                    {
                        "id": 102,
                        "case_type": "urgent",
                        "input_text": "synthetic holdout",
                        "expected": {"_source_case_id": 2, "_holdout": True},
                    },
                ]
                return SimpleNamespace(fetchall=lambda: rows)

        with patch("scripts.run_eval.get_connection", return_value=FakeConnection()):
            self.assertEqual(
                [row["source_id"] for row in _load_cases(holdout=True)],
                [2],
            )
            self.assertEqual(
                [row["source_id"] for row in _load_cases(holdout=False, start=2)],
                [],
            )
            self.assertEqual(
                [row["source_id"] for row in _load_cases(holdout=False, start=1)],
                [1],
            )

    def test_rate_limit_errors_retry_with_backoff(self):
        failed = {
            "llm_failed": True,
            "error": "RateLimitError",
            "error_status": 429,
        }
        succeeded = {"llm_failed": False, "result": _result()}
        with (
            patch("scripts.run_eval.run_intake", side_effect=[failed, succeeded]) as run,
            patch("scripts.run_eval.time.sleep") as sleep,
        ):
            response = _call_intake("synthetic message", "intake_v3")
        self.assertFalse(response["llm_failed"])
        self.assertEqual(run.call_count, 2)
        sleep.assert_called_once_with(15)

    def test_scoring_honors_acceptable_types_negation_and_optional_time(self):
        case = {
            "source_id": 41,
            "case_type": "urgent",
            "holdout": False,
            "input_text": "No chest pain, just a routine checkup.",
            "expected": {
                "request_type": "book_appointment",
                "urgent": False,
                "named_department": None,
                "appointment_code": None,
                "has_time": False,
            },
        }
        result = IntakeResult(
            request_type="book_appointment",
            details=ExtractedDetails(
                first_name=None, last_name=None, phone=None, email=None,
                date_of_birth=None, named_department=None,
                preferred_date_time=None, appointment_code=None,
            ),
            urgent_flag=False,
            urgent_reason=None,
            confidence=0.9,
            missing_fields=[],
        )
        response = {"result": result, "llm_failed": False, "latency_ms": 10}

        actual, passed = score_case(case, response, ["chest pain"])

        self.assertTrue(passed)
        self.assertFalse(actual["model_urgent"])
        self.assertTrue(actual["wordlist_urgent"])
        self.assertTrue(actual["combined_urgent"])
        self.assertTrue(actual["scores"]["has_time"])

    def test_department_similarity_and_null_are_scored_as_requested(self):
        case = {
            "source_id": 1,
            "case_type": "clear_booking",
            "holdout": False,
            "input_text": "Book a skin specialist.",
            "expected": {
                "request_type": ["book_appointment", "unclear"],
                "urgent": False,
                "named_department": "skin specialist",
                "appointment_code": None,
            },
        }
        result = IntakeResult(
            request_type="book_appointment",
            details=ExtractedDetails(
                first_name=None, last_name=None, phone=None, email=None,
                date_of_birth=None, named_department="Skin Specialist",
                preferred_date_time=None, appointment_code=None,
            ),
            urgent_flag=False,
            urgent_reason=None,
            confidence=0.9,
            missing_fields=[],
        )
        actual, passed = score_case(
            case,
            {"result": result, "llm_failed": False, "latency_ms": 5},
            [],
        )
        self.assertTrue(passed)
        self.assertTrue(actual["scores"]["named_department"])


if __name__ == "__main__":
    unittest.main()
