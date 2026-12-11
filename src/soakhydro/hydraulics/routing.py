"""Framework-neutral routing of runoff hydrographs through a GAH-3D basin."""

from __future__ import annotations

import math
from typing import Any, Literal, Optional, Sequence

from .gah_3d_engine import GAH3D_Basin
from .basin_geometry import StageStorageGeometry
from .structures import build_structure, compute_structure_outflows
from .upstream import build_upstream_structure
from ..models.results import HydrographResult, SoakwellTimeSeries


def basin_storage_m3_at_depth(
    base_length_m: float,
    base_width_m: float,
    side_slope_ratio: float,
    depth_m: float,
) -> float:
    depth = max(0.0, depth_m)
    return (
        base_length_m * base_width_m * depth
        + side_slope_ratio * (base_length_m + base_width_m) * depth * depth
        + (4.0 / 3.0)
        * side_slope_ratio
        * side_slope_ratio
        * depth
        * depth
        * depth
    )


def basin_depth_m_from_storage(
    storage_m3: float,
    base_length_m: float,
    base_width_m: float,
    side_slope_ratio: float,
    max_depth_m: float,
) -> float:
    if storage_m3 <= 0.0:
        return 0.0

    lower = 0.0
    upper = max(max_depth_m, 1.0)
    while basin_storage_m3_at_depth(
        base_length_m=base_length_m,
        base_width_m=base_width_m,
        side_slope_ratio=side_slope_ratio,
        depth_m=upper,
    ) < storage_m3:
        upper *= 2.0

    for _ in range(40):
        midpoint = 0.5 * (lower + upper)
        midpoint_volume = basin_storage_m3_at_depth(
            base_length_m=base_length_m,
            base_width_m=base_width_m,
            side_slope_ratio=side_slope_ratio,
            depth_m=midpoint,
        )
        if midpoint_volume < storage_m3:
            lower = midpoint
        else:
            upper = midpoint
    return 0.5 * (lower + upper)


