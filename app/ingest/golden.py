"""Recompute golden records for the people touched by a change.

golden = f(all stored versions, human decisions, rules). It is never edited in place, so
replaying, reordering or undoing anything gives the same answer.
"""

from dataclasses import asdict
from datetime import UTC, datetime
from itertools import groupby
from uuid import NAMESPACE_OID, UUID, uuid5

from sqlalchemy import ARRAY, Text, any_, cast, delete, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.domain import rules
from app.domain.eligibility import exclusion_reasons, must_never_be_called
from app.domain.matching import Pair, resolve
from app.domain.priority import priority
from app.domain.survivorship import build_golden, build_record
from app.domain.types import Golden, Member, Outcome, Record, Version
from app.ingest.adapters import source_time, version_rank
from app.models import (
    AuditEvent,
    ContactOutcome,
    GoldenMember,
    MatchOverride,
    MemberLink,
    Quarantine,
    ReviewItem,
    SourceVersion,
    VersionOverride,
)

RETIRED = "retired_schema_version"  # readable, but no longer accepted
RETIRED_OPT_OUT = "retired_schema_version_opt_out"  # same, and it said "don't call": holds the member


def is_any(column, values):
    """column = ANY(array): one parameter, however many values."""
    return column == any_(cast(list(values), ARRAY(Text)))


def golden_id_for(tenant_id: str, record_key: str) -> UUID:
    """Deterministic, and opaque because the namespace is secret."""
    namespace = uuid5(NAMESPACE_OID, get_settings().golden_id_namespace)
    return uuid5(namespace, f"{tenant_id}|{record_key}")


def member_to_json(m: Member) -> dict:
    return asdict(m) | {"last_contact_at": m.last_contact_at.isoformat() if m.last_contact_at else None}


def member_from_json(data: dict) -> Member:
    contact, gaps = data["last_contact_at"], data["open_gaps"]
    parsed = {
        "last_contact_at": datetime.fromisoformat(contact) if contact else None,
        "open_gaps": None if gaps is None else tuple(gaps),
    }
    return Member(**data | parsed)


async def rebuild_people(session: AsyncSession, tenant_id: str, touched: set[str]) -> None:
    """Caller holds the tenant lock and commits."""
    versions = await _load_neighbourhood(session, tenant_id, touched)
    if not versions:
        return
    keys = set(versions)
    accepted = await _accepted_versions(session, tenant_id, keys)
    records = {key: build_record(vs, frozenset(accepted.get(key, ()))) for key, vs in versions.items()}
    overrides = await _overrides(session, tenant_id, keys)
    outcomes = await _outcomes(session, tenant_id, keys)
    held = await _quarantined(session, tenant_id, keys) | {r.key for r in records.values() if r.disputed}

    resolution = resolve(records, overrides, get_settings().block_cap)

    people = [
        build_golden([records[k] for k in cluster], [o for k in cluster for o in outcomes.get(k, [])])
        for cluster in resolution.clusters
    ]
    # An unsure pair stays two people, but one person's opt-out must still protect the other.
    blocked = {
        k
        for cluster, golden in zip(resolution.clusters, people, strict=True)
        if must_never_be_called(golden)
        for k in cluster
    }
    at_risk = {k for pair in resolution.reviews if blocked.intersection(pair) for k in pair} - blocked

    rows = []
    for cluster, golden in zip(resolution.clusters, people, strict=True):
        golden_id = golden_id_for(tenant_id, cluster[0])  # lowest record key
        reasons = exclusion_reasons(
            golden,
            on_hold=bool(held.intersection(cluster)),
            may_be_opted_out=bool(at_risk.intersection(cluster)),
        )
        rows.append(_golden_row(tenant_id, golden_id, golden, reasons))
    await _save_people(session, tenant_id, resolution.clusters, rows)
    await _save_reviews(session, tenant_id, records, resolution.reviews)


def _golden_row(tenant_id: str, golden_id: UUID, golden: Golden, reasons: list[str]) -> dict:
    p = priority(golden)
    return asdict(golden) | {
        "tenant_id": tenant_id,
        "golden_id": golden_id,
        "contactable": not reasons,
        "exclusion_reasons": reasons,
        "prio_tier": p.tier,
        "prio_risk": p.risk,
        "prio_gaps": p.gaps,
        "prio_contact": p.contact,
        "rules_version": rules.RULES_VERSION,
    }


# --- Loading ---


