"""Prometheus text format. Totals over all tenants: no tenant names, no member data."""

from collections import Counter

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import GoldenMember, IngestRun, MemberLink, Quarantine, ReviewItem

requests: Counter[tuple[str, str, int]] = Counter()  # since this process started
seconds: Counter[tuple[str, str]] = Counter()


def observe(method: str, route: str, status: int, duration_s: float) -> None:
    requests[method, route, status] += 1
    seconds[method, route] += duration_s


async def render(session: AsyncSession) -> str:
    gauges = {
        "source_records": select(func.count()).select_from(MemberLink),
        "golden_members": select(func.count()).select_from(GoldenMember),
        "contactable_members": select(func.count()).select_from(GoldenMember).where(GoldenMember.contactable),
        "open_review_items": select(func.count()).select_from(ReviewItem).where(ReviewItem.status == "open"),
        "open_quarantine": select(func.count()).select_from(Quarantine).where(Quarantine.status == "open"),
        "failed_runs": select(func.count()).select_from(IngestRun).where(IngestRun.status == "failed"),
    }
    lines = []
    for name, query in gauges.items():
        lines += [f"# TYPE {name} gauge", f"{name} {await session.scalar(query)}"]
    lines.append("# TYPE http_requests_total counter")
    for (method, route, status), n in sorted(requests.items()):
        lines.append(f'http_requests_total{{method="{method}",route="{route}",status="{status}"}} {n}')
    lines.append("# TYPE http_request_seconds_total counter")
    for (method, route), total in sorted(seconds.items()):
        lines.append(f'http_request_seconds_total{{method="{method}",route="{route}"}} {total:.4f}')
    return "\n".join(lines) + "\n"
