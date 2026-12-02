import hashlib
import hmac
import logging
import re
import secrets
from fastapi.responses import FileResponse, JSONResponse
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Body,
    Depends,
    File,
    Form,
    Header,
    HTTPException,
    Request,
    UploadFile,
)
from agents.booking import BookingError, book_choice
from agents.confirm import run_confirmation
from api.schemas import ReplyIn
from fastapi import APIRouter, HTTPException
from psycopg.types.json import Jsonb

from agents.trail import change_status
from api.schemas import AckIn
from api.db import get_connection
from api.schemas import RequestIn, RequestOut
from agents.waitlist import (
    WaitlistJoinError,
    accept_waitlist_offer,
    join_waitlist_for_request,
)
from api.schemas import WaitlistAcceptIn, WaitlistJoinIn
from agents.documents import (
    get_document_file_metadata,
    get_document_checklist,
    record_document_submission,
    review_document_submission,
)
from api.document_storage import (
    DocumentUploadError,
    remove_stored_document,
    resolve_document_path,
    store_document_upload,
)
from agents.graph import MAX_CLARIFICATION_ROUNDS, run_request
from api.schemas import DocumentReviewIn, MoreInfoIn
from api.security import require_staff, valid_secret

logger = logging.getLogger("careflow")
router = APIRouter()
DOCUMENT_REVIEW_ROLES = {"receptionist", "coordinator", "approver", "admin"}
IST = ZoneInfo("Asia/Kolkata")


def _process_new_request(request_id: int):
    try:
        run_request(request_id)
    except Exception as exc:
        logger.error(
            "Request processing failed for request %s: %s",
            request_id,
            type(exc).__name__,
        )
        try:
            with get_connection() as conn:
                row = conn.execute(
                    """update careflow.patient_requests
                       set status = 'failed', updated_at = now()
                       where id = %s and status = 'received'
                       returning id""",
                    (request_id,),
                ).fetchone()
                if row is not None:
                    conn.execute(
                        """insert into careflow.request_events
                             (request_id, from_status, to_status, actor, note)
                           values (%s, 'received', 'failed', 'system',
                                   'Request processing failed')""",
                        (request_id,),
                    )
        except Exception as status_exc:
            logger.error(
                "Could not record request processing failure for request %s: %s",
                request_id,
                type(status_exc).__name__,
            )


