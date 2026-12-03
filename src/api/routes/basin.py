"""Authenticated DEM extraction preview."""

from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from starlette.concurrency import run_in_threadpool

from src.api.legal import require_current_eula
from src.soakhydro.hydraulics.dem_extractor import MAX_BYTES, DemSelectionError, extract_dem
from src.soakhydro.hydraulics.grid_crs import GridConfig

router = APIRouter(prefix="/api/basin", tags=["basin"])


@router.post("/extract-dem")
async def extract_dem_preview(
    file: UploadFile = File(...),
    crest_elevation_m_ahd: Optional[float] = Form(None),
    epsg: Optional[int] = Form(None),
    base_slice_pct: float = Form(10.0),
    seed_row: Optional[int] = Form(None),
    seed_col: Optional[int] = Form(None),
    grid_config: Optional[str] = Form(None),
    user: dict = Depends(require_current_eula),
) -> dict:
    del user
    try:
        content = await file.read(MAX_BYTES + 1)
    finally:
        await file.close()
    if len(content) > MAX_BYTES:
        raise HTTPException(status_code=413, detail="DEM exceeds the 5 MB limit.")
    try:
        grid = GridConfig.model_validate_json(grid_config) if grid_config else None
        return await run_in_threadpool(
            extract_dem, file.filename or "", content, crest_elevation_m_ahd, epsg,
            base_slice_pct, seed_row, seed_col, grid,
        )
    except DemSelectionError as exc:
        raise HTTPException(status_code=422, detail={
            "message": str(exc), "preview": exc.preview,
            "z_min": exc.z_min, "spill_elevation_m_ahd": exc.spill,
        }) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