def route_through_basin(
    hydrograph: HydrographResult,
    base_length_m: float,
    base_width_m: float,
    side_slope_ratio: float,
    max_depth_m: float,
    vertical_k_mm_per_hr: float,
    horizontal_k_mm_per_hr: Optional[float],
    design_drain_time_hours: float,
    soil_moderation_factor: float,
    initial_moisture_deficit: float,
    capillary_suction_head_m: float,
    specific_yield: float,
    surface_level_m_ahd: float,
    design_gwl_m_ahd: float,
    base_aquifer_level_m_ahd: float,
    use_clogged_layer: bool,
    clogged_k_m_per_day: Optional[float],
    clogged_thickness_m: Optional[float],
    basin_side_infil_enabled: bool = True,
    hydraulic_structures: Optional[Sequence[Any]] = None,
    geometry: Optional[StageStorageGeometry] = None,
    clogging_mode: Literal["uniform", "base_only", "separate"] = "uniform",
    batter_clogged_k_m_per_day: Optional[float] = None,
    batter_clogged_thickness_m: Optional[float] = None,
    initial_depth_m: float = 0.0,
    mound_rise_alpha: float = 0.0,
    upstream_structure: Optional[Any] = None,
) -> SoakwellTimeSeries:
    if not math.isfinite(mound_rise_alpha) or mound_rise_alpha < 0:
        raise ValueError("mound_rise_alpha must be finite and nonnegative.")
    if clogging_mode not in ("uniform", "base_only", "separate"):
        raise ValueError("Invalid clogging mode.")
    if clogging_mode == "separate" and (
        batter_clogged_k_m_per_day is None or not math.isfinite(batter_clogged_k_m_per_day)
        or batter_clogged_k_m_per_day <= 0
        or batter_clogged_thickness_m is None or not math.isfinite(batter_clogged_thickness_m)
        or batter_clogged_thickness_m <= 0
    ):
        raise ValueError("Separate batter clogging requires positive conductivity and thickness.")
    dt_s = hydrograph.timestep_minutes * 60.0
    storm_steps = len(hydrograph.discharge_cms)
    max_drain_steps = int(
        math.ceil(10.0 * design_drain_time_hours * 3600.0 / dt_s)
    )
    total_steps = storm_steps + max_drain_steps

    max_storage_m3 = basin_storage_m3_at_depth(
        base_length_m=base_length_m,
        base_width_m=base_width_m,
        side_slope_ratio=side_slope_ratio,
        depth_m=max_depth_m,
    )
    if geometry is not None:
        max_storage_m3 = geometry.max_storage_m3
        base_length_m = geometry.length_m
        base_width_m = geometry.width_m
        max_depth_m = geometry.max_depth_m
        surface_level_m_ahd = geometry.invert_m_ahd

    vertical_k_m_per_s = vertical_k_mm_per_hr / 1000.0 / 3600.0
    adjusted_vertical_k_m_per_s = vertical_k_m_per_s * soil_moderation_factor
    horizontal_k = (
        horizontal_k_mm_per_hr
        if horizontal_k_mm_per_hr is not None
        else vertical_k_mm_per_hr * 5.0
    )
    horizontal_k_m_per_s = horizontal_k / 1000.0 / 3600.0
    adjusted_horizontal_k_m_per_s = horizontal_k_m_per_s * soil_moderation_factor
    clog_k_m_per_s = (
        ((clogged_k_m_per_day or 0.0) / 86400.0)
        if use_clogged_layer and clogged_k_m_per_day is not None
        else None
    )

    if not math.isfinite(initial_depth_m) or not 0 <= initial_depth_m <= max_depth_m:
        raise ValueError("Initial water depth must be finite and between zero and the basin maximum depth.")
    if design_gwl_m_ahd >= surface_level_m_ahd + max_depth_m:
        raise ValueError("Design groundwater level must be below the basin crest.")
    floor_level = geometry.effective_floor_m_ahd if geometry is not None else surface_level_m_ahd
    depth_to_groundwater_m = max(0.0, floor_level - design_gwl_m_ahd)
    equilibrium_depth = max(0.0, design_gwl_m_ahd - surface_level_m_ahd)
    starting_depth = max(initial_depth_m, equilibrium_depth)
    equilibrium_storage = (geometry.storage(equilibrium_depth) if geometry is not None else
                           basin_storage_m3_at_depth(base_length_m, base_width_m, side_slope_ratio, equilibrium_depth))
    initial_storage = (geometry.storage(starting_depth) if geometry is not None else
                       basin_storage_m3_at_depth(base_length_m, base_width_m, side_slope_ratio, starting_depth))
    standing_water_mode = starting_depth > 0.0 or depth_to_groundwater_m <= 1e-9
    aquifer_thickness_m = max(0.1, design_gwl_m_ahd - base_aquifer_level_m_ahd)
    engine = GAH3D_Basin(
        Ks=adjusted_vertical_k_m_per_s,
        psi=capillary_suction_head_m,
        Sy=specific_yield,
        b=aquifer_thickness_m,
        L=base_length_m,
        W=base_width_m,
        D_gw=depth_to_groundwater_m,
        mound_rise_alpha=mound_rise_alpha,
        Kh=adjusted_horizontal_k_m_per_s,
        k_cl=clog_k_m_per_s,
        l_cl=clogged_thickness_m if use_clogged_layer else None,
        slope=side_slope_ratio,
        enable_batters=basin_side_infil_enabled if geometry is None else False,
        theta_deficit=max(initial_moisture_deficit, 1e-3),
        clog_batters=(clogging_mode != "base_only" or not use_clogged_layer
                      or not basin_side_infil_enabled),
        k_cl_batter=(batter_clogged_k_m_per_day / 86400.0
                     if clogging_mode == "separate" and use_clogged_layer
                     and basin_side_infil_enabled and batter_clogged_k_m_per_day is not None
                     else None),
        l_cl_batter=(batter_clogged_thickness_m
                     if clogging_mode == "separate" and use_clogged_layer
                     and basin_side_infil_enabled else None),
    )

    cumulative_inflow = 0.0
    cumulative_infiltration = 0.0
    cumulative_structure_outflow = 0.0
    stored = initial_storage

    structures = []
    for structure_input in hydraulic_structures or []:
        payload = (
            structure_input.model_dump()
            if hasattr(structure_input, "model_dump")
            else dict(structure_input)
        )
        payload["_basin_invert_m_ahd"] = surface_level_m_ahd
        structures.append(build_structure(payload))

    upstream = None
    if upstream_structure is not None:
        payload = (
            upstream_structure.model_dump()
            if hasattr(upstream_structure, "model_dump")
            else dict(upstream_structure)
        )
        if payload.get("enabled", False):
            upstream = build_upstream_structure(payload)
            if upstream is None:
                raise ValueError("Failed to build upstream hydraulic structure.")

    time_minutes: list[float] = []
    cumulative_inflow_m3: list[float] = []
    storage_volume_m3: list[float] = []
    depth_m: list[float] = []
    cumulative_infiltration_m3: list[float] = []
    cumulative_overflow_m3: list[float] = []
    spill_flag: list[bool] = []
    mound_height_m: list[float] = []
    infiltration_rate_m_per_day: list[float] = []
    structure_outflow_m3: list[float] = []
    cumulative_structure_outflow_m3: list[float] = []
    upstream_pit_level_m_ahd: list[float] = []
    upstream_pipe_flow_m3s: list[float] = []
    upstream_weir_flow_m3s: list[float] = []
    upstream_pipe_velocity_m_s: list[float] = []
    upstream_pipe_full_capacity_m3s: list[float] = []
    upstream_pipe_regime: list[str] = []
    upstream_sag_storage_m3: list[float] = []
    upstream_reverse_flow_m3s: list[float] = []
    upstream_surcharge_depth_m: list[float] = []
    upstream_tailwater_submergence_m: list[float] = []
    previous_sag_storage_m3 = 0.0

    if starting_depth > 0:
        time_minutes.append(0.0)
        cumulative_inflow_m3.append(0.0)
        storage_volume_m3.append(round(stored, 6))
        depth_m.append(round(starting_depth, 4))
        cumulative_infiltration_m3.append(0.0)
        cumulative_overflow_m3.append(0.0)
        spill_flag.append(False)
        mound_height_m.append(0.0)
        infiltration_rate_m_per_day.append(0.0)
        structure_outflow_m3.append(0.0)
        cumulative_structure_outflow_m3.append(0.0)
        if upstream is not None:
            upstream_pit_level_m_ahd.append(round(surface_level_m_ahd + starting_depth, 4))
            upstream_pipe_flow_m3s.append(0.0)
            upstream_weir_flow_m3s.append(0.0)
            upstream_pipe_velocity_m_s.append(0.0)
            upstream_pipe_full_capacity_m3s.append(round(upstream.pipe.full_pipe_capacity_m3s(), 6))
            upstream_pipe_regime.append("initial")
            upstream_sag_storage_m3.append(round(previous_sag_storage_m3, 6))
            upstream_reverse_flow_m3s.append(0.0)
            upstream_surcharge_depth_m.append(0.0)
            upstream_tailwater_submergence_m.append(0.0)

    for step in range(total_steps):
        elapsed_minutes = (step + (1 if starting_depth > 0 else 0)) * hydrograph.timestep_minutes
        inflow_rate = hydrograph.discharge_cms[step] if step < storm_steps else 0.0
        inflow_volume = inflow_rate * dt_s

        depth_before = geometry.depth(stored) if geometry is not None else basin_depth_m_from_storage(
            storage_m3=stored,
            base_length_m=base_length_m,
            base_width_m=base_width_m,
            side_slope_ratio=side_slope_ratio,
            max_depth_m=max_depth_m,
        )

        base_area = base_length_m * base_width_m
        upstream_result = None
        basin_inflow_volume = inflow_volume
        if upstream is not None:
            tailwater_level = surface_level_m_ahd + depth_before
            upstream_result = upstream.solve_head(
                inflow_m3s=inflow_rate,
                tailwater_level_m_ahd=tailwater_level,
                dt_s=dt_s,
                previous_sag_storage_m3=previous_sag_storage_m3,
            )
            basin_inflow_volume = (
                upstream_result.pipe_flow_m3s + upstream_result.weir_flow_m3s
            ) * dt_s
            previous_sag_storage_m3 = upstream_result.sag_storage_m3

        available = stored + basin_inflow_volume
        if available < 0:
            available = 0.0
        available_depth = (
            (max(0.0, available - equilibrium_storage) if standing_water_mode else available) / base_area
            if base_area > 0 else 0.0
        )
        ponding_head = max(0.0, depth_before - equilibrium_depth)
        mound_fits_surface = None
        if depth_to_groundwater_m <= 1e-9:
            def mound_fits_surface(flux, mound):
                depth = equilibrium_depth + mound
                mound_storage = (geometry.storage(depth) if geometry is not None else
                                 basin_storage_m3_at_depth(base_length_m, base_width_m, side_slope_ratio, depth))
                return available - flux * base_area * dt_s >= mound_storage - 1e-9
        if geometry is None:
            infiltration_flux = engine.step(dt_s, ponding_head, available_depth,
                                            limit_available_to_base=True,
                                            mound_fits_surface=mound_fits_surface)
        else:
            area = (geometry.wetted_area(depth_before) if basin_side_infil_enabled
                    else geometry.plan_area(depth_before))
            infiltration_flux = engine.step(dt_s, ponding_head, available_depth, area,
                                            limit_available_to_base=True,
                                            mound_fits_surface=mound_fits_surface)
        infiltration_volume = infiltration_flux * base_area * dt_s
        stored = available - infiltration_volume

        structure_outflow_volume = 0.0
        if structures:
            minimum_storage = equilibrium_storage
            if depth_to_groundwater_m <= 1e-9:
                mound_depth = equilibrium_depth + engine.H_m
                minimum_storage = (geometry.storage(mound_depth) if geometry is not None else
                                   basin_storage_m3_at_depth(base_length_m, base_width_m, side_slope_ratio, mound_depth))
            depth_after_infiltration = geometry.depth(stored) if geometry is not None else basin_depth_m_from_storage(
                storage_m3=stored,
                base_length_m=base_length_m,
                base_width_m=base_width_m,
                side_slope_ratio=side_slope_ratio,
                max_depth_m=max_depth_m,
            )
            structure_outflow_volume, _ = compute_structure_outflows(
                structures=structures,
                water_depth_m=depth_after_infiltration,
                dt_s=dt_s,
                available_storage_m3=max(stored - minimum_storage, 0.0),
            )
            stored -= structure_outflow_volume
        cumulative_structure_outflow += structure_outflow_volume

        is_spilling = stored > max_storage_m3
        cumulative_inflow += inflow_volume
        cumulative_infiltration += infiltration_volume
        depth_after = geometry.depth(stored) if geometry is not None else basin_depth_m_from_storage(
            storage_m3=stored,
            base_length_m=base_length_m,
            base_width_m=base_width_m,
            side_slope_ratio=side_slope_ratio,
            max_depth_m=max_depth_m,
        )

        time_minutes.append(round(elapsed_minutes, 2))
        cumulative_inflow_m3.append(round(cumulative_inflow, 6))
        storage_volume_m3.append(round(stored, 6))
        depth_m.append(round(depth_after, 4))
        cumulative_infiltration_m3.append(round(cumulative_infiltration, 6))
        cumulative_overflow_m3.append(0.0)
        spill_flag.append(is_spilling)
        mound_height_m.append(round(engine.H_m, 4))
        infiltration_rate_m_per_day.append(round(infiltration_flux * 86400, 4))
        structure_outflow_m3.append(round(structure_outflow_volume, 6))
        cumulative_structure_outflow_m3.append(
            round(cumulative_structure_outflow, 6)
        )
        if upstream_result is not None:
            upstream_pit_level_m_ahd.append(round(upstream_result.pit_level_m_ahd, 4))
            upstream_pipe_flow_m3s.append(round(upstream_result.pipe_flow_m3s, 8))
            upstream_weir_flow_m3s.append(round(upstream_result.weir_flow_m3s, 8))
            upstream_pipe_velocity_m_s.append(round(upstream_result.pipe_velocity_m_s, 6))
            upstream_pipe_full_capacity_m3s.append(round(upstream_result.pipe_full_capacity_m3s, 8))
            upstream_pipe_regime.append(upstream_result.pipe_regime)
            upstream_sag_storage_m3.append(round(upstream_result.sag_storage_m3, 6))
            upstream_reverse_flow_m3s.append(round(upstream_result.reverse_flow_m3s, 8))
            upstream_surcharge_depth_m.append(round(upstream_result.surcharge_depth_m, 6))
            upstream_tailwater_submergence_m.append(round(upstream_result.tailwater_submergence_m, 6))

        drained = ((stored - equilibrium_storage) < 1e-6 if standing_water_mode else stored < 1e-9)
        if step >= storm_steps and drained:
            time_since_storm_end = elapsed_minutes - (
                storm_steps * hydrograph.timestep_minutes
            )
            if (
                engine.H_m < 0.01
                or time_since_storm_end > design_drain_time_hours * 60.0 * 2.0
            ):
                break

    reason = (
        f"GAH-3D routing with batters={side_slope_ratio}H:1V "
        f"and GWD={depth_to_groundwater_m}m."
    )
    if geometry is not None:
        reason = (
            f"GAH-3D routing with a stage-storage table, equivalent rectangle "
            f"{geometry.length_m:.2f} x {geometry.width_m:.2f} m, "
            f"and GWD={depth_to_groundwater_m:.2f} m."
        )
    if initial_depth_m > 0:
        reason += f" Initial water depth={starting_depth:.2f} m."
    if depth_to_groundwater_m <= 1e-9:
        reason += f" Groundwater-connected equilibrium depth={equilibrium_depth:.2f} m above invert."
    elif equilibrium_depth > 0:
        reason += f" Ambient standing-water depth={equilibrium_depth:.2f} m above invert; effective floor remains above groundwater."
    if (
        use_clogged_layer
        and clogged_k_m_per_day is not None
        and clogged_thickness_m is not None
    ):
        if clogging_mode == "uniform":
            reason += (
                f" Clogged-layer resistance active (Kc={clogged_k_m_per_day:.3f} m/day, "
                f"thickness={clogged_thickness_m:.3f} m)."
            )
        elif not basin_side_infil_enabled:
            reason += f" Base clogging active (Kc={clogged_k_m_per_day:.3f} m/day); batter infiltration disabled."
        elif clogging_mode == "base_only":
            reason += f" Base-only clogging active (Kc={clogged_k_m_per_day:.3f} m/day)."
        else:
            reason += (
                f" Separate clogging active (Base Kc={clogged_k_m_per_day:.3f} m/day, "
                f"Batter Kc={batter_clogged_k_m_per_day:.3f} m/day)."
            )

    return SoakwellTimeSeries(
        timestep_minutes=hydrograph.timestep_minutes,
        time_minutes=time_minutes,
        cumulative_inflow_m3=cumulative_inflow_m3,
        storage_volume_m3=storage_volume_m3,
        depth_m=depth_m,
        cumulative_infiltration_m3=cumulative_infiltration_m3,
        spill_flag=spill_flag,
        cumulative_overflow_m3=cumulative_overflow_m3,
        mound_height_m=mound_height_m,
        infiltration_rate_m_per_day=infiltration_rate_m_per_day,
        structure_outflow_m3=structure_outflow_m3,
        cumulative_structure_outflow_m3=cumulative_structure_outflow_m3,
        selected_model="green_ampt_hantush",
        model_selection_reason=reason,
        initial_storage_m3=initial_storage,
        equilibrium_depth_m=equilibrium_depth,
        equilibrium_storage_m3=equilibrium_storage,
        groundwater_connected=depth_to_groundwater_m <= 1e-9,
        upstream_pit_level_m_ahd=upstream_pit_level_m_ahd,
        upstream_pipe_flow_m3s=upstream_pipe_flow_m3s,
        upstream_weir_flow_m3s=upstream_weir_flow_m3s,
        upstream_pipe_velocity_m_s=upstream_pipe_velocity_m_s,
        upstream_pipe_full_capacity_m3s=upstream_pipe_full_capacity_m3s,
        upstream_pipe_regime=upstream_pipe_regime,
        upstream_sag_storage_m3=upstream_sag_storage_m3,
        upstream_reverse_flow_m3s=upstream_reverse_flow_m3s,
        upstream_surcharge_depth_m=upstream_surcharge_depth_m,
        upstream_tailwater_submergence_m=upstream_tailwater_submergence_m,
    )