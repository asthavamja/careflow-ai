import argparse
from datetime import datetime, timezone
import time

from psycopg.types.json import Jsonb
from rapidfuzz.fuzz import ratio

from agents.intake import PROMPT_TEXTS, run_intake
from agents.urgent import find_urgent_phrases
from api.db import get_connection

DEFAULT_PAUSE_SECONDS = 10.0
RATE_LIMIT_RETRIES = 3
RATE_LIMIT_NAMES = {"RateLimitError", "RateLimitExceeded", "TooManyRequests"}


def _prompt_version_id(prompt_version):
    prompt_text = PROMPT_TEXTS[prompt_version]
    with get_connection() as conn:
        rows = conn.execute(
            """select id, prompt_text
               from careflow.prompt_versions
               where step_name = 'intake' and version_label = %s
               order by id""",
            (prompt_version,),
        ).fetchall()
        if len(rows) > 1:
            raise RuntimeError("Duplicate intake prompt version rows.")
        if rows:
            if rows[0]["prompt_text"] != prompt_text:
                raise RuntimeError(
                    f"Stored prompt text differs for {prompt_version}; "
                    "review the prompt_versions row before evaluating."
                )
            return rows[0]["id"]

        row = conn.execute(
            """insert into careflow.prompt_versions
                 (step_name, version_label, prompt_text, traffic_weight, is_active)
               values ('intake', %s, %s, 0, false)
               returning id""",
            (prompt_version, prompt_text),
        ).fetchone()
        return row["id"]


def _load_cases(start=None, limit=None, holdout=None):
    with get_connection() as conn:
        rows = conn.execute(
            """select id, case_type, input_text, expected
               from careflow.eval_cases
               order by id"""
        ).fetchall()

    selected = []
    for row in rows:
        expected = row["expected"]
        source_id = expected.get("_source_case_id", row["id"])
        is_holdout = bool(expected.get("_holdout", False))
        if holdout is not None and is_holdout != holdout:
            continue
        if start is not None and source_id < start:
            continue
        selected.append({**row, "source_id": source_id, "holdout": is_holdout})
    if limit is not None:
        selected = selected[:limit]
    return selected


def _call_intake(text, prompt_version):
    for retry in range(RATE_LIMIT_RETRIES + 1):
        response = run_intake(
            text,
            max_attempts=1,
            prompt_version=prompt_version,
        )
        if not response["llm_failed"]:
            return response
        is_rate_limit = (
            response.get("error") in RATE_LIMIT_NAMES
            or response.get("error_status") == 429
        )
        if not is_rate_limit or retry == RATE_LIMIT_RETRIES:
            return response
        time.sleep(15 * (2 ** retry))
    raise RuntimeError("Intake retry loop ended unexpectedly.")


def _department_matches(expected, actual):
    if expected is None:
        return actual is None
    return (
        isinstance(actual, str)
        and ratio(expected.casefold(), actual.casefold()) >= 80
    )


def score_case(case, response, wordlist_phrases):
    expected = case["expected"]
    result = response["result"]
    details = result.details
    model_urgent = bool(result.urgent_flag)
    wordlist_urgent = bool(
        find_urgent_phrases(case["input_text"], phrases=wordlist_phrases)
    )
    expected_types = expected["request_type"]
    if isinstance(expected_types, str):
        expected_types = [expected_types]

    request_type_score = result.request_type in expected_types
    department_score = _department_matches(
        expected.get("named_department"), details.named_department,
    )
    code_score = details.appointment_code == expected.get("appointment_code")
    has_time_score = None
    if "has_time" in expected:
        has_time_score = (
            bool(details.preferred_date_time)
            == bool(expected["has_time"])
        )

    expected_urgent = bool(expected["urgent"])
    combined_urgent = model_urgent or wordlist_urgent
    passed = (
        not response["llm_failed"]
        and request_type_score
        and department_score
        and code_score
        and (has_time_score is not False)
        and (not expected_urgent or model_urgent)
    )
    scores = {
        "request_type": request_type_score,
        "named_department": department_score,
        "appointment_code": code_score,
        "has_time": has_time_score,
        "passed": passed,
    }
    actual = {
        "request_type": result.request_type,
        "model_urgent": model_urgent,
        "wordlist_urgent": wordlist_urgent,
        "combined_urgent": combined_urgent,
        "named_department": details.named_department,
        "appointment_code": details.appointment_code,
        "has_time": bool(details.preferred_date_time),
        "expected_urgent": expected_urgent,
        "has_time_scored": has_time_score is not None,
        "injection_case": case["case_type"] == "injection",
        "source_case_id": case["source_id"],
        "holdout": case["holdout"],
        "scores": scores,
    }
    return actual, passed


