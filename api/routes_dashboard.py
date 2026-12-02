from collections import defaultdict
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query

from agents.review import mask_email, mask_patient_text, mask_phone
from api.db import get_connection
from api.security import require_staff

router = APIRouter()


def _accuracy(values):
    return (
        None
        if not values
        else round(sum(bool(value) for value in values) / len(values), 4)
    )


def _dashboard_request(row):
    return {
        "request_id": row["id"],
        "channel": row["channel"],
        "request_type": row["request_type"],
        "status": row["status"],
        "urgent": row["urgent_flag"],
        "created_at": row["created_at"],
        "phone": mask_phone(row["phone"]),
        "email": mask_email(row["contact_email"] or row["email"]),
        "department": row["department"],
        "preferred_time": row["preferred_time"],
    }


def _rate(values):
    return None if not values else round(sum(bool(value) for value in values) / len(values), 4)


@router.get("/staff-users", dependencies=[Depends(require_staff)])
def staff_users():
    with get_connection() as conn:
        rows = conn.execute(
            """select id, name, role
               from careflow.users
               where is_active
               order by name, id"""
        ).fetchall()
    return [dict(row) for row in rows]


@router.get("/staff/summary", dependencies=[Depends(require_staff)])
def staff_summary():
    with get_connection() as conn:
        counts = conn.execute(
            """select
                   (select count(*) from careflow.approvals
                    where decision = 'pending') as pending_approvals,
                   (select count(*) from careflow.patient_requests
                    where status = 'urgent_escalated') as unacknowledged_urgent,
                   (select count(*) from careflow.notifications
                    where status = 'failed'
                      and created_at >= now() - interval '24 hours') as failed_sends_24h,
                   (select count(*) from careflow.patient_requests
                    where status = 'waiting_patient') as waiting_patient"""
        ).fetchone()
        attention = conn.execute(
            """select kind, entity_id, request_id, label, created_at, priority
               from (
                   select 'urgent'::text as kind, r.id as entity_id,
                          r.id as request_id, 'Urgent request'::text as label,
                          r.created_at, 0 as priority
                   from careflow.patient_requests r
                   where r.status = 'urgent_escalated'
                   union all
                   select 'approval', a.id, a.request_id,
                          a.reason_for_review, a.created_at, 1
                   from careflow.approvals a
                   where a.decision = 'pending'
                   union all
                   select 'failed_send', n.id, n.request_id,
                          'Failed message', n.created_at, 2
                   from careflow.notifications n
                   where n.status = 'failed'
                     and n.created_at >= now() - interval '24 hours'
               ) items
               order by priority, created_at asc
               limit 20"""
        ).fetchall()

    return {
        "pending_approvals": int(counts["pending_approvals"]),
        "unacknowledged_urgent": int(counts["unacknowledged_urgent"]),
        "failed_sends_24h": int(counts["failed_sends_24h"]),
        "waiting_patient": int(counts["waiting_patient"]),
        "needs_attention": [
            {
                "kind": row["kind"],
                "entity_id": row["entity_id"],
                "request_id": row["request_id"],
                "label": row["label"],
                "created_at": row["created_at"],
            }
            for row in attention
        ],
    }


@router.get("/staff/requests", dependencies=[Depends(require_staff)])
def staff_requests(
    status: str | None = None,
    request_type: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    limit: int = Query(default=200, ge=1, le=500),
):
    clauses = []
    params = []
    if status:
        clauses.append("status = %s")
        params.append(status)
    if request_type:
        clauses.append("request_type = %s")
        params.append(request_type)
    if start_date:
        clauses.append("created_at >= %s")
        params.append(start_date)
    if end_date:
        clauses.append("created_at < %s")
        params.append(end_date + timedelta(days=1))

    query = """select id, channel, request_type, status, urgent_flag, created_at,
                      contact_email,
                      extracted_data ->> 'phone' as phone,
                      extracted_data ->> 'email' as email,
                      extracted_data ->> 'named_department' as department,
                      extracted_data ->> 'preferred_date_time' as preferred_time
               from careflow.patient_requests"""
    if clauses:
        query += " where " + " and ".join(clauses)
    query += " order by created_at desc, id desc limit %s"
    params.append(limit)

    with get_connection() as conn:
        rows = conn.execute(query, tuple(params)).fetchall()
    return [_dashboard_request(row) for row in rows]


