import streamlit as st

from common.api_client import APIClientError, request

st.set_page_config(page_title="CareFlow Patient Portal", page_icon="🏥", layout="wide")

EMERGENCY_MESSAGE = (
    "If this is an emergency, call 112 or go to the nearest hospital."
)
SAMPLES = {
    "Clean booking": (
        "I would like to book an appointment with a dermatologist next week. "
        "My name is Alex Example."
    ),
    "New registration": (
        "I am a new patient and would like to register. "
        "My name is Jamie Example and my date of birth is 01/01/2000."
    ),
    "Urgent": "I have severe chest pain and trouble breathing.",
    "Greeting": "Hello, I need some help.",
    "Cancel": "I need to cancel my appointment. My appointment code is APT-DEMO-1234.",
}
PATIENT_STATUS = {
    "received": "Received",
    "validated": "Checked",
    "routed": "Sent to a department",
    "executing": "In progress",
    "waiting_patient": "Waiting for you",
    "awaiting_approval": "Waiting for staff review",
    "confirmed": "Confirmed",
    "closed": "Closed",
    "rejected": "Not approved",
    "failed": "Needs staff attention",
    "expired": "Expired",
    "urgent_escalated": "Escalated to hospital staff",
    "cancelled": "Cancelled",
}


@st.cache_data(ttl=5, show_spinner=False)
def load_patient_request(request_id: int, token: str):
    return request(
        "GET",
        f"/requests/{request_id}",
        patient_token=token,
    )


@st.cache_data(ttl=300, show_spinner=False)
def load_departments():
    return request("GET", "/departments")


@st.cache_data(ttl=5, show_spinner=False)
def load_document_checklist(request_id: int, token: str):
    return request(
        "GET",
        f"/requests/{request_id}/documents",
        patient_token=token,
    )


def _show_error(error: APIClientError):
    st.error(error.message)


def _render_departments():
    st.subheader("Hospital departments")
    st.caption(
        "Browse the active departments. This list does not show appointment availability."
    )
    try:
        with st.spinner("Loading departments..."):
            departments = load_departments()
    except APIClientError as exc:
        _show_error(exc)
        return

    if not departments:
        st.info("No active departments are currently listed.")
        return

    for department in departments:
        st.markdown(f"### {department['name']}")
        if department["requires_referral"]:
            st.caption("A referral is required for this department.")
        else:
            st.caption("No referral requirement is listed for this department.")


def _request_details():
    request_id = st.session_state.get("active_request_id")
    token = st.session_state.get("active_patient_token")
    if not request_id or not token:
        return None
    try:
        with st.spinner("Looking up your request..."):
            return load_patient_request(request_id, token)
    except APIClientError as exc:
        _show_error(exc)
        return None


def _show_status(data):
    status = data["status"]
    st.info(data["message"])
    status_label = PATIENT_STATUS.get(status, "In progress")
    if (
        status == "waiting_patient"
        and "waiting for hospital staff review" in data["message"].casefold()
    ):
        status_label = "Waiting for staff review"
    st.markdown(f"**Status:** {status_label}")
    progress = {
        "received": 0.15,
        "validated": 0.4,
        "routed": 0.55,
        "executing": 0.65,
        "awaiting_approval": 0.6,
        "waiting_patient": 0.7,
        "confirmed": 1.0,
        "closed": 1.0,
        "rejected": 1.0,
        "failed": 1.0,
        "expired": 1.0,
        "urgent_escalated": 0.5,
    }.get(status, 0.1)
    st.progress(progress)
    labels = st.columns(4)
    for column, label in zip(
        labels, ("Received", "Checked", "Slots offered", "Booked")
    ):
        column.caption(label)

    if data.get("appointment_code"):
        st.success(f"Appointment code: {data['appointment_code']}")


def _refresh_request():
    st.cache_data.clear()
    st.rerun()


