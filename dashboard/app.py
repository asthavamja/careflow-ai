from datetime import date, datetime, timedelta, timezone

import pandas as pd
import streamlit as st

from common.api_client import APIClientError, download_file, request

st.set_page_config(page_title="CareFlow Staff", page_icon="🏥", layout="wide")

STATUS_LABELS = {
    "received": "Received",
    "validated": "Checked",
    "routed": "Routed",
    "executing": "In progress",
    "awaiting_approval": "Waiting for staff review",
    "waiting_patient": "Waiting for patient",
    "confirmed": "Confirmed",
    "closed": "Closed",
    "urgent_escalated": "Urgent",
    "failed": "Failed",
    "rejected": "Rejected",
    "expired": "Expired",
    "cancelled": "Cancelled",
}
STATUS_PRESENTATION = {
    "confirmed": ("🟢", "#e0eee4", "#286044"),
    "closed": ("🟢", "#e0eee4", "#286044"),
    "awaiting_approval": ("🟠", "#f7ebce", "#72531c"),
    "waiting_patient": ("🟠", "#f7ebce", "#72531c"),
    "executing": ("🔵", "#e2edf8", "#315e8b"),
    "validated": ("🔵", "#e2edf8", "#315e8b"),
    "routed": ("🔵", "#e2edf8", "#315e8b"),
    "urgent_escalated": ("🔴", "#f7e4df", "#9c4334"),
    "failed": ("🔴", "#f7e4df", "#9c4334"),
    "expired": ("⚪", "#eee9df", "#51483f"),
    "rejected": ("⚪", "#eee9df", "#51483f"),
    "cancelled": ("⚪", "#eee9df", "#51483f"),
    "received": ("⚪", "#eee9df", "#51483f"),
}
ROLE_BY_LEVEL = {
    1: {"receptionist", "coordinator", "approver"},
    2: {"approver"},
}
ACK_ROLES = {"clinical_staff", "approver", "admin"}
DOCUMENT_REVIEW_ROLES = {"receptionist", "coordinator", "approver", "admin"}
DECISION_LABELS = {
    "same_person": "This is the same patient",
    "different_person": "This is a different patient",
    "choose_department": "Choose a department",
    "approve_registration": "Approve registration",
    "approve_without_referral": "Approve without referral",
    "request_referral": "Request referral",
    "more_info_needed": "Ask for more information",
    "reject": "Reject request",
}
PAGE_LABELS = {
    "Overview": "▦  Overview",
    "Requests": "☷  Requests",
    "Approval Center": "☑  Approval Center",
    "Documents": "▧  Document review",
    "Urgent": "🚨  Urgent",
    "Monitoring": "⌁  Monitoring",
    "Reports": "▤  Reports",
}
DEMO_SCENARIOS = [
    (
        "Clean booking",
        "I would like to see a dermatologist next week. I am Alex Example.",
        "Slots are offered; selecting one books it and sends confirmation.",
    ),
    (
        "Duplicate registration",
        "I am a new patient. My name is Alex Example, born 01/01/2000.",
        "A possible duplicate pauses in Approval Center for staff review.",
    ),
    (
        "Urgent request",
        "I have severe chest pain and trouble breathing.",
        "The request appears in Urgent and can be acknowledged by an eligible role.",
    ),
    (
        "Greeting",
        "Hello, I need some help.",
        "The hospital asks for more information and the patient can reply.",
    ),
    (
        "Cancel and waitlist",
        "Please cancel appointment APT-DEMO-1234. My name is Alex Example.",
        "Cancellation frees a slot; the waitlist workflow can offer it to another patient.",
    ),
    (
        "Failed send",
        "Use the configured test failure to check a notification send.",
        "The attempt appears in Monitoring without message payloads.",
    ),
    (
        "Reports and evaluation",
        "Open Reports after running prompt evaluations.",
        "Weekly totals and prompt-version evaluation comparisons are displayed.",
    ),
]