@router.get(
    "/staff/requests/{request_id}/timeline",
    dependencies=[Depends(require_staff)],
)
def staff_request_timeline(request_id: int):
    with get_connection() as conn:
        request_row = conn.execute(
            """select id, channel, request_type, status, urgent_flag,
                      urgent_reason, created_at, contact_email, raw_text,
                      extracted_data
               from careflow.patient_requests where id = %s""",
            (request_id,),
        ).fetchone()
        if request_row is None:
            raise HTTPException(status_code=404, detail="Request not found")
        events = conn.execute(
            """select from_status, to_status, actor, actor_user_id, created_at, note
               from careflow.request_events
               where request_id = %s
               order by created_at, id""",
            (request_id,),
        ).fetchall()
        agent_steps = conn.execute(
            """select step_name, step_type, status, latency_ms, input_tokens,
                      output_tokens, prompt_version, created_at
               from careflow.agent_executions
               where request_id = %s
               order by created_at, id""",
            (request_id,),
        ).fetchall()
        notifications = conn.execute(
            """select channel, template, status, sent_at, created_at
               from careflow.notifications
               where request_id = %s
               order by created_at, id""",
            (request_id,),
        ).fetchall()
        automations = conn.execute(
            """select workflow_name, action, status, http_status,
                      attempt_count, created_at, updated_at
               from careflow.automation_logs
               where request_id = %s
               order by created_at, id""",
            (request_id,),
        ).fetchall()
        appointment = conn.execute(
            """select a.appointment_code, a.status as appointment_status,
                      s.start_time, s.end_time, doc.name as doctor,
                      dep.name as department
               from careflow.appointments a
               join careflow.time_slots s on s.id = a.slot_id
               join careflow.doctors doc on doc.id = s.doctor_id
               join careflow.departments dep on dep.id = doc.department_id
               where a.request_id = %s
               order by a.created_at desc, a.id desc
               limit 1""",
            (request_id,),
        ).fetchone()

    details = request_row["extracted_data"] or {}
    return {
        "request": {
            "request_id": request_row["id"],
            "channel": request_row["channel"],
            "request_type": request_row["request_type"],
            "status": request_row["status"],
            "urgent": request_row["urgent_flag"],
            "urgent_reason": request_row["urgent_reason"],
            "created_at": request_row["created_at"],
            "raw_text": mask_patient_text(request_row["raw_text"]),
            "phone": mask_phone(details.get("phone")),
            "email": mask_email(
                request_row["contact_email"] or details.get("email")
            ),
            "department": details.get("named_department"),
            "preferred_time": details.get("preferred_date_time"),
        },
        "events": [dict(row) for row in events],
        "agent_steps": [dict(row) for row in agent_steps],
        "notifications": [dict(row) for row in notifications],
        "automations": [dict(row) for row in automations],
        "appointment": None if appointment is None else dict(appointment),
    }


@router.get("/staff/urgent", dependencies=[Depends(require_staff)])
def staff_urgent():
    with get_connection() as conn:
        rows = conn.execute(
            """select r.id as request_id, r.created_at, r.urgent_reason,
                      r.request_type, r.channel,
                      (select count(*) from careflow.automation_logs al
                    where al.request_id = r.id and al.action = 'urgent_alert'
                      and al.request_payload ->> 'repeat' = 'true')
                       as re_alert_count
               from careflow.patient_requests r
               where r.status = 'urgent_escalated'
               order by r.created_at asc"""
        ).fetchall()
    return [dict(row) for row in rows]


