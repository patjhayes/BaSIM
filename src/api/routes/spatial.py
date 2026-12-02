"""Georeferenced DEM overlays."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from starlette.concurrency import run_in_threadpool

from src.api.legal import require_current_eula
from src.soakhydro.hydraulics.dem_extractor import MAX_BYTES
from src.soakhydro.hydraulics.dem_overlay import render_dem_overlay


router = APIRouter(prefix="/api/spatial", tags=["spatial"])


async def _read_limited(file: UploadFile) -> bytes:
    try:
        content = await file.read(MAX_BYTES + 1)
    finally:
        await file.close()
    if len(content) > MAX_BYTES:
        raise HTTPException(status_code=413, detail="DEM exceeds the 5 MB limit.")
    return content


@router.post("/dem-overlay")
async def create_dem_overlay(
    file: UploadFile = File(...),
    epsg: Optional[int] = Form(7850),
    user: dict = Depends(require_current_eula),
) -> dict:
    del user
    content = await _read_limited(file)
    try:
        return await run_in_threadpool(
            render_dem_overlay, file.filename or "", content, epsg,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
