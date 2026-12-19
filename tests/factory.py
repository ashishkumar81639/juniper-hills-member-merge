"""Hand-written synthetic records. Never copy values from a real or provided export."""

from datetime import date

from app.domain.survivorship import build_record
from app.domain.types import Version
from app.domain.validate import validate
from app.ingest.pipeline import content_hash

DAY1, DAY2, DAY3 = date(2026, 3, 1), date(2026, 3, 2), date(2026, 3, 3)


def raw(mbr_id="T-1", **changes) -> dict:
    record = {
        "mbr_id": mbr_id,
        "first_name": "Robert",
        "last_name": "Quillfeather",
        "birth_year": 1950,
        "sex": "M",
        "phone": "555-010-2000",
        "preferred_language": "en",
        "care_manager": "Tester A.",
        "risk_level": "High",
        "open_gaps": ["CBP"],
        "last_contact_at": "2026-02-10T10:00:00Z",
        "last_contact_outcome": "no_answer",
        "outreach_consent": "granted",
        "enrollment_status": "active",
    }
    return record | changes


def version(mbr_id="T-1", first=DAY1, last=None, **changes) -> Version:
    record = raw(mbr_id, **changes)
    member, flags = validate(record)
    return Version(f"corvana:{mbr_id}", content_hash(record), member, first, last or first, flags)


def record(mbr_id="T-1", first=DAY1, last=None, **changes):
    return build_record([version(mbr_id, first, last, **changes)])


def page(*records, page=1, total=1, snapshot=DAY1, **envelope) -> dict:
    return {
        "snapshot_date": snapshot.isoformat(),
        "page": page,
        "page_size": 50,
        "total_pages": total,
        "next_page": f"/v1/members?page={page + 1}" if page < total else None,
        "data": list(records),
    } | envelope
