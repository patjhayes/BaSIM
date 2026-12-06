"""Extract stage-storage geometry from a bounded projected-metre DEM."""

from __future__ import annotations

import math
import heapq
from pathlib import PurePath
from typing import Optional

import numpy as np
from rasterio.crs import CRS
from rasterio.errors import CRSError, RasterioError
from rasterio.io import MemoryFile
from rasterio.transform import Affine, array_bounds
from rasterio.warp import Resampling, calculate_default_transform, reproject
from scipy.ndimage import binary_dilation, distance_transform_edt, label

from .grid_crs import GridConfig, resolve_grid

MAX_BYTES = 5 * 1024 * 1024
MAX_DIMENSION = 500
PREVIEW_DIMENSION = 64
NEIGHBORS = tuple((dr, dc) for dr in (-1, 0, 1) for dc in (-1, 0, 1) if dr or dc)


class DemSelectionError(ValueError):
    def __init__(self, message: str, preview: dict, z_min: float, spill: float):
        super().__init__(message)
        self.preview = preview
        self.z_min = z_min
        self.spill = spill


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


def _read_ascii(content: bytes, epsg: Optional[int | CRS]) -> tuple[np.ndarray, np.ndarray, tuple[float, ...], CRS]:
    if epsg is None:
        raise ValueError("ASCII grids require an EPSG code.")
    try:
        crs = epsg if isinstance(epsg, CRS) else CRS.from_epsg(epsg)
    except CRSError as exc:
        raise ValueError("Invalid DEM EPSG code.") from exc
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
    x = fields.get("xllcorner", fields.get("xllcenter", 0) - cell / 2)
    y = fields.get("yllcorner", fields.get("yllcenter", 0) - cell / 2)
    return grid, mask, (cell, 0.0, x, 0.0, -cell, y + rows * cell), crs


def _read_tiff(
    content: bytes, epsg: Optional[int] = None, override_crs: Optional[CRS] = None,
) -> tuple[np.ndarray, np.ndarray, tuple[float, ...], CRS]:
    try:
        with MemoryFile(content) as memory:
            with memory.open(driver="GTiff") as src:
                _check_shape(src.height, src.width)
                if src.count != 1:
                    raise ValueError("GeoTIFF must contain exactly one elevation band.")
                crs = override_crs or src.crs
                if crs is None:
                    if epsg is None:
                        raise ValueError(
                            "GeoTIFF has no embedded CRS. Select the coordinate system used by this file."
                        )
                    crs = CRS.from_epsg(epsg)
                transform = src.transform
                matrix = (transform.a, transform.b, transform.c,
                          transform.d, transform.e, transform.f)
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
    return grid, mask, matrix, crs


def _project_to_metric(
    grid: np.ndarray,
    valid: np.ndarray,
    transform_values: tuple[float, ...],
    source_crs: CRS,
) -> tuple[np.ndarray, np.ndarray, tuple[float, ...]]:
    try:
        _metric_crs(source_crs)
        return grid, valid, transform_values
    except ValueError:
        pass

    affine = Affine(*transform_values)
    left, bottom, right, top = array_bounds(grid.shape[0], grid.shape[1], affine)
    try:
        target_crs = CRS.from_epsg(7850)
        target_transform, width, height = calculate_default_transform(
            source_crs, target_crs, grid.shape[1], grid.shape[0],
            left, bottom, right, top,
        )
    except (CRSError, RasterioError, ValueError) as exc:
        raise ValueError("Unable to reproject the DEM into a metric WA grid.") from exc
    _check_shape(height, width)
    source = np.where(valid, grid, np.nan).astype(np.float32)
    projected = np.full((height, width), np.nan, dtype=np.float32)
    try:
        reproject(
            source=source,
            destination=projected,
            src_transform=affine,
            src_crs=source_crs,
            src_nodata=np.nan,
            dst_transform=target_transform,
            dst_crs=target_crs,
            dst_nodata=np.nan,
            resampling=Resampling.bilinear,
        )
    except (CRSError, RasterioError, ValueError) as exc:
        raise ValueError("Unable to reproject the DEM into a metric WA grid.") from exc
    projected_valid = np.isfinite(projected)
    if not projected_valid.any():
        raise ValueError("The DEM could not be reprojected to a metric grid.")
    return (
        projected.astype(float),
        projected_valid,
        (target_transform.a, target_transform.b, target_transform.c,
         target_transform.d, target_transform.e, target_transform.f),
    )


def _neighbors(row: int, col: int, shape: tuple[int, int]):
    for dr, dc in NEIGHBORS:
        r, c = row + dr, col + dc
        if 0 <= r < shape[0] and 0 <= c < shape[1]:
            yield r, c


def _downhill_seed(grid: np.ndarray, valid: np.ndarray, seed: tuple[int, int]) -> tuple[int, int]:
    # Explore equal-elevation plateaus before choosing the lowest adjacent cell.
    while True:
        height = grid[seed]
        pending = [seed]
        plateau = {seed}
        lower = None
        while pending:
            row, col = pending.pop()
            for neighbor in _neighbors(row, col, grid.shape):
                if not valid[neighbor]:
                    continue
                z = grid[neighbor]
                if z < height and (lower is None or z < grid[lower]):
                    lower = neighbor
                elif z == height and neighbor not in plateau:
                    plateau.add(neighbor)
                    pending.append(neighbor)
        if lower is None:
            return seed
        seed = lower


def _spill_elevation(grid: np.ndarray, valid: np.ndarray, boundary: np.ndarray,
                     seed: tuple[int, int]) -> float:
    costs = np.full(grid.shape, np.inf)
    costs[seed] = grid[seed]
    queue = [(float(grid[seed]), *seed)]
    while queue:
        height, row, col = heapq.heappop(queue)
        if height > costs[row, col]:
            continue
        if boundary[row, col]:
            return height
        for r, c in _neighbors(row, col, grid.shape):
            if valid[r, c]:
                candidate = max(height, float(grid[r, c]))
                if candidate < costs[r, c]:
                    costs[r, c] = candidate
                    heapq.heappush(queue, (candidate, r, c))
    raise ValueError("The selected basin has no reachable grid boundary.")


def _connected(grid: np.ndarray, valid: np.ndarray, seed: tuple[int, int], z: float) -> np.ndarray:
    components, _ = label(valid & (grid <= z), structure=np.ones((3, 3), dtype=bool))
    component = components[seed]
    if not component:
        return np.zeros(valid.shape, dtype=bool)
    return components == component