st.markdown(
    """
    <style>
    :root {
        --canvas: #f7f5ef;
        --paper: #fffefa;
        --ink: #241d18;
        --muted: #777168;
        --line: #e6e0d6;
        --sidebar: #211a15;
        --accent: #e87532;
        --teal: #6bc8be;
    }
    [data-testid="stAppViewContainer"], [data-testid="stMain"] {
        background: var(--canvas);
        color: var(--ink);
    }
    [data-testid="stHeader"] { background: transparent; }
    [data-testid="stSidebar"] {
        background: var(--sidebar);
        border-right: 1px solid #392e26;
    }
    [data-testid="stSidebar"] * { color: #eee8df; }
    [data-testid="stSidebar"] [data-testid="stCaptionContainer"] { color: #aaa096; }
    [data-testid="stSidebar"] [data-testid="stSelectbox"] [data-baseweb="select"] > div {
        background: #fffefa;
        border-color: #cfc7bc;
    }
    [data-testid="stSidebar"] [data-testid="stSelectbox"] [data-baseweb="select"] * {
        color: #241d18 !important;
    }
    [data-testid="stSidebar"] [data-testid="stSelectbox"] [data-baseweb="select"] svg {
        fill: #241d18 !important;
    }
    .cf-brand { display:flex; align-items:center; gap:.75rem; margin:.3rem 0 1.8rem; }
    .cf-brand-mark {
        display:grid; width:2.6rem; height:2.6rem; place-items:center;
        border-radius:.8rem; background:var(--teal); color:#15312e!important;
        font-size:.85rem; font-weight:800; letter-spacing:.06em;
    }
    .cf-brand-name { color:#fffefa; font-size:1.05rem; font-weight:700; }
    .cf-brand-subtitle { color:#aaa096; font-size:.78rem; margin-top:.12rem; }
    .cf-kicker {
        color:#287c75; font-size:.72rem; font-weight:750;
        letter-spacing:.2em; margin:.2rem 0 .55rem; text-transform:uppercase;
    }
    .cf-title {
        color:var(--ink); font-family:Georgia,"Times New Roman",serif;
        font-size:clamp(2.35rem,5vw,3.5rem); font-weight:500;
        letter-spacing:-.045em; line-height:1.03; margin:0 0 .55rem;
    }
    .cf-subtitle { color:var(--muted); font-size:1rem; margin:0 0 1.5rem; }
    div[data-testid="stMetric"] {
        background:var(--paper); border:1px solid var(--line);
        border-radius:.9rem; padding:1rem 1.1rem;
    }
    div[data-testid="stMetricValue"] {
        color:var(--ink); font-family:Georgia,"Times New Roman",serif;
    }
    [data-testid="stDataFrame"] {
        background:var(--paper); border:1px solid var(--line);
        border-radius:.8rem; overflow:hidden;
    }
    [data-testid="stButton"] button, [data-testid="stFormSubmitButton"] button {
        background:var(--accent); border:1px solid var(--accent);
        border-radius:.55rem; color:#fffefa; font-weight:650;
    }
    [data-testid="stButton"] button:hover, [data-testid="stFormSubmitButton"] button:hover {
        background:#cc5d22; border-color:#cc5d22; color:#fffefa;
    }
    h2,h3 { color:var(--ink); letter-spacing:-.02em; }
    hr { border-color:var(--line); }
    </style>
    """,
    unsafe_allow_html=True,
)


@st.cache_data(ttl=5, show_spinner=False)
def _cached_get(path: str, params: tuple, staff_token: str):
    return request(
        "GET",
        path,
        params=dict(params),
        staff_token=staff_token,
    )


def _read(path, params=None):
    staff_token = st.session_state.get("staff_access_token")
    if not staff_token:
        return None
    try:
        with st.spinner("Loading CareFlow data..."):
            return _cached_get(
                path,
                tuple(sorted((params or {}).items())),
                staff_token,
            )
    except APIClientError as exc:
        if exc.status_code == 401:
            st.session_state.pop("staff_access_token", None)
            st.session_state.pop("staff_user", None)
            st.session_state.pop("document_preview", None)
        st.error(exc.message)
        return None


