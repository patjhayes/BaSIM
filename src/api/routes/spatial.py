"""Georeferenced DEM overlays."""

from __future__ import annotations

import json
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from starlette.concurrency import run_in_threadpool

from src.api.legal import require_current_eula
from src.soakhydro.hydraulics.dem_extractor import MAX_BYTES
from src.soakhydro.hydraulics.dem_overlay import render_dem_overlay
from src.soakhydro.hydraulics.dem_profile import inspect_dem, sample_profile
from src.soakhydro.hydraulics.grid_crs import GridConfig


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
    epsg: Optional[int] = Form(None),
    grid_config: Optional[str] = Form(None),
    user: dict = Depends(require_current_eula),
) -> dict:
    del user
    content = await _read_limited(file)
    try:
        grid = GridConfig.model_validate_json(grid_config) if grid_config else None
        return await run_in_threadpool(render_dem_overlay, file.filename or "", content, epsg, grid)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/dem-inspect")
async def inspect_dem_upload(
    file: UploadFile = File(...),
    user: dict = Depends(require_current_eula),
) -> dict:
    del user
    content = await _read_limited(file)
    try:
        return await run_in_threadpool(inspect_dem, file.filename or "", content)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/sample-profile")
async def sample_dem_profile(
    file: UploadFile = File(...),
    points: str = Form(...),
    count: int = Form(100),
    epsg: Optional[int] = Form(None),
    grid_config: Optional[str] = Form(None),
    user: dict = Depends(require_current_eula),
) -> dict:
    del user
    content = await _read_limited(file)
    try:
        raw_points = json.loads(points)
        if not isinstance(raw_points, list) or not 2 <= len(raw_points) <= 100:
            raise ValueError("Provide 2–100 profile vertices as [longitude, latitude] pairs.")
        if any(not isinstance(point, list) or len(point) != 2 or
               any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in point)
               for point in raw_points):
            raise ValueError("Profile vertices must be numeric [longitude, latitude] pairs.")
        vertices = [(float(point[0]), float(point[1])) for point in raw_points]
        grid = GridConfig.model_validate_json(grid_config) if grid_config else None
        return await run_in_threadpool(sample_profile, file.filename or "", content, vertices, epsg, grid, count)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