async def _load_neighbourhood(session, tenant_id: str, touched: set[str]) -> dict[str, list[Version]]:
    """The touched records plus everyone who could be, or was, grouped with them. Earlier
    pages are included, so a match is found whichever page its records arrive on."""
    loaded: dict[str, list[Version]] = {}
    todo = set(touched)
    seen = set(touched)
    while todo:
        rows = list(
            await session.scalars(
                select(SourceVersion)
                .where(SourceVersion.tenant_id == tenant_id, is_any(SourceVersion.record_key, todo))
                .order_by(SourceVersion.record_key)
                .execution_options(populate_existing=True)
            )
        )
        for key, group in groupby(rows, key=lambda r: r.record_key):
            loaded[key] = [_version(r) for r in group]
        found = await _neighbours(session, tenant_id, todo, rows)
        todo = found - seen
        seen |= found
    return loaded


def _version(r: SourceVersion) -> Version:
    return Version(
        record_key=r.record_key,
        raw_hash=r.raw_hash,
        member=member_from_json(r.canonical),
        first_seen_snapshot=r.first_seen_snapshot,
        last_seen_snapshot=r.last_seen_snapshot,
        flags=tuple(r.flags),
        # Read from the raw record, so versions stored before this rule need no migration.
        source_time=source_time(r.schema_version, r.raw),
        version_rank=version_rank(r.schema_version),
    )


async def _neighbours(session, tenant_id: str, keys: set[str], rows: list[SourceVersion]) -> set[str]:
    # Blocks of every version, not just the current one, so former partners are revisited.
    names = {r.name_block for r in rows}
    phones = {r.phone_block for r in rows if r.phone_block}
    same_block = select(SourceVersion.record_key).where(
        SourceVersion.tenant_id == tenant_id,
        or_(is_any(SourceVersion.name_block, names), is_any(SourceVersion.phone_block, phones)),
    )
    golden_ids = select(MemberLink.golden_id).where(
        MemberLink.tenant_id == tenant_id, is_any(MemberLink.record_key, keys)
    )
    same_person = select(MemberLink.record_key).where(
        MemberLink.tenant_id == tenant_id, MemberLink.golden_id.in_(golden_ids)
    )
    decided = select(MatchOverride.record_a, MatchOverride.record_b).where(
        MatchOverride.tenant_id == tenant_id,
        or_(is_any(MatchOverride.record_a, keys), is_any(MatchOverride.record_b, keys)),
    )
    found = set(await session.scalars(same_block)) | set(await session.scalars(same_person))
    for a, b in await session.execute(decided):
        found |= {a, b}
    return found


async def _accepted_versions(session, tenant_id: str, keys: set[str]) -> dict[str, set[str]]:
    accepted: dict[str, set[str]] = {}
    for key, raw_hash in await session.execute(
        select(VersionOverride.record_key, VersionOverride.raw_hash).where(
            VersionOverride.tenant_id == tenant_id, is_any(VersionOverride.record_key, keys)
        )
    ):
        accepted.setdefault(key, set()).add(raw_hash)
    return accepted


async def _overrides(session, tenant_id: str, keys: set[str]) -> dict[Pair, str]:
    rows = await session.execute(
        select(MatchOverride.record_a, MatchOverride.record_b, MatchOverride.decision).where(
            MatchOverride.tenant_id == tenant_id, is_any(MatchOverride.record_a, keys)
        )
    )
    return {(a, b): decision for a, b, decision in rows}


async def _outcomes(session, tenant_id: str, keys: set[str]) -> dict[str, list[Outcome]]:
    outcomes: dict[str, list[Outcome]] = {}
    for o in await session.scalars(
        select(ContactOutcome).where(
            ContactOutcome.tenant_id == tenant_id, is_any(ContactOutcome.anchor_record, keys)
        )
    ):
        outcomes.setdefault(o.anchor_record, []).append(Outcome(str(o.outcome_id), o.outcome, o.contacted_at))
    return outcomes


async def _quarantined(session, tenant_id: str, keys: set[str]) -> set[str]:
    """The rejected record may have said "revoked" or "deceased", so its member is held. A record in a
    retired format was readable and said neither, so it must not empty the call list."""
    rows = await session.scalars(
        select(Quarantine.record_key).where(
            Quarantine.tenant_id == tenant_id,
            Quarantine.status == "open",
            Quarantine.reason != RETIRED,
            is_any(Quarantine.record_key, keys),
        )
    )
    return set(rows)


