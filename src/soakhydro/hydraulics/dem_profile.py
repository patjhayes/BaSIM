"""Sample a browser-supplied DEM along a WGS84 polyline."""

from __future__ import annotations

import math
from pathlib import PurePath
from typing import Optional

import numpy as np
from pyproj import Geod, Transformer
from pyproj.exceptions import ProjError
from rasterio.errors import RasterioError
from rasterio.io import MemoryFile
from rasterio.windows import Window

from .dem_extractor import MAX_BYTES, _check_shape
from .dem_overlay import _read_dem
from .grid_crs import GridConfig, resolve_grid


def inspect_dem(filename: str, content: bytes) -> dict:
    if not content or len(content) > MAX_BYTES:
        raise ValueError("DEM must be nonempty and no larger than 5 MB.")
    suffix = PurePath(filename).suffix.lower()
    if suffix == ".asc":
        return {"detected_crs": None, "requires_selection": True}
    if suffix not in (".tif", ".tiff"):
        raise ValueError("Upload a GeoTIFF or ESRI ASCII grid.")
    try:
        with MemoryFile(content) as memory, memory.open(driver="GTiff") as src:
            _check_shape(src.height, src.width)
            if src.count != 1:
                raise ValueError("GeoTIFF must contain exactly one elevation band.")
            if src.crs is None:
                return {"detected_crs": None, "requires_selection": True}
            try:
                grid = resolve_grid(None, src.crs, None)
            except ValueError:
                return {"detected_crs": src.crs.to_string(), "requires_selection": True}
            return {"detected_crs": grid.name, "requires_selection": False}
    except RasterioError as exc:
        raise ValueError("Unable to read GeoTIFF raster.") from exc


def sample_profile(
    filename: str, content: bytes, points: list[tuple[float, float]],
    epsg: Optional[int], config: Optional[GridConfig], count: int,
) -> dict:
    if not content or len(content) > MAX_BYTES:
        raise ValueError("DEM must be nonempty and no larger than 5 MB.")
    if not 2 <= len(points) <= 100 or not 2 <= count <= 500:
        raise ValueError("Provide 2–100 profile vertices and request 2–500 samples.")
    if any(not (math.isfinite(lon) and math.isfinite(lat) and -180 <= lon <= 180 and -90 <= lat <= 90)
           for lon, lat in points):
        raise ValueError("Profile coordinates must be finite WGS84 longitude/latitude pairs.")
    geod = Geod(ellps="WGS84")
    segments = [geod.inv(*a, *b) for a, b in zip(points, points[1:])]
    lengths = [segment[2] for segment in segments]
    total = sum(lengths)
    if not 0 < total <= 10000:
        raise ValueError("Profile length must be greater than zero and at most 10 km.")
    locations = []
    for distance in np.linspace(0, total, count):
        remaining = float(distance)
        index = 0
        while index < len(lengths) - 1 and remaining > lengths[index]:
            remaining -= lengths[index]
            index += 1
        lon, lat, _ = geod.fwd(*points[index], segments[index][0], remaining)
        locations.append((float(distance), lon, lat))

    suffix = PurePath(filename).suffix.lower()
    if suffix == ".asc":
        array, valid, affine, grid = _read_dem(filename, content, epsg, config)
        reader = None
    elif suffix in (".tif", ".tiff"):
        array = valid = None
        reader = MemoryFile(content)
    else:
        raise ValueError("Upload a GeoTIFF or ESRI ASCII grid.")

    def collect(grid, affine, src=None):
        transformer = Transformer.from_crs(4326, grid.crs, always_xy=True, allow_ballpark=False)
        inverse = ~affine
        results = []
        for distance, lon, lat in locations:
            x, y = transformer.transform(lon, lat, errcheck=True)
            col_float, row_float = inverse * (x, y)
            row, col = math.floor(row_float), math.floor(col_float)
            height, width = (src.height, src.width) if src is not None else array.shape
            elevation = None
            if 0 <= row < height and 0 <= col < width:
                if src is not None:
                    pixel = src.read(1, window=Window(col, row, 1, 1), masked=True)
                    if not np.ma.getmaskarray(pixel)[0, 0] and np.isfinite(pixel.data[0, 0]):
                        elevation = float(pixel.data[0, 0])
                elif valid[row, col] and np.isfinite(array[row, col]):
                    elevation = float(array[row, col])
            results.append({"distance_m": distance, "longitude": lon, "latitude": lat,
                            "elevation_m": elevation})
        return {"samples": results, "length_m": total, "crs": grid.name,
                "vertical_datum": "as supplied by DEM; mAHD is not inferred"}

    try:
        if reader is None:
            return collect(grid, affine)
        with reader, reader.open(driver="GTiff") as src:
            _check_shape(src.height, src.width)
            if src.count != 1:
                raise ValueError("GeoTIFF must contain exactly one elevation band.")
            grid = resolve_grid(config, src.crs, epsg)
            return collect(grid, grid.affine(src.transform), src)
    except RasterioError as exc:
        raise ValueError("Unable to read GeoTIFF raster.") from exc
    except ProjError as exc:
        raise ValueError("Unable to transform profile coordinates to the DEM grid.") from exc
