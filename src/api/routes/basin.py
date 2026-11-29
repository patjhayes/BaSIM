"""Authenticated DEM extraction preview."""

from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from starlette.concurrency import run_in_threadpool

from src.api.legal import require_current_eula
from src.soakhydro.hydraulics.dem_extractor import MAX_BYTES, extract_dem

router = APIRouter(prefix="/api/basin", tags=["basin"])


@router.post("/extract-dem")
async def extract_dem_preview(
    file: UploadFile = File(...),
    crest_elevation_m_ahd: Optional[float] = Form(None),
    epsg: Optional[int] = Form(None),
    user: dict = Depends(require_current_eula),
) -> dict:
    del user
    content = await file.read(MAX_BYTES + 1)
    if len(content) > MAX_BYTES:
        raise HTTPException(status_code=413, detail="DEM exceeds the 5 MB limit.")
    try:
        return await run_in_threadpool(
            extract_dem, file.filename or "", content, crest_elevation_m_ahd, epsg
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