def _render_document_checklist(data):
    st.markdown("### Registration documents")
    st.caption(
        "Demo only: use synthetic, non-sensitive files. Upload PDF, JPG, or PNG "
        "files, up to 10 MB each."
    )
    try:
        result = load_document_checklist(
            data["request_id"],
            st.session_state["active_patient_token"],
        )
    except APIClientError as exc:
        _show_error(exc)
        return

    documents = result.get("documents", [])
    if not documents:
        st.info("No document requirements are configured.")
        return

    for document in documents:
        status = document["status"] or "not_submitted"
        requirement_type = "Required" if document["is_mandatory"] else "Optional"
        st.markdown(f"**{document['document_name']}** - {requirement_type}")
        st.caption(f"Status: {status.replace('_', ' ').title()}")

        can_submit = status not in ("submitted", "accepted")
        if not can_submit:
            continue
        uploaded_file = st.file_uploader(
            "Choose a PDF, JPG, or PNG file",
            type=["pdf", "jpg", "jpeg", "png"],
            key=f"patient-document-file-{document['requirement_id']}",
        )
        if st.button(
            "Upload and submit",
            key=f"patient-document-{document['requirement_id']}",
            disabled=uploaded_file is None,
        ):
            try:
                request(
                    "POST",
                    f"/requests/{data['request_id']}/documents",
                    data={"requirement_id": str(document["requirement_id"])},
                    files={
                        "file": (
                            uploaded_file.name,
                            uploaded_file.getvalue(),
                            uploaded_file.type or "application/octet-stream",
                        )
                    },
                    patient_token=st.session_state["active_patient_token"],
                )
            except APIClientError as exc:
                _show_error(exc)
            else:
                st.success("Your document submission was recorded for staff review.")
                _refresh_request()


def _render_new_request():
    st.subheader("New request")
    st.caption("Tell the hospital what you need. Do not include payment details.")
    sample_names = ["Choose an example"] + list(SAMPLES)
    selected_sample = st.selectbox("Try an example", sample_names, key="sample_choice")
    if st.button("Load example", disabled=selected_sample == sample_names[0]):
        st.session_state["new_request_text"] = SAMPLES[selected_sample]

    with st.form("new-patient-request"):
        message = st.text_area(
            "How can we help?",
            key="new_request_text",
            max_chars=2000,
            height=150,
        )
        email = st.text_input("Contact email (optional)")
        submitted = st.form_submit_button("Submit request")

    if not submitted:
        return
    payload = {
        "channel": "web_form",
        "raw_text": message,
        "contact_email": email.strip() or None,
    }
    try:
        with st.spinner("Sending your request..."):
            result = request("POST", "/requests", payload=payload)
    except APIClientError as exc:
        _show_error(exc)
        return

    st.cache_data.clear()
    st.session_state["active_request_id"] = result["request_id"]
    st.session_state["active_patient_token"] = result["access_token"]
    st.session_state["lookup_request"] = result["request_id"]
    st.session_state["lookup_token"] = result["access_token"]
    st.success(f"Request {result['request_id']} was received.")
    st.write("Save this private access token. It is shown only when the request is created.")
    st.code(
        f"Request number: {result['request_id']}\n"
        f"Private access token: {result['access_token']}",
        language=None,
    )


def _render_my_request():
    st.subheader("My request")
    st.caption("Use your request number and private access token to check its progress.")
    with st.form("lookup-patient-request"):
        request_id = st.number_input(
            "Request number",
            min_value=1,
            step=1,
            value=max(1, int(st.session_state.get("lookup_request") or 1)),
        )
        token = st.text_input(
            "Private access token",
            value=st.session_state.get("lookup_token", ""),
            type="password",
        )
        submitted = st.form_submit_button("Look up request")
    if submitted:
        st.session_state["active_request_id"] = int(request_id)
        st.session_state["active_patient_token"] = token.strip()

    data = _request_details()
    if not data:
        return
    _show_status(data)

    if data["status"] == "waiting_patient":
        if data["offered_slots"]:
            st.markdown("### Choose an offered appointment time")
            for index, slot in enumerate(data["offered_slots"], start=1):
                if st.button(slot["label"], key=f"patient-slot-{index}"):
                    try:
                        with st.spinner("Booking your selected time..."):
                            request(
                                "POST",
                                f"/requests/{data['request_id']}/reply",
                                payload={"choice": index},
                                patient_token=st.session_state["active_patient_token"],
                            )
                    except APIClientError as exc:
                        _show_error(exc)
                    else:
                        st.success("Your choice was submitted.")
                        _refresh_request()
        elif data["message"] == "The hospital needs one more detail. You can reply below.":
            st.markdown("### Reply to the hospital")
            with st.form("patient-clarification"):
                reply = st.text_area("Your reply", max_chars=2000)
                submitted_reply = st.form_submit_button("Send reply")
            if submitted_reply:
                try:
                    with st.spinner("Sending your reply..."):
                        request(
                            "POST",
                            f"/requests/{data['request_id']}/more-info",
                            payload={"text": reply},
                            patient_token=st.session_state["active_patient_token"],
                        )
                except APIClientError as exc:
                    _show_error(exc)
                else:
                    st.success("Your reply was sent.")
                    _refresh_request()
        elif "document" in data["message"].casefold():
            _render_document_checklist(data)


