"""Resolve WA project grids and local origins without losing datum information."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field
from pyproj import CRS as PyCRS, Transformer
from pyproj.crs import ProjectedCRS
from pyproj.crs.coordinate_operation import TransverseMercatorConversion
from pyproj.exceptions import ProjError
from rasterio.crs import CRS
from rasterio.errors import RasterioError
from rasterio.transform import Affine
from rasterio.warp import transform_bounds


# EPSG definitions reproduce Landgate's published project-grid parameters.
PROJECT_GRIDS = {
    "PCG2020": (8031, 165), "PCG94": (10464, 165),
    "BCG2020": (8016, 250), "BCG94": (10451, 250),
    "ALB2020": (8013, 190), "ALB94": (10448, 190),
    "GCG2020": (8023, 195), "GCG94": (10456, 195),
}
DATUMS = {"GDA2020": 7844, "GDA94": 4283, "AGD84": 4203, "WGS84": 4326}


class LocalAnchor(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    easting: float
    northing: float
    longitude: float = Field(ge=-180, le=180)
    latitude: float = Field(ge=-90, le=90)
    rotation_deg: float = Field(default=0, ge=-180, le=180)


class GridConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    mode: Literal["standard", "preset", "custom"]
    epsg: Optional[int] = None
    preset: Optional[str] = None
    datum: Optional[Literal["GDA2020", "GDA94", "AGD84", "WGS84"]] = None
    central_meridian: Optional[str | float] = None
    scale_factor: Optional[float] = Field(default=None, gt=0)
    false_easting: Optional[float] = None
    false_northing: Optional[float] = None
    anchor: Optional[LocalAnchor] = None


def parse_meridian(value: str | float) -> float:
    text = str(value).strip().upper()
    direction = text[-1:] if text[-1:] in ("E", "W") else ""
    if direction:
        text = text[:-1]
    text = re.sub(r"""[°'′"″:DMS]""", " ", text).strip()
    if not re.fullmatch(r"[+-]?\d+(?:\.\d+)?(?:\s+\d+(?:\.\d+)?){0,2}", text):
        raise ValueError("Central meridian must be decimal degrees or degrees, minutes and seconds.")
    parts = [float(part) for part in text.split()]
    degrees = parts[0]
    minutes = parts[1] if len(parts) > 1 else 0
    seconds = parts[2] if len(parts) > 2 else 0
    if minutes >= 60 or seconds >= 60 or (degrees < 0 and direction == "E"):
        raise ValueError("Invalid central meridian.")
    result = abs(degrees) + minutes / 60 + seconds / 3600
    if degrees < 0 or direction == "W":
        result = -result
    if not math.isfinite(result) or not -180 <= result <= 180:
        raise ValueError("Central meridian must be between -180 and 180 degrees.")
    return result


@dataclass(frozen=True)
class ResolvedGrid:
    crs: PyCRS
    name: str
    anchor: Optional[LocalAnchor] = None
    height_limit_m: Optional[float] = None

    def rasterio_crs(self) -> CRS:
        return CRS.from_wkt(self.crs.to_wkt())

    def affine(self, source: Affine) -> Affine:
        if self.anchor is None:
            result = source
        else:
            try:
                transform = Transformer.from_crs(4326, self.crs, always_xy=True, allow_ballpark=False)
                x, y = transform.transform(self.anchor.longitude, self.anchor.latitude, errcheck=True)
            except ProjError as exc:
                raise ValueError("Cannot transform the local anchor into the selected datum and grid.") from exc
            result = (Affine.translation(x, y) * Affine.rotation(self.anchor.rotation_deg)
                      * Affine.translation(-self.anchor.easting, -self.anchor.northing) * source)
        if not all(math.isfinite(value) for value in tuple(result)[:6]) or abs(result.determinant) <= 1e-12:
            raise ValueError("DEM grid transform must be finite and have nonzero cell area.")
        return result

    def geographic_bounds(self, affine: Affine, width: int, height: int) -> tuple[float, float, float, float]:
        corners = [affine * (col, row) for col in (0, width) for row in (0, height)]
        left, right = min(p[0] for p in corners), max(p[0] for p in corners)
        bottom, top = min(p[1] for p in corners), max(p[1] for p in corners)
        try:
            west, south, east, north = transform_bounds(
                self.rasterio_crs(), CRS.from_epsg(4326), left, bottom, right, top, densify_pts=21,
            )
        except RasterioError as exc:
            raise ValueError("Unable to transform DEM bounds to WGS84.") from exc
        if not all(math.isfinite(x) for x in (west, south, east, north)) or west >= east or south >= north:
            raise ValueError("DEM has invalid geographic bounds.")
        return west, south, east, north

    def metadata(self, bounds: tuple[float, float, float, float], max_elevation: float) -> dict:
        operation = self.crs.coordinate_operation
        scale = next((p.value for p in operation.params
                      if "scale factor" in p.name.lower()), None) if operation else None
        warnings = []
        area = self.crs.area_of_use
        west, south, east, north = bounds
        if area and (west < area.west or east > area.east or south < area.south or north > area.north):
            warnings.append("DEM bounds extend outside the CRS's approximate area of use.")
        if self.height_limit_m is not None and max_elevation > self.height_limit_m:
            warnings.append(
                f"DEM elevation exceeds this project grid's {self.height_limit_m:g} m AHD height limit; "
                "verify the vertical datum and Landgate extent/height limits."
            )
        if self.crs.geodetic_crs and self.crs.geodetic_crs.to_epsg() == 4203:
            warnings.append("AGD84 transformations may be approximate if official transformation grids are unavailable; verify survey control.")
        if self.anchor is not None:
            warnings.append("Local-anchor placement assumes the supplied rotation and unit scale; verify against independent survey control.")
        return {
            "name": self.name, "datum": self.crs.geodetic_crs.name if self.crs.geodetic_crs else "Unknown",
            "scale_factor": scale, "height_limit_m_ahd": self.height_limit_m,
            "warnings": warnings,
        }


def resolve_grid(config: Optional[GridConfig], embedded: Optional[CRS], epsg: Optional[int]) -> ResolvedGrid:
    try:
        height_limit = None
        anchor = None
        if config is None:
            if embedded is not None:
                crs = PyCRS.from_wkt(embedded.to_wkt())
            elif epsg is not None:
                crs = PyCRS.from_epsg(epsg)
            else:
                raise ValueError("DEM has no embedded CRS. Select the coordinate system used by this file.")
            name = crs.name
            for grid_name, (code, limit) in PROJECT_GRIDS.items():
                if crs.to_epsg() == code:
                    name, height_limit = grid_name, limit
                    break
        elif config.mode == "standard":
            if config.anchor is not None:
                raise ValueError("A local anchor requires a custom TM grid.")
            if config.epsg not in (7850, 28350, 4326):
                raise ValueError("Select a supported standard WA grid.")
            crs = PyCRS.from_epsg(config.epsg)
            name = crs.name
        elif config.mode == "preset":
            if config.anchor is not None:
                raise ValueError("A local anchor requires a custom TM grid.")
            if config.preset not in PROJECT_GRIDS:
                raise ValueError("Select a supported Landgate project grid.")
            code, height_limit = PROJECT_GRIDS[config.preset]
            crs = PyCRS.from_epsg(code)
            name = config.preset
        else:
            if (config.datum is None or config.central_meridian is None or config.scale_factor is None
                    or config.false_easting is None or config.false_northing is None):
                raise ValueError("Custom TM requires datum, central meridian, scale factor, false easting and false northing.")
            conversion = TransverseMercatorConversion(
                latitude_natural_origin=0,
                longitude_natural_origin=parse_meridian(config.central_meridian),
                scale_factor_natural_origin=config.scale_factor,
                false_easting=config.false_easting,
                false_northing=config.false_northing,
            )
            crs = ProjectedCRS(name=f"Custom TM ({config.datum})",
                               geodetic_crs=PyCRS.from_epsg(DATUMS[config.datum]),
                               conversion=conversion)
            name = crs.name
            anchor = config.anchor
        Transformer.from_crs(crs, 4326, always_xy=True, allow_ballpark=False)
        return ResolvedGrid(crs, name, anchor, height_limit)
    except ProjError as exc:
        raise ValueError("DEM CRS is invalid or cannot be transformed to WGS84; specify its grid.") from exc
