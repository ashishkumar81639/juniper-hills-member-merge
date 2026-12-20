"""Plain data passed between the rules. No database, no web framework."""

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time


@dataclass(frozen=True)
class Member:
    """One source record in our own shape, whatever the vendor's schema version was."""

    first_name: str
    last_name: str
    birth_year: int
    outreach_consent: str
    enrollment_status: str
    sex: str | None = None
    phone: str | None = None
    preferred_language: str | None = None
    care_manager: str | None = None
    risk_level: str | None = None
    open_gaps: tuple[str, ...] | None = None  # None = unknown, () = no gaps
    last_contact_at: datetime | None = None  # UTC
    last_contact_outcome: str | None = None


@dataclass(frozen=True)
class Version:
    """One distinct content of one source record."""

    record_key: str  # "corvana:<mbr_id>"
    raw_hash: str
    member: Member
    first_seen_snapshot: date
    last_seen_snapshot: date
    flags: tuple[str, ...] = ()
    source_time: datetime | None = None  # the vendor's own timestamp; the first exports had none
    version_rank: int = 1  # a newer schema version wins a tie

    @property
    def freshness(self) -> tuple:
        """Which content is newer. The vendor's timestamp decides, then the schema version. Content
        without a timestamp is older than any with one, and falls back to contact time."""
        never = datetime.min.replace(tzinfo=UTC)
        end_of_export_day = datetime.combine(self.last_seen_snapshot, time.max, UTC)
        stamp = min(self.source_time, end_of_export_day) if self.source_time else never
        rank = self.version_rank if self.source_time else 0
        return (stamp, rank, self.event_time or never)

    @property
    def event_time(self) -> datetime | None:
        """Contact time, capped at the end of the export day: a future time can't win forever."""
        contact = self.member.last_contact_at
        if contact is None:
            return None
        return min(contact, datetime.combine(self.last_seen_snapshot, time.max, UTC))


@dataclass(frozen=True)
class Record:
    """A source record reduced to the versions the rules need."""

    key: str
    current: Version  # newest by freshness
    latest: Version  # newest by export date
    versions: tuple[Version, ...]  # accepted versions, oldest first
    disputed: tuple[tuple[Version, Version], ...] = ()  # (before, after) that look like two people


@dataclass(frozen=True)
class Outcome:
    """A call result reported to us by a care manager."""

    outcome_id: str
    outcome: str
    contacted_at: datetime


@dataclass
class Golden:
    first_name: str
    last_name: str
    birth_year: int
    sex: str | None
    phone: str | None
    preferred_language: str | None
    care_manager: str | None
    risk_level: str | None
    open_gaps: list[str]
    last_contact_at: datetime | None
    last_contact_outcome: str | None
    outreach_consent: str
    enrollment_status: str
    last_seen_snapshot: date
    source_count: int
    flags: list[str] = field(default_factory=list)
    lineage: dict[str, dict] = field(default_factory=dict)  # field -> which record and rule