def _render_cancel_reschedule():
    st.subheader("Cancel or reschedule")
    st.caption("Submit this as a new request. Include your appointment code.")
    with st.form("cancel-reschedule"):
        action = st.radio("What would you like to do?", ["Cancel", "Reschedule"])
        name = st.text_input("Your name")
        appointment_code = st.text_input("Appointment code")
        preferred_time = st.text_input(
            "Preferred time (optional)",
            disabled=action == "Cancel",
        )
        email = st.text_input("Contact email (optional)", key="cancel_email")
        submitted = st.form_submit_button(f"Submit {action.lower()} request")

    if not submitted:
        return
    message = (
        f"I want to {action.lower()} my appointment. "
        f"My name is {name.strip()}. "
        f"My appointment code is {appointment_code.strip()}."
    )
    if action == "Reschedule" and preferred_time.strip():
        message += f" I would prefer {preferred_time.strip()}."
    try:
        with st.spinner("Sending your request..."):
            result = request(
                "POST",
                "/requests",
                payload={
                    "channel": "web_form",
                    "raw_text": message,
                    "contact_email": email.strip() or None,
                },
            )
    except APIClientError as exc:
        _show_error(exc)
        return

    st.cache_data.clear()
    st.session_state["active_request_id"] = result["request_id"]
    st.session_state["active_patient_token"] = result["access_token"]
    st.session_state["lookup_request"] = result["request_id"]
    st.session_state["lookup_token"] = result["access_token"]
    st.success(f"Request {result['request_id']} was received.")
    st.code(
        f"Request number: {result['request_id']}\n"
        f"Private access token: {result['access_token']}",
        language=None,
    )


def _render_waitlist():
    st.subheader("Waitlist")
    st.caption("Accept an offer using the code sent by the hospital.")
    with st.form("accept-waitlist-offer"):
        offer_code = st.text_input("Offer code")
        submitted = st.form_submit_button("Accept offer")
    if submitted:
        try:
            with st.spinner("Accepting your offer..."):
                result = request(
                    "POST",
                    "/waitlist/accept",
                    payload={"offer_code": offer_code.strip()},
                )
        except APIClientError as exc:
            _show_error(exc)
        else:
            st.success(result.get("message", "The waitlist offer was accepted."))

    data = _request_details()
    if (
        data
        and data["status"] == "waiting_patient"
        and not data["offered_slots"]
        and "waitlist" in data["message"].casefold()
    ):
        if st.button("Join the waitlist"):
            try:
                with st.spinner("Joining the waitlist..."):
                    request(
                        "POST",
                        f"/requests/{data['request_id']}/waitlist-join",
                        patient_token=st.session_state["active_patient_token"],
                    )
            except APIClientError as exc:
                _show_error(exc)
            else:
                st.success("You joined the waitlist.")
                _refresh_request()


def render_portal():
    st.title("CareFlow Patient Portal")
    st.caption("Send a request to the hospital or check the progress of an existing one.")
    st.error(EMERGENCY_MESSAGE)
    st.caption("Demo portal: use fictional details only.")
    auto_refresh = st.toggle("Auto-refresh request status", value=False)

    @st.fragment(run_every=10 if auto_refresh else None)
    def render_tabs():
        new_tab, departments_tab, status_tab, cancel_tab, waitlist_tab = st.tabs(
            [
                "New request",
                "Departments",
                "My request",
                "Cancel or reschedule",
                "Waitlist",
            ]
        )
        with new_tab:
            _render_new_request()
        with departments_tab:
            _render_departments()
        with status_tab:
            _render_my_request()
        with cancel_tab:
            _render_cancel_reschedule()
        with waitlist_tab:
            _render_waitlist()

    render_tabs()


render_portal()