# --- Saving (only what changed) ---


async def _save_people(session, tenant_id: str, clusters: list[list[str]], rows: list[dict]) -> None:
    new_links = {key: row["golden_id"] for group, row in zip(clusters, rows, strict=True) for key in group}
    old_links = {
        link.record_key: link.golden_id
        for link in await session.scalars(
            select(MemberLink)
            .where(MemberLink.tenant_id == tenant_id, is_any(MemberLink.record_key, new_links))
            .execution_options(populate_existing=True)
        )
    }
    changed = [key for key in new_links if old_links.get(key) != new_links[key]]
    if changed:
        stmt = insert(MemberLink).values(
            [
                {
                    "tenant_id": tenant_id,
                    "record_key": key,
                    "golden_id": new_links[key],
                    "solo_id": golden_id_for(tenant_id, key),
                }
                for key in changed
            ]
        )
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=["tenant_id", "record_key"], set_={"golden_id": stmt.excluded.golden_id}
            )
        )
        _audit_regrouping(session, tenant_id, old_links, new_links)

    ids = {*old_links.values(), *new_links.values()}
    existing = {
        g.golden_id: g
        for g in await session.scalars(
            select(GoldenMember).where(GoldenMember.tenant_id == tenant_id, GoldenMember.golden_id.in_(ids))
        )
    }
    gone = existing.keys() - set(new_links.values())
    if gone:
        await session.execute(
            delete(GoldenMember).where(GoldenMember.tenant_id == tenant_id, GoldenMember.golden_id.in_(gone))
        )
    for row in rows:
        golden = existing.get(row["golden_id"])
        if golden is None:
            session.add(GoldenMember(**row))
        elif any(getattr(golden, name) != value for name, value in row.items()):
            for name, value in row.items():
                setattr(golden, name, value)
            golden.updated_at = datetime.now(UTC)
    await session.flush()


def _audit_regrouping(session, tenant_id: str, old: dict[str, UUID], new: dict[str, UUID]) -> None:
    """Record merges and splits. Records are named by solo_id, never by the vendor's ID."""

    def groups(links: dict[str, UUID]) -> dict[UUID, set[str]]:
        result: dict[UUID, set[str]] = {}
        for key, golden_id in links.items():
            result.setdefault(golden_id, set()).add(key)
        return result

    def add_event(kind: str, golden_id: UUID, group: set[str]) -> None:
        records = sorted(str(golden_id_for(tenant_id, key)) for key in group)
        session.add(
            AuditEvent(
                tenant_id=tenant_id,
                kind=kind,
                golden_ids=sorted({str(golden_id), *records}),
                details={"records": records, "rules_version": rules.RULES_VERSION},
            )
        )

    before, after = groups(old), groups(new)
    for golden_id, group in after.items():
        if len(group) > 1 and not any(group <= g for g in before.values()):
            add_event("merge", golden_id, group)
    for golden_id, group in before.items():
        if len({new[key] for key in group}) > 1:
            add_event("split", golden_id, group)


async def _save_reviews(
    session, tenant_id: str, records: dict[str, Record], reviews: dict[Pair, list[str]]
) -> None:
    """Open items are derived, so replace the ones for these records. Decided items stay."""
    wanted = {
        ("match", a, b, records[a].current.raw_hash, records[b].current.raw_hash): reasons
        for (a, b), reasons in reviews.items()
    }
    for r in records.values():
        for before, after in r.disputed:
            wanted["identity_change", r.key, r.key, before.raw_hash, after.raw_hash] = [
                "same_id_different_person"
            ]

    for item in await session.scalars(
        select(ReviewItem).where(
            ReviewItem.tenant_id == tenant_id,
            ReviewItem.status == "open",
            is_any(ReviewItem.record_a, records),
            is_any(ReviewItem.record_b, records),
        )
    ):
        if (item.kind, item.record_a, item.record_b, item.hash_a, item.hash_b) not in wanted:
            await session.delete(item)
    await session.flush()
    if wanted:
        rows = [
            dict(
                tenant_id=tenant_id, kind=kind, record_a=a, record_b=b, hash_a=ha, hash_b=hb, reasons=reasons
            )
            for (kind, a, b, ha, hb), reasons in wanted.items()
        ]
        await session.execute(insert(ReviewItem).values(rows).on_conflict_do_nothing())
