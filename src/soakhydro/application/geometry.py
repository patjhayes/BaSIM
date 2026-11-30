"""Shared request validation for basin geometry."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator

from ..hydraulics.basin_geometry import StageStorageGeometry, StageStoragePoint


class StageStorageRow(BaseModel):
    elevation_m_ahd: float
    area_m2: float
    volume_m3: Optional[float] = None
    wetted_area_m2: Optional[float] = None


class BasinGeometryRequest(BaseModel):
    geometry_mode: Literal["trapezoidal", "stage_storage"] = "trapezoidal"
    stage_storage: list[StageStorageRow] = Field(default_factory=list, max_length=1000)
    aspect_ratio: float = Field(1.5, gt=0)
    effective_floor_m_ahd: Optional[float] = None
    hantush_area_m2: Optional[float] = Field(None, gt=0, allow_inf_nan=False)
    basin_base_length_m: Optional[float] = Field(None, gt=0)
    basin_base_width_m: Optional[float] = Field(None, gt=0)
    basin_side_slope_ratio: Optional[float] = Field(None, gt=0)
    basin_max_depth_m: Optional[float] = Field(None, gt=0)
    surface_level_m_ahd: float = Field(10.0, allow_inf_nan=False)
    design_gwl_m_ahd: float = Field(7.0, allow_inf_nan=False)
    initial_depth_m: float = Field(0.0, ge=0, allow_inf_nan=False)

    def stage_geometry(self) -> Optional[StageStorageGeometry]:
        if self.geometry_mode == "trapezoidal":
            return None
        return StageStorageGeometry(
            [StageStoragePoint(**row.model_dump()) for row in self.stage_storage],
            self.aspect_ratio,
            self.effective_floor_m_ahd,
            self.hantush_area_m2,
        )

    def routing_dimensions(self) -> tuple[float, float, float, float]:
        geometry = self.stage_geometry()
        if geometry is not None:
            return geometry.length_m, geometry.width_m, 0.0, geometry.max_depth_m
        if (self.basin_base_length_m is None or self.basin_base_width_m is None
                or self.basin_side_slope_ratio is None or self.basin_max_depth_m is None):
            raise ValueError("Trapezoidal basin dimensions are required.")
        return (self.basin_base_length_m, self.basin_base_width_m,
                self.basin_side_slope_ratio, self.basin_max_depth_m)

    @model_validator(mode="after")
    def validate_geometry(self) -> "BasinGeometryRequest":
        geometry = self.stage_geometry()
        if geometry is None:
            required = (
                "basin_base_length_m", "basin_base_width_m",
                "basin_side_slope_ratio", "basin_max_depth_m",
            )
            missing = [name for name in required if getattr(self, name) is None]
            if missing:
                raise ValueError(f"Missing basin inputs: {', '.join(missing)}")
            invert = self.surface_level_m_ahd
            max_depth = self.basin_max_depth_m
        else:
            invert = geometry.invert_m_ahd
            max_depth = geometry.max_depth_m
        if max_depth is None:
            raise ValueError("Basin maximum depth is required.")
        if self.initial_depth_m > max_depth:
            raise ValueError("Initial water depth must not exceed the basin maximum depth.")
        if self.design_gwl_m_ahd >= invert + max_depth:
            raise ValueError("Design groundwater level must be below the basin crest.")
        return self


def geometry_result(geometry: StageStorageGeometry) -> dict:
    return {
        "geometry_mode": "stage_storage",
        "base_length_m": geometry.length_m,
        "base_width_m": geometry.width_m,
        "side_slope_ratio": None,
        "max_depth_m": geometry.max_depth_m,
        "invert_m_ahd": geometry.invert_m_ahd,
        "crest_m_ahd": geometry.invert_m_ahd + geometry.max_depth_m,
        "effective_floor_m_ahd": geometry.effective_floor_m_ahd,
        "aspect_ratio": geometry.aspect_ratio,
        "hantush_area_m2": geometry.hantush_area_m2,
        "max_storage_m3": geometry.max_storage_m3,
        "stage_storage": [
            {
                "elevation_m_ahd": float(z),
                "area_m2": float(area),
                "volume_m3": float(volume),
                "wetted_area_m2": float(wet),
            }
            for z, area, volume, wet in zip(
                geometry.elevations, geometry.areas, geometry.volumes, geometry.wetted_areas
            )
        ],
    }
