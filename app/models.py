"""Database tables. Every key starts with tenant_id.

Source data (versions, quarantine, claims, outcomes, overrides) is the truth.
Links, golden records and open review items are derived and can be rebuilt.
"""

from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import Date, DateTime, Index, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    type_annotation_map = {
        str: Text,
        datetime: DateTime(timezone=True),
        date: Date,
        list[str]: ARRAY(Text),
        dict: JSONB,
    }


def created():
    return mapped_column(server_default=func.now())


class Tenant(Base):
    __tablename__ = "tenants"
    tenant_id: Mapped[str] = mapped_column(primary_key=True)
    api_key_hash: Mapped[str] = mapped_column(unique=True)
    created_at: Mapped[datetime] = created()


class User(Base):
    """A care manager who can log in. They see only their own members."""

    __tablename__ = "users"
    username: Mapped[str] = mapped_column(primary_key=True)  # unique overall: it decides the tenant
    tenant_id: Mapped[str]
    care_manager: Mapped[str]
    password_hash: Mapped[str]
    created_at: Mapped[datetime] = created()


class LoginSession(Base):
    __tablename__ = "login_sessions"
    token_hash: Mapped[str] = mapped_column(primary_key=True)
    username: Mapped[str]
    expires_at: Mapped[datetime]


# --- Ingest bookkeeping ---


class IngestRun(Base):
    __tablename__ = "ingest_runs"
    run_id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[str]
    source_system: Mapped[str]
    mode: Mapped[str]  # pull | push
    status: Mapped[str]  # running | complete | inconsistent | failed
    snapshot_date: Mapped[date | None]
    pages_expected: Mapped[int | None]
    problems: Mapped[list[str]] = mapped_column(default=list)
    error_code: Mapped[str | None]
    started_at: Mapped[datetime] = created()
    heartbeat_at: Mapped[datetime] = created()
    finished_at: Mapped[datetime | None]
    __table_args__ = (
        # Pushed pages of one export always land in the same run, however often they are sent.
        Index(
            "one_push_run_per_export", "tenant_id", "source_system", "snapshot_date",
            unique=True, postgresql_where=text("mode = 'push'"),
        ),
        Index(
            "one_active_pull", "tenant_id", "source_system",
            unique=True, postgresql_where=text("mode = 'pull' AND status = 'running'"),
        ),
    )  # fmt: skip


class IngestPage(Base):
    __tablename__ = "ingest_pages"
    run_id: Mapped[UUID] = mapped_column(primary_key=True)
    page: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str]
    snapshot_date: Mapped[date]
    total_pages: Mapped[int]
    record_keys: Mapped[list[str]]  # to notice records that moved between pages
    quarantined: Mapped[int]
    times_read: Mapped[int]
    read_at: Mapped[datetime] = created()


# --- Source data ---


class SourceVersion(Base):
    """Each distinct content of each source record, once. The hash is the idempotency key."""

    __tablename__ = "source_versions"
    tenant_id: Mapped[str] = mapped_column(primary_key=True)
    record_key: Mapped[str] = mapped_column(primary_key=True)  # "corvana:<mbr_id>"
    raw_hash: Mapped[str] = mapped_column(primary_key=True)
    schema_version: Mapped[str]
    raw: Mapped[dict]
    canonical: Mapped[dict]
    flags: Mapped[list[str]]
    first_seen_snapshot: Mapped[date]
    last_seen_snapshot: Mapped[date]  # moves forward when the same content is exported again
    name_block: Mapped[str]
    phone_block: Mapped[str | None]
    created_at: Mapped[datetime] = created()
    __table_args__ = (
        Index("versions_by_name", "tenant_id", "name_block"),
        Index("versions_by_phone", "tenant_id", "phone_block"),
    )


class Quarantine(Base):
    """Dead letters. An open row holds its member off every call list."""

    __tablename__ = "quarantine"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[str]
    record_key: Mapped[str | None]
    raw_hash: Mapped[str]
    schema_version: Mapped[str]
    snapshot_date: Mapped[date]
    reason: Mapped[str]
    raw: Mapped[dict]  # any JSON value
    status: Mapped[str] = mapped_column(default="open")  # open | replayed | dismissed
    created_at: Mapped[datetime] = created()
    __table_args__ = (
        UniqueConstraint("tenant_id", "raw_hash"),
        Index("quarantine_by_record", "tenant_id", "record_key"),
    )


class Claim(Base):
    """Stored as evidence only: we have no confirmed mapping from claim code to care gap."""

    __tablename__ = "claims"
    tenant_id: Mapped[str] = mapped_column(primary_key=True)
    raw_hash: Mapped[str] = mapped_column(primary_key=True)
    record_key: Mapped[str]
    raw: Mapped[dict]
    created_at: Mapped[datetime] = created()