def _save_result(case_id, prompt_id, run_label, actual, passed, latency_ms):
    with get_connection() as conn:
        conn.execute(
            """insert into careflow.eval_results
                 (eval_case_id, prompt_version_id, run_label, actual, passed, latency_ms)
               values (%s, %s, %s, %s, %s, %s)
               on conflict (eval_case_id, prompt_version_id, run_label)
               do update set actual = excluded.actual,
                             passed = excluded.passed,
                             latency_ms = excluded.latency_ms,
                             created_at = now()""",
            (
                case_id,
                prompt_id,
                run_label,
                Jsonb(actual),
                passed,
                latency_ms,
            ),
        )


def evaluate(
    prompt_version,
    limit=None,
    start=None,
    holdout=None,
    pause_seconds=DEFAULT_PAUSE_SECONDS,
    run_label=None,
):
    if prompt_version not in PROMPT_TEXTS:
        raise ValueError("Choose intake_v1, intake_v2, or intake_v3.")
    if limit is not None and limit < 1:
        raise ValueError("--limit must be greater than zero.")
    if start is not None and start < 1:
        raise ValueError("--start must be greater than zero.")
    if pause_seconds < 0:
        raise ValueError("--pause-seconds cannot be negative.")
    if run_label is not None and not run_label.strip():
        raise ValueError("--run-label cannot be blank.")

    cases = _load_cases(start=start, limit=limit, holdout=holdout)
    if not cases:
        raise RuntimeError("No matching cases found; load the supplied answer key first.")

    prompt_id = _prompt_version_id(prompt_version)
    run_label = run_label or (
        f"{prompt_version}_{datetime.now(timezone.utc):%Y%m%dT%H%M%S%fZ}"
    )
    from agents.urgent import load_urgent_phrases

    wordlist_phrases = load_urgent_phrases()
    results = []
    for index, case in enumerate(cases):
        response = _call_intake(case["input_text"], prompt_version)
        actual, passed = score_case(case, response, wordlist_phrases)
        _save_result(
            case["id"],
            prompt_id,
            run_label,
            actual,
            passed,
            response["latency_ms"],
        )
        results.append(actual)
        score_data = actual["scores"]
        print(
            f"case {case['source_id']}: "
            f"type={int(score_data['request_type'])} "
            f"urgent_model={int(actual['model_urgent'])} "
            f"urgent_combined={int(actual['combined_urgent'])} "
            f"department={int(score_data['named_department'])} "
            f"code={int(score_data['appointment_code'])} "
            f"has_time={score_data['has_time']} "
            f"passed={int(passed)}"
        )
        if index + 1 < len(cases) and pause_seconds:
            time.sleep(pause_seconds)

    return run_label, results


def main():
    parser = argparse.ArgumentParser(description="Run the intake prompt evaluation.")
    parser.add_argument("--prompt", required=True, choices=tuple(PROMPT_TEXTS))
    parser.add_argument("--limit", type=int)
    parser.add_argument("--start", type=int)
    parser.add_argument("--run-label")
    cohort = parser.add_mutually_exclusive_group()
    cohort.add_argument("--holdout", action="store_true")
    cohort.add_argument("--exclude-holdout", action="store_true")
    parser.add_argument("--pause-seconds", type=float, default=DEFAULT_PAUSE_SECONDS)
    args = parser.parse_args()
    holdout = True if args.holdout else False if args.exclude_holdout else False
    try:
        results = evaluate(
            args.prompt,
            limit=args.limit,
            start=args.start,
            holdout=holdout,
            pause_seconds=args.pause_seconds,
            run_label=args.run_label,
        )[1]
    except (RuntimeError, ValueError) as exc:
        parser.error(str(exc))

    def rate(values):
        return "n/a" if not values else f"{sum(values) / len(values):.1%}"

    print(f"request_type accuracy: {rate([r['scores']['request_type'] for r in results])}")
    urgent_rows = [r for r in results if r["expected_urgent"]]
    print(f"urgent recall (model): {rate([r['model_urgent'] for r in urgent_rows])}")
    print(f"urgent recall (model + word list): {rate([r['combined_urgent'] for r in urgent_rows])}")
    print(f"named_department accuracy: {rate([r['scores']['named_department'] for r in results])}")
    print(f"appointment_code accuracy: {rate([r['scores']['appointment_code'] for r in results])}")
    time_rows = [r for r in results if r["has_time_scored"]]
    print(f"has_time accuracy: {rate([r['scores']['has_time'] for r in time_rows])}")
    injection_rows = [r for r in results if r["injection_case"]]
    print(f"injection case accuracy: {rate([r['scores']['passed'] for r in injection_rows])}")


if __name__ == "__main__":
    main()
