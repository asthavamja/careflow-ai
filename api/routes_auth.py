import secrets

from fastapi import APIRouter, Depends, Header, HTTPException

from api.auth import (
    SESSION_TTL_HOURS,
    bearer_token,
    burn_password_check,
    hash_session_token,
    verify_password,
)
from api.db import get_connection
from api.security import require_staff
from api.schemas import LoginIn

router = APIRouter()


@router.post("/auth/login")
def login(body: LoginIn):
    with get_connection() as conn:
        user = conn.execute(
            """select id, name, role, password_hash
               from careflow.users
               where lower(username) = lower(%s) and is_active""",
            (body.username,),
        ).fetchone()

    if user is None:
        burn_password_check(body.password)
        raise HTTPException(status_code=401, detail="Invalid username or password")
    if not user["password_hash"]:
        burn_password_check(body.password)
        raise HTTPException(status_code=401, detail="Invalid username or password")
    if not verify_password(body.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid username or password")

    token = secrets.token_urlsafe(32)
    token_hash = hash_session_token(token)
    with get_connection() as conn:
        conn.execute(
            "delete from careflow.staff_sessions where expires_at <= now()"
        )
        session = conn.execute(
            """insert into careflow.staff_sessions (token_hash, user_id, expires_at)
               select %s, id, now() + (%s * interval '1 hour')
               from careflow.users
               where id = %s and is_active
               returning user_id""",
            (token_hash, SESSION_TTL_HOURS, user["id"]),
        ).fetchone()
    if session is None:
        raise HTTPException(status_code=401, detail="Invalid username or password")

    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": SESSION_TTL_HOURS * 60 * 60,
        "user": {"id": user["id"], "name": user["name"], "role": user["role"]},
    }


@router.post("/auth/logout")
def logout(
    staff: dict = Depends(require_staff),
    authorization: str | None = Header(default=None, alias="Authorization"),
):
    token = bearer_token(authorization)
    if token is None:
        raise HTTPException(status_code=401, detail="Staff login required")
    with get_connection() as conn:
        conn.execute(
            "delete from careflow.staff_sessions where token_hash = %s and user_id = %s",
            (hash_session_token(token), staff["id"]),
        )
    return {"status": "logged_out"}


@router.get("/auth/me")
def current_staff(staff: dict = Depends(require_staff)):
    return staff
