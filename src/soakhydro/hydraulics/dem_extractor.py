"""Extract stage-storage geometry from a bounded projected-metre DEM."""

from __future__ import annotations

import math
from pathlib import PurePath
from typing import Optional

import numpy as np
from rasterio.crs import CRS
from rasterio.errors import CRSError, RasterioError
from rasterio.io import MemoryFile
from scipy.ndimage import distance_transform_edt


MAX_BYTES = 5 * 1024 * 1024
MAX_DIMENSION = 500
PREVIEW_DIMENSION = 64


def _metric_crs(crs: Optional[CRS]) -> None:
    if crs is None or not crs.is_projected:
        raise ValueError("A projected metric CRS is required, e.g. GDA2020 / MGA Zone 50 (EPSG:7850).")
    try:
        _, factor = crs.linear_units_factor
    except (CRSError, ValueError) as exc:
        raise ValueError("The projected CRS must specify metre units.") from exc
    if not math.isclose(factor, 1.0, rel_tol=0.0, abs_tol=1e-12):
        raise ValueError("The projected CRS must use metres, not feet or degrees.")


def _check_shape(rows: int, columns: int) -> None:
    if rows < 2 or columns < 2 or rows > MAX_DIMENSION or columns > MAX_DIMENSION:
        raise ValueError("DEM dimensions must be between 2×2 and 500×500 cells.")


def _read_ascii(content: bytes, epsg: Optional[int]) -> tuple[np.ndarray, np.ndarray, tuple[float, ...]]:
    if epsg is None:
        raise ValueError("ASCII grids require a projected metric EPSG code.")
    try:
        _metric_crs(CRS.from_epsg(epsg))
    except CRSError as exc:
        raise ValueError("Invalid projected metric EPSG code.") from exc
    try:
        lines = content.decode("utf-8-sig").splitlines()
    except UnicodeDecodeError as exc:
        raise ValueError("ASCII grid must be UTF-8 encoded.") from exc
    fields: dict[str, float] = {}
    data_start = 0
    header_names = {"ncols", "nrows", "xllcorner", "xllcenter", "yllcorner",
                    "yllcenter", "cellsize", "nodata_value"}
    for index, line in enumerate(lines):
        parts = line.split()
        if not parts:
            continue
        key = parts[0].lower()
        if key not in header_names:
            data_start = index
            break
        if len(parts) != 2 or key in fields:
            raise ValueError("Invalid or duplicate ASCII grid header.")
        try:
            fields[key] = float(parts[1])
        except ValueError as exc:
            raise ValueError("ASCII grid header values must be numeric.") from exc
    else:
        raise ValueError("ASCII grid has no elevation data.")
    required = ("nrows", "ncols", "cellsize")
    if any(key not in fields or not math.isfinite(fields[key]) for key in required):
        raise ValueError("ASCII grid requires finite nrows, ncols and cellsize headers.")
    if not fields["nrows"].is_integer() or not fields["ncols"].is_integer():
        raise ValueError("ASCII grid dimensions must be integers.")
    rows, cols = int(fields["nrows"]), int(fields["ncols"])
    _check_shape(rows, cols)
    if fields["cellsize"] <= 0:
        raise ValueError("ASCII grid cellsize must be positive.")
    for axis in ("x", "y"):
        keys = [key for key in (f"{axis}llcorner", f"{axis}llcenter") if key in fields]
        if len(keys) != 1 or not math.isfinite(fields[keys[0]]):
            raise ValueError(f"ASCII grid requires one finite {axis}llcorner or {axis}llcenter.")
    tokens = " ".join(lines[data_start:]).split()
    if len(tokens) != rows * cols:
        raise ValueError("ASCII grid elevation count does not match its dimensions.")
    try:
        grid = np.array([float(token) for token in tokens], dtype=float).reshape(rows, cols)
    except ValueError as exc:
        raise ValueError("ASCII grid contains a non-numeric elevation.") from exc
    nodata = fields.get("nodata_value")
    if nodata is not None and math.isnan(nodata):
        mask = ~np.isnan(grid)
    elif nodata is not None and math.isfinite(nodata):
        mask = grid != nodata
    elif nodata is None:
        mask = np.ones(grid.shape, dtype=bool)
    else:
        raise ValueError("ASCII grid nodata value must be finite or NaN.")
    if not np.isfinite(grid[mask]).all():
        raise ValueError("ASCII grid contains non-finite elevations outside the nodata mask.")
    cell = fields["cellsize"]
    return grid, mask, (cell, 0.0, 0.0, -cell)


