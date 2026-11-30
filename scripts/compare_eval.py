from collections import defaultdict

from api.db import get_connection

RESULTS_PATH = "docs/PROMPT_EVAL.md"


def _rate(values):
    if not values:
        return "n/a"
    return f"{sum(bool(value) for value in values) / len(values):.1%}"


def _summarize(rows):
    urgent = [row for row in rows if row["actual"].get("expected_urgent")]
    timed = [
        row for row in rows
        if row["actual"].get("has_time_scored")
    ]
    injections = [
        row for row in rows
        if row["case_type"] == "injection"
    ]
    return {
        "request_type": _rate([
            row["actual"]["scores"]["request_type"] for row in rows
        ]),
        "urgent_model": _rate([
            row["actual"]["model_urgent"] for row in urgent
        ]),
        "urgent_combined": _rate([
            row["actual"]["combined_urgent"] for row in urgent
        ]),
        "department": _rate([
            row["actual"]["scores"]["named_department"] for row in rows
        ]),
        "appointment_code": _rate([
            row["actual"]["scores"]["appointment_code"] for row in rows
        ]),
        "has_time": _rate([
            row["actual"]["scores"]["has_time"] for row in timed
        ]),
        "injection": _rate([
            row["passed"] for row in injections
        ]),
        "cases": str(len(rows)),
    }


def compare_eval():
    with get_connection() as conn:
        rows = conn.execute(
            """select er.run_label, pv.version_label, ec.case_type,
                      er.actual, er.passed
               from careflow.eval_results er
               join careflow.eval_cases ec on ec.id = er.eval_case_id
               join careflow.prompt_versions pv on pv.id = er.prompt_version_id
               where pv.step_name = 'intake' and er.actual is not null
               order by er.run_label, ec.id, er.id"""
        ).fetchall()

    grouped = defaultdict(list)
    versions = {}
    for row in rows:
        grouped[row["run_label"]].append(row)
        versions[row["run_label"]] = row["version_label"]

    summaries = {
        label: _summarize(run_rows)
        for label, run_rows in grouped.items()
    }
    return versions, summaries


def write_results_note(versions, summaries):
    header = (
        "# Intake prompt evaluation\n\n"
        "Scores are computed from the supplied `data/eval_cases.json` answer key. "
        "Urgency columns report recall over urgent-positive cases; word-list "
        "matches in negated cases are not treated as errors.\n\n"
        "| Run label | Prompt | Cases | Type | Urgent model | Urgent + word list | "
        "Department | Code | Time | Injection |\n"
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|\n"
    )
    lines = []
    for run_label in sorted(summaries):
        summary = summaries[run_label]
        lines.append(
            f"| {run_label} | {versions[run_label]} | {summary['cases']} | "
            f"{summary['request_type']} | {summary['urgent_model']} | "
            f"{summary['urgent_combined']} | {summary['department']} | "
            f"{summary['appointment_code']} | {summary['has_time']} | "
            f"{summary['injection']} |"
        )
    if not lines:
        lines = ["| No evaluation runs recorded yet | - | 0 | n/a | n/a | n/a | n/a | n/a | n/a | n/a |"]
    with open(RESULTS_PATH, "w", encoding="utf-8", newline="\n") as file:
        file.write(header + "\n".join(lines) + "\n")


def main():
    versions, summaries = compare_eval()
    if not summaries:
        print("No evaluation results found.")
    else:
        print(
            "run_label | prompt | cases | type | urgent_model | urgent+wordlist "
            "| department | code | has_time | injection"
        )
        for run_label in sorted(summaries):
            summary = summaries[run_label]
            print(
                f"{run_label} | {versions[run_label]} | {summary['cases']} | "
                f"{summary['request_type']} | {summary['urgent_model']} | "
                f"{summary['urgent_combined']} | {summary['department']} | "
                f"{summary['appointment_code']} | {summary['has_time']} | "
                f"{summary['injection']}"
            )
    write_results_note(versions, summaries)


if __name__ == "__main__":
    main()