def _write(method, path, payload=None):
    staff_token = st.session_state.get("staff_access_token")
    if not staff_token:
        return None
    try:
        with st.spinner("Saving your action..."):
            return request(
                method,
                path,
                payload=payload,
                staff_token=staff_token,
            )
    except APIClientError as exc:
        if exc.status_code == 401:
            st.session_state.pop("staff_access_token", None)
            st.session_state.pop("staff_user", None)
            st.session_state.pop("document_preview", None)
        st.error(exc.message)
        return None


def _render_login():
    st.title("CareFlow staff sign in")
    st.caption("Sign in with the staff credentials configured for your account.")
    with st.form("staff-login"):
        username = st.text_input("Username", max_chars=64)
        password = st.text_input("Password", type="password", max_chars=128)
        submitted = st.form_submit_button("Sign in")

    if not submitted:
        return
    try:
        with st.spinner("Signing in..."):
            result = request(
                "POST",
                "/auth/login",
                payload={"username": username, "password": password},
            )
    except APIClientError as exc:
        st.error(exc.message)
        return

    st.session_state["staff_access_token"] = result["access_token"]
    st.session_state["staff_user"] = result["user"]
    st.session_state.pop("document_preview", None)
    st.cache_data.clear()
    st.rerun()


def _logout():
    token = st.session_state.get("staff_access_token")
    if token:
        try:
            request("POST", "/auth/logout", staff_token=token)
        except APIClientError as exc:
            st.error(exc.message)
    st.session_state.pop("staff_access_token", None)
    st.session_state.pop("staff_user", None)
    st.session_state.pop("document_preview", None)
    st.cache_data.clear()
    st.rerun()


def _load_staff_session():
    token = st.session_state.get("staff_access_token")
    if not token:
        return None
    try:
        user = request("GET", "/auth/me", staff_token=token)
    except APIClientError as exc:
        if exc.status_code == 401:
            st.session_state.pop("staff_access_token", None)
            st.session_state.pop("staff_user", None)
            st.session_state.pop("document_preview", None)
            st.cache_data.clear()
        else:
            st.error(exc.message)
            st.stop()
        return None
    st.session_state["staff_user"] = user
    return user


def _header(kicker, title, help_text):
    st.markdown(
        f'<div class="cf-kicker">{kicker}</div>'
        f'<div class="cf-title">{title}</div>'
        f'<div class="cf-subtitle">{help_text}</div>',
        unsafe_allow_html=True,
    )


def _status_text(status):
    icon, _, _ = STATUS_PRESENTATION.get(
        status, ("⚪", "#eee9df", "#51483f")
    )
    return f"{icon} {STATUS_LABELS.get(status, status.replace('_', ' ').title())}"


def _style_status(value):
    status = next(
        (
            key for key in STATUS_PRESENTATION
            if value.endswith(STATUS_LABELS.get(key, ""))
        ),
        None,
    )
    _, background, foreground = STATUS_PRESENTATION.get(
        status, ("⚪", "#eee9df", "#51483f")
    )
    return f"background-color: {background}; color: {foreground}; font-weight: 600"


def _request_table(rows):
    if not rows:
        st.info("Nothing needs attention.")
        return
    table = pd.DataFrame([
        {
            "Request": row["request_id"],
            "Type": row["request_type"].replace("_", " ").title(),
            "Status": _status_text(row["status"]),
            "Channel": row["channel"],
            "Urgent": "Yes" if row["urgent"] else "No",
            "Created": row["created_at"],
            "Department": row["department"],
            "Phone": row["phone"],
            "Email": row["email"],
        }
        for row in rows
    ])
    styled = table.style.map(_style_status, subset=["Status"])
    st.dataframe(styled, hide_index=True, width="stretch")


