"""Which value wins? First within one source record, then across the records of one person.

Nothing here depends on the order in which data arrived, only on the data itself.
"""

from datetime import UTC, datetime

from app.domain.normalize import normalize_name
from app.domain.types import Golden, Outcome, Record, Version

NEVER = datetime.min.replace(tzinfo=UTC)


def _by_freshness(v: Version):
    # Freshness first; export date breaks ties. If both tie, "revoked" wins, then the hash.
    return (v.freshness, v.last_seen_snapshot, v.member.outreach_consent == "revoked", v.raw_hash)


def _by_export(v: Version):
    return (v.last_seen_snapshot, v.freshness, v.member.outreach_consent == "revoked", v.raw_hash)


def _looks_like_someone_else(before: Version, after: Version) -> bool:
    a, b = before.member, after.member
    both_names_changed = normalize_name(a.first_name) != normalize_name(b.first_name) and normalize_name(
        a.last_name
    ) != normalize_name(b.last_name)
    return a.birth_year != b.birth_year or both_names_changed


def build_record(versions: list[Version], accepted: frozenset[str] = frozenset()) -> Record:
    """Order one record's versions. An ID that seems to have been reused for another person is
    disputed: that version is not used until a human accepts its hash."""
    good, disputed = [], []
    for v in sorted(versions, key=lambda v: (v.first_seen_snapshot, _by_export(v))):
        if good and v.raw_hash not in accepted and _looks_like_someone_else(good[-1], v):
            disputed.append((good[-1], v))
        else:
            good.append(v)
    # After an accepted identity change, only the versions since then describe this person.
    start = 0
    for i in range(1, len(good)):
        if _looks_like_someone_else(good[i - 1], good[i]):
            start = i
    good = good[start:]
    return Record(
        key=good[0].record_key,
        current=max(good, key=_by_freshness),
        latest=max(good, key=_by_export),
        versions=tuple(good),
        disputed=tuple(disputed),
    )


def build_golden(records: list[Record], outcomes: list[Outcome] = ()) -> Golden:
    # Newest first; a full tie goes to the lowest record key.
    ranked = sorted(records, key=lambda r: r.key)
    ranked.sort(key=lambda r: (r.current.freshness, r.current.last_seen_snapshot), reverse=True)
    newest = ranked[0]
    flags = {f for r in records for f in r.current.flags}
    lineage: dict[str, dict] = {}

    def take(field: str, record: Record, rule: str):
        lineage[field] = {"record": record.key, "rule": rule}
        return getattr(record.current.member, field)

    def newest_known(field: str):
        """Newest record that has a value: a missing value carries no information."""
        source = next((r for r in ranked if getattr(r.current.member, field) is not None), newest)
        return take(field, source, "newest_known")

    # Consent: a withdrawal sticks (Compliance rule). Revoked in any version of any of the person's
    # records blocks contact, and a later "granted" does not undo it, whichever is newer.
    consents = {v.member.outreach_consent: r for r in reversed(ranked) for v in (r.current, r.latest)}
    withdrawn = [r for r in ranked if any(v.member.outreach_consent == "revoked" for v in r.versions)]
    if withdrawn:
        consents["revoked"] = withdrawn[0]
    consent = next(c for c in ("revoked", "granted", "unknown") if c in consents)
    lineage["outreach_consent"] = {
        "record": consents[consent].key,
        "rule": "withdrawal_sticks" if withdrawn else "strictest",
    }
    if {"revoked", "granted"} <= consents.keys():
        flags.add("consent_conflict")

    # Deceased is sticky: one valid report at any time is enough.
    deceased = [r for r in ranked if any(v.member.enrollment_status == "deceased" for v in r.versions)]
    if deceased:
        enrollment = "deceased"
        lineage["enrollment_status"] = {"record": deceased[0].key, "rule": "deceased_sticky"}
        if all(r.latest.member.enrollment_status != "deceased" for r in deceased):
            flags.add("deceased_reversed")
    else:
        enrollment = take("enrollment_status", newest, "newest")

    # Gaps are "as of snapshot_date", so they follow the export date, not the contact time.
    snapshot = max(r.latest.last_seen_snapshot for r in records)
    gaps: set[str] = set()
    # A feed with source timestamps may hold only what changed, so a record missing from it keeps its gaps.
    full = [r.latest.last_seen_snapshot for r in records if r.latest.source_time is None]
    gap_records = [r for r in ranked if r.latest.source_time or r.latest.last_seen_snapshot == max(full)]
    for r in gap_records:
        known = [v for v in sorted(r.versions, key=_by_export) if v.member.open_gaps is not None]
        if r.latest.member.open_gaps is None:
            flags.add("gaps_unknown")
        if known:
            gaps.update(known[-1].member.open_gaps)
    lineage["open_gaps"] = {"record": [r.key for r in gap_records], "rule": "union_newest_export"}

    managers = {r.current.member.care_manager for r in records} - {None}
    if len(managers) > 1:
        flags.add("care_manager_conflict")
    if managers:
        flags.discard("missing:care_manager")

    contact_at, contact_outcome = (
        newest.current.member.last_contact_at,
        take("last_contact_outcome", newest, "newest"),
    )
    lineage["last_contact_at"] = {"record": newest.key, "rule": "newest"}
    if contact_at and contact_at > newest.current.event_time:
        flags.add("contact_after_snapshot")
    if outcomes:
        latest_call = max(outcomes, key=lambda o: (o.contacted_at, o.outcome_id))
        if latest_call.contacted_at > (newest.current.event_time or NEVER):
            contact_at, contact_outcome = latest_call.contacted_at, latest_call.outcome
            lineage["last_contact_at"] = lineage["last_contact_outcome"] = {
                "record": None,
                "rule": "reported_call",
            }
            flags.discard("contact_after_snapshot")
    if contact_outcome == "wrong_number":
        flags.add("verify_phone")
    if consent == "unknown":
        flags.add("ask_consent")

    return Golden(
        first_name=take("first_name", newest, "newest"),
        last_name=take("last_name", newest, "newest"),
        birth_year=take("birth_year", newest, "newest"),
        sex=newest_known("sex"),
        phone=newest_known("phone"),
        preferred_language=newest_known("preferred_language"),
        care_manager=newest_known("care_manager"),
        risk_level=newest_known("risk_level"),
        open_gaps=sorted(gaps),
        last_contact_at=contact_at,
        last_contact_outcome=contact_outcome,
        outreach_consent=consent,
        enrollment_status=enrollment,
        last_seen_snapshot=snapshot,
        source_count=len(records),
        flags=sorted(flags),
        lineage=lineage,
    )
