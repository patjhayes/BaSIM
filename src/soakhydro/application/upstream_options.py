"""Request schema for the optional coupled upstream hydraulic structure."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator


class UpstreamPitOptions(BaseModel):
    invert_level_m_ahd: float
    grate_level_m_ahd: float
    inlet_count: int = Field(1, ge=1)
    grate_type: Literal["grated", "combination", "side_entry", "kerb_inlet", "custom"] = "grated"
    junction_loss_coefficient: Optional[float] = Field(None, ge=0)
    sag_area_m2: float = Field(10.0, ge=0)
    storage_mode: Literal["dynamic", "quasi_steady"] = "dynamic"


class UpstreamPipeOptions(BaseModel):
    diameter_mm: float = Field(gt=0)
    length_m: float = Field(gt=0)
    upstream_invert_m_ahd: Optional[float] = None
    downstream_invert_m_ahd: Optional[float] = None
    slope: Optional[float] = None
    roughness_model: Literal["manning", "colebrook_white"] = "manning"
    manning_n: float = Field(0.013, gt=0)
    colebrook_ks_mm: float = Field(0.6, ge=0)
    allow_reverse_flow: bool = True


class UpstreamHeadwallOptions(BaseModel):
    configuration: Literal[
        "square_edge_headwall",
        "grooved_end_headwall",
        "grooved_end_projecting",
        "projecting_from_fill",
        "mitered_to_fill_slope",
        "bevelled_1_to_1",
        "bevelled_1.5_to_1",
        "wingwalls_flared_30_75",
        "wingwalls_flared_18_33.7",
        "wingwalls_parallel_0",
    ] = "square_edge_headwall"
    entrance_loss_coefficient: Optional[float] = Field(None, ge=0)
    exit_loss_coefficient: Optional[float] = Field(None, ge=0)


class UpstreamWeirOptions(BaseModel):
    crest_level_m_ahd: float
    discharge_coefficient: float = Field(1.7, gt=0)
    reference_top_width_m: float = Field(20.0, gt=0)
    reference_depth_m: float = Field(0.3, gt=0)
    submergence_model: Literal["villemonte"] = "villemonte"


class UpstreamStructureOptions(BaseModel):
    enabled: bool = False
    pit: Optional[UpstreamPitOptions] = None
    pipe: Optional[UpstreamPipeOptions] = None
    headwall: UpstreamHeadwallOptions = Field(default_factory=UpstreamHeadwallOptions)
    overflow_weir: Optional[UpstreamWeirOptions] = None

    @model_validator(mode="after")
    def validate_enabled(self) -> "UpstreamStructureOptions":
        if not self.enabled:
            return self
        if self.pit is None or self.pipe is None or self.overflow_weir is None:
            raise ValueError("Enabled upstream_structure requires pit, pipe and overflow_weir.")
        if self.pit.grate_level_m_ahd <= self.pit.invert_level_m_ahd:
            raise ValueError("Pit grate level must be above the pit invert.")
        if self.pipe.upstream_invert_m_ahd is None:
            self.pipe.upstream_invert_m_ahd = self.pit.invert_level_m_ahd
        if self.pipe.downstream_invert_m_ahd is None and self.pipe.slope is None:
            raise ValueError("Pipe downstream invert or slope is required.")
        return self