def _parse_datetime(value):
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _age(value):
    delta = datetime.now(timezone.utc) - _parse_datetime(value)
    hours = max(0, int(delta.total_seconds() // 3600))
    return f"{hours}h" if hours < 48 else f"{hours // 24}d {hours % 24}h"


def _render_overview(user):
    _header("Staff workspace", "CareFlow overview", "The items that need staff attention, in priority order.")
    data = _read("/staff/summary")
    if data is None:
        return
    metrics = st.columns(4)
    metrics[0].metric("Pending approvals", data["pending_approvals"])
    metrics[1].metric("Unacknowledged urgent", data["unacknowledged_urgent"])
    metrics[2].metric("Failed sends · 24 hours", data["failed_sends_24h"])
    metrics[3].metric("Waiting for patient", data["waiting_patient"])

    st.subheader("Needs attention")
    if not data["needs_attention"]:
        st.success("Nothing needs attention.")
        return
    for item in data["needs_attention"]:
        with st.container(border=True):
            left, right = st.columns([5, 1])
            left.markdown(
                f"**{item['label']}** · Request {item['request_id']}  \n"
                f"{item['kind'].replace('_', ' ').title()} · "
                f"{_age(item['created_at'])} ago"
            )
            target_page = {
                "urgent": "Urgent",
                "approval": "Approval Center",
                "failed_send": "Monitoring",
            }.get(item["kind"], "Requests")
            if right.button("Open", key=f"open-{item['kind']}-{item['entity_id']}"):
                st.session_state["focus_request_id"] = item["request_id"]
                if item["kind"] == "approval":
                    st.session_state["focus_approval_id"] = item["entity_id"]
                st.session_state["staff_page"] = target_page
                st.rerun()


def _render_requests():
    _header("Request desk", "Requests", "Filter the queue, then open a request for its message and activity timeline.")
    left, middle, right = st.columns(3)
    status_values = ["All"] + list(STATUS_LABELS)
    status = left.selectbox(
        "Status", status_values,
        format_func=lambda value: "All statuses" if value == "All" else _status_text(value),
    )
    types = [
        "All", "new_registration", "book_appointment", "reschedule",
        "cancel", "documents", "unclear",
    ]
    request_type = middle.selectbox(
        "Request type",
        types,
        format_func=lambda value: "All types" if value == "All" else value.replace("_", " ").title(),
    )
    use_dates = right.checkbox("Filter by date range", value=False)
    params = {"limit": 500}
    if status != "All":
        params["status"] = status
    if request_type != "All":
        params["request_type"] = request_type
    if use_dates:
        date_columns = st.columns(2)
        start = date_columns[0].date_input("From", value=date.today() - timedelta(days=7))
        end = date_columns[1].date_input("To", value=date.today())
        params["start_date"] = start.isoformat()
        params["end_date"] = end.isoformat()
    rows = _read("/staff/requests", params)
    if rows is None:
        return
    _request_table(rows)
    if not rows:
        return
    request_ids = [row["request_id"] for row in rows]
    focus = st.session_state.pop("focus_request_id", None)
    selected_index = request_ids.index(focus) if focus in request_ids else 0
    request_id = st.selectbox(
        "Open request",
        request_ids,
        index=selected_index,
        format_func=lambda value: f"Request {value}",
    )
    timeline = _read(f"/staff/requests/{request_id}/timeline")
    if timeline is None:
        return
    item = timeline["request"]
    st.subheader(f"Request {request_id} · {_status_text(item['status'])}")
    metadata = st.columns(4)
    metadata[0].metric("Type", item["request_type"].replace("_", " ").title())
    metadata[1].metric("Channel", item["channel"])
    metadata[2].metric("Department", item["department"] or "Not assigned")
    metadata[3].metric("Urgent", "Yes" if item["urgent"] else "No")
    if item["urgent_reason"]:
        st.warning(item["urgent_reason"])
    st.text_area("Patient message (contact details masked)", item["raw_text"], disabled=True, height=130)
    if item["phone"] or item["email"]:
        st.caption(
            f"Phone: {item['phone'] or 'Not provided'} · "
            f"Email: {item['email'] or 'Not provided'}"
        )
    st.subheader("Request timeline")
    if timeline["events"]:
        for event in timeline["events"]:
            st.markdown(
                f"**{_status_text(event['to_status'])}** · "
                f"{event['created_at']} · {event['actor']}"
            )
            if event["note"]:
                st.caption(event["note"])
    else:
        st.info("No timeline activity is recorded yet.")
    st.subheader("Agent steps")
    if timeline["agent_steps"]:
        st.dataframe(timeline["agent_steps"], hide_index=True, width="stretch")
    else:
        st.info("No agent steps are recorded yet.")
    st.subheader("Notification and automation status")
    statuses = [
        {"Kind": "Notification", **row} for row in timeline["notifications"]
    ] + [
        {"Kind": "Automation", **row} for row in timeline["automations"]
    ]
    if statuses:
        st.dataframe(statuses, hide_index=True, width="stretch")
    else:
        st.info("No notification or automation attempts are recorded.")
    if timeline["appointment"]:
        appointment = timeline["appointment"]
        st.subheader("Appointment")
        st.write(
            f"{appointment['appointment_code']} · {appointment['doctor']} · "
            f"{appointment['department']} · {_status_text(appointment['appointment_status'])}"
        )


def _render_approval_center(user):
    _header("Staff decisions", "Approval Center", "Review the evidence, choose an allowed action, and confirm the decision.")
    pending = _read("/approvals/pending")
    if pending is None:
        return
    if not pending:
        st.success("Nothing needs attention.")
        return
    st.dataframe(
        [
            {
                "Approval": row["id"],
                "Request": row["request_id"],
                "Reason": row["reason_for_review"].replace("_", " ").title(),
                "Level": row["level"],
                "Age": _age(row["created_at"]),
                "Escalated": "Yes" if row["escalated_at"] else "No",
                "Created": row["created_at"],
            }
            for row in pending
        ],
        hide_index=True,
        width="stretch",
    )
    approval_ids = [row["id"] for row in pending]
    focus = st.session_state.pop("focus_approval_id", None)
    selected_index = approval_ids.index(focus) if focus in approval_ids else 0
    approval_id = st.selectbox(
        "Select approval",
        approval_ids,
        index=selected_index,
        format_func=lambda value: f"Approval {value}",
    )
    detail = _read(f"/approvals/{approval_id}")
    references = _read("/dashboard/reference-data")
    if detail is None or references is None:
        return
    age = _age(detail["created_at"])
    escalated = " · 🔴 Escalated" if detail.get("escalated_at") else ""
    st.markdown(
        f"**Level {detail['level']}** · Open for {age}{escalated} · "
        f"{detail['reason'].replace('_', ' ').title()}"
    )
    patient_col, candidates_col = st.columns(2)
    with patient_col:
        st.markdown("### What the patient wrote")
        patient = detail["patient_wrote"]
        if patient.get("message"):
            st.text_area("Message (phone and email masked)", patient["message"], disabled=True, height=140)
        for label, value in (
            ("Name", patient.get("name")),
            ("Date of birth", patient.get("date_of_birth")),
            ("Phone", patient.get("phone")),
            ("Email", patient.get("email")),
            ("Department", patient.get("department")),
            ("Preferred time", patient.get("preferred_time")),
        ):
            st.markdown(f"**{label}:** {value or 'Not provided'}")
    with candidates_col:
        st.markdown("### Possible matching records")
        if detail["candidates"]:
            st.dataframe(
                [
                    {
                        "Patient": row["patient_code"],
                        "Name": row["name"],
                        "City": row["city"],
                        "Phone": row["phone"],
                        "Email": row["email"],
                        "Name similarity": row["name_similarity"],
                        "Phone match": row["phone_matches"],
                        "Email match": row["email_matches"],
                        "Date of birth match": row["dob_matches"],
                    }
                    for row in detail["candidates"]
                ],
                hide_index=True,
                width="stretch",
            )
        else:
            st.info("No possible matching records were found.")

    allowed_roles = ROLE_BY_LEVEL.get(detail["level"], set())
    role_allowed = user is not None and user["role"] in allowed_roles
    if not role_allowed:
        st.warning("The selected staff role cannot decide this approval level.")
    decisions = detail["allowed_decisions"]
    decision = st.selectbox(
        "Decision",
        decisions,
        format_func=lambda value: DECISION_LABELS.get(value, value.replace("_", " ").title()),
        key=f"approval-decision-{approval_id}",
    )
    patient_id = None
    if decision == "same_person" and detail["candidates"]:
        patient_id = st.selectbox(
            "Matching patient",
            [row["patient_id"] for row in detail["candidates"]],
            format_func=lambda value: next(
                row["patient_code"] for row in detail["candidates"]
                if row["patient_id"] == value
            ),
            key=f"approval-patient-{approval_id}",
        )
    department_id = None
    departments = references["departments"]
    if decision == "choose_department" and departments:
        department_id = st.selectbox(
            "Department",
            [row["id"] for row in departments],
            format_func=lambda value: next(
                row["name"] for row in departments if row["id"] == value
            ),
            key=f"approval-department-{approval_id}",
        )
    reason = st.text_area(
        "Decision note (optional)",
        max_chars=500,
        key=f"approval-reason-{approval_id}",
    )
    confirmed = st.checkbox(
        "I have reviewed the evidence and confirm this decision.",
        key=f"approval-confirm-{approval_id}",
    )
    can_submit = (
        role_allowed
        and (decision != "same_person" or patient_id is not None)
        and (decision != "choose_department" or department_id is not None)
    )
    submitted = st.button(
        "Submit decision",
        key=f"submit-approval-{approval_id}",
        disabled=not can_submit,
    )
    if submitted:
        if not confirmed:
            st.warning("Confirm that you reviewed the evidence before submitting.")
        else:
            result = _write(
                "POST",
                f"/approvals/{approval_id}/decide",
                {
                    "decision": decision,
                    "patient_id": patient_id,
                    "department_id": department_id,
                    "reason": reason.strip() or None,
                },
            )
            if result is not None:
                st.success(
                    f"Decision recorded. Request {result['request_id']} is "
                    f"{_status_text(result['request_status'])}."
                )
                st.cache_data.clear()
                st.rerun()


def _render_urgent(user):
    _header("Clinical attention", "Urgent requests", "Review escalated requests and acknowledge them when your role permits.")
    rows = _read("/staff/urgent")
    if rows is None:
        return
    if not rows:
        st.success("Nothing needs attention.")
        return
    for row in rows:
        with st.container(border=True):
            st.markdown(
                f"### 🚨 Request {row['request_id']} · "
                f"{row['request_type'].replace('_', ' ').title()}"
            )
            st.write(row["urgent_reason"] or "Urgent request escalated to staff.")
            st.caption(
                f"Age: {_age(row['created_at'])} · "
                f"Re-alerts sent: {row['re_alert_count']}"
            )
            allowed = user is not None and user["role"] in ACK_ROLES
            if not allowed:
                st.info("Acknowledgement is enabled for clinical staff, approvers, and admins.")
            if st.button(
                "Acknowledge",
                key=f"ack-urgent-{row['request_id']}",
                disabled=not allowed,
            ):
                result = _write(
                    "POST",
                    f"/requests/{row['request_id']}/acknowledge",
                    payload={},
                )
                if result is not None:
                    st.success("Urgent request acknowledged and closed.")
                    st.cache_data.clear()
                    st.rerun()


def _render_documents(user):
    _header(
        "Registration",
        "Document review",
        "Review uploaded registration documents. This local demo should use synthetic files only.",
    )
    rows = _read("/staff/document-submissions")
    if rows is None:
        return
    if not rows:
        st.success("Nothing needs attention.")
        return

    can_review = user is not None and user["role"] in DOCUMENT_REVIEW_ROLES
    if not can_review:
        st.warning("The selected staff role cannot review registration documents.")

    for row in rows:
        with st.container(border=True):
            st.markdown(
                f"### Request {row['request_id']} · {row['document_name']}"
            )
            st.caption(
                f"Submitted {_age(row['submitted_at'])} ago · "
                f"{'Required' if row['is_mandatory'] else 'Optional'} document"
            )
            if row.get("file_available"):
                st.caption(
                    f"{row['original_filename']} · {row['file_size']:,} bytes"
                )
                if st.button(
                    "View document",
                    key=f"view-document-{row['document_id']}",
                    disabled=not can_review,
                ):
                    token = st.session_state.get("staff_access_token")
                    if not token:
                        st.error("Sign in again before opening this document.")
                        continue
                    try:
                        content = download_file(
                            f"/documents/{row['document_id']}/file",
                            staff_token=token,
                        )
                    except APIClientError as exc:
                        st.error(exc.message)
                        if exc.status_code == 401:
                            st.session_state.pop("staff_access_token", None)
                            st.session_state.pop("staff_user", None)
                            st.session_state.pop("document_preview", None)
                    else:
                        st.session_state["document_preview"] = {
                            "document_id": row["document_id"],
                            "content": content,
                        }
                preview = st.session_state.get("document_preview")
                if preview and preview["document_id"] == row["document_id"]:
                    if row["mime_type"].startswith("image/"):
                        st.image(preview["content"], caption=row["original_filename"])
                    st.download_button(
                        "Download document",
                        data=preview["content"],
                        file_name=row["original_filename"],
                        mime=row["mime_type"],
                        key=f"download-document-{row['document_id']}",
                    )
            else:
                st.info("This older demo submission has no file attached.")
            decision = st.selectbox(
                "Review decision",
                ["accepted", "rejected"],
                format_func=lambda value: value.title(),
                key=f"document-decision-{row['document_id']}",
            )
            confirmed = st.checkbox(
                "I have reviewed this document submission.",
                key=f"document-confirm-{row['document_id']}",
            )
            if st.button(
                "Save review",
                key=f"save-document-review-{row['document_id']}",
                disabled=not can_review,
            ):
                if not confirmed:
                    st.warning("Confirm that you reviewed the submission before saving.")
                else:
                    result = _write(
                        "POST",
                        f"/documents/{row['document_id']}/review",
                        {
                            "decision": decision,
                        },
                    )
                    if result is not None:
                        st.success(
                            f"Document marked {decision}. "
                            f"Request {row['request_id']} has been updated."
                        )
                        st.cache_data.clear()
                        st.rerun()


def _render_monitoring():
    _header("System health", "Monitoring", "Review failed or retrying sends and aggregate model performance.")
    data = _read("/staff/monitoring")
    if data is None:
        return
    st.subheader("Failed or retrying automations")
    if data["automations"]:
        st.dataframe(data["automations"], hide_index=True, width="stretch")
    else:
        st.success("Nothing needs attention.")
    st.subheader("Agent latency and failure rate")
    if data["latency_by_step"]:
        st.dataframe(data["latency_by_step"], hide_index=True, width="stretch")
        frame = pd.DataFrame(data["latency_by_step"]).set_index("step_name")
        st.bar_chart(frame[["median_ms", "p95_ms"]])
    else:
        st.info("No agent latency data is available yet.")
    st.subheader("Tokens by prompt version")
    if data["tokens_by_prompt"]:
        st.dataframe(data["tokens_by_prompt"], hide_index=True, width="stretch")
        tokens = pd.DataFrame(data["tokens_by_prompt"]).set_index("prompt_version")
        st.bar_chart(tokens[["input_tokens", "output_tokens"]])
    else:
        st.info("No prompt token data is available yet.")


def _render_reports():
    _header("Performance", "Reports", "Review weekly operations and compare intake prompt evaluations.")
    report = _read("/reports/weekly")
    if report is None:
        return
    metrics = st.columns(4)
    metrics[0].metric("Completed requests", report["processing"]["completed_requests"])
    metrics[1].metric("Bookings", report["appointments"]["bookings_created"])
    metrics[2].metric("Cancellations", report["appointments"]["cancellations"])
    metrics[3].metric("Failed automations", report["automations"]["failed"])
    st.caption(
        f"Last 7 days: {report['period']['start']} — {report['period']['end']}"
    )
    left, right = st.columns(2)
    with left:
        st.subheader("Requests by status")
        rows = report["requests"]["by_status"]
        if rows:
            st.bar_chart(pd.DataFrame(rows).set_index("status"))
        else:
            st.info("No requests were recorded this week.")
    with right:
        st.subheader("Requests by type")
        rows = report["requests"]["by_type"]
        if rows:
            st.bar_chart(pd.DataFrame(rows).set_index("request_type"))
        else:
            st.info("No request types are available.")
    st.subheader("Appointments, approvals, waitlist, and urgent alerts")
    st.dataframe(
        [
            {"Metric": "Approvals opened", "Value": report["approvals"]["opened"]},
            {"Metric": "Approvals decided", "Value": report["approvals"]["decided"]},
            {"Metric": "Waitlist offers", "Value": report["waitlist"]["offers"]},
            {"Metric": "Waitlist accepts", "Value": report["waitlist"]["accepts"]},
            {"Metric": "Urgent alerts", "Value": report["urgent_alerts"]["attempts"]},
            {"Metric": "Urgent acknowledged", "Value": report["urgent_alerts"]["acknowledged"]},
        ],
        hide_index=True,
        width="stretch",
    )

    st.subheader("Prompt evaluation comparison")
    include_holdout = st.toggle("Include holdout cases", value=False)
    evaluations = _read(
        "/staff/evaluations",
        {"include_holdout": include_holdout},
    )
    if evaluations is None:
        return
    runs = evaluations["runs"]
    if not runs:
        st.info("No prompt evaluation results are available.")
        return
    st.dataframe(runs, hide_index=True, width="stretch")
    comparison = (
        pd.DataFrame(runs)
        .groupby("prompt_version", as_index=True)["passed_accuracy"]
        .mean()
    )
    st.bar_chart(comparison)


def _render_demo_guide():
    with st.sidebar.expander("Demo guide", expanded=False):
        for index, (title, sample, expected) in enumerate(DEMO_SCENARIOS, start=1):
            st.checkbox(title, key=f"demo-scenario-{index}")
            st.caption(f"Sample: {sample}")
            st.caption(f"Expected: {expected}")


st.sidebar.markdown(
    """
    <div class="cf-brand">
        <div class="cf-brand-mark">CF</div>
        <div>
            <div class="cf-brand-name">CareFlow AI</div>
            <div class="cf-brand-subtitle">Staff workspace</div>
        </div>
    </div>
    <div class="cf-kicker" style="color:#e87532">OPS / CONSOLE</div>
    """,
    unsafe_allow_html=True,
)
user = _load_staff_session()
if user is None:
    _render_login()
    st.stop()

st.sidebar.markdown(f"Signed in: **{user['name']}** · {user['role']}")
if st.sidebar.button("Log out"):
    _logout()
page = st.sidebar.radio(
    "Navigate",
    list(PAGE_LABELS),
    format_func=lambda value: PAGE_LABELS[value],
    key="staff_page",
)
auto_refresh = st.sidebar.toggle("Auto-refresh every 10 seconds", value=False)
_render_demo_guide()


def _render_selected_page():
    if page == "Overview":
        _render_overview(user)
    elif page == "Requests":
        _render_requests()
    elif page == "Approval Center":
        _render_approval_center(user)
    elif page == "Documents":
        _render_documents(user)
    elif page == "Urgent":
        _render_urgent(user)
    elif page == "Monitoring":
        _render_monitoring()
    else:
        _render_reports()


st.fragment(run_every=10 if auto_refresh else None)(_render_selected_page)()
