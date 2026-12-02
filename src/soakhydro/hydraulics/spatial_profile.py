"""Georeferenced DEM rendering and terrain/water-table profile sampling."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import base64
import math
from pathlib import PurePath
from typing import Optional, Sequence

import numpy as np
import requests
from rasterio.crs import CRS
from rasterio.io import MemoryFile
from rasterio.transform import Affine, array_bounds, from_bounds
from rasterio.warp import Resampling, calculate_default_transform, reproject, transform, transform_bounds

from .dem_extractor import MAX_BYTES, _check_shape, _read_ascii


DPIRD_QUERY_URL = (
    "https://public-services.slip.wa.gov.au/public/rest/services/"
    "SLIP_Public_Services/Terrain/MapServer/0/query"
)
DWER_IDENTIFY_URL = (
    "https://public-services.slip.wa.gov.au/public/rest/services/"
    "SLIP_Public_Services/Environment/MapServer/identify"
)
DWER_EXTENT = (115.4825531027582, -32.29820966285144, 116.05569771154855, -31.285898532432437)
MAX_PROFILE_POINTS = 100
MAX_PROFILE_LENGTH_M = 10_000.0
MAX_DPIRD_FEATURES = 2_000


def _read_dem(
    filename: str,
    content: bytes,
    assumed_epsg: Optional[int],
) -> tuple[np.ndarray, np.ndarray, Affine, CRS]:
    if not content or len(content) > MAX_BYTES:
        raise ValueError("DEM must be nonempty and no larger than 5 MB.")
    suffix = PurePath(filename).suffix.lower()
    if suffix == ".asc":
        if assumed_epsg is None:
            raise ValueError("ASCII grids require an EPSG code.")
        grid, valid, matrix, crs = _read_ascii(content, assumed_epsg)
        return grid, valid, Affine(*matrix), crs
    if suffix not in (".tif", ".tiff"):
        raise ValueError("Upload a GeoTIFF or ESRI ASCII grid.")
    try:
        with MemoryFile(content) as memory:
            with memory.open(driver="GTiff") as src:
                _check_shape(src.height, src.width)
                if src.count != 1:
                    raise ValueError("DEM must contain exactly one elevation band.")
                crs = src.crs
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
                return grid, valid, src.transform, crs
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("Unable to read GeoTIFF DEM.") from exc


def _metric_resolution(transform_affine: Affine, width: int, height: int, crs: CRS) -> float:
    center_x, center_y = transform_affine * (width / 2, height / 2)
    sample_x, sample_y = transform_affine * (width / 2 + 1, height / 2)
    across_x, across_y = transform_affine * (width / 2, height / 2 + 1)
    xs, ys = transform(
        crs, CRS.from_epsg(7850),
        [center_x, sample_x, across_x], [center_y, sample_y, across_y],
    )
    return float(max(math.hypot(xs[1] - xs[0], ys[1] - ys[0]),
                     math.hypot(xs[2] - xs[0], ys[2] - ys[0])))


def render_dem_overlay(
    filename: str,
    content: bytes,
    assumed_epsg: Optional[int] = None,
) -> dict:
    """Reproject a small DEM to a bounded, browser-ready RGBA PNG."""
    grid, valid, source_transform, source_crs = _read_dem(filename, content, assumed_epsg)
    left, bottom, right, top = array_bounds(grid.shape[0], grid.shape[1], source_transform)
    west, south, east, north = transform_bounds(
        source_crs, CRS.from_epsg(4326), left, bottom, right, top, densify_pts=21,
    )
    if not all(math.isfinite(x) for x in (west, south, east, north)) or west >= east or south >= north:
        raise ValueError("DEM has invalid geographic bounds.")
    dst_transform, native_width, native_height = calculate_default_transform(
        source_crs, CRS.from_epsg(4326), grid.shape[1], grid.shape[0],
        left, bottom, right, top,
    )
    scale = min(1.0, 1024 / native_width, 1024 / native_height)
    width = max(1, int(math.ceil(native_width * scale)))
    height = max(1, int(math.ceil(native_height * scale)))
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
    normalized = np.clip((elevations - minimum) / span, 0, 1)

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
    from rasterio.io import MemoryFile

    with MemoryFile() as output:
        with output.open(
            driver="PNG", width=width, height=height, count=4, dtype="uint8",
        ) as png:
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
    }


def sample_profile_locations(points: Sequence[Sequence[float]]) -> list[dict[str, float]]:
    if not 2 <= len(points) <= 20:
        raise ValueError("Draw a profile using between 2 and 20 vertices.")
    coordinates = []
    for pair in points:
        if len(pair) != 2:
            raise ValueError("Each profile vertex must be [longitude, latitude].")
        lon, lat = float(pair[0]), float(pair[1])
        if not math.isfinite(lon) or not math.isfinite(lat) or not -180 <= lon <= 180 or not -85 <= lat <= 85:
            raise ValueError("Profile coordinates must be finite longitude/latitude pairs.")
        coordinates.append((lon, lat))
    xs, ys = transform(
        CRS.from_epsg(4326), CRS.from_epsg(7850),
        [point[0] for point in coordinates], [point[1] for point in coordinates],
    )
    metric = []
    for point in zip(xs, ys):
        if not metric or math.dist(metric[-1], point) > 0:
            metric.append(point)
    if len(metric) < 2:
        raise ValueError("Profile line must be longer than zero.")
    cumulative = [0.0]
    for start, end in zip(metric, metric[1:]):
        cumulative.append(cumulative[-1] + math.dist(start, end))
    total = cumulative[-1]
    if not math.isfinite(total) or total <= 0 or total > MAX_PROFILE_LENGTH_M:
        raise ValueError("Profile line must be longer than zero and no longer than 10 km.")
    count = min(MAX_PROFILE_POINTS, max(50, int(math.ceil(total / 10)) + 1))
    targets = np.linspace(0, total, count)
    sampled = []
    segment_index = 0
    for distance in targets:
        while segment_index < len(cumulative) - 2 and distance > cumulative[segment_index + 1]:
            segment_index += 1
        start_distance, end_distance = cumulative[segment_index:segment_index + 2]
        fraction = (distance - start_distance) / (end_distance - start_distance)
        x0, y0 = metric[segment_index]
        x1, y1 = metric[segment_index + 1]
        sampled.append({
            "distance_m": float(distance),
            "x_m": x0 + fraction * (x1 - x0),
            "y_m": y0 + fraction * (y1 - y0),
        })
    lons, lats = transform(
        CRS.from_epsg(7850), CRS.from_epsg(4326),
        [item["x_m"] for item in sampled], [item["y_m"] for item in sampled],
    )
    for item, lon, lat in zip(sampled, lons, lats):
        item["longitude"] = float(lon)
        item["latitude"] = float(lat)
    return sampled


def sample_user_dem(
    filename: str,
    content: bytes,
    points: Sequence[dict[str, float]],
    assumed_epsg: Optional[int] = None,
) -> list[Optional[float]]:
    grid, valid, affine, crs = _read_dem(filename, content, assumed_epsg)
    xs, ys = transform(
        CRS.from_epsg(4326), crs,
        [point["longitude"] for point in points],
        [point["latitude"] for point in points],
    )
    values = []
    inverse = ~affine
    for x, y in zip(xs, ys):
        col, row = inverse * (x, y)
        row, col = int(math.floor(row)), int(math.floor(col))
        if 0 <= row < grid.shape[0] and 0 <= col < grid.shape[1] and valid[row, col]:
            values.append(float(grid[row, col]))
        else:
            values.append(None)
    return values


def _distance_to_segment_m(
    lon: float, lat: float, a: Sequence[float], b: Sequence[float],
) -> float:
    cos_lat = math.cos(math.radians(lat))
    ax, ay = (a[0] - lon) * 111_320 * cos_lat, (a[1] - lat) * 110_574
    bx, by = (b[0] - lon) * 111_320 * cos_lat, (b[1] - lat) * 110_574
    dx, dy = bx - ax, by - ay
    denom = dx * dx + dy * dy
    t = 0.0 if denom == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / denom))
    return math.hypot(ax + t * dx, ay + t * dy)


def sample_dpird_contours(points: Sequence[dict[str, float]]) -> list[Optional[float]]:
    pad = 0.002
    west = min(point["longitude"] for point in points) - pad
    east = max(point["longitude"] for point in points) + pad
    south = min(point["latitude"] for point in points) - pad
    north = max(point["latitude"] for point in points) + pad
    response = requests.get(
        DPIRD_QUERY_URL,
        params={
            "where": "1=1",
            "geometry": f"{west},{south},{east},{north}",
            "geometryType": "esriGeometryEnvelope",
            "inSR": "4326",
            "outSR": "4326",
            "outFields": "elevation_m",
            "returnGeometry": "true",
            "resultRecordCount": str(MAX_DPIRD_FEATURES),
            "f": "geojson",
        },
        timeout=15,
    )
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict) or data.get("type") != "FeatureCollection":
        raise ValueError("DPIRD contour service returned an invalid response.")
    features = data.get("features", [])[:MAX_DPIRD_FEATURES]
    nearest_by_point: list[dict[float, float]] = [dict() for _ in points]
    for feature in features:
        try:
            elevation = float(feature["properties"]["elevation_m"])
            geometry = feature["geometry"]
            lines = [geometry["coordinates"]] if geometry["type"] == "LineString" else geometry["coordinates"]
        except (KeyError, TypeError, ValueError):
            continue
        for line in lines:
            for a, b in zip(line, line[1:]):
                for index, point in enumerate(points):
                    distance = _distance_to_segment_m(
                        point["longitude"], point["latitude"], a, b,
                    )
                    current = nearest_by_point[index].get(elevation)
                    if current is None or distance < current:
                        nearest_by_point[index][elevation] = distance
    output: list[Optional[float]] = []
    for candidates in nearest_by_point:
        ordered = sorted(candidates.items(), key=lambda entry: entry[1])
        if not ordered or ordered[0][1] > 250:
            output.append(None)
        elif ordered[0][1] <= 0.5:
            output.append(float(ordered[0][0]))
        elif len(ordered) < 2 or ordered[1][1] > 250:
            output.append(None)
        else:
            z1, d1 = ordered[0]
            z2, d2 = ordered[1]
            output.append(float((z1 * d2 + z2 * d1) / (d1 + d2)))
    return output


@lru_cache(maxsize=4096)
def sample_dwer_2019_max(lon_key: float, lat_key: float) -> Optional[float]:
    west, south, east, north = DWER_EXTENT
    if not west <= lon_key <= east or not south <= lat_key <= north:
        return None
    delta = 0.001
    response = requests.get(
        DWER_IDENTIFY_URL,
        params={
            "geometry": f'{{"x":{lon_key},"y":{lat_key}}}',
            "geometryType": "esriGeometryPoint",
            "sr": "4326",
            "layers": "visible:74",
            "mapExtent": f"{lon_key-delta},{lat_key-delta},{lon_key+delta},{lat_key+delta}",
            "imageDisplay": "256,256,96",
            "tolerance": "1",
            "returnGeometry": "false",
            "f": "json",
        },
        timeout=8,
    )
    response.raise_for_status()
    results = response.json().get("results", [])
    for result in results:
        if result.get("layerId") != 74:
            continue
        for key, value in result.get("attributes", {}).items():
            if "pixel value" in key.lower():
                try:
                    elevation = float(value)
                except (TypeError, ValueError):
                    return None
                return elevation if math.isfinite(elevation) else None
    return None


def sample_groundwater(points: Sequence[dict[str, float]]) -> list[Optional[float]]:
    keys = [(round(item["longitude"], 5), round(item["latitude"], 5)) for item in points]
    with ThreadPoolExecutor(max_workers=12) as executor:
        return list(executor.map(lambda pair: sample_dwer_2019_max(*pair), keys))


def build_profile(
    points: Sequence[Sequence[float]],
    dem_filename: Optional[str] = None,
    dem_content: Optional[bytes] = None,
    assumed_epsg: Optional[int] = None,
) -> dict:
    sampled = sample_profile_locations(points)
    if (dem_filename is None) != (dem_content is None):
        raise ValueError("Provide both the user DEM filename and file content.")
    if dem_content is not None and dem_filename is not None:
        ground = sample_user_dem(dem_filename, dem_content, sampled, assumed_epsg)
        sources = ["user_dem" if value is not None else None for value in ground]
    else:
        ground = [None] * len(sampled)
        sources = [None] * len(sampled)
    if any(value is None for value in ground):
        contour_values = sample_dpird_contours(sampled)
        for index, value in enumerate(ground):
            if value is None and contour_values[index] is not None:
                ground[index] = contour_values[index]
                sources[index] = "dpird_contour_interpolation"
    groundwater = sample_groundwater(sampled)
    rows = [
        {
            "distance_m": item["distance_m"],
            "longitude": item["longitude"],
            "latitude": item["latitude"],
            "ground_surface_mAHD": ground_value,
            "groundwater_2019_max_mAHD": gw_value,
            "ground_surface_source": source,
        }
        for item, ground_value, gw_value, source in zip(sampled, ground, groundwater, sources)
    ]
    return {
        "samples": rows,
        "ground_surface_note": (
            "User DEM elevations retain the vertical datum supplied in the file. "
            "DPIRD 2 m contour interpolation is approximate and available only within its mapped coverage. "
            "No unverified elevation fallback is used outside these sources; unavailable samples are null."
        ),
        "groundwater_note": (
            "DWER-102 2019 maximum water-table values are returned only within the raster footprint."
        ),
        "outside_ground_surface_coverage": all(value is None for value in ground),
        "outside_groundwater_coverage": all(value is None for value in groundwater),
    }
