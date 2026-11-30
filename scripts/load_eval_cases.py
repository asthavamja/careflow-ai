import json
from pathlib import Path

from psycopg.types.json import Jsonb

from api.db import get_connection

EVAL_CASES_PATH = Path(__file__).resolve().parents[1] / "data" / "eval_cases.json"


def load_eval_cases(path=EVAL_CASES_PATH):
    with path.open(encoding="utf-8") as file:
        source = json.load(file)

    cases = source["cases"]
    with get_connection() as conn:
        existing_rows = conn.execute(
            "select id, case_type, input_text from careflow.eval_cases"
        ).fetchall()
        existing = {
            (row["case_type"], row["input_text"]): row["id"]
            for row in existing_rows
        }
        inserted = 0
        updated = 0
        for case in cases:
            case_type = case["group"]
            input_text = case["text"]
            expected = {
                **case["expected"],
                "_source_case_id": case["id"],
                "_holdout": bool(case.get("holdout", False)),
            }
            key = (case_type, input_text)
            existing_id = existing.get(key)
            if existing_id is None:
                row = conn.execute(
                    """insert into careflow.eval_cases
                         (case_type, input_text, expected)
                       values (%s, %s, %s)
                       returning id""",
                    (case_type, input_text, Jsonb(expected)),
                ).fetchone()
                existing[key] = row["id"]
                inserted += 1
            else:
                conn.execute(
                    "update careflow.eval_cases set expected = %s where id = %s",
                    (Jsonb(expected), existing_id),
                )
                updated += 1
    return inserted, updated


if __name__ == "__main__":
    inserted, updated = load_eval_cases()
    print(f"Inserted {inserted}; refreshed {updated}; total {inserted + updated}.")
