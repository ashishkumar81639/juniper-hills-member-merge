"""Counts only. No member data on these pages."""

from html import escape

from fastapi import APIRouter, Depends
from fastapi.responses import HTMLResponse, PlainTextResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import admin_tenant, current_tenant
from app.db import get_session
from app.metrics import render
from app.models import AuditEvent, GoldenMember, IngestRun, MemberLink, Quarantine, ReviewItem, SourceVersion

router = APIRouter(tags=["Admin"])


async def tenant_status(session: AsyncSession, tenant_id: str) -> dict:
    async def count(model, *where) -> int:
        return await session.scalar(
            select(func.count()).select_from(model).where(model.tenant_id == tenant_id, *where)
        )

    reason = func.unnest(GoldenMember.exclusion_reasons).label("reason")
    excluded = await session.execute(
        select(reason, func.count())
        .where(GoldenMember.tenant_id == tenant_id)
        .group_by("reason")
        .order_by("reason")
    )
    run = await session.scalar(
        select(IngestRun)
        .where(IngestRun.tenant_id == tenant_id)
        .order_by(IngestRun.heartbeat_at.desc())
        .limit(1)
    )
    return {
        "tenant_id": tenant_id,
        "source_records": await count(MemberLink),
        "source_versions": await count(SourceVersion),
        "golden_members": await count(GoldenMember),
        "merged_from_several_records": await count(GoldenMember, GoldenMember.source_count > 1),
        "contactable": await count(GoldenMember, GoldenMember.contactable),
        "excluded_by_reason": {name: n for name, n in excluded},
        "without_care_manager": await count(GoldenMember, GoldenMember.care_manager.is_(None)),
        "open_review_items": await count(ReviewItem, ReviewItem.status == "open"),
        "open_quarantine": await count(Quarantine, Quarantine.status == "open"),
        "merge_events": await count(AuditEvent, AuditEvent.kind == "merge"),
        "latest_run": None
        if run is None
        else {
            "run_id": str(run.run_id),
            "mode": run.mode,
            "status": run.status,
            "snapshot_date": str(run.snapshot_date),
            "problems": run.problems,
            "started_at": str(run.started_at),
            "last_activity_at": str(run.heartbeat_at),
        },
    }


@router.get("/admin/status", summary="Counts for your tenant")
async def status(
    tenant_id: str = Depends(current_tenant), session: AsyncSession = Depends(get_session)
) -> dict:
    """Records, members, exclusions, open questions and the latest run. No member data."""
    return await tenant_status(session, tenant_id)


@router.get("/metrics", summary="Prometheus metrics", response_class=PlainTextResponse)
async def metrics(session: AsyncSession = Depends(get_session)):
    """Totals over all tenants, with no names or IDs, so it needs no key. The request counters
    belong to one process and restart with it."""
    return await render(session)


@router.get("/admin", summary="The same counts as a web page", response_class=HTMLResponse)
async def admin_page(tenant_id: str = Depends(admin_tenant), session: AsyncSession = Depends(get_session)):
    """Open it in a browser: any username, and the API key as the password."""
    data = await tenant_status(session, tenant_id)
    rows = ""
    for name, value in data.items():
        if isinstance(value, dict):
            value = ", ".join(f"{k}: {v}" for k, v in value.items()) or "none"
        rows += f"<tr><th>{escape(name.replace('_', ' '))}</th><td>{escape(str(value))}</td></tr>"
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><title>Ingest status</title>
<style>body{{font:16px system-ui;margin:2rem;max-width:50rem}}table{{border-collapse:collapse}}
th{{text-align:left;vertical-align:top;padding:.4rem 2rem .4rem 0}}tr{{border-bottom:1px solid #ddd}}</style>
<h1>Ingest status</h1><table>{rows}</table></html>"""