class ContactOutcome(Base):
    """Call results. Anchored to a source record because golden IDs can change on a split."""

    __tablename__ = "contact_outcomes"
    tenant_id: Mapped[str] = mapped_column(primary_key=True)
    outcome_id: Mapped[UUID] = mapped_column(primary_key=True)  # chosen by the client
    anchor_record: Mapped[str]
    outcome: Mapped[str]
    contacted_at: Mapped[datetime]
    created_at: Mapped[datetime] = created()
    __table_args__ = (Index("outcomes_by_record", "tenant_id", "anchor_record"),)


# --- Human decisions ---


class MatchOverride(Base):
    __tablename__ = "match_overrides"
    tenant_id: Mapped[str] = mapped_column(primary_key=True)
    record_a: Mapped[str] = mapped_column(primary_key=True)  # record_a < record_b
    record_b: Mapped[str] = mapped_column(primary_key=True)
    decision: Mapped[str]  # force_merge | never_merge
    created_at: Mapped[datetime] = created()
    __table_args__ = (Index("overrides_by_b", "tenant_id", "record_b"),)


class VersionOverride(Base):
    """A human accepted an identity change on one record."""

    __tablename__ = "version_overrides"
    tenant_id: Mapped[str] = mapped_column(primary_key=True)
    record_key: Mapped[str] = mapped_column(primary_key=True)
    raw_hash: Mapped[str] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = created()


# --- Derived ---


class MemberLink(Base):
    __tablename__ = "member_links"
    tenant_id: Mapped[str] = mapped_column(primary_key=True)
    record_key: Mapped[str] = mapped_column(primary_key=True)
    golden_id: Mapped[UUID]
    # The golden ID this record has when it is alone. Every golden ID ever handed out is some
    # record's solo_id, so old IDs keep working after a merge without a redirect table.
    solo_id: Mapped[UUID]
    __table_args__ = (
        Index("links_by_golden", "tenant_id", "golden_id"),
        Index("links_by_solo", "tenant_id", "solo_id"),
    )


class GoldenMember(Base):
    __tablename__ = "golden_members"
    tenant_id: Mapped[str] = mapped_column(primary_key=True)
    golden_id: Mapped[UUID] = mapped_column(primary_key=True)
    first_name: Mapped[str]
    last_name: Mapped[str]
    birth_year: Mapped[int]
    sex: Mapped[str | None]
    phone: Mapped[str | None]
    preferred_language: Mapped[str | None]
    care_manager: Mapped[str | None]
    risk_level: Mapped[str | None]
    open_gaps: Mapped[list[str]]
    last_contact_at: Mapped[datetime | None]
    last_contact_outcome: Mapped[str | None]
    outreach_consent: Mapped[str]
    enrollment_status: Mapped[str]
    last_seen_snapshot: Mapped[date]
    source_count: Mapped[int]
    flags: Mapped[list[str]]
    lineage: Mapped[dict]
    contactable: Mapped[bool]
    exclusion_reasons: Mapped[list[str]]
    prio_tier: Mapped[int]
    prio_risk: Mapped[int]
    prio_gaps: Mapped[int]
    prio_contact: Mapped[datetime]
    rules_version: Mapped[str]
    updated_at: Mapped[datetime] = created()
    __table_args__ = (
        Index(
            "worklist", "tenant_id", "care_manager",
            "prio_tier", "prio_risk", "prio_gaps", "prio_contact", "golden_id",
            postgresql_where=text("contactable"),
        ),
        Index("members_by_manager", "tenant_id", "care_manager", "golden_id"),
    )  # fmt: skip


class ReviewItem(Base):
    __tablename__ = "review_items"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[str]
    kind: Mapped[str]  # match | identity_change
    record_a: Mapped[str]
    record_b: Mapped[str]  # same as record_a for identity_change
    hash_a: Mapped[str]
    hash_b: Mapped[str]
    reasons: Mapped[list[str]]
    status: Mapped[str] = mapped_column(default="open")  # open | merged | rejected | accepted
    decided_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = created()
    __table_args__ = (
        UniqueConstraint("tenant_id", "kind", "record_a", "record_b", "hash_a", "hash_b"),
        Index("reviews_by_status", "tenant_id", "status", "id"),
    )


class AuditEvent(Base):
    """What happened to which golden record. Opaque IDs and codes only, never member data."""

    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[str]
    kind: Mapped[str]
    golden_ids: Mapped[list[str]]
    details: Mapped[dict] = mapped_column(default=dict)
    created_at: Mapped[datetime] = created()
    __table_args__ = (Index("audit_by_golden", "golden_ids", postgresql_using="gin"),)
