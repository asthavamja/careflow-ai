import re
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class RequestIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    channel: Literal["web_form", "email", "api"]
    raw_text: str = Field(min_length=1, max_length=2000)
    contact_email: Optional[str] = Field(default=None, max_length=254)

    @field_validator("contact_email")
    @classmethod
    def valid_contact_email(cls, value):
        if value is not None and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
            raise ValueError("contact_email must be a valid email address")
        return value


class MoreInfoIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    text: str = Field(min_length=1, max_length=2000)


class RequestOut(BaseModel):
    request_id: int
    status: str
    access_token: Optional[str] = None

class ReplyIn(BaseModel):
    choice: int = Field(ge=1, le=9)


class LoginIn(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=1, max_length=128)

    @field_validator("username")
    @classmethod
    def normalize_username(cls, value):
        value = value.strip()
        if not re.fullmatch(r"[A-Za-z0-9._-]{3,64}", value):
            raise ValueError("username must be 3-64 valid characters")
        return value


class DecideIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    decision: Literal["same_person", "different_person", "choose_department",
                      "approve_registration",
                      "approve_without_referral", "request_referral",
                      "more_info_needed", "reject"]
    patient_id: Optional[int] = None
    department_id: Optional[int] = None
    reason: Optional[str] = Field(default=None, max_length=500)

class AckIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    note: Optional[str] = Field(default=None, max_length=500)


class WaitlistAcceptIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    offer_code: str = Field(min_length=1, max_length=32)


class WaitlistJoinIn(BaseModel):
    preferred_from: Optional[datetime] = None
    preferred_to: Optional[datetime] = None

    @model_validator(mode="after")
    def validate_preferred_window(self):
        for value in (self.preferred_from, self.preferred_to):
            if value is not None and value.utcoffset() is None:
                raise ValueError("Preferred waitlist times must include a timezone")
        if (
            self.preferred_from is not None
            and self.preferred_to is not None
            and self.preferred_to <= self.preferred_from
        ):
            raise ValueError("preferred_to must be later than preferred_from")
        return self


class DocumentSubmitIn(BaseModel):
    requirement_id: int = Field(gt=0)


class DocumentReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["accepted", "rejected"]