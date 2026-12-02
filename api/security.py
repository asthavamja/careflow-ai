import hmac
import re

from fastapi import HTTPException, Header, Request, Security
from fastapi.security import APIKeyHeader

from api.auth import bearer_token, staff_from_token
from api.config import settings

_key_header = APIKeyHeader(name="X-Webhook-Secret", auto_error=False)
_PATIENT_TOKEN_ROUTES = {
    ("GET", re.compile(r"^/requests/\d+$")),
    ("GET", re.compile(r"^/requests/\d+/documents$")),
    ("POST", re.compile(r"^/requests/\d+/(?:reply|more-info)$")),
    ("POST", re.compile(r"^/requests/\d+/documents$")),
}
_STAFF_ONLY_PATHS = (
    re.compile(r"^/staff-users$"),
    re.compile(r"^/staff(?:/.*)?$"),
    re.compile(r"^/approvals(?:/.*)?$"),
    re.compile(r"^/dashboard(?:/.*)?$"),
    re.compile(r"^/reports/weekly$"),
    re.compile(r"^/documents/\d+/file$"),
    re.compile(r"^/documents/\d+/review$"),
    re.compile(r"^/requests/\d+/acknowledge$"),
    re.compile(r"^/auth/(?:logout|me)$"),
)


def valid_secret(key: str | None) -> bool:
    expected = settings.n8n_shared_secret
    return bool(expected and key and hmac.compare_digest(key, expected))


def _patient_token_route(request: Request) -> bool:
    return any(
        request.method == method and pattern.fullmatch(request.url.path)
        for method, pattern in _PATIENT_TOKEN_ROUTES
    )


def _staff_only_route(request: Request) -> bool:
    return any(pattern.fullmatch(request.url.path) for pattern in _STAFF_ONLY_PATHS)


def require_secret(
    request: Request,
    key: str | None = Security(_key_header),
    patient_token: str | None = Header(default=None, alias="X-Patient-Token"),
    authorization: str | None = Header(default=None, alias="Authorization"),
):
    if _staff_only_route(request):
        staff = staff_from_token(bearer_token(authorization))
        if staff is None:
            raise HTTPException(status_code=401, detail="Staff login required")
        request.state.staff_user = dict(staff)
        return staff
    if valid_secret(key):
        return
    if _patient_token_route(request) and patient_token:
        return
    raise HTTPException(status_code=401, detail="Unauthorized")


def require_staff(request: Request) -> dict:
    staff = getattr(request.state, "staff_user", None)
    if staff is None:
        raise HTTPException(status_code=401, detail="Staff login required")
    return staff