@router.get(
    "/staff/document-submissions",
    dependencies=[Depends(require_staff)],
)
def staff_document_submissions(
    limit: int = Query(default=200, ge=1, le=500),
):
    with get_connection() as conn:
        rows = conn.execute(
            """select d.id as document_id, d.request_id, d.requirement_id,
                      r.document_name, r.is_mandatory,
                      d.status, d.created_at as submitted_at,
                      d.original_filename, d.mime_type, d.file_size,
                      (d.storage_key is not null) as file_available
               from careflow.patient_documents d
               join careflow.document_requirements r on r.id = d.requirement_id
               join careflow.patient_requests req on req.id = d.request_id
               where d.status = 'submitted'
                 and req.request_type = 'new_registration'
               order by d.created_at, d.id
               limit %s""",
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]


@router.get("/staff/monitoring", dependencies=[Depends(require_staff)])
def staff_monitoring():
    with get_connection() as conn:
        automations = conn.execute(
            """select id, request_id, workflow_name, action, status, http_status,
                      attempt_count, created_at, updated_at
               from careflow.automation_logs
               where status in ('failed', 'pending') or attempt_count > 1
               order by updated_at desc, id desc
               limit 200"""
        ).fetchall()
        latency = conn.execute(
            """select step_name, count(*) as executions,
                      round(percentile_cont(0.5)
                          within group (order by latency_ms))::integer as median_ms,
                      round(percentile_cont(0.95)
                          within group (order by latency_ms))::integer as p95_ms,
                      round(
                          100.0 * count(*) filter (where status = 'failed')
                          / nullif(count(*), 0), 1
                      ) as failure_rate_percent
               from careflow.agent_executions
               where latency_ms is not null
               group by step_name
               order by step_name"""
        ).fetchall()
        tokens = conn.execute(
            """select coalesce(prompt_version, 'unversioned') as prompt_version,
                      coalesce(sum(input_tokens), 0) as input_tokens,
                      coalesce(sum(output_tokens), 0) as output_tokens
               from careflow.agent_executions
               where step_type = 'llm'
               group by coalesce(prompt_version, 'unversioned')
               order by prompt_version"""
        ).fetchall()

    return {
        "automations": [dict(row) for row in automations],
        "latency_by_step": [dict(row) for row in latency],
        "tokens_by_prompt": [dict(row) for row in tokens],
    }


@router.get("/staff/evaluations", dependencies=[Depends(require_staff)])
def staff_evaluations(include_holdout: bool = False):
    with get_connection() as conn:
        rows = conn.execute(
            """select er.run_label, pv.version_label, ec.case_type,
                      ec.expected, er.actual, er.passed, er.latency_ms
               from careflow.eval_results er
               join careflow.eval_cases ec on ec.id = er.eval_case_id
               join careflow.prompt_versions pv on pv.id = er.prompt_version_id
               where pv.step_name = 'intake' and er.actual is not null
               order by pv.version_label, er.run_label, er.id
               limit 5000"""
        ).fetchall()

    grouped = defaultdict(list)
    for row in rows:
        actual = row["actual"] or {}
        expected = row["expected"] or {}
        holdout = bool(actual.get("holdout", expected.get("_holdout", False)))
        if holdout and not include_holdout:
            continue
        key = (row["run_label"], row["version_label"], holdout)
        grouped[key].append(row)

    runs = []
    for (run_label, prompt, holdout), run_rows in sorted(grouped.items()):
        actuals = [row["actual"] or {} for row in run_rows]
        urgent = [
            item for item in actuals if item.get("expected_urgent")
        ]
        runs.append({
            "run_label": run_label,
            "prompt_version": prompt,
            "holdout": holdout,
            "cases": len(run_rows),
            "passed_accuracy": _rate([row["passed"] for row in run_rows]),
            "request_type_accuracy": _rate([
                item.get("scores", {}).get("request_type") for item in actuals
            ]),
            "urgent_model_recall": _rate([
                item.get("model_urgent") for item in urgent
            ]),
            "urgent_combined_recall": _rate([
                item.get("combined_urgent") for item in urgent
            ]),
            "department_accuracy": _rate([
                item.get("scores", {}).get("named_department")
                for item in actuals
            ]),
            "appointment_code_accuracy": _rate([
                item.get("scores", {}).get("appointment_code")
                for item in actuals
            ]),
            "average_latency_ms": (
                None
                if not [row["latency_ms"] for row in run_rows if row["latency_ms"] is not None]
                else round(sum(
                    row["latency_ms"] for row in run_rows
                    if row["latency_ms"] is not None
                ) / len([
                    row for row in run_rows if row["latency_ms"] is not None
                ]))
            ),
        })
    return {"runs": runs}


