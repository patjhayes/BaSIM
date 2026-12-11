"""Synchronous GAH-3D basin design analysis."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Optional

from pydantic import BaseModel, Field

from .common import (
    CatchmentInput,
    select_model_critical,
    summarise_timeseries,
    timeseries_to_dict,
)
from .geometry import BasinGeometryRequest, geometry_result
from .clogging_options import CloggingOptions
from .upstream_options import UpstreamStructureOptions
from ..climate_change import apply_climate_change_factors
from ..external_hydrographs import hydrograph_result_from_external
from ..hydraulics.routing import basin_storage_m3_at_depth, route_through_basin
from ..models.common import AEP, Coordinate, Project, ProjectSettings
from ..models.results import HydrographResult, SoakwellTimeSeries
from ..pipeline import DataRepository, run_full_pipeline


GAH3D_MODEL_KEY = "green_ampt_hantush"
GAH3D_MODEL_LABEL = "Green-Ampt/Hantush"
ProgressCallback = Callable[[dict[str, Any]], None]


class HydraulicStructureInput(BaseModel):
    type: str
    name: str = ""
    weir_crest_level_m_ahd: Optional[float] = None
    weir_length_m: Optional[float] = Field(None, gt=0)
    weir_lining: Optional[str] = "concrete"
    culvert_material: Optional[str] = None
    culvert_diameter_mm: Optional[int] = Field(None, gt=0)
    culvert_width_mm: Optional[int] = Field(None, gt=0)
    culvert_height_mm: Optional[int] = Field(None, gt=0)
    culvert_invert_level_m_ahd: Optional[float] = None
    culvert_length_m: Optional[float] = Field(10.0, gt=0)
    culvert_slope: Optional[float] = Field(0.0, ge=0)
    culvert_count: int = Field(1, ge=1)
    pit_inlet_level_m_ahd: Optional[float] = None
    pit_length_m: Optional[float] = Field(None, gt=0)
    pit_width_m: Optional[float] = Field(None, gt=0)
    pit_opening_ratio: Optional[float] = Field(0.5, gt=0, le=1)


class DesignRequest(BasinGeometryRequest, CloggingOptions):
    project_name: Optional[str] = None
    scenario_name: Optional[str] = None
    latitude: float = Field(-31.95, ge=-44.0, le=-10.0)
    longitude: float = Field(115.86, ge=112.0, le=154.0)
    catchments: list[CatchmentInput] = Field(
        default_factory=lambda: [CatchmentInput()]
    )
    aep_percentages: list[float] = Field(default_factory=lambda: [10.0, 5.0])
    durations_minutes: list[int] = Field(default_factory=lambda: [30, 60])
    vertical_k_mm_per_hr: float = Field(50.0, gt=0)
    horizontal_k_mm_per_hr: Optional[float] = Field(None, gt=0)
    design_drain_time_hours: float = Field(24.0, gt=0)
    soil_moderation_factor: float = Field(0.5, gt=0)
    base_aquifer_level_m_ahd: float = 0.0
    pattern_rank: int = Field(5, ge=1, le=10)
    first_flush_calculation: bool = False
    design_aep_percent: Optional[float] = Field(None, gt=0)
    initial_moisture_deficit: Optional[float] = Field(None, gt=0, le=0.5)
    capillary_suction_head_m: Optional[float] = Field(None, ge=0)
    specific_yield: Optional[float] = Field(None, ge=0)
    mound_rise_alpha: float = Field(0.0, ge=0, le=1, allow_inf_nan=False)
    basin_side_infil_enabled: bool = True
    use_live_data: bool = False
    hydraulic_structures: list[HydraulicStructureInput] = Field(default_factory=list)
    upstream_structure: Optional[UpstreamStructureOptions] = None
    climate_scenario: Optional[str] = None
    climate_epoch: Optional[int] = Field(None, ge=2030, le=2100)
    external_hydrographs: list[dict[str, Any]] = Field(default_factory=list)


def _validate_request(request: DesignRequest) -> None:
    if request.basin_use_clogged_layer and (
        request.basin_clogged_k_m_per_day is None
        or request.basin_clogged_thickness_m is None
    ):
        raise ValueError(
            "When basin_use_clogged_layer is true, basin_clogged_k_m_per_day "
            "and basin_clogged_thickness_m are required."
        )
    if (
        request.climate_scenario
        and request.climate_scenario.lower() not in ("historical", "none")
        and request.climate_epoch is None
    ):
        raise ValueError("climate_epoch is required when climate_scenario is set.")
    if len(request.external_hydrographs) > 20:
        raise ValueError("A maximum of 20 external hydrographs may be submitted.")
    if request.first_flush_calculation and request.external_hydrographs:
        raise ValueError("First flush calculation requires generated ARR rainfall, not uploaded hydrographs.")


def _emit(progress: Optional[ProgressCallback], event: dict[str, Any]) -> None:
    if progress is not None:
        progress(event)


def _water_balance_series(hydrograph: HydrographResult, series: SoakwellTimeSeries) -> dict[str, Any]:
    """Return interval-average flows and boundary storage for one routed event."""
    initial_sample = series.initial_storage_m3 > 0
    offset = 1 if initial_sample else 0
    timestep = series.timestep_minutes
    seconds = timestep * 60.0
    count = len(series.storage_volume_m3) - offset
    previous_infiltration = 0.0
    infiltration = []
    for cumulative in series.cumulative_infiltration_m3[offset:]:
        infiltration.append((cumulative - previous_infiltration) / seconds)
        previous_infiltration = cumulative
    return {
        "time_minutes": [index * timestep for index in range(count + 1)],
        "storage_m3": [series.initial_storage_m3, *series.storage_volume_m3[offset:]],
        "inflow_cms": [
            hydrograph.discharge_cms[index] if index < len(hydrograph.discharge_cms) else 0.0
            for index in range(count)
        ],
        "infiltration_cms": infiltration,
        "structure_outflow_cms": [
            volume / seconds for volume in series.structure_outflow_m3[offset:]
        ],
    }


def run_design_analysis(
    payload: DesignRequest | dict[str, Any],
    progress: Optional[ProgressCallback] = None,
) -> dict[str, Any]:
    request = (
        payload if isinstance(payload, DesignRequest) else DesignRequest.model_validate(payload)
    )
    _validate_request(request)
    if request.external_hydrographs:
        return _run_external_design(request, progress)
    if request.first_flush_calculation:
        request = request.model_copy(update={
            "aep_percentages": [63.2], "design_aep_percent": 63.2,
            "durations_minutes": [60], "pattern_rank": 5,
        })

    geometry = request.stage_geometry()
    design_aep_percent = request.design_aep_percent or min(request.aep_percentages)
    design_aep = AEP.from_percent(design_aep_percent)
    aep_percentages = set(request.aep_percentages)
    aep_percentages.add(design_aep_percent)
    ae_ps = tuple(
        AEP.from_percent(value) for value in sorted(aep_percentages, reverse=True)
    )

    project = Project(
        coordinate=Coordinate(
            latitude=request.latitude,
            longitude=request.longitude,
        ),
        catchments=tuple(item.to_domain() for item in request.catchments),
        settings=ProjectSettings(
            ae_ps=ae_ps,
            durations_minutes=tuple(request.durations_minutes),
        ),
        additional_metadata={
            "project_name": request.project_name or "GAH-3D Basin Engine"
        },
    )
    data_repo = DataRepository(
        use_live_data=request.use_live_data,
        allow_sample_fallback=not request.first_flush_calculation,
        first_flush=request.first_flush_calculation,
    )
    report = run_full_pipeline(
        project=project,
        data_repo=data_repo,
        aep_for_design=design_aep,
        pattern_rank=request.pattern_rank,
        climate_scenario=request.climate_scenario,
        climate_epoch=request.climate_epoch,
        progress=progress,
    )

    # Design rainfall depths and ARR temporal pattern metadata actually used,
    # for inclusion in the generated report (re-fetched from the same cached
    # DataRepository response, so this is cheap and consistent with `report`).
    design_rainfalls_used: list[dict[str, Any]] = []
    temporal_patterns_used: list[dict[str, Any]] = []
    try:
        baseline_rainfalls = data_repo.fetch_design_rainfalls(project)
        adjusted_rainfalls = apply_climate_change_factors(
            baseline_rainfalls,
            request.climate_scenario,
            request.climate_epoch,
            arr_client=data_repo.arr_client if data_repo.use_live_data else None,
            coordinate=project.coordinate,
        )
        design_rainfalls_used = sorted(
            (
                {
                    "aep": item.aep.to_label(),
                    "duration_minutes": item.duration_minutes,
                    "depth_mm": round(item.depth_mm, 2),
                    "intensity_mm_per_hr": round(item.intensity_mm_per_hr, 2),
                }
                for item in adjusted_rainfalls
            ),
            key=lambda row: (row["aep"], row["duration_minutes"]),
        )
        patterns_map = data_repo.fetch_temporal_patterns(project)
        for (aep, duration), patterns_for_key in patterns_map.items():
            for item in patterns_for_key:
                temporal_patterns_used.append(
                    {
                        "aep": aep.to_label(),
                        "duration_minutes": duration,
                        "pattern_rank": item.pattern_rank,
                        "event_id": item.metadata.get("event_id", "-"),
                        "region": item.metadata.get("region", "-"),
                        "source_aep_percent": item.metadata.get("source_aep_percent"),
                    }
                )
        temporal_patterns_used.sort(
            key=lambda row: (row["aep"], row["duration_minutes"], row["pattern_rank"])
        )
    except Exception:  # noqa: BLE001
        # Reporting-only data; never fail the analysis if this can't be rebuilt.
        design_rainfalls_used = []
        temporal_patterns_used = []

    runoff_table = [
        {
            "aep": result.aep.to_label(),
            "duration_minutes": result.duration_minutes,
            "pattern_rank": result.pattern_rank,
            "peak_discharge_cms": round(result.peak_discharge_cms, 6),
            "runoff_volume_m3": round(result.runoff_volume_m3, 3),
            "time_to_peak_minutes": round(result.time_to_peak_minutes, 1),
        }
        for result in sorted(
            report.runoff_results.values(),
            key=lambda item: (item.aep.value, item.duration_minutes, item.pattern_rank),
        )
    ]

    patterns_to_route = [
        result
        for (result_aep, _), ensemble in report.ensembles.items()
        if result_aep == design_aep and ensemble.results
        for result in ensemble.results
    ]
    if request.first_flush_calculation and (
        len(patterns_to_route) != 10
        or {item.pattern_rank for item in patterns_to_route} != set(range(1, 11))
    ):
        raise ValueError("First flush calculation requires all 10 one-hour 1 EY temporal patterns and rainfall data.")
    routed_by_duration = {}
    total_patterns = len(patterns_to_route)
    for index, hydrograph in enumerate(patterns_to_route):
        storm_label = (
            f"{design_aep.to_label()} {hydrograph.duration_minutes} min "
            f"- pattern {hydrograph.pattern_rank}"
        )
        _emit(
            progress,
            {
                "phase": "routing",
                "step": index,
                "total": total_patterns,
                "storm": storm_label,
            },
        )
        timeseries = route_through_basin(
            hydrograph=hydrograph,
            base_length_m=request.basin_base_length_m or 1.0,
            base_width_m=request.basin_base_width_m or 1.0,
            side_slope_ratio=request.basin_side_slope_ratio or 3.0,
            max_depth_m=request.basin_max_depth_m or 1.0,
            vertical_k_mm_per_hr=request.vertical_k_mm_per_hr,
            horizontal_k_mm_per_hr=request.horizontal_k_mm_per_hr,
            design_drain_time_hours=request.design_drain_time_hours,
            soil_moderation_factor=request.soil_moderation_factor,
            initial_moisture_deficit=request.initial_moisture_deficit or 0.2,
            capillary_suction_head_m=request.capillary_suction_head_m or 0.15,
            specific_yield=max(request.specific_yield or 0.25, 0.01),
            surface_level_m_ahd=request.surface_level_m_ahd,
            design_gwl_m_ahd=request.design_gwl_m_ahd,
            base_aquifer_level_m_ahd=request.base_aquifer_level_m_ahd,
            use_clogged_layer=request.basin_use_clogged_layer,
            clogged_k_m_per_day=request.basin_clogged_k_m_per_day,
            clogged_thickness_m=request.basin_clogged_thickness_m,
            basin_side_infil_enabled=request.basin_side_infil_enabled,
            hydraulic_structures=request.hydraulic_structures,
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
        _emit(
            progress,
            {
                "phase": "routing",
                "step": index + 1,
                "total": total_patterns,
                "storm": storm_label,
                "done": True,
            },
        )

    hyetographs = [
        {
            "key": f"{aep.to_label()} {duration}min Rank {rank}",
            "timestep_minutes": hyetograph.timestep_minutes,
            "depths_mm": [round(depth, 4) for depth in hyetograph.depths_mm],
        }
        for (aep, duration, rank), hyetograph in sorted(
            report.hyetographs.items(),
            key=lambda item: (item[0][0].value, item[0][1], item[0][2]),
        )
    ]
    hydrographs = [
        {
            "key": f"{aep.to_label()} {duration}min Rank {rank}",
            "timestep_minutes": hydrograph.timestep_minutes,
            "discharge_cms": [
                round(discharge, 6) for discharge in hydrograph.discharge_cms
            ],
        }
        for (aep, duration, rank), hydrograph in sorted(
            report.runoff_results.items(),
            key=lambda item: (item[0][0].value, item[0][1], item[0][2]),
        )
    ]

    (
        depth_result,
        depth_timeseries,
        drawdown_result,
        drawdown_timeseries,
    ) = select_model_critical(routed_by_duration, request.pattern_rank)
    selected_model = GAH3D_MODEL_KEY
    selected_model_reason = "GAH-3D Basin Engine"
    model_runs = []
    max_capacity = basin_storage_m3_at_depth(
        base_length_m=request.basin_base_length_m or 1.0,
        base_width_m=request.basin_base_width_m or 1.0,
        side_slope_ratio=request.basin_side_slope_ratio or 0.0,
        depth_m=request.basin_max_depth_m or 0.0,
    )
    if geometry is not None:
        max_capacity = geometry.max_storage_m3
    if (
        depth_result is not None
        and depth_timeseries is not None
        and drawdown_result is not None
        and drawdown_timeseries is not None
    ):
        selected_model = depth_timeseries.selected_model or GAH3D_MODEL_KEY
        selected_model_reason = (
            depth_timeseries.model_selection_reason or selected_model_reason
        )
        depth_summary = summarise_timeseries(
            depth_timeseries,
            len(depth_result.discharge_cms) * depth_result.timestep_minutes,
            depth_result.duration_minutes,
            depth_result.pattern_rank,
            max_capacity,
        )
        drawdown_summary = summarise_timeseries(
            drawdown_timeseries,
            len(drawdown_result.discharge_cms) * drawdown_result.timestep_minutes,
            drawdown_result.duration_minutes,
            drawdown_result.pattern_rank,
            max_capacity,
        )
        model_runs.append(
            {
                "model_key": GAH3D_MODEL_KEY,
                "label": GAH3D_MODEL_LABEL,
                "depth_summary": depth_summary,
                "drawdown_summary": drawdown_summary,
                "timeseries": timeseries_to_dict(depth_timeseries),
                "timeseries_drawdown": timeseries_to_dict(drawdown_timeseries),
            }
        )

    dashboard_times = {}
    dashboard_depths = {}
    dashboard_mound = {}
    dashboard_infiltration = {}
    dashboard_cumulative_infiltration = {}
    dashboard_balance = {}
    dashboard_upstream = {}
    for duration, routed in routed_by_duration.items():
        if not routed:
            continue
        dashboard_times[duration] = routed[0][2].time_minutes
        dashboard_depths[duration] = {}
        dashboard_mound[duration] = {}
        dashboard_infiltration[duration] = {}
        dashboard_cumulative_infiltration[duration] = {}
        dashboard_balance[duration] = {}
        dashboard_upstream[duration] = {}
        for _, hydrograph, timeseries in routed:
            rank = hydrograph.pattern_rank
            dashboard_depths[duration][rank] = timeseries.depth_m
            dashboard_mound[duration][rank] = timeseries.mound_height_m
            dashboard_infiltration[duration][rank] = (
                timeseries.infiltration_rate_m_per_day
            )
            dashboard_cumulative_infiltration[duration][rank] = (
                timeseries.cumulative_infiltration_m3
            )
            dashboard_balance[duration][rank] = _water_balance_series(hydrograph, timeseries)
            if timeseries.upstream_pit_level_m_ahd:
                dashboard_upstream[duration][rank] = timeseries_to_dict(timeseries)

    warnings = []
    if model_runs and model_runs[0]["drawdown_summary"].get("reached_equilibrium") is False:
        warnings.append("The critical drawdown event has not returned to equilibrium within the simulated period; its reported drain time is a lower bound.")
    basin_max_depth = geometry.max_depth_m if geometry is not None else (request.basin_max_depth_m or 0.0)
    spill_storms = []
    worst_peak = 0.0
    for duration, routed in routed_by_duration.items():
        for _, hydrograph, timeseries in routed:
            peak_depth = max(timeseries.depth_m) if timeseries.depth_m else 0.0
            worst_peak = max(worst_peak, peak_depth)
            if basin_max_depth > 0 and peak_depth > basin_max_depth + 1e-6:
                max_stored = (
                    max(timeseries.storage_volume_m3)
                    if timeseries.storage_volume_m3
                    else 0.0
                )
                spill_storms.append(
                    (
                        duration,
                        hydrograph.pattern_rank,
                        peak_depth,
                        max(0.0, max_stored - max_capacity),
                    )
                )
    if spill_storms:
        total_events = sum(len(routed) for routed in routed_by_duration.values())
        warnings.append(
            f"Basin overtops in {len(spill_storms)} of {total_events} design events; "
            f"peak depth {worst_peak:.2f} m exceeds max depth {basin_max_depth:.2f} m. "
            "Water is assumed to pool above the crest (see Help section 7.3). "
            "Overflow volume is reported per event."
        )
        for duration, rank, peak_depth, overflow_m3 in sorted(spill_storms):
            warnings.append(
                f"{design_aep.to_label()} {duration}min Rank {rank}: peak depth "
                f"{peak_depth:.2f} m > max {basin_max_depth:.2f} m "
                f"(overtops, ~{overflow_m3:.1f} m3 above crest)."
            )

    result = {
        "project_name": report.project_name,
        "runoff_table": runoff_table,
        "basin_geometry": {
            "base_length_m": request.basin_base_length_m or 0.0,
            "base_width_m": request.basin_base_width_m or 0.0,
            "side_slope_ratio": request.basin_side_slope_ratio or 0.0,
            "max_depth_m": request.basin_max_depth_m or 0.0,
            "use_clogged_layer": request.basin_use_clogged_layer,
            "clogged_k_m_per_day": request.basin_clogged_k_m_per_day,
            "clogged_thickness_m": request.basin_clogged_thickness_m,
        },
        "selected_model": selected_model,
        "model_selection_reason": selected_model_reason,
        "model_runs": model_runs,
        "basin_routing_times": dashboard_times,
        "basin_routing_depths": dashboard_depths,
        "basin_routing_mound": dashboard_mound,
        "basin_routing_infil": dashboard_infiltration,
        "basin_routing_cum_infil": dashboard_cumulative_infiltration,
        "basin_routing_balance": dashboard_balance,
        "hyetographs": hyetographs,
        "hydrographs": hydrographs,
        "design_rainfalls_used": design_rainfalls_used,
        "temporal_patterns_used": temporal_patterns_used,
        "warnings": warnings,
        "climate_scenario_label": (
            f"{request.climate_scenario} ({request.climate_epoch})"
            if request.climate_scenario and request.climate_epoch is not None
            else "Historical"
        ),
        "climate_epoch": request.climate_epoch,
    }
    if geometry is not None:
        result["basin_geometry"].update(geometry_result(geometry))
    if request.upstream_structure is not None and request.upstream_structure.enabled:
        result["basin_routing_upstream"] = dashboard_upstream
    if request.clogging_mode != "uniform" and request.basin_use_clogged_layer:
        result["basin_geometry"].update({
            "clogging_mode": request.clogging_mode,
            "batter_clogged_k_m_per_day": request.batter_clogged_k_m_per_day,
            "batter_clogged_thickness_m": request.batter_clogged_thickness_m,
        })
    if request.scenario_name:
        result["scenario_name"] = request.scenario_name
    if request.first_flush_calculation:
        summary = result["model_runs"][0]["depth_summary"]
        invert = geometry.invert_m_ahd if geometry is not None else request.surface_level_m_ahd
        result["first_flush"] = {
            "aep_percent": 63.2,
            "duration_minutes": 60,
            "pattern_rank": summary["critical_pattern_rank"],
            "peak_depth_m": summary["peak_depth_m"],
            "peak_water_level_m_ahd": round(invert + summary["peak_depth_m"], 4),
            "total_infiltration_m3": summary["total_infiltration_m3"],
            "warnings": result["warnings"],
        }
    return result


def _run_external_design(
    request: DesignRequest,
    progress: Optional[ProgressCallback],
) -> dict[str, Any]:
    routed = []
    geometry = request.stage_geometry()
    max_capacity = basin_storage_m3_at_depth(
        base_length_m=request.basin_base_length_m or 1.0,
        base_width_m=request.basin_base_width_m or 1.0,
        side_slope_ratio=request.basin_side_slope_ratio or 0.0,
        depth_m=request.basin_max_depth_m or 0.0,
    )
    if geometry is not None:
        max_capacity = geometry.max_storage_m3
    for index, external in enumerate(request.external_hydrographs):
        hydrograph = hydrograph_result_from_external(external, index)
        _emit(
            progress,
            {
                "phase": "routing",
                "step": index,
                "total": len(request.external_hydrographs),
                "storm": external["filename"],
            },
        )
        timeseries = route_through_basin(
            hydrograph=hydrograph,
            base_length_m=request.basin_base_length_m or 1.0,
            base_width_m=request.basin_base_width_m or 1.0,
            side_slope_ratio=request.basin_side_slope_ratio or 3.0,
            max_depth_m=request.basin_max_depth_m or 1.0,
            vertical_k_mm_per_hr=request.vertical_k_mm_per_hr,
            horizontal_k_mm_per_hr=request.horizontal_k_mm_per_hr,
            design_drain_time_hours=request.design_drain_time_hours,
            soil_moderation_factor=request.soil_moderation_factor,
            initial_moisture_deficit=request.initial_moisture_deficit or 0.2,
            capillary_suction_head_m=request.capillary_suction_head_m or 0.15,
            specific_yield=max(request.specific_yield or 0.25, 0.01),
            surface_level_m_ahd=request.surface_level_m_ahd,
            design_gwl_m_ahd=request.design_gwl_m_ahd,
            base_aquifer_level_m_ahd=request.base_aquifer_level_m_ahd,
            use_clogged_layer=request.basin_use_clogged_layer,
            clogged_k_m_per_day=request.basin_clogged_k_m_per_day,
            clogged_thickness_m=request.basin_clogged_thickness_m,
            basin_side_infil_enabled=request.basin_side_infil_enabled,
            hydraulic_structures=request.hydraulic_structures,
            geometry=geometry,
            clogging_mode=request.clogging_mode,
            batter_clogged_k_m_per_day=request.batter_clogged_k_m_per_day,
            batter_clogged_thickness_m=request.batter_clogged_thickness_m,
            initial_depth_m=request.initial_depth_m,
            mound_rise_alpha=request.mound_rise_alpha,
            upstream_structure=request.upstream_structure,
        )
        routed.append((external, hydrograph, timeseries))
        _emit(
            progress,
            {
                "phase": "routing",
                "step": index + 1,
                "total": len(request.external_hydrographs),
                "storm": external["filename"],
                "done": True,
            },
        )

    def peak_depth(item: tuple[dict[str, Any], Any, Any]) -> float:
        return max(item[2].depth_m) if item[2].depth_m else 0.0

    depth_event = max(routed, key=peak_depth)
    drawdown_event = max(
        routed,
        key=lambda item: summarise_timeseries(
            item[2],
            len(item[1].discharge_cms) * item[1].timestep_minutes,
            item[1].duration_minutes,
            item[1].pattern_rank,
            max_capacity,
        )["drain_time_hours"],
    )

    def summary(item: tuple[dict[str, Any], Any, Any]) -> dict[str, Any]:
        external, hydrograph, timeseries = item
        result = summarise_timeseries(
            timeseries,
            len(hydrograph.discharge_cms) * hydrograph.timestep_minutes,
            hydrograph.duration_minutes,
            hydrograph.pattern_rank,
            max_capacity,
        )
        result["source_filename"] = external["filename"]
        return result

    depth_summary = summary(depth_event)
    drawdown_summary = summary(drawdown_event)
    warnings = []
    if drawdown_summary.get("reached_equilibrium") is False:
        warnings.append("The critical drawdown event has not returned to equilibrium within the simulated period; its reported drain time is a lower bound.")
    for external, _, timeseries in routed:
        peak = max(timeseries.depth_m) if timeseries.depth_m else 0.0
        max_depth = geometry.max_depth_m if geometry is not None else (request.basin_max_depth_m or 0.0)
        if peak > max_depth + 1e-6:
            warnings.append(
                f"{external['filename']}: peak depth {peak:.2f} m exceeds the basin maximum depth."
            )
    result = {
        "project_name": request.project_name or "BaSIM Project",
        "runoff_table": [
            {
                "aep": "External inflow",
                "duration_minutes": hydrograph.duration_minutes,
                "pattern_rank": hydrograph.pattern_rank,
                "peak_discharge_cms": round(hydrograph.peak_discharge_cms, 6),
                "runoff_volume_m3": round(hydrograph.runoff_volume_m3, 3),
                "time_to_peak_minutes": round(hydrograph.time_to_peak_minutes, 1),
                "source_filename": external["filename"],
            }
            for external, hydrograph, _ in routed
        ],
        "basin_geometry": {
            "base_length_m": request.basin_base_length_m,
            "base_width_m": request.basin_base_width_m,
            "side_slope_ratio": request.basin_side_slope_ratio,
            "max_depth_m": request.basin_max_depth_m,
            "use_clogged_layer": request.basin_use_clogged_layer,
            "clogged_k_m_per_day": request.basin_clogged_k_m_per_day,
            "clogged_thickness_m": request.basin_clogged_thickness_m,
        },
        "selected_model": GAH3D_MODEL_KEY,
        "model_selection_reason": "GAH-3D routing of uploaded hydrographs.",
        "model_runs": [{
            "model_key": GAH3D_MODEL_KEY,
            "label": GAH3D_MODEL_LABEL,
            "depth_summary": depth_summary,
            "drawdown_summary": drawdown_summary,
            "timeseries": timeseries_to_dict(depth_event[2]),
            "timeseries_drawdown": timeseries_to_dict(drawdown_event[2]),
        }],
        "basin_routing_times": {},
        "basin_routing_depths": {},
        "basin_routing_mound": {},
        "basin_routing_infil": {},
        "basin_routing_cum_infil": {},
        "external_water_balance": [
            {"filename": external["filename"], **_water_balance_series(hydrograph, timeseries)}
            for external, hydrograph, timeseries in routed
        ],
        "hyetographs": [],
        "hydrographs": [
            {
                "key": external["filename"],
                "timestep_minutes": hydrograph.timestep_minutes,
                "discharge_cms": [round(value, 6) for value in hydrograph.discharge_cms],
                "duration_minutes": hydrograph.duration_minutes,
                "source_filename": external["filename"],
            }
            for external, hydrograph, _ in routed
        ],
        "external_hydrographs": request.external_hydrographs,
        "warnings": warnings,
        "climate_scenario_label": "External hydrographs",
    }
    if geometry is not None:
        result["basin_geometry"].update(geometry_result(geometry))
    if request.initial_depth_m > 0 or depth_event[2].equilibrium_depth_m > 0 or depth_event[2].groundwater_connected:
        result["model_selection_reason"] = depth_event[2].model_selection_reason
    if request.clogging_mode != "uniform" and request.basin_use_clogged_layer:
        result["basin_geometry"].update({
            "clogging_mode": request.clogging_mode,
            "batter_clogged_k_m_per_day": request.batter_clogged_k_m_per_day,
            "batter_clogged_thickness_m": request.batter_clogged_thickness_m,
        })
        result["model_selection_reason"] = depth_event[2].model_selection_reason
    return result