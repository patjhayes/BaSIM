"""Synchronous GAH-3D clogging degradation analysis."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Optional

from pydantic import Field

from .common import (
    CatchmentInput,
    select_model_critical,
    summarise_timeseries,
    timeseries_to_dict,
)
from .geometry import BasinGeometryRequest
from .clogging_options import CloggingOptions
from .upstream_options import UpstreamStructureOptions
from ..external_hydrographs import hydrograph_result_from_external
from ..config import DEFAULT_DURATIONS_MIN
from ..hydraulics.routing import basin_storage_m3_at_depth, route_through_basin
from ..models.common import AEP, Coordinate, Project, ProjectSettings
from ..pipeline import DataRepository, run_full_pipeline


ProgressCallback = Callable[[dict[str, Any]], None]


class CloggingRequest(BasinGeometryRequest, CloggingOptions):
    project_name: Optional[str] = None
    scenario_name: Optional[str] = None
    latitude: float
    longitude: float
    catchments: list[CatchmentInput]
    design_aep_percent: float
    critical_duration_minutes: int
    critical_pattern_rank: int
    initial_moisture_deficit: float
    capillary_suction_head_m: float
    specific_yield: float
    mound_rise_alpha: float = Field(0.0, ge=0, le=1, allow_inf_nan=False)
    vertical_k_mm_per_hr: float
    horizontal_k_mm_per_hr: Optional[float] = None
    soil_moderation_factor: float = Field(0.5, gt=0)
    base_aquifer_level_m_ahd: float = 0.0
    basin_side_infil_enabled: bool = True
    clogging_years: int
    final_k_cl_m_per_day: float
    final_l_cl_m: float
    use_live_data: bool = False
    first_flush_calculation: bool = False
    climate_scenario: Optional[str] = None
    climate_epoch: Optional[int] = None
    external_hydrographs: list[dict[str, Any]] = Field(default_factory=list)
    upstream_structure: Optional[UpstreamStructureOptions] = None


def prepare_clogging_analysis(
    request: CloggingRequest, progress: Optional[ProgressCallback] = None
) -> dict[str, Any]:
    geometry = request.stage_geometry()
    length, width, slope, depth = request.routing_dimensions()
    max_capacity = (
        geometry.max_storage_m3 if geometry is not None else
        basin_storage_m3_at_depth(length, width, slope, depth)
    )
    if request.first_flush_calculation and (
        request.external_hydrographs or request.design_aep_percent != 63.2
        or request.critical_duration_minutes != 60 or request.critical_pattern_rank != 5
    ):
        raise ValueError("First-flush maintenance requires the generated 1 EY, 1-hour ensemble and median rank 5.")
    if request.external_hydrographs:
        return {
            "external_hydrographs": [
                (external, hydrograph_result_from_external(external, index))
                for index, external in enumerate(request.external_hydrographs)
            ],
            "initial_k": (request.basin_clogged_k_m_per_day if request.basin_use_clogged_layer
                          else request.vertical_k_mm_per_hr / 1000.0 / 3600.0 * 86400.0),
            "initial_l": request.basin_clogged_thickness_m if request.basin_use_clogged_layer else 0.001,
            "num_years": max(1, request.clogging_years),
            "max_capacity": max_capacity,
        }
    design_aep = AEP.from_percent(request.design_aep_percent)
    project = Project(
        coordinate=Coordinate(
            latitude=request.latitude,
            longitude=request.longitude,
        ),
        catchments=tuple(item.to_domain() for item in request.catchments),
        settings=ProjectSettings(
            ae_ps=(design_aep,),
            durations_minutes=(60,) if request.first_flush_calculation else DEFAULT_DURATIONS_MIN,
        ),
        additional_metadata={
            "project_name": request.project_name or "Clogging Assessment"
        },
    )
    report = run_full_pipeline(
        project=project,
        data_repo=DataRepository(
            use_live_data=request.use_live_data,
            allow_sample_fallback=not request.first_flush_calculation,
            first_flush=request.first_flush_calculation,
        ),
        aep_for_design=design_aep,
        pattern_rank=request.critical_pattern_rank,
        climate_scenario=request.climate_scenario,
        climate_epoch=request.climate_epoch,
        progress=progress,
    )
    if request.first_flush_calculation:
        ensemble = report.ensembles.get((design_aep, 60))
        if ensemble is None or {item.pattern_rank for item in ensemble.results} != set(range(1, 11)):
            raise ValueError("First-flush maintenance requires all 10 one-hour 1 EY temporal patterns and rainfall data.")
    return {
        "design_aep": design_aep,
        "report": report,
        "initial_k": (request.basin_clogged_k_m_per_day if request.basin_use_clogged_layer
                      else request.vertical_k_mm_per_hr / 1000.0 / 3600.0 * 86400.0),
        "initial_l": request.basin_clogged_thickness_m if request.basin_use_clogged_layer else 0.001,
        "num_years": max(1, request.clogging_years),
        "max_capacity": max_capacity,
    }


def route_clogging_year(
    request: CloggingRequest,
    setup: dict[str, Any],
    year: int,
    fraction: float,
) -> dict[str, Any]:
    length, width, slope, depth = request.routing_dimensions()
    geometry = request.stage_geometry()
    initial_k = setup["initial_k"]
    initial_l = setup["initial_l"]
    if initial_k > 0 and request.final_k_cl_m_per_day > 0:
        current_k = initial_k * (
            request.final_k_cl_m_per_day / initial_k
        ) ** fraction
    else:
        current_k = initial_k - (
            initial_k - request.final_k_cl_m_per_day
        ) * fraction
    current_l = initial_l + (request.final_l_cl_m - initial_l) * fraction

    if setup.get("external_hydrographs"):
        return _route_external_clogging_year(
            request, setup, year, current_k, current_l, fraction
        )

    routed_by_duration = {}
    for hydrograph_key, hydrograph in setup["report"].runoff_results.items():
        if hydrograph_key[0] != setup["design_aep"]:
            continue
        timeseries = route_through_basin(
            hydrograph=hydrograph,
            base_length_m=length,
            base_width_m=width,
            side_slope_ratio=slope,
            max_depth_m=depth,
            vertical_k_mm_per_hr=request.vertical_k_mm_per_hr,
            horizontal_k_mm_per_hr=request.horizontal_k_mm_per_hr,
            design_drain_time_hours=72.0,
            soil_moderation_factor=request.soil_moderation_factor,
            initial_moisture_deficit=request.initial_moisture_deficit,
            capillary_suction_head_m=request.capillary_suction_head_m,
            specific_yield=request.specific_yield,
            surface_level_m_ahd=request.surface_level_m_ahd,
            design_gwl_m_ahd=request.design_gwl_m_ahd,
            base_aquifer_level_m_ahd=request.base_aquifer_level_m_ahd,
            use_clogged_layer=request.basin_use_clogged_layer or fraction > 0.0,
            clogged_k_m_per_day=current_k,
            clogged_thickness_m=current_l,
            basin_side_infil_enabled=request.basin_side_infil_enabled,
            hydraulic_structures=None,
            geometry=geometry,
            clogging_mode=request.clogging_mode,
            batter_clogged_k_m_per_day=request.batter_clogged_k_m_per_day,
            batter_clogged_thickness_m=request.batter_clogged_thickness_m,
            initial_depth_m=request.initial_depth_m,
            mound_rise_alpha=request.mound_rise_alpha,
            upstream_structure=request.upstream_structure,
        )
        peak_depth = max(timeseries.depth_m) if timeseries.depth_m else 0.0
        routed_by_duration.setdefault(hydrograph.duration_minutes, []).append(
            (peak_depth, hydrograph, timeseries)
        )

    (
        depth_result,
        depth_timeseries,
        drawdown_result,
        drawdown_timeseries,
    ) = select_model_critical(routed_by_duration, request.critical_pattern_rank)

    peak_depth = 0.0
    drain_time_hours = 0.0
    spilled = False
    depth_summary = None
    drawdown_summary = None
    timeseries_result = None
    drawdown_timeseries_result = None
    if (
        depth_result is not None
        and depth_timeseries is not None
        and drawdown_result is not None
        and drawdown_timeseries is not None
    ):
        depth_summary = summarise_timeseries(
            depth_timeseries,
            len(depth_result.discharge_cms) * depth_result.timestep_minutes,
            depth_result.duration_minutes,
            depth_result.pattern_rank,
            setup["max_capacity"],
        )
        drawdown_summary = summarise_timeseries(
            drawdown_timeseries,
            len(drawdown_result.discharge_cms) * drawdown_result.timestep_minutes,
            drawdown_result.duration_minutes,
            drawdown_result.pattern_rank,
            setup["max_capacity"],
        )
        peak_depth = depth_summary["peak_depth_m"]
        drain_time_hours = drawdown_summary["drain_time_hours"]
        spilled = depth_summary["spilled"]
        timeseries_result = timeseries_to_dict(depth_timeseries)
        drawdown_timeseries_result = timeseries_to_dict(drawdown_timeseries)

    return {
        "year": year,
        "k_cl_m_per_day": current_k,
        "l_cl_m": current_l,
        "peak_depth_m": peak_depth,
        "drain_time_hours": drain_time_hours,
        "spilled": spilled,
        "depth_summary": depth_summary,
        "drawdown_summary": drawdown_summary,
        "timeseries": timeseries_result,
        "timeseries_drawdown": drawdown_timeseries_result,
    }


def _route_external_clogging_year(
    request: CloggingRequest,
    setup: dict[str, Any],
    year: int,
    current_k: float,
    current_l: float,
    fraction: float,
) -> dict[str, Any]:
    routed = []
    length, width, slope, depth = request.routing_dimensions()
    geometry = request.stage_geometry()
    for external, hydrograph in setup["external_hydrographs"]:
        timeseries = route_through_basin(
            hydrograph=hydrograph,
            base_length_m=length,
            base_width_m=width,
            side_slope_ratio=slope,
            max_depth_m=depth,
            vertical_k_mm_per_hr=request.vertical_k_mm_per_hr,
            horizontal_k_mm_per_hr=request.horizontal_k_mm_per_hr,
            design_drain_time_hours=72.0,
            soil_moderation_factor=request.soil_moderation_factor,
            initial_moisture_deficit=request.initial_moisture_deficit,
            capillary_suction_head_m=request.capillary_suction_head_m,
            specific_yield=request.specific_yield,
            surface_level_m_ahd=request.surface_level_m_ahd,
            design_gwl_m_ahd=request.design_gwl_m_ahd,
            base_aquifer_level_m_ahd=request.base_aquifer_level_m_ahd,
            use_clogged_layer=request.basin_use_clogged_layer or fraction > 0.0,
            clogged_k_m_per_day=current_k,
            clogged_thickness_m=current_l,
            basin_side_infil_enabled=request.basin_side_infil_enabled,
            hydraulic_structures=None,
            geometry=geometry,
            clogging_mode=request.clogging_mode,
            batter_clogged_k_m_per_day=request.batter_clogged_k_m_per_day,
            batter_clogged_thickness_m=request.batter_clogged_thickness_m,
            initial_depth_m=request.initial_depth_m,
            mound_rise_alpha=request.mound_rise_alpha,
            upstream_structure=request.upstream_structure,
        )
        routed.append((external, hydrograph, timeseries))

    def summary(item: tuple[dict[str, Any], Any, Any]) -> dict[str, Any]:
        external, hydrograph, timeseries = item
        result = summarise_timeseries(
            timeseries,
            len(hydrograph.discharge_cms) * hydrograph.timestep_minutes,
            hydrograph.duration_minutes,
            hydrograph.pattern_rank,
            setup["max_capacity"],
        )
        result["source_filename"] = external["filename"]
        return result

    depth_event = max(routed, key=lambda item: max(item[2].depth_m))
    drawdown_event = max(routed, key=lambda item: summary(item)["drain_time_hours"])
    depth_summary = summary(depth_event)
    drawdown_summary = summary(drawdown_event)
    return {
        "year": year,
        "k_cl_m_per_day": current_k,
        "l_cl_m": current_l,
        "peak_depth_m": depth_summary["peak_depth_m"],
        "drain_time_hours": drawdown_summary["drain_time_hours"],
        "spilled": depth_summary["spilled"],
        "depth_summary": depth_summary,
        "drawdown_summary": drawdown_summary,
        "timeseries": timeseries_to_dict(depth_event[2]),
        "timeseries_drawdown": timeseries_to_dict(drawdown_event[2]),
        "source_filename": depth_event[0]["filename"],
    }


def run_clogging_analysis(
    payload: CloggingRequest | dict[str, Any],
    progress: Optional[ProgressCallback] = None,
) -> dict[str, Any]:
    request = (
        payload
        if isinstance(payload, CloggingRequest)
        else CloggingRequest.model_validate(payload)
    )
    if progress is not None:
        progress(
            {
                "phase": "setup",
                "message": "Fetching rainfall data and running hydrology…",
            }
        )
    setup = prepare_clogging_analysis(request, progress=progress)
    total_steps = setup["num_years"] + 1
    timeline = []
    for year in range(total_steps):
        fraction = (
            1.0
            if setup["num_years"] == 0
            else year / float(setup["num_years"])
        )
        if progress is not None:
            progress(
                {
                    "phase": "routing",
                    "step": year,
                    "total": total_steps,
                    "year": year,
                }
            )
        year_result = route_clogging_year(request, setup, year, fraction)
        timeline.append(year_result)
        if progress is not None:
            progress(
                {
                    "phase": "routing",
                    "step": year + 1,
                    "total": total_steps,
                    "year": year,
                    "done": True,
                }
            )
    result = {"timeline": timeline}
    if request.project_name:
        result["project_name"] = request.project_name
    if request.scenario_name:
        result["scenario_name"] = request.scenario_name
    return result