"""Proposed handoff between Policy, video reader and SafeCampus. No raw media."""

from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

Identifier = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$")]
Category = Literal["suitcase", "knife", "cigarette", "vape", "torn_pants", "smartphone", "smartwatch"]
Level = Literal["low", "medium", "high"]
Status = Literal["pending", "confirmed", "dismissed"]
Decision = Literal["confirmed", "dismissed"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class PolicyAlert(Input):
    alert_id: Identifier
    camera_id: Identifier
    detected_object: Category
    event_type: Identifier
    review_level: Level
    timestamp: AwareDatetime
    temporary_person_id: str | None = Field(default=None, pattern=r"^Person_[0-9]{1,12}$")
    session_id: Identifier | None = None

    @field_validator("timestamp", mode="before")
    @classmethod
    def iso_only(cls, value):
        if not isinstance(value, str) or "T" not in value:
            raise ValueError("Send an ISO 8601 timestamp with timezone.")
        return value


class ReviewInput(Input):
    decision: Decision
    note: str | None = Field(default=None, max_length=300)


class Heartbeat(Input):
    camera_id: Identifier
    state: Literal["online", "offline"]


class ReviewOut(BaseModel):
    decision: Decision
    note: str | None
    reviewer: str
    reviewed_at: AwareDatetime


class AlertOut(BaseModel):
    alert_id: str
    camera_id: str
    detected_object: Category
    event_type: str
    review_level: Level
    timestamp: AwareDatetime
    temporary_person_id: str | None
    session_id: str | None
    received_at: AwareDatetime
    status: Status
    review: ReviewOut | None


class CameraOut(BaseModel):
    camera_id: str
    state: Literal["online", "offline", "stale"]
    last_seen: AwareDatetime


class Summary(BaseModel):
    pending: int
    confirmed: int
    dismissed: int
    total: int


class SessionStatus(BaseModel):
    authenticated: bool


class Charts(BaseModel):
    hours: int
    categories: dict[str, int]
    series: dict[str, list[int]]


class Page(BaseModel):
    charts: Charts | None = None
    items: list[AlertOut]
    total: int
    counts: Summary
    cameras: list[CameraOut]
    server_time: AwareDatetime
    latest_pending: str | None
    retention_hours: int
