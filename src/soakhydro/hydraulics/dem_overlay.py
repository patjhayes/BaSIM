"""Georeferenced DEM rendering for map overlays."""

from __future__ import annotations

import base64
import math
from pathlib import PurePath
from typing import Optional

import numpy as np
from pyproj import Geod
from rasterio.crs import CRS
from rasterio.io import MemoryFile
from rasterio.transform import Affine, from_bounds
from rasterio.warp import Resampling, calculate_default_transform, reproject, transform
from rasterio.errors import RasterioError

from .dem_extractor import MAX_BYTES, _check_shape, _read_ascii
from .grid_crs import GridConfig, ResolvedGrid, resolve_grid


def _read_dem(
    filename: str,
    content: bytes,
    assumed_epsg: Optional[int],
    grid_config: Optional[GridConfig] = None,
) -> tuple[np.ndarray, np.ndarray, Affine, ResolvedGrid]:
    if not content or len(content) > MAX_BYTES:
        raise ValueError("DEM must be nonempty and no larger than 5 MB.")
    suffix = PurePath(filename).suffix.lower()
    override = resolve_grid(grid_config, None, None) if grid_config else None
    if suffix == ".asc":
        if assumed_epsg is None and override is None:
            raise ValueError("ASCII grids require an EPSG code.")
        grid, valid, matrix, crs = _read_ascii(
            content, override.rasterio_crs() if override else assumed_epsg
        )
        resolved = override or resolve_grid(None, crs, assumed_epsg)
        return grid, valid, resolved.affine(Affine(*matrix)), resolved
    if suffix not in (".tif", ".tiff"):
        raise ValueError("Upload a GeoTIFF or ESRI ASCII grid.")
    try:
        with MemoryFile(content) as memory:
            with memory.open(driver="GTiff") as src:
                _check_shape(src.height, src.width)
                if src.count != 1:
                    raise ValueError("DEM must contain exactly one elevation band.")
                crs = override.rasterio_crs() if override else src.crs
                if crs is None:
                    if assumed_epsg is None:
                        raise ValueError(
                            "GeoTIFF has no embedded CRS. Select the coordinate system used by this file."
                        )
                    crs = CRS.from_epsg(assumed_epsg)
                data = src.read(1, masked=True).astype(float)
                grid = np.asarray(data.data)
                valid = ~np.ma.getmaskarray(data) & np.isfinite(grid)
                if not valid.any():
                    raise ValueError("DEM contains no valid elevation cells.")
                resolved = override or resolve_grid(None, crs, assumed_epsg)
                return grid, valid, resolved.affine(src.transform), resolved
    except ValueError:
        raise
    except RasterioError as exc:
        raise ValueError("Unable to read GeoTIFF DEM.") from exc


def _metric_resolution(transform_affine: Affine, width: int, height: int, crs: CRS) -> float:
    center_x, center_y = transform_affine * (width / 2, height / 2)
    sample_x, sample_y = transform_affine * (width / 2 + 1, height / 2)
    across_x, across_y = transform_affine * (width / 2, height / 2 + 1)
    lons, lats = transform(
        crs, CRS.from_epsg(4326),
        [center_x, sample_x, across_x], [center_y, sample_y, across_y],
    )
    geod = Geod(ellps="WGS84")
    _, _, along = geod.inv(lons[0], lats[0], lons[1], lats[1])
    _, _, across = geod.inv(lons[0], lats[0], lons[2], lats[2])
    return float(max(along, across))


def render_dem_overlay(
    filename: str,
    content: bytes,
    assumed_epsg: Optional[int] = None,
    grid_config: Optional[GridConfig] = None,
) -> dict:
    """Reproject a small DEM to a bounded, browser-ready RGBA PNG."""
    grid, valid, source_transform, resolved = _read_dem(filename, content, assumed_epsg, grid_config)
    source_crs = resolved.rasterio_crs()
    corners = [source_transform * (col, row)
               for col in (0, grid.shape[1]) for row in (0, grid.shape[0])]
    left, right = min(p[0] for p in corners), max(p[0] for p in corners)
    bottom, top = min(p[1] for p in corners), max(p[1] for p in corners)
    west, south, east, north = resolved.geographic_bounds(source_transform, grid.shape[1], grid.shape[0])
    _, native_width, native_height = calculate_default_transform(
        source_crs, CRS.from_epsg(4326), grid.shape[1], grid.shape[0],
        left, bottom, right, top,
    )
    scale = min(1.0, 1024 / native_width, 1024 / native_height)
    width = max(2, int(math.ceil(native_width * scale)))
    height = max(2, int(math.ceil(native_height * scale)))
    dst_transform = from_bounds(west, south, east, north, width, height)
    elevations = np.full((height, width), np.nan, dtype=np.float32)
    reproject(
        source=np.where(valid, grid, np.nan).astype(np.float32),
        destination=elevations,
        src_transform=source_transform,
        src_crs=source_crs,
        src_nodata=np.nan,
        dst_transform=dst_transform,
        dst_crs=CRS.from_epsg(4326),
        dst_nodata=np.nan,
        resampling=Resampling.bilinear,
    )
    out_valid = np.isfinite(elevations)
    if not out_valid.any():
        raise ValueError("DEM could not be reprojected to WGS84.")
    z = elevations[out_valid]
    minimum, maximum = float(np.min(z)), float(np.max(z))
    span = max(maximum - minimum, 1e-6)
    normalized = np.where(out_valid, np.clip((elevations - minimum) / span, 0, 1), 0)

    filled = np.where(out_valid, elevations, minimum)
    mid_lat = math.radians((south + north) / 2)
    x_spacing = max(abs(dst_transform.a) * 111_320 * math.cos(mid_lat), 0.1)
    y_spacing = max(abs(dst_transform.e) * 111_320, 0.1)
    grad_y, grad_x = np.gradient(filled, y_spacing, x_spacing)
    slope = np.pi / 2 - np.arctan(np.hypot(grad_x, grad_y))
    aspect = np.arctan2(-grad_x, grad_y)
    azimuth, altitude = math.radians(315), math.radians(45)
    illumination = (
        np.sin(altitude) * np.sin(slope)
        + np.cos(altitude) * np.cos(slope) * np.cos(azimuth - aspect)
    )
    shade = np.clip(0.62 + 0.38 * illumination, 0.35, 1.0)
    rgb = np.stack(
        (
            35 + 185 * normalized,
            80 + 130 * normalized,
            115 - 75 * normalized,
        ),
        axis=0,
    )
    rgba = np.zeros((4, height, width), dtype=np.uint8)
    rgba[:3] = np.clip(rgb * shade[np.newaxis, :, :], 0, 255).astype(np.uint8)
    rgba[3] = np.where(out_valid, 220, 0).astype(np.uint8)

    with MemoryFile() as output:
        with output.open(driver="PNG", width=width, height=height, count=4, dtype="uint8") as png:
            png.write(rgba)
        encoded = base64.b64encode(output.read()).decode("ascii")
    resolution_m = _metric_resolution(source_transform, grid.shape[1], grid.shape[0], source_crs)
    return {
        "overlay_url": f"data:image/png;base64,{encoded}",
        "bounds_wgs84": [[south, west], [north, east]],
        "crs": source_crs.to_string(),
        "resolution_m": resolution_m,
        "min_elev_mAHD": minimum,
        "max_elev_mAHD": maximum,
        "vertical_datum": "as supplied by DEM; mAHD is not inferred",
        "grid_metadata": resolved.metadata((west, south, east, north), float(np.max(grid[valid]))),
    }