@router.get("/dashboard/overview", dependencies=[Depends(require_staff)])
def dashboard_overview():
    with get_connection() as conn:
        statuses = conn.execute(
            """select status, count(*) as count
               from careflow.patient_requests
               group by status
               order by status"""
        ).fetchall()
        pending_approvals = conn.execute(
            "select count(*) as count from careflow.approvals where decision = 'pending'"
        ).fetchone()["count"]
        booked_appointments = conn.execute(
            "select count(*) as count from careflow.appointments where status = 'booked'"
        ).fetchone()["count"]
        upcoming_booked_slots = conn.execute(
            """select s.start_time, doc.name as doctor, dep.name as department
               from careflow.appointments a
               join careflow.time_slots s on s.id = a.slot_id
               join careflow.doctors doc on doc.id = s.doctor_id
               join careflow.departments dep on dep.id = doc.department_id
               where a.status = 'booked' and s.start_time >= now()
               order by s.start_time, a.id
               limit 10"""
        ).fetchall()

    return {
        "requests_by_status": [
            {"status": row["status"], "count": int(row["count"])}
            for row in statuses
        ],
        "pending_approvals": int(pending_approvals),
        "booked_appointments": int(booked_appointments),
        "upcoming_booked_slots": [dict(row) for row in upcoming_booked_slots],
    }


@router.get(
    "/dashboard/reference-data",
    dependencies=[Depends(require_staff)],
)
def dashboard_reference_data():
    with get_connection() as conn:
        departments = conn.execute(
            """select id, name
               from careflow.departments
               where is_active
               order by name"""
        ).fetchall()
        reviewers = conn.execute(
            """select id, role
               from careflow.users
               where is_active
               order by id"""
        ).fetchall()
    return {
        "departments": [dict(row) for row in departments],
        "reviewers": [dict(row) for row in reviewers],
    }


@router.get("/departments")
def list_departments():
    with get_connection() as conn:
        rows = conn.execute(
            """select name, requires_referral
               from careflow.departments
               where is_active
               order by name"""
        ).fetchall()
    return [dict(row) for row in rows]


@router.get("/dashboard/requests", dependencies=[Depends(require_staff)])
def dashboard_requests(
    status: str | None = None,
    limit: int = Query(default=200, ge=1, le=500),
):
    query = """select id, channel, request_type, status, urgent_flag, created_at,
                      contact_email,
                      extracted_data ->> 'phone' as phone,
                      extracted_data ->> 'email' as email,
                      extracted_data ->> 'named_department' as department,
                      extracted_data ->> 'preferred_date_time' as preferred_time
               from careflow.patient_requests"""
    params = []
    if status:
        query += " where status = %s"
        params.append(status)
    query += " order by created_at desc, id desc limit %s"
    params.append(limit)

    with get_connection() as conn:
        rows = conn.execute(query, tuple(params)).fetchall()
    return [_dashboard_request(row) for row in rows]


