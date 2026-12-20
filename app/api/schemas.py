"""Request and response shapes. The descriptions here are the API documentation (/docs)."""

from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

# --- Errors ---


class ErrorDetail(BaseModel):
    code: str = Field(description="Stable code to program against.", examples=["not_found"])
    message: str = Field(description="For people. Never contains the values you sent.")
    request_id: str | None = Field(description="Quote this when asking for help.")
    fields: list[str] | None = Field(None, description="validation_failed only: names of the bad fields.")


class ErrorBody(BaseModel):
    error: ErrorDetail


def errors(**codes: str) -> dict:
    """errors(e404="not_found") -> the OpenAPI responses for a route."""
    return {int(name[1:]): {"model": ErrorBody, "description": code} for name, code in codes.items()}


# --- Login ---


class NewUser(BaseModel):
    username: str = Field(pattern=r"^[a-z0-9._-]{3,50}$", examples=["tester.a"])
    password: str = Field(min_length=12, max_length=200, examples=["a-long-made-up-password"])
    care_manager: str = Field(description="Exact name in the member data.", examples=["Tester A."])


class CreatedUser(BaseModel):
    username: str
    care_manager: str


class Token(BaseModel):
    access_token: str = Field(description="Send as Authorization: Bearer <token>.")
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = Field(description="Seconds.")


# --- Ingest ---


class RecordCounts(BaseModel):
    seen: int = Field(description="Records on this page.")
    new: int = Field(description="Contents stored for the first time. 0 when a page is replayed.")
    unchanged: int = Field(description="Contents we already had.")
    quarantined: int = Field(description="Records set aside because they can't be trusted.")


class PageResult(BaseModel):
    run_id: UUID
    run_status: str = Field(description="running until every page of the export has arrived.")
    page: int
    records: RecordCounts


class ClaimsFeed(BaseModel):
    data: list[Any] = Field(
        description="Vendor claims, unchanged. A claim without an mbr_id is rejected.",
        examples=[[{"mbr_id": "T-1", "code": "X-LAB", "service_date": "2026-02-01"}]],
    )


class ClaimsResult(BaseModel):
    seen: int
    new: int
    rejected: int


class Run(BaseModel):
    run_id: UUID
    mode: Literal["push", "pull"]
    status: Literal["running", "complete", "inconsistent", "failed"] = Field(
        description="inconsistent: everything read was used, but the export changed while we read it."
    )
    snapshot_date: date | None
    pages_expected: int | None
    pages_stored: int
    records_with_id: int
    records_quarantined: int
    problems: list[str] = Field(
        description="missing_pages, mixed_export or records_moved_between_pages. "
        "undated_export is only a note: the vendor sent no export date.",
        examples=[[]],
    )
    error_code: str | None = Field(description="Why a pull failed. Starting it again resumes it.")
    started_at: datetime
    finished_at: datetime | None


# --- Members ---


class Member(BaseModel):
    """One real person, merged from one or more source records."""

    golden_id: UUID = Field(description="Our ID. Opaque, so it is safe in URLs.")
    first_name: str = Field(examples=["Robert"])
    last_name: str = Field(examples=["Quillfeather"])
    birth_year: int = Field(examples=[1950])
    sex: str | None
    phone: str | None = Field(examples=["555-010-2000"])
    preferred_language: str | None = Field(examples=["en"])
    care_manager: str | None = Field(examples=["Tester A."])
    risk_level: str | None = Field(description="Very High, High, Moderate, Low, or null when unknown.")
    open_gaps: list[str] = Field(description="Open quality measures.", examples=[["CBP", "EED"]])
    last_contact_at: datetime | None = Field(description="UTC. null: never contacted.")
    last_contact_outcome: str | None = Field(examples=["no_answer"])
    outreach_consent: str = Field(
        description="revoked: do not contact. unknown: not asked yet, which is not an opt-out."
    )
    enrollment_status: str = Field(description="active, pending, disenrolled or deceased.")
    contactable: bool = Field(description="false: this person must not be called.")
    exclusion_reasons: list[str] = Field(
        description="Why not: revoked, deceased, pending, disenrolled, on_hold (bad or disputed data), "
        "possible_match_opted_out (may be the same person as someone revoked or deceased), no_open_gaps.",
        examples=[[]],
    )
    flags: list[str] = Field(
        description="Worth knowing, not blocking: ask_consent, verify_phone, consent_conflict, "
        "care_manager_conflict, absent_from_latest_export, gaps_unknown and data-quality notes.",
        examples=[["ask_consent"]],
    )
    source_count: int = Field(description="How many source records were merged.")
    as_of: date = Field(description="Newest export that contained this person.")


