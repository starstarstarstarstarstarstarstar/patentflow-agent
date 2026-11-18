"""FastAPI backend.

Run: uvicorn patentflow.api.main:app --reload
"""

from __future__ import annotations

import logging
import threading

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel, Field

from patentflow import __version__
from patentflow.logging_setup import setup_logging
from patentflow.pipeline.review import ReviewError
from patentflow.providers import PROVIDERS, ProviderError
from patentflow.reports.render import EXPORTERS, build_report
from patentflow.schemas import ResearchRequest, ResearchRun, ReviewDecision
from patentflow.service import PatentFlowService, default_service

setup_logging()
log = logging.getLogger(__name__)
app = FastAPI(title="PatentFlow Agent", version=__version__,
              description="Evidence-backed patent landscape research with verification and "
                          "human review. Not legal advice.")


def svc() -> PatentFlowService:
    return default_service()


class ReviewBody(BaseModel):
    decision: ReviewDecision
    edited_statement: str | None = Field(None, max_length=600)
    note: str | None = Field(None, max_length=1000)


class ApproveBody(BaseModel):
    require_all_reviewed: bool = False


def _run_or_404(s: PatentFlowService, run_id: str) -> ResearchRun:
    run = s.store.get(run_id)
    if run is None:
        raise HTTPException(404, f"run {run_id} not found")
    return run


@app.get("/health")
def health(s: PatentFlowService = Depends(svc)) -> dict:
    return {"status": "ok", "version": __version__, "provider": s.settings.provider,
            "llm_backend": s.settings.llm_backend, "llm_model": s.settings.llm_model}


@app.get("/providers")
def providers(s: PatentFlowService = Depends(svc)) -> dict:
    out = {}
    for name in PROVIDERS:
        try:
            out[name] = {"available": True, **s.provider(name).describe()}
        except ProviderError as e:
            out[name] = {"available": False, "reason": str(e)}
    return out


@app.get("/models")
def models(s: PatentFlowService = Depends(svc)) -> dict:
    """Models the configured OpenAI-compatible server (LM Studio) reports, if reachable."""
    from patentflow.llm.openai_compat import OpenAICompatibleClient
    client = s.llm("openai_compatible")
    assert isinstance(client, OpenAICompatibleClient)
    try:
        return {"reachable": True, "base_url": s.settings.llm_base_url,
                "models": client.list_models()}
    except Exception as e:  # noqa: BLE001 - report any connection problem to the UI
        return {"reachable": False, "base_url": s.settings.llm_base_url, "error": str(e)[:300]}


@app.post("/runs", status_code=201)
def create_run(req: ResearchRequest, sync: bool = Query(False),
               s: PatentFlowService = Depends(svc)) -> dict:
    try:
        run = s.create_run(req)
    except ProviderError as e:
        raise HTTPException(400, str(e)) from e
    if sync:
        run = s.execute(run.run_id)
    else:
        threading.Thread(target=_safe_execute, args=(s, run.run_id), daemon=True).start()
    return {"run_id": run.run_id, "status": run.status.value}


def _safe_execute(s: PatentFlowService, run_id: str) -> None:
    try:
        s.execute(run_id)
    except Exception:  # noqa: BLE001 - background thread must log, not crash silently
        log.exception("run %s crashed", run_id)


@app.post("/runs/{run_id}/resume")
def resume(run_id: str, s: PatentFlowService = Depends(svc)) -> dict:
    _run_or_404(s, run_id)
    run = s.execute(run_id)
    return {"run_id": run_id, "status": run.status.value, "error": run.error}


@app.get("/runs")
def list_runs(limit: int = Query(50, ge=1, le=500), s: PatentFlowService = Depends(svc)) -> list:
    return s.store.list(limit)


@app.get("/runs/{run_id}")
def get_run(run_id: str, s: PatentFlowService = Depends(svc)) -> ResearchRun:
    return _run_or_404(s, run_id)


@app.get("/runs/{run_id}/events")
def run_events(run_id: str, s: PatentFlowService = Depends(svc)) -> list:
    _run_or_404(s, run_id)
    return s.store.events(run_id)


@app.post("/runs/{run_id}/facts/{fact_id}/review")
def review_fact(run_id: str, fact_id: str, body: ReviewBody,
                s: PatentFlowService = Depends(svc)) -> dict:
    _run_or_404(s, run_id)
    try:
        run = s.review(run_id, fact_id, body.decision, body.edited_statement, body.note)
    except ReviewError as e:
        raise HTTPException(409, str(e)) from e
    v = run.verifications.get(fact_id)
    return {"fact_id": fact_id, "decision": body.decision.value,
            "verification": v.model_dump(mode="json") if v else None,
            "in_report": fact_id in run.report_fact_ids()}


@app.post("/runs/{run_id}/approve")
def approve_run(run_id: str, body: ApproveBody | None = None,
                s: PatentFlowService = Depends(svc)) -> dict:
    _run_or_404(s, run_id)
    try:
        run = s.approve(run_id, require_all_reviewed=bool(body and body.require_all_reviewed))
    except ReviewError as e:
        raise HTTPException(409, str(e)) from e
    return {"run_id": run_id, "status": run.status.value, "approved_at": run.approved_at}


@app.get("/runs/{run_id}/report")
def report(run_id: str, s: PatentFlowService = Depends(svc)) -> dict:
    return build_report(_run_or_404(s, run_id))


@app.get("/runs/{run_id}/export/{fmt}")
def export(run_id: str, fmt: str, s: PatentFlowService = Depends(svc)) -> Response:
    run = _run_or_404(s, run_id)
    if fmt not in EXPORTERS:
        raise HTTPException(400, f"format must be one of {', '.join(EXPORTERS)}")
    media, fn = EXPORTERS[fmt]
    ext = fmt.split(".")[-1]
    name = f"patentflow_{run_id}{'_documents' if fmt == 'documents.csv' else ''}.{ext}"
    return PlainTextResponse(fn(run), media_type=media,
                             headers={"Content-Disposition": f'attachment; filename="{name}"'})
