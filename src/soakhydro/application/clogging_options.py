"""Shared design and maintenance clogging inputs."""

from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator


class CloggingOptions(BaseModel):
    basin_use_clogged_layer: bool = False
    basin_clogged_k_m_per_day: Optional[float] = Field(None, gt=0, allow_inf_nan=False)
    basin_clogged_thickness_m: Optional[float] = Field(None, gt=0, allow_inf_nan=False)
    clogging_mode: Literal["uniform", "base_only", "separate"] = "uniform"
    batter_clogged_k_m_per_day: Optional[float] = Field(None, gt=0, allow_inf_nan=False)
    batter_clogged_thickness_m: Optional[float] = Field(None, gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_clogging_options(self) -> "CloggingOptions":
        if self.basin_use_clogged_layer and (
            self.basin_clogged_k_m_per_day is None
            or self.basin_clogged_thickness_m is None
        ):
            raise ValueError("An active base clogging layer requires conductivity and thickness.")
        if self.clogging_mode == "separate" and (
            self.batter_clogged_k_m_per_day is None
            or self.batter_clogged_thickness_m is None
        ):
            raise ValueError("Separate batter clogging requires conductivity and thickness.")
        return self