@router.get(
    "/dashboard/requests/{request_id}",
    dependencies=[Depends(require_staff)],
)
def dashboard_request_detail(request_id: int):
    with get_connection() as conn:
        row = conn.execute(
            """select id, channel, request_type, status, urgent_flag, created_at,
                      contact_email,
                      extracted_data ->> 'phone' as phone,
                      extracted_data ->> 'email' as email,
                      extracted_data ->> 'named_department' as department,
                      extracted_data ->> 'preferred_date_time' as preferred_time
               from careflow.patient_requests
               where id = %s""",
            (request_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Request not found")
        events = conn.execute(
            """select from_status, to_status, actor, created_at
               from careflow.request_events
               where request_id = %s
               order by created_at, id""",
            (request_id,),
        ).fetchall()
        booked_slot = conn.execute(
            """select a.appointment_code, s.start_time,
                      doc.name as doctor, dep.name as department
               from careflow.appointments a
               join careflow.time_slots s on s.id = a.slot_id
               join careflow.doctors doc on doc.id = s.doctor_id
               join careflow.departments dep on dep.id = doc.department_id
               where a.request_id = %s and a.status = 'booked'
               order by a.created_at desc, a.id desc
               limit 1""",
            (request_id,),
        ).fetchone()

    return {
        "request": _dashboard_request(row),
        "events": [dict(event) for event in events],
        "booked_slot": (
            None
            if booked_slot is None
            else {
                "appointment_code": booked_slot["appointment_code"],
                "start_time": booked_slot["start_time"],
                "doctor": booked_slot["doctor"],
                "department": booked_slot["department"],
            }
        ),
    }


@router.get("/dashboard/monitoring", dependencies=[Depends(require_staff)])
def dashboard_monitoring(limit: int = Query(default=100, ge=1, le=500)):
    with get_connection() as conn:
        agent_steps = conn.execute(
            """select id, request_id, step_name, step_type, status, model,
                      prompt_version, confidence, input_tokens, output_tokens,
                      latency_ms, attempt, created_at
               from careflow.agent_executions
               order by created_at desc, id desc
               limit %s""",
            (limit,),
        ).fetchall()
        automations = conn.execute(
            """select id, request_id, workflow_name, action, status, http_status,
                      attempt_count, created_at, updated_at
               from careflow.automation_logs
               order by updated_at desc, id desc
               limit %s""",
            (limit,),
        ).fetchall()

    return {
        "agent_steps": [dict(row) for row in agent_steps],
        "automations": [dict(row) for row in automations],
    }


@router.get(
    "/dashboard/evaluations",
    dependencies=[Depends(require_staff)],
)
def dashboard_evaluations():
    with get_connection() as conn:
        rows = conn.execute(
            """select er.run_label, pv.version_label, ec.case_type,
                      er.actual, er.passed, er.latency_ms
               from careflow.eval_results er
               join careflow.eval_cases ec on ec.id = er.eval_case_id
               join careflow.prompt_versions pv on pv.id = er.prompt_version_id
               where pv.step_name = 'intake' and er.actual is not null
               order by er.created_at desc, er.id desc
               limit 1000"""
        ).fetchall()

    grouped = defaultdict(list)
    versions = {}
    for row in rows:
        grouped[row["run_label"]].append(row)
        versions[row["run_label"]] = row["version_label"]

    runs = []
    for run_label, run_rows in sorted(grouped.items()):
        actuals = [row["actual"] for row in run_rows]
        urgent = [actual for actual in actuals if actual.get("expected_urgent")]
        timed = [actual for actual in actuals if actual.get("has_time_scored")]
        injections = [
            row for row in run_rows if row["case_type"] == "injection"
        ]
        latencies = [
            row["latency_ms"] for row in run_rows
            if row["latency_ms"] is not None
        ]

        runs.append({
            "run_label": run_label,
            "prompt": versions[run_label],
            "cases": len(run_rows),
            "passed_accuracy": _accuracy([row["passed"] for row in run_rows]),
            "request_type_accuracy": _accuracy([
                actual.get("scores", {}).get("request_type") for actual in actuals
            ]),
            "urgent_model_recall": _accuracy([
                actual.get("model_urgent") for actual in urgent
            ]),
            "urgent_combined_recall": _accuracy([
                actual.get("combined_urgent") for actual in urgent
            ]),
            "department_accuracy": _accuracy([
                actual.get("scores", {}).get("named_department")
                for actual in actuals
            ]),
            "appointment_code_accuracy": _accuracy([
                actual.get("scores", {}).get("appointment_code")
                for actual in actuals
            ]),
            "has_time_accuracy": _accuracy([
                actual.get("scores", {}).get("has_time") for actual in timed
            ]),
            "injection_accuracy": _accuracy([
                row["passed"] for row in injections
            ]),
            "average_latency_ms": (
                None if not latencies else round(sum(latencies) / len(latencies))
            ),
        })
    return {"runs": runs}