def extract_dem(
    filename: str,
    content: bytes,
    crest_elevation_m_ahd: Optional[float] = None,
    epsg: Optional[int] = None,
    base_slice_pct: float = 10.0,
    seed_row: Optional[int] = None,
    seed_col: Optional[int] = None,
    grid_config: Optional[GridConfig] = None,
) -> dict:
    """Return seeded cell-sum slices and a pseudo-base PCA rectangle."""
    if not content or len(content) > MAX_BYTES:
        raise ValueError("DEM must be nonempty and no larger than 5 MB.")
    suffix = PurePath(filename).suffix.lower()
    override = resolve_grid(grid_config, None, None) if grid_config else None
    if suffix == ".asc":
        grid, valid, transform, source_crs = _read_ascii(
            content, override.rasterio_crs() if override else epsg
        )
    elif suffix in (".tif", ".tiff"):
        grid, valid, transform, source_crs = _read_tiff(
            content, epsg, override.rasterio_crs() if override else None
        )
    else:
        raise ValueError("Upload an ESRI ASCII grid or GeoTIFF (.asc, .tif, .tiff).")
    resolved = override or resolve_grid(None, source_crs, epsg)
    source_affine = resolved.affine(Affine(*transform))
    transform = tuple(source_affine)[:6]
    if not valid.any():
        raise ValueError("DEM contains no valid elevation cells.")
    bounds = resolved.geographic_bounds(source_affine, grid.shape[1], grid.shape[0])
    grid_metadata = resolved.metadata(bounds, float(np.max(grid[valid])))
    grid, valid, transform = _project_to_metric(grid, valid, transform, source_crs)
    a, b, x0, d, e, y0 = transform
    if not valid.any():
        raise ValueError("DEM contains no valid elevation cells.")
    if not math.isfinite(base_slice_pct) or not 1 <= base_slice_pct <= 50:
        raise ValueError("Pseudo-base percentage must be between 1 and 50.")
    if (seed_row is None) != (seed_col is None):
        raise ValueError("Provide both seed row and seed column.")
    if seed_row is None:
        seed = tuple(int(i) for i in np.unravel_index(np.argmin(np.where(valid, grid, np.inf)), grid.shape))
    else:
        if seed_col is None or not (0 <= seed_row < grid.shape[0] and 0 <= seed_col < grid.shape[1]):
            raise ValueError("Seed must lie inside the DEM.")
        seed = (seed_row, seed_col)
        if not valid[seed]:
            raise ValueError("Seed must select a valid elevation cell.")
        seed = _downhill_seed(grid, valid, seed)
    min_z = float(grid[seed])
    boundary = np.zeros(valid.shape, dtype=bool)
    boundary[0, :] = boundary[-1, :] = True
    boundary[:, 0] = boundary[:, -1] = True
    # Nodata boundaries also represent the edge of the supplied DEM.
    boundary |= binary_dilation(~valid, structure=np.ones((3, 3), dtype=bool))
    spill = _spill_elevation(grid, valid, boundary, seed)
    step = max(1, math.ceil(max(grid.shape) / PREVIEW_DIMENSION))
    sampled_grid, sampled_mask = grid[::step, ::step], valid[::step, ::step]
    preview = {
        "elevations": [
            [float(value) if keep else None for value, keep in zip(values, keep_row)]
            for values, keep_row in zip(sampled_grid, sampled_mask)
        ],
        "min_elevation": float(grid[valid].min()),
        "max_elevation": float(grid[valid].max()),
        "transform": [a, b, x0, d, e, y0],
        "step": step, "rows": grid.shape[0], "cols": grid.shape[1],
        "seed_row": seed[0], "seed_col": seed[1],
    }
    crest = spill if crest_elevation_m_ahd is None else crest_elevation_m_ahd
    if not math.isfinite(crest) or crest <= min_z:
        raise DemSelectionError(
            "Crest must be above the selected basin low point. Click the DEM to choose another seed or set a crest.",
            preview, min_z, spill,
        )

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
        # At the spill elevation the limiting interior excludes the spill saddle.
        threshold = np.nextafter(z, -np.inf) if z == spill and crest == spill else z
        flooded = _connected(grid, valid, seed, threshold)
        table.append({
            "elevation_m_ahd": float(z),
            "area_m2": float(np.count_nonzero(flooded) * cell_area),
            "volume_m3": float(np.sum(z - grid[flooded]) * cell_area),
            "wetted_area_m2": float(np.sum(surface_area[flooded])),
        })

    crest_mask = flooded
    base_z = min_z + (crest - min_z) * base_slice_pct / 100
    flooded = _connected(grid, valid, seed, base_z)
    row, col = np.nonzero(flooded)
    if len(row) < 3:
        raise DemSelectionError("At least three flooded cells are required at the pseudo-base slice for PCA. "
                                "Increase the pseudo-base depth slider, choose another seed or crest, "
                                "or use a higher-resolution DEM; review the resulting basin footprint.",
                                preview, min_z, spill)
    coordinates = np.column_stack((x0 + a * (col + 0.5) + b * (row + 0.5),
                                   y0 + d * (col + 0.5) + e * (row + 0.5)))
    eigenvalues, eigenvectors = np.linalg.eigh(np.cov(coordinates, rowvar=False, bias=True))
    if eigenvalues[0] <= eigenvalues[1] * 1e-12:
        raise DemSelectionError("Pseudo-base flooded cells must span two dimensions for PCA. "
                                "Increase the pseudo-base depth slider, choose another seed or crest, "
                                "or use a higher-resolution DEM; review the resulting basin footprint.",
                                preview, min_z, spill)
    ratio = float(np.sqrt(eigenvalues[1] / eigenvalues[0]))
    area = len(row) * cell_area
    axis = eigenvectors[:, 1]
    angle = (math.degrees(math.atan2(axis[1], axis[0])) + 90) % 180 - 90
    centroid = np.mean(coordinates, axis=0)
    preview["crest_mask"] = ["".join("1" if cell else "0" for cell in line) for line in crest_mask]
    preview["base_mask"] = ["".join("1" if cell else "0" for cell in line) for line in flooded]
    elevations = np.unique(grid[valid])
    warnings = []
    if (np.equal(elevations, np.floor(elevations)).all()
            or (len(elevations) > 1 and np.min(np.diff(elevations)) >= 0.5)):
        warnings.append(
            "Coarse vertical resolution detected (whole-metre elevation steps). "
            "Fine slider adjustments may jump abruptly; use a sub-decimetre DEM for detailed design."
        )
    if area < 0.1 * table[-1]["area_m2"]:
        warnings.append(
            "Selected pseudo-base is very small relative to the basin footprint (<10% of crest area). "
            "Verify the dashed rectangle covers the primary infiltrating floor so groundwater mounding "
            "is not artificially concentrated."
        )
    return {
        "grid_metadata": grid_metadata,
        "stage_storage": table,
        "z_min": min_z,
        "z_crest": crest,
        "z_eff": float(np.mean(grid[flooded])),
        "aspect_ratio": ratio,
        "base_slice_pct": base_slice_pct,
        "base_area_m2": area,
        "centroid_x": float(centroid[0]),
        "centroid_y": float(centroid[1]),
        "orientation_deg": angle,
        "length_eq_m": math.sqrt(area * ratio),
        "width_eq_m": math.sqrt(area / ratio),
        "max_volume_m3": table[-1]["volume_m3"],
        "spill_elevation_m_ahd": spill,
        "preview": preview,
        "warnings": warnings,
    }