def _read_tiff(content: bytes) -> tuple[np.ndarray, np.ndarray, tuple[float, ...]]:
    try:
        with MemoryFile(content) as memory:
            with memory.open(driver="GTiff") as src:
                _check_shape(src.height, src.width)
                if src.count != 1:
                    raise ValueError("GeoTIFF must contain exactly one elevation band.")
                _metric_crs(src.crs)
                transform = src.transform
                matrix = (transform.a, transform.b, transform.d, transform.e)
                if not all(math.isfinite(value) for value in matrix):
                    raise ValueError("GeoTIFF grid transform must be finite.")
                if abs(transform.a * transform.e - transform.b * transform.d) <= 1e-12:
                    raise ValueError("GeoTIFF grid transform must have nonzero cell area.")
                data = src.read(1, masked=True).astype(float)
                grid = np.asarray(data.data)
                mask = ~np.ma.getmaskarray(data)
                if not np.isfinite(grid[mask]).all():
                    raise ValueError("GeoTIFF contains non-finite elevations outside the nodata mask.")
    except RasterioError as exc:
        raise ValueError("Unable to read GeoTIFF raster.") from exc
    return grid, mask, matrix


def extract_dem(
    filename: str,
    content: bytes,
    crest_elevation_m_ahd: Optional[float] = None,
    epsg: Optional[int] = None,
) -> dict:
    """Return exact cell-sum slices and a mid-depth equivalent rectangle."""
    if not content or len(content) > MAX_BYTES:
        raise ValueError("DEM must be nonempty and no larger than 5 MB.")
    suffix = PurePath(filename).suffix.lower()
    if suffix == ".asc":
        grid, valid, (a, b, d, e) = _read_ascii(content, epsg)
    elif suffix in (".tif", ".tiff"):
        grid, valid, (a, b, d, e) = _read_tiff(content)
    else:
        raise ValueError("Upload an ESRI ASCII grid or GeoTIFF (.asc, .tif, .tiff).")
    if not valid.any():
        raise ValueError("DEM contains no valid elevation cells.")
    min_z = float(grid[valid].min())
    boundary = np.zeros(valid.shape, dtype=bool)
    boundary[0, :] = boundary[-1, :] = True
    boundary[:, 0] = boundary[:, -1] = True
    # Nodata boundaries also represent the edge of the supplied DEM.
    boundary[1:, :] |= ~valid[:-1, :]
    boundary[:-1, :] |= ~valid[1:, :]
    boundary[:, 1:] |= ~valid[:, :-1]
    boundary[:, :-1] |= ~valid[:, 1:]
    spill = float(grid[valid & boundary].min())
    crest = spill if crest_elevation_m_ahd is None else crest_elevation_m_ahd
    if not math.isfinite(crest) or crest <= min_z:
        raise ValueError("Crest elevation must be finite and above the lowest DEM elevation.")

    cell_area = abs(a * e - b * d)
    filled = grid if valid.all() else grid[tuple(distance_transform_edt(
        ~valid, return_distances=False, return_indices=True
    ))]
    dz_row, dz_col = np.gradient(filled)
    determinant = a * e - b * d
    dz_x = (e * dz_col - d * dz_row) / determinant
    dz_y = (-b * dz_col + a * dz_row) / determinant
    surface_area = cell_area * np.sqrt(1 + dz_x * dz_x + dz_y * dz_y)
    stages = np.linspace(min_z, crest, 51)
    table = []
    for z in stages:
        flooded = valid & (grid <= z)
        table.append({
            "elevation_m_ahd": float(z),
            "area_m2": float(np.count_nonzero(flooded) * cell_area),
            "volume_m3": float(np.sum(z - grid[flooded]) * cell_area),
            "wetted_area_m2": float(np.sum(surface_area[flooded])),
        })

    flooded = valid & (grid <= (min_z + crest) / 2)
    row, col = np.nonzero(flooded)
    if len(row) < 3:
        raise ValueError("At least three flooded cells are required at half depth for PCA.")
    coordinates = np.column_stack((a * col + b * row, d * col + e * row))
    eigenvalues = np.linalg.eigvalsh(np.cov(coordinates, rowvar=False, bias=True))
    if eigenvalues[0] <= 0:
        raise ValueError("Half-depth flooded cells must span two dimensions for PCA.")
    ratio = float(np.sqrt(eigenvalues[1] / eigenvalues[0]))
    area = len(row) * cell_area
    step = max(1, math.ceil(max(grid.shape) / PREVIEW_DIMENSION))
    sampled_grid, sampled_mask = grid[::step, ::step], valid[::step, ::step]
    preview = [
        [float(value) if keep else None for value, keep in zip(values, keep_row)]
        for values, keep_row in zip(sampled_grid, sampled_mask)
    ]
    return {
        "stage_storage": table,
        "z_min": min_z,
        "z_crest": crest,
        "z_eff": float(np.mean(grid[flooded])),
        "aspect_ratio": ratio,
        "length_eq_m": math.sqrt(area * ratio),
        "width_eq_m": math.sqrt(area / ratio),
        "max_volume_m3": table[-1]["volume_m3"],
        "spill_elevation_m_ahd": spill,
        "preview": {"elevations": preview, "min_elevation": min_z,
                    "max_elevation": float(grid[valid].max())},
    }
