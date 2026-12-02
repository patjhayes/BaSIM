"""Georeferenced DEM overlays and cross-section elevation profiles."""

from __future__ import annotations

import json
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from requests import RequestException
from starlette.concurrency import run_in_threadpool

from src.api.legal import require_current_eula
from src.soakhydro.hydraulics.dem_extractor import MAX_BYTES
from src.soakhydro.hydraulics.spatial_profile import build_profile, render_dem_overlay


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


@router.post("/sample-profile")
async def sample_profile(
    points: str = Form(...),
    file: Optional[UploadFile] = File(None),
    epsg: Optional[int] = Form(7850),
    user: dict = Depends(require_current_eula),
) -> dict:
    del user
    try:
        coordinates = json.loads(points)
    except (TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=422, detail="Profile points must be a JSON array of [longitude, latitude] pairs."
        ) from exc
    if not isinstance(coordinates, list):
        raise HTTPException(status_code=422, detail="Profile points must be a JSON array.")
    filename = None
    content = None
    if file is not None:
        filename = file.filename or ""
        content = await _read_limited(file)
    try:
        return await run_in_threadpool(
            build_profile, coordinates, filename, content, epsg,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RequestException as exc:
        raise HTTPException(
            status_code=502, detail="A WA elevation service is unavailable. Please try the profile again."
        ) from exc