def _request_token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _require_patient_token(request_id: int, token: str | None):
    if not token:
        raise HTTPException(status_code=401, detail="A patient access token is required")
    with get_connection() as conn:
        row = conn.execute(
            "select access_token_hash from careflow.patient_requests where id = %s",
            (request_id,),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Request not found")
    stored_hash = row["access_token_hash"]
    if not stored_hash or not hmac.compare_digest(
        stored_hash, _request_token_hash(token)
    ):
        raise HTTPException(status_code=401, detail="The patient access token is invalid")


def _authorize_patient_action(
    request_id: int,
    request: Request,
    patient_token: str | None,
):
    if valid_secret(request.headers.get("X-Webhook-Secret")):
        return
    _require_patient_token(request_id, patient_token)


def _patient_message(
    status: str,
    offered_slots: list,
    appointment: dict | None,
    last_waiting_note: str | None,
) -> str:
    if status == "waiting_patient" and offered_slots:
        return "Please choose one of the appointment times offered below."
    if status == "waiting_patient":
        if last_waiting_note and "No appointment slots available" in last_waiting_note:
            return "No appointment slots are available. You can join the waitlist below."
        if last_waiting_note == "More information needed":
            return "The hospital needs one more detail. You can reply below."
        if last_waiting_note and "required registration documents" in last_waiting_note.casefold():
            return "The hospital is waiting for required registration documents."
        if last_waiting_note and (
            "submitted for staff review" in last_waiting_note.casefold()
            or "waiting for staff review" in last_waiting_note.casefold()
            or "submission accepted by staff" in last_waiting_note.casefold()
        ):
            return (
                "Your document submission is waiting for hospital staff review. "
                "Follow any instructions from the hospital for other required documents."
            )
        if last_waiting_note and "needs to be resubmitted" in last_waiting_note.casefold():
            return (
                "The hospital needs you to resubmit a document. "
                "Please follow the instructions provided by the hospital."
            )
        return (
            "The hospital is waiting for you to follow its instructions. "
            "Contact the hospital if you need help."
        )
    if status == "confirmed" and appointment:
        start_time = appointment["start_time"]
        if isinstance(start_time, str):
            start_time = datetime.fromisoformat(start_time.replace("Z", "+00:00"))
        if start_time.tzinfo is None:
            start_time = start_time.replace(tzinfo=IST)
        when = start_time.astimezone(IST).strftime(
            "%A, %d %B %Y at %I:%M %p IST"
        )
        return (
            f"Your appointment is confirmed for {when} with "
            f"{appointment['doctor']} ({appointment['department']})."
        )
    return {
        "received": "We received your request and will review it.",
        "validated": "Your request has been checked and is being processed.",
        "routed": "Your request has been sent to the appropriate department.",
        "executing": "Your request is being processed.",
        "awaiting_approval": "Your request is waiting for staff review.",
        "urgent_escalated": "Your request has been escalated to the hospital team.",
        "closed": "This request is closed.",
        "rejected": "The hospital could not approve this request.",
        "failed": "We could not complete this request. Please contact the hospital.",
        "expired": "This request has expired. Please submit a new request.",
    }.get(status, "Your request is being reviewed.")


@router.post("/requests", response_model=RequestOut, status_code=201)
def create_request(body: RequestIn, background: BackgroundTasks):
    access_token = secrets.token_urlsafe(32)
    try:
        with get_connection() as conn:
            row = conn.execute(
                """insert into careflow.patient_requests
                       (channel, request_type, raw_text, contact_email, status,
                        access_token_hash)
                   values (%s, 'unclear', %s, %s, 'received', %s)
                   returning id, status""",
                (
                    body.channel,
                    body.raw_text,
                    body.contact_email,
                    _request_token_hash(access_token),
                ),
            ).fetchone()
            conn.execute(
                """insert into careflow.request_events
                       (request_id, from_status, to_status, actor, note)
                   values (%s, null, 'received', 'system', 'Request created')""",
                (row["id"],),
            )
    except Exception as exc:
        # Log only the error type: error details can contain the message text
        logger.error("Could not save request: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Could not save the request")
    background.add_task(_process_new_request, row["id"])
    return RequestOut(
        request_id=row["id"],
        status=row["status"],
        access_token=access_token,
    )


@router.get("/requests/{request_id}")
def get_patient_request(
    request_id: int,
    patient_token: str = Header(..., alias="X-Patient-Token"),
):
    _require_patient_token(request_id, patient_token)
    with get_connection() as conn:
        request_row = conn.execute(
            """select id, status, offered_slots
               from careflow.patient_requests where id = %s""",
            (request_id,),
        ).fetchone()
        if request_row is None:
            raise HTTPException(status_code=404, detail="Request not found")
        appointment = conn.execute(
            """select a.appointment_code, s.start_time, doc.name as doctor,
                      dep.name as department
               from careflow.appointments a
               join careflow.time_slots s on s.id = a.slot_id
               join careflow.doctors doc on doc.id = s.doctor_id
               join careflow.departments dep on dep.id = doc.department_id
               where a.request_id = %s and a.status = 'booked'
               order by a.created_at desc, a.id desc
               limit 1""",
            (request_id,),
        ).fetchone()
        waiting_event = conn.execute(
            """select note from careflow.request_events
               where request_id = %s and to_status = 'waiting_patient'
               order by created_at desc, id desc
               limit 1""",
            (request_id,),
        ).fetchone()

    offered_slots = [
        {"slot_id": item["slot_id"], "label": item["label"]}
        for item in (request_row["offered_slots"] or [])
        if isinstance(item, dict) and "slot_id" in item and "label" in item
    ]
    return {
        "request_id": request_row["id"],
        "status": request_row["status"],
        "message": _patient_message(
            request_row["status"],
            offered_slots,
            appointment,
            None if waiting_event is None else waiting_event["note"],
        ),
        "offered_slots": offered_slots,
        "appointment_code": None if appointment is None else appointment["appointment_code"],
    }


@router.post("/requests/{request_id}/more-info")
def provide_more_info(
    request_id: int,
    body: MoreInfoIn,
    request: Request,
    patient_token: str | None = Header(default=None, alias="X-Patient-Token"),
):
    _authorize_patient_action(request_id, request, patient_token)
    with get_connection() as conn:
        req = conn.execute(
            """select raw_text, status, clarification_count
               from careflow.patient_requests where id = %s for update""",
            (request_id,),
        ).fetchone()
        if req is None:
            raise HTTPException(status_code=404, detail="Request not found")
        if req["status"] != "waiting_patient":
            raise HTTPException(
                status_code=409, detail="Request is not waiting for clarification",
            )
        if req["clarification_count"] >= MAX_CLARIFICATION_ROUNDS:
            raise HTTPException(
                status_code=409, detail="The clarification limit has been reached",
            )
        asked = conn.execute(
            """select exists (
                   select 1 from careflow.request_events
                   where request_id = %s and to_status = 'waiting_patient'
                     and note = 'More information needed'
               ) as asked""",
            (request_id,),
        ).fetchone()["asked"]
        if not asked:
            raise HTTPException(
                status_code=409, detail="This request was not waiting for clarification",
            )

        updated_text = f"{req['raw_text']}\n\nPatient reply: {body.text}"
        if len(updated_text) > 4000:
            raise HTTPException(
                status_code=413, detail="Combined request text is too long",
            )
        conn.execute(
            """update careflow.patient_requests
               set raw_text = %s, status = 'received', clarification_count = %s,
                   updated_at = now()
               where id = %s""",
            (updated_text, req["clarification_count"] + 1, request_id),
        )
        conn.execute(
            """insert into careflow.request_events
                   (request_id, from_status, to_status, actor, note)
               values (%s, 'waiting_patient', 'received', 'system',
                       'Patient provided clarification')""",
            (request_id,),
        )

    try:
        run_request(request_id)
    except Exception as exc:
        logger.error("Could not resume clarified request %s: %s", request_id, type(exc).__name__)
        raise HTTPException(status_code=503, detail="Could not process the clarification")

    with get_connection() as conn:
        status = conn.execute(
            "select status from careflow.patient_requests where id = %s",
            (request_id,),
        ).fetchone()["status"]
    return {"request_id": request_id, "status": status}


@router.get("/requests/{request_id}/documents")
def document_checklist(
    request_id: int,
    request: Request,
    patient_token: str | None = Header(default=None, alias="X-Patient-Token"),
):
    _authorize_patient_action(request_id, request, patient_token)
    try:
        return {"request_id": request_id, "documents": get_document_checklist(request_id)}
    except ValueError as exc:
        code = 404 if str(exc) == "Request not found" else 409
        raise HTTPException(status_code=code, detail=str(exc))


@router.post("/requests/{request_id}/documents")
async def submit_registration_document(
    request_id: int,
    request: Request,
    requirement_id: int = Form(gt=0),
    file: UploadFile = File(...),
    patient_token: str | None = Header(default=None, alias="X-Patient-Token"),
):
    stored = None
    try:
        _authorize_patient_action(request_id, request, patient_token)
        stored = await store_document_upload(file, request_id)
        document = record_document_submission(
            request_id,
            requirement_id,
            **stored,
        )
        return {"status": "submitted", "document": document}
    except DocumentUploadError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))
    except ValueError as exc:
        if stored is not None:
            try:
                remove_stored_document(stored["storage_key"])
            except OSError:
                logger.exception("Could not remove unrecorded document upload")
        code = 404 if str(exc) == "Request not found" else 409
        raise HTTPException(status_code=code, detail=str(exc))
    except Exception as exc:
        if stored is not None:
            try:
                remove_stored_document(stored["storage_key"])
            except OSError:
                logger.exception("Could not remove unrecorded document upload")
        logger.error("Could not record document submission: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Could not record the document submission")
    finally:
        await file.close()


@router.get("/documents/{document_id}/file")
def download_document_file(
    document_id: int,
    staff: dict = Depends(require_staff),
):
    if staff["role"] not in DOCUMENT_REVIEW_ROLES:
        raise HTTPException(status_code=403, detail="This role cannot review documents")
    try:
        metadata = get_document_file_metadata(document_id)
        path = resolve_document_path(metadata["storage_key"])
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except OSError as exc:
        logger.error("Could not resolve document file: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Could not access the document file")
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Document file not found")
    return FileResponse(
        path,
        media_type=metadata["mime_type"],
        filename=metadata["original_filename"],
        content_disposition_type="attachment",
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.post("/documents/{document_id}/review")
def review_registration_document(
    document_id: int,
    body: DocumentReviewIn,
    staff: dict = Depends(require_staff),
):
    if staff["role"] not in DOCUMENT_REVIEW_ROLES:
        raise HTTPException(status_code=403, detail="This role cannot review documents")
    try:
        result = review_document_submission(document_id, staff["id"], body.decision)
        return {"status": "reviewed", **result}
    except ValueError as exc:
        code = 404 if str(exc) == "Document submission not found" else 409
        raise HTTPException(status_code=code, detail=str(exc))
    except Exception as exc:
        logger.error("Could not review document: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Could not review the document")


@router.post("/requests/{request_id}/reply")
def reply_to_request(
    request_id: int,
    body: ReplyIn,
    background: BackgroundTasks,
    request: Request,
    patient_token: str | None = Header(default=None, alias="X-Patient-Token"),
):
    _authorize_patient_action(request_id, request, patient_token)
    try:
        result = book_choice(request_id, body.choice)
        background.add_task(run_confirmation, result["appointment_id"])
        return result
    except BookingError as e:
        code = {"not_found": 404, "invalid_choice": 400}.get(e.code, 409)
        return JSONResponse(status_code=code, content={
            "status": e.code,
            "message": e.message,
            "new_offers": [{"slot_id": o["slot_id"], "label": o["label"]} for o in e.new_offers],
        })
    except Exception as exc:
        logger.error("Could not book: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Could not complete the booking")

@router.post("/waitlist/accept")
def accept_waitlist(body: WaitlistAcceptIn, background: BackgroundTasks):
    try:
        result = accept_waitlist_offer(body.offer_code)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except Exception as exc:
        logger.error("Could not accept waitlist offer: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Could not accept the waitlist offer")
    background.add_task(run_confirmation, result["appointment_id"])
    return result


@router.post("/requests/{request_id}/waitlist-join", status_code=201)
def join_request_waitlist(
    request_id: int,
    body: WaitlistJoinIn | None = Body(default=None),
):
    try:
        result = join_waitlist_for_request(
            request_id,
            body.preferred_from if body else None,
            body.preferred_to if body else None,
        )
    except WaitlistJoinError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail)

    if not result["email_sent"]:
        logger.error(
            "Waitlist confirmation email failed for request %s: %s",
            request_id,
            result["email_error"] or "unknown error",
        )
        raise HTTPException(
            status_code=503,
            detail="Joined the waitlist, but the confirmation email could not be sent",
        )
    return result


