"""A small stand-in for the Corvana API, because its documented address does not exist.

Same paths, page format and 3 requests/second limit. Every person in it is generated.
Enabled with MOCK_CORVANA=1.
"""

import random
import time
from collections import deque
from datetime import UTC, date, datetime, timedelta

from fastapi import APIRouter
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/mock/corvana/v1", include_in_schema=False)

PAGE_SIZE = 50
SNAPSHOT = date(2026, 3, 1)
FIRST = [
    ("Robert", "Bob", "M"), ("Margaret", "Peggy", "F"), ("Thomas", "Tom", "M"), ("Patricia", "Pat", "F"),
    ("Samuel", "Sam", "M"), ("Deborah", "Debbie", "F"), ("Kenneth", "Ken", "M"), ("Susan", "Sue", "F"),
]  # fmt: skip
LAST_START = ["Quill", "Bramble", "Thistle", "Marrow", "Copper", "Lantern", "Pebble", "Saffron"]
LAST_END = ["feather", "wick", "worth", "stead", "field"]


def _members() -> list[dict]:
    rng = random.Random(7)  # the same people every time
    members = []
    for n in range(120):
        first, nickname, sex = rng.choice(FIRST)
        contact = datetime(2026, 2, 1, tzinfo=UTC) + timedelta(hours=rng.randrange(600))
        never = rng.random() < 0.2
        person = {
            "mbr_id": f"MOCK-{n:04d}",
            "first_name": first,
            "last_name": rng.choice(LAST_START) + rng.choice(LAST_END),
            "birth_year": rng.randrange(1935, 1962),
            "sex": sex,
            "phone": f"555-030-{n:04d}",
            "preferred_language": rng.choice(["en", "en", "es"]),
            "care_manager": rng.choice(["Mock Manager 1", "Mock Manager 2"]),
            "risk_level": rng.choice(["Low", "Moderate", "High", "Very High"]),
            "open_gaps": rng.sample(["CBP", "EED", "BCS-E"], rng.randrange(0, 3)),
            "last_contact_at": None if never else contact.isoformat(),
            "last_contact_outcome": None if never else rng.choice(["reached", "voicemail", "wrong_number"]),
            "outreach_consent": rng.choice(["granted"] * 6 + ["unknown", "revoked"]),
            "enrollment_status": rng.choice(["active"] * 18 + ["pending", "deceased"]),
        }
        members.append(person)
        if n % 12 == 0:  # the same person again, under another ID and a nickname
            members.append(person | {"mbr_id": f"MOCK-{n + 5000:04d}", "first_name": nickname})
    rng.shuffle(members)
    return members


MEMBERS = _members()
_recent: deque[float] = deque()


@router.get("/members")
async def members(page: int = 1):
    now = time.monotonic()
    while _recent and now - _recent[0] >= 1:
        _recent.popleft()
    if len(_recent) >= 3:
        return JSONResponse({"error": "rate limited"}, status_code=429, headers={"Retry-After": "1"})
    _recent.append(now)
    total = -(-len(MEMBERS) // PAGE_SIZE)
    if not 1 <= page <= total:
        return JSONResponse({"error": "no such page"}, status_code=404)
    return {
        "snapshot_date": SNAPSHOT,
        "page": page,
        "page_size": PAGE_SIZE,
        "total_pages": total,
        "next_page": f"/v1/members?page={page + 1}" if page < total else None,
        "data": MEMBERS[(page - 1) * PAGE_SIZE : page * PAGE_SIZE],
    }
