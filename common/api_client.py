import os
from pathlib import Path

import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

API_URL = os.getenv("CAREFLOW_API_URL", "http://127.0.0.1:8000").rstrip("/")
API_SECRET = os.getenv("N8N_SHARED_SECRET", "")
TIMEOUT = httpx.Timeout(20.0, connect=5.0)

_FRIENDLY_ERRORS = {
    400: "Some information is invalid. Please check your entries and try again.",
    401: "Your access details could not be verified. Check your request number and token.",
    403: "Your selected staff role is not allowed to perform this action.",
    404: "We could not find that request. Check the number and try again.",
    409: "This request has changed and that action is no longer available. Refresh and try again.",
    413: "The message is too long. Please shorten it and try again.",
    503: "CareFlow is temporarily unavailable. Please try again shortly.",
}


class APIClientError(RuntimeError):
    def __init__(self, status_code: int | None, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def _error_message(response: httpx.Response) -> str:
    data = None
    try:
        data = response.json()
    except ValueError:
        pass

    detail = data.get("detail") if isinstance(data, dict) else None
    message = data.get("message") if isinstance(data, dict) else None
    safe_detail = detail if isinstance(detail, str) and len(detail) <= 240 else None
    safe_message = message if isinstance(message, str) and len(message) <= 240 else None
    return (
        safe_message
        or safe_detail
        or _FRIENDLY_ERRORS.get(
            response.status_code,
            "CareFlow could not complete that request. Please try again.",
        )
    )


def request(
    method: str,
    path: str,
    *,
    params: dict | None = None,
    payload: dict | None = None,
    data: dict | None = None,
    files: dict | None = None,
    patient_token: str | None = None,
    staff_token: str | None = None,
):
    if not API_SECRET:
        raise APIClientError(
            None,
            "The CareFlow API secret is not configured on the server.",
        )

    headers = {"X-Webhook-Secret": API_SECRET}
    if patient_token:
        headers["X-Patient-Token"] = patient_token
    if staff_token:
        headers["Authorization"] = f"Bearer {staff_token}"
    if files is not None and payload is not None:
        raise ValueError("Multipart requests cannot also include a JSON payload")

    try:
        response = httpx.request(
            method,
            f"{API_URL}{path}",
            headers=headers,
            params=params,
            json=payload if files is None else None,
            data=data,
            files=files,
            timeout=TIMEOUT,
        )
    except httpx.TimeoutException as exc:
        raise APIClientError(
            None, "CareFlow took too long to respond. Please try again."
        ) from exc
    except httpx.RequestError as exc:
        raise APIClientError(
            None, "Could not connect to CareFlow. Check that the API is running."
        ) from exc

    if response.is_error:
        raise APIClientError(response.status_code, _error_message(response))
    if response.status_code == 204:
        return None
    try:
        return response.json()
    except ValueError as exc:
        raise APIClientError(
            response.status_code,
            "CareFlow returned an unreadable response. Please try again.",
        ) from exc


def download_file(path: str, *, staff_token: str) -> bytes:
    if not API_SECRET:
        raise APIClientError(
            None,
            "The CareFlow API secret is not configured on the server.",
        )

    try:
        response = httpx.get(
            f"{API_URL}{path}",
            headers={
                "X-Webhook-Secret": API_SECRET,
                "Authorization": f"Bearer {staff_token}",
            },
            timeout=TIMEOUT,
        )
    except httpx.TimeoutException as exc:
        raise APIClientError(
            None, "CareFlow took too long to respond. Please try again."
        ) from exc
    except httpx.RequestError as exc:
        raise APIClientError(
            None, "Could not connect to CareFlow. Check that the API is running."
        ) from exc

    if response.is_error:
        raise APIClientError(response.status_code, _error_message(response))
    return response.content