@router.post("/requests/{request_id}/acknowledge")
def acknowledge_urgent(
    request_id: int,
    body: AckIn,
    staff: dict = Depends(require_staff),
):
    with get_connection() as conn:
        req = conn.execute(
            "select status from careflow.patient_requests where id = %s", (request_id,)
        ).fetchone()
    if req is None:
        raise HTTPException(status_code=404, detail="Request not found")
    if staff["role"] not in ("clinical_staff", "approver", "admin"):
        raise HTTPException(status_code=403, detail="Only clinical staff can acknowledge urgent requests")
    if req["status"] != "urgent_escalated":
        raise HTTPException(status_code=409, detail="This request is not waiting as urgent")

    change_status(request_id, "closed", "staff", "Urgent request acknowledged by clinical staff",
                  actor_user_id=staff["id"])
    with get_connection() as conn:
        conn.execute(
            """update careflow.follow_ups set status = 'cancelled'
               where request_id = %s and kind = 'urgent_realert' and status = 'pending'""",
            (request_id,),
        )
        conn.execute(
            """insert into careflow.audit_logs
                   (actor_type, actor_user_id, action, entity_type, entity_id, after_data)
               values ('user', %s, 'urgent_acknowledged', 'request', %s, %s)""",
            (staff["id"], str(request_id), Jsonb({"note_given": bool(body.note)})),
        )
    return {"status": "acknowledged", "request_id": request_id}