class MemberDetail(Member):
    source_records: list[str] = Field(examples=[["corvana:T-1", "corvana:T-2"]])
    lineage: dict[str, Any] = Field(
        description="For each value: the source record it came from and the rule that chose it.",
        examples=[{"first_name": {"record": "corvana:T-1", "rule": "newest"}}],
    )


class WorklistEntry(Member):
    priority_reasons: list[str] = Field(examples=[["risk:Very High", "gaps:2", "never_contacted"]])


NextCursor = Field(description="Send as ?cursor= to get the next page. null: this is the last page.")


class MemberList(BaseModel):
    items: list[Member]
    next_cursor: UUID | None = NextCursor


class Worklist(BaseModel):
    items: list[WorklistEntry]
    next_cursor: UUID | None = NextCursor


class LookupRequest(BaseModel):
    source_record_id: str = Field(
        min_length=1,
        max_length=100,
        description="The vendor's mbr_id (v1) or member_key (v2).",
        examples=["T-1"],
    )


class HistoryEvent(BaseModel):
    kind: str = Field(examples=["merge"])
    at: datetime
    details: dict[str, Any] = Field(description="Opaque IDs and codes only.")


class History(BaseModel):
    golden_id: UUID
    events: list[HistoryEvent]


# --- Call outcomes ---


class OutcomeReport(BaseModel):
    outcome_id: UUID = Field(description="You choose it, one per call. Reuse it when retrying.")
    golden_id: UUID
    outcome: Literal["reached", "no_answer", "voicemail", "wrong_number"]
    contacted_at: AwareDatetime = Field(
        description="With a timezone, and not in the future.", examples=["2026-03-02T14:30:00-05:00"]
    )


class OutcomeResult(BaseModel):
    outcome_id: UUID
    golden_id: UUID = Field(description="The member's current ID.")
    created: bool = Field(description="false: we already had this report and changed nothing.")


# --- Review ---


class ReviewItem(BaseModel):
    id: UUID
    kind: Literal["match", "identity_change"] = Field(
        description="match: are these two records one person? "
        "identity_change: does this ID now describe someone else?"
    )
    status: str
    reasons: list[str] = Field(examples=[["phone_differs"]])
    a: dict[str, Any] = Field(description="First record (or the record before the change).")
    b: dict[str, Any] = Field(description="Second record (or the record after the change).")


class ReviewList(BaseModel):
    items: list[ReviewItem]
    next_cursor: UUID | None = NextCursor


class Decision(BaseModel):
    decision: Literal["merge", "reject", "accept"] = Field(
        description="match: merge or reject. "
        "identity_change: accept (use the new data) or reject (keep the hold)."
    )


class MatchCorrection(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={"example": {"source_record_ids": ["T-1", "T-2"], "decision": "never_merge"}}
    )
    source_record_ids: list[str] = Field(min_length=2, max_length=2)
    decision: Literal["force_merge", "never_merge"]


class ActionResult(BaseModel):
    action: str = Field(examples=["review_merged"])
    golden_ids: list[UUID] = Field(description="Where the records involved are now.")


class QuarantinedRecord(BaseModel):
    id: UUID
    reason: str = Field(examples=["invalid:outreach_consent"])
    schema_version: str
    snapshot_date: date
    status: str
    record: Any = Field(description="The record as received.")


class QuarantineList(BaseModel):
    items: list[QuarantinedRecord]


class ReplayResult(BaseModel):
    tried: int
    accepted: int
    still_quarantined: int
