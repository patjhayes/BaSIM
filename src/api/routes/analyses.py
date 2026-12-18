"""Authenticated submission of design and clogging analysis jobs."""

from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache
import logging
from typing import Any, Optional
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status

from src.api.legal import require_current_eula
from src.api.schemas import (
    CloggingAnalysisRequest,
    DesignAnalysisRequest,
    JobSubmissionResponse,
)
from src.billing.credits import (
    debit_analysis_credit,
    normalize_project_code,
    refund_analysis_credit,
)
from src.billing.organisation import has_organisation_access, verified_corporate_domain
from src.jobs.store import JobStore, get_job_store
from src.soakhydro.external_hydrographs import parse_external_hydrograph
from src.worker.celery_app import celery_app


LOGGER = logging.getLogger(__name__)
router = APIRouter(prefix="/api/analyses", tags=["analyses"])
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_UPLOAD_FILES = 20
FREE_ACCESS_START = datetime(2026, 11, 18, 2, 54, tzinfo=timezone.utc)
FREE_ACCESS_END = datetime(2026, 12, 31, 16, 0, tzinfo=timezone.utc)


@lru_cache(maxsize=1)
def job_store_dependency() -> JobStore:
    return get_job_store()


def _is_free_tier(email: str) -> bool:
    if FREE_ACCESS_START <= datetime.now(timezone.utc) < FREE_ACCESS_END:
        return True
    normalized = email.strip().lower()
    return normalized.endswith("@innealta.com.au")


def _billing_error(exc: Exception) -> HTTPException:
    message = str(exc).upper()
    if "INSUFFICIENT_CREDITS" in message:
        return HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail="Insufficient credits")
    if "PROJECT_FORBIDDEN" in message:
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Project does not belong to this company")
    if "PROJECT_NOT_FOUND" in message:
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Billing service unavailable")


def _refund_after_dispatch_failure(
    project_code: Optional[str],
    user_id: str,
    job_id: str,
    charged: bool,
) -> None:
    if not charged or project_code is None:
        return
    try:
        refund_analysis_credit(project_code, user_id, job_id)
    except Exception:
        LOGGER.exception("Failed to refund analysis job %s after dispatch failure", job_id)


@router.post("/external-hydrographs/preview")
async def preview_external_hydrographs(
    files: list[UploadFile] = File(...),
    time_column: Optional[str] = Form(None),
    flow_column: Optional[str] = Form(None),
    time_unit: Optional[str] = Form(None),
    flow_unit: Optional[str] = Form(None),
    user: dict = Depends(require_current_eula),
) -> dict:
    """Validate uploads and return JSON-safe hydrographs for a later job request."""
    del user
    if not files or len(files) > MAX_UPLOAD_FILES:
        raise HTTPException(
            status_code=400,
            detail=f"Upload between 1 and {MAX_UPLOAD_FILES} hydrograph files.",
        )
    hydrographs = []
    for upload in files:
        filename = upload.filename or ""
        content = await upload.read(MAX_UPLOAD_BYTES + 1)
        if len(content) > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"{filename}: file exceeds the 5 MB limit.",
            )
        try:
            hydrographs.append(
                parse_external_hydrograph(
                    filename,
                    content,
                    time_column=time_column,
                    flow_column=flow_column,
                    time_unit=time_unit,
                    flow_unit=flow_unit,
                )
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=f"{filename}: {exc}") from exc
    return {"hydrographs": hydrographs}


def submit_analysis_job(
    *,
    analysis_type: str,
    payload: dict[str, Any],
    project_code: Optional[str],
    user: dict[str, Any],
    store: JobStore,
) -> JobSubmissionResponse:
    job_id = str(uuid.uuid4())
    user_id = str(user["id"])
    email = str(user.get("email") or "")
    free_tier = _is_free_tier(email)
    if not free_tier and email.strip().lower().endswith(".gov.au"):
        verified_corporate_domain(user)
        free_tier = True
    free_tier = free_tier or has_organisation_access(user)
    cost = 0 if free_tier else 1
    charged = False

    if not free_tier:
        if not project_code:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="project_code is required for commercial users",
            )
        try:
            project_code = normalize_project_code(project_code)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc
        company_id = user.get("company_id")
        if not company_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User is not assigned to a company",
            )
        try:
            debit_analysis_credit(project_code, str(company_id), user_id, job_id)
            charged = True
        except Exception as exc:
            raise _billing_error(exc) from exc

    try:
        store.create_job(
            job_id,
            analysis_type,
            payload,
            user_id=user_id,
            project_code=project_code,
            cost=cost,
        )
        celery_app.send_task(
            f"basim.analysis.{analysis_type}",
            args=[job_id, payload],
        )
    except Exception as exc:
        state = store.update_job(job_id, status="failed", error=str(exc))
        if state is not None:
            store.append_event(
                job_id,
                {
                    "type": "error",
                    "status": "failed",
                    "message": "Failed to enqueue analysis",
                },
            )
        _refund_after_dispatch_failure(project_code, user_id, job_id, charged)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Failed to enqueue analysis",
        ) from exc

    return JobSubmissionResponse(job_id=job_id, status="queued", cost=cost)


@router.post("/design", response_model=JobSubmissionResponse, status_code=202)
def submit_design(
    request: DesignAnalysisRequest,
    user: dict = Depends(require_current_eula),
    store: JobStore = Depends(job_store_dependency),
) -> JobSubmissionResponse:
    payload = request.model_dump(mode="json", exclude={"project_code"})
    return submit_analysis_job(
        analysis_type="design",
        payload=payload,
        project_code=request.project_code,
        user=user,
        store=store,
    )


@router.post("/clogging", response_model=JobSubmissionResponse, status_code=202)
def submit_clogging(
    request: CloggingAnalysisRequest,
    user: dict = Depends(require_current_eula),
    store: JobStore = Depends(job_store_dependency),
) -> JobSubmissionResponse:
    payload = request.model_dump(mode="json", exclude={"project_code"})
    return submit_analysis_job(
        analysis_type="clogging",
        payload=payload,
        project_code=request.project_code,
        user=user,
        store=store,
    )