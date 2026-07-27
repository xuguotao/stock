"""Research adjustment refresh-audit API routes."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request


router = APIRouter()
_RESEARCH_ADJUSTMENT_REFRESH_DECISIONS = {"published", "noop", "blocked", "failed"}


@router.get("/api/data/research-adjustment-refresh-audits")
def get_research_adjustment_refresh_audits(request: Request, limit: int = 30, decision: str | None = None) -> dict:
    if not 1 <= limit <= 100:
        raise HTTPException(status_code=400, detail="limit must be between 1 and 100")
    if decision is not None and decision not in _RESEARCH_ADJUSTMENT_REFRESH_DECISIONS:
        raise HTTPException(status_code=400, detail="decision must be published, noop, blocked, or failed")
    return request.app.state.research_adjustment_refresh_audit_service.list_audits(limit=limit, decision=decision)


@router.get("/api/data/research-adjustment-refresh-audits/{refresh_id}")
def get_research_adjustment_refresh_audit(refresh_id: str, request: Request) -> dict:
    item = request.app.state.research_adjustment_refresh_audit_service.get_audit(refresh_id)
    if item is None:
        raise HTTPException(status_code=404, detail="research adjustment refresh audit not found")
    return {"item": item}
