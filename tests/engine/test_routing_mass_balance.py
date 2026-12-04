"""Mass-balance test for basin routing.

Verifies the fundamental conservation law at every timestep:

    cumulative_inflow  ≈  storage  +  cumulative_infiltration  +  cumulative_overflow

Also covers the pooling/overtopping case: when the basin overtops the depth
exceeds the design max depth and a spilling event is flagged, but mass is
still conserved (the overflow volume accounts for water above the crest).
"""

from __future__ import annotations

import math

import pytest

from soakhydro.models.common import AEP
from soakhydro.models.results import HydrographResult
from soakhydro.hydraulics.routing import route_through_basin
from soakhydro.hydraulics.basin_geometry import StageStorageGeometry, StageStoragePoint


def _synthetic_hydrograph(
    peak_cms: float = 0.5,
    n_steps: int = 60,
    timestep_minutes: float = 5.0,
    duration_minutes: int = 60,
    pattern_rank: int = 4,
) -> HydrographResult:
    """A triangular hydrograph peaking at step n_steps//2."""
    half = n_steps // 2
    discharge = []
    for i in range(n_steps):
        if i <= half:
            q = peak_cms * (i / max(half, 1))
        else:
            q = peak_cms * (1.0 - (i - half) / max(n_steps - half, 1))
        discharge.append(max(0.0, q))
    return HydrographResult(
        aep=AEP.AEP_5,
        duration_minutes=duration_minutes,
        pattern_rank=pattern_rank,
        discharge_cms=discharge,
        timestep_minutes=timestep_minutes,
        peak_discharge_cms=max(discharge),
        runoff_volume_m3=sum(q * timestep_minutes * 60.0 for q in discharge),
        time_to_peak_minutes=(half + 1) * timestep_minutes,
    )


def _route(
    hydrograph: HydrographResult,
    basin_max_depth_m: float = 1.0,
    base_length_m: float = 8.0,
    base_width_m: float = 5.0,
    **kw,
):
    return route_through_basin(
        hydrograph=hydrograph,
        base_length_m=base_length_m,
        base_width_m=base_width_m,
        side_slope_ratio=4.0,
        max_depth_m=basin_max_depth_m,
        vertical_k_mm_per_hr=50.0,
        horizontal_k_mm_per_hr=None,
        design_drain_time_hours=24.0,
        soil_moderation_factor=0.5,
        initial_moisture_deficit=0.2,
        capillary_suction_head_m=0.15,
        specific_yield=0.25,
        surface_level_m_ahd=10.0,
        design_gwl_m_ahd=7.0,
        base_aquifer_level_m_ahd=0.0,
        use_clogged_layer=kw.pop("use_clogged_layer", False),
        clogged_k_m_per_day=kw.pop("clogged_k_m_per_day", None),
        clogged_thickness_m=kw.pop("clogged_thickness_m", None),
        basin_side_infil_enabled=True,
        **kw,
    )


def test_mass_balance_holds_at_every_timestep():
    """inflow ≈ storage + infiltration + overflow (tolerance for rounding)."""
    hydro = _synthetic_hydrograph()
    ts = _route(hydro)
    assert len(ts.time_minutes) > 0
    for i in range(len(ts.time_minutes)):
        inflow = ts.cumulative_inflow_m3[i]
        storage = ts.storage_volume_m3[i]
        infil = ts.cumulative_infiltration_m3[i]
        overflow = ts.cumulative_overflow_m3[i]
        balance = storage + infil + overflow
        assert abs(inflow - balance) < 1e-3, (
            f"Timestep {i}: inflow {inflow:.4f} != storage+infil+overflow {balance:.4f}"
        )


def test_pooling_case_flags_overtopping_and_conerves_mass():
    """A deliberately undersized basin (tiny max depth) overtops: peak depth
    exceeds the max depth, spill_flag is True, but mass is still conserved."""
    hydro = _synthetic_hydrograph(peak_cms=2.0, n_steps=60)
    ts = _route(hydro, basin_max_depth_m=0.2, base_length_m=2.0, base_width_m=1.0)
    peak_depth = max(ts.depth_m)
    assert peak_depth > 0.2, "Expected overtopping (peak depth > max depth)"
    assert any(ts.spill_flag), "Expected spill_flag to be True for an overtopping basin"
    # Mass balance still holds
    for i in range(len(ts.time_minutes)):
        inflow = ts.cumulative_inflow_m3[i]
        storage = ts.storage_volume_m3[i]
        infil = ts.cumulative_infiltration_m3[i]
        overflow = ts.cumulative_overflow_m3[i]
        assert abs(inflow - (storage + infil + overflow)) < 1e-3


def test_drains_to_near_zero_after_storm():
    """After the storm the basin should drain toward empty (storage -> 0).

    The v1.2.0 engine uses the phase 4 back-calculation throttle (alpha=0,
    peak-preserving) which is deliberately conservative on the recession: the
    mound is pinned at the basin invert and infiltration is damped to the
    lateral-drainage rate. So the basin drains more slowly than under the old
    logistic-blend throttle. We verify the basin has drained substantially
    below its peak (the conservative recession holds water longer, but the
    basin still drains to near-empty given enough time).
    """
    hydro = _synthetic_hydrograph(peak_cms=0.05, n_steps=20)
    ts = _route(hydro)
    peak_storage = max(ts.storage_volume_m3)
    final_storage = ts.storage_volume_m3[-1]
    assert final_storage < peak_storage, "Basin did not drain at all"
    assert final_storage < 0.5, f"Basin did not drain: final storage {final_storage:.3f} m3"


def test_mound_height_bounded_by_depth_to_groundwater():
    """The groundwater mound cannot rise above the ground surface (D_gw)."""
    hydro = _synthetic_hydrograph(peak_cms=1.0, n_steps=60)
    ts = _route(hydro)
    # D_gw = surface_level (10) - design_gwl (7) = 3.0 m
    assert all(0.0 <= h <= 3.0 + 1e-6 for h in ts.mound_height_m)


def test_irregular_geometry_mass_balance_with_structure():
    geometry = StageStorageGeometry([
        StageStoragePoint(10, 5, 0, 5),
        StageStoragePoint(10.3, 25, 4.5, 30),
        StageStoragePoint(11, 80, 41.25, 100),
    ])
    ts = _route(
        _synthetic_hydrograph(peak_cms=0.1, n_steps=20),
        geometry=geometry,
        hydraulic_structures=[{
            "type": "weir", "weir_crest_level_m_ahd": 10.5,
            "weir_length_m": 1.0, "weir_lining": "concrete",
        }],
    )
    for i, inflow in enumerate(ts.cumulative_inflow_m3):
        balance = (ts.storage_volume_m3[i] + ts.cumulative_infiltration_m3[i]
                   + ts.cumulative_overflow_m3[i] + ts.cumulative_structure_outflow_m3[i])
        assert abs(inflow - balance) < 1e-5
        assert ts.storage_volume_m3[i] >= 0


def test_irregular_groundwater_scope_uses_effective_floor():
    geometry = StageStorageGeometry(
        [StageStoragePoint(6, 10), StageStoragePoint(10, 10)],
        effective_floor_m_ahd=8,
    )
    ts = _route(_synthetic_hydrograph(n_steps=2), geometry=geometry)
    assert ts.time_minutes
    connected = _route(
        _synthetic_hydrograph(n_steps=2),
        geometry=StageStorageGeometry(
            [StageStoragePoint(6, 10), StageStoragePoint(10, 10)],
            effective_floor_m_ahd=7,
        ),
    )
    assert connected.equilibrium_depth_m == 1


@pytest.mark.parametrize("irregular", [False, True])
@pytest.mark.parametrize("mode", ["uniform", "base_only", "separate"])
def test_clogging_modes_conserve_water_with_outflow(irregular, mode):
    geometry = StageStorageGeometry([
        StageStoragePoint(10, 5, 0, 5),
        StageStoragePoint(10.3, 25, 4.5, 30),
        StageStoragePoint(11, 80, 41.25, 100),
    ]) if irregular else None
    ts = _route(
        _synthetic_hydrograph(peak_cms=0.1, n_steps=20),
        geometry=geometry, use_clogged_layer=True,
        clogged_k_m_per_day=0.01, clogged_thickness_m=0.1,
        clogging_mode=mode,
        batter_clogged_k_m_per_day=10 if mode == "separate" else None,
        batter_clogged_thickness_m=0.1 if mode == "separate" else None,
        hydraulic_structures=[{"type": "weir", "weir_crest_level_m_ahd": 10.5,
                               "weir_length_m": 1.0, "weir_lining": "concrete"}],
    )
    for i, inflow in enumerate(ts.cumulative_inflow_m3):
        balance = (ts.storage_volume_m3[i] + ts.cumulative_infiltration_m3[i]
                   + ts.cumulative_overflow_m3[i] + ts.cumulative_structure_outflow_m3[i])
        assert inflow == pytest.approx(balance, abs=1e-5)
        assert ts.storage_volume_m3[i] >= -1e-9


@pytest.mark.parametrize("irregular", [False, True])
def test_clean_or_permeable_batters_infiltrate_more(irregular):
    geometry = StageStorageGeometry([
        StageStoragePoint(10, 40, 0, 40),
        StageStoragePoint(11, 150, 95, 180),
    ], hantush_area_m2=20) if irregular else None
    args = dict(geometry=geometry, use_clogged_layer=True,
                clogged_k_m_per_day=0.1, clogged_thickness_m=0.1)
    hydro = _synthetic_hydrograph(peak_cms=0.02, n_steps=20)
    uniform = _route(hydro, clogging_mode="uniform", **args)
    base = _route(hydro, clogging_mode="base_only", **args)
    separate = _route(hydro, clogging_mode="separate", batter_clogged_k_m_per_day=100,
                      batter_clogged_thickness_m=0.1, **args)
    assert max(base.depth_m) < max(uniform.depth_m)
    assert base.cumulative_infiltration_m3[20] > uniform.cumulative_infiltration_m3[20]
    assert base.time_minutes[-1] < uniform.time_minutes[-1]
    assert max(separate.depth_m) == pytest.approx(max(base.depth_m), rel=0.02)


@pytest.mark.parametrize("alpha", [0.0, 0.5, 1.0])
@pytest.mark.parametrize("irregular", [False, True])
def test_alpha_surface_balance_with_initial_storage_clogging_and_outlet(alpha, irregular):
    geometry = StageStorageGeometry([
        StageStoragePoint(10, 40, 0, 40),
        StageStoragePoint(11.2, 120, 96, 130),
    ]) if irregular else None
    result = _route(
        _synthetic_hydrograph(peak_cms=0.05, n_steps=40),
        geometry=geometry, initial_depth_m=0.2, mound_rise_alpha=alpha,
        use_clogged_layer=True, clogged_k_m_per_day=0.2, clogged_thickness_m=0.1,
        hydraulic_structures=[{"type": "weir", "weir_crest_level_m_ahd": 10.5,
                               "weir_length_m": 1.0, "weir_lining": "concrete"}],
    )
    for i, inflow in enumerate(result.cumulative_inflow_m3):
        assert result.storage_volume_m3[i] >= -1e-6
        assert result.initial_storage_m3 + inflow == pytest.approx(
            result.storage_volume_m3[i] + result.cumulative_infiltration_m3[i]
            + result.cumulative_structure_outflow_m3[i] + result.cumulative_overflow_m3[i],
            abs=3e-6,
        )


def test_alpha_changes_cap_sensitive_run_and_dry_batter_does_not_overdraw():
    rates = [0.05] * 48 + [0.01] * 48 + [0.0] * 48
    hydro = HydrographResult(AEP.AEP_5, 720, 1, rates, 5, max(rates), sum(rates) * 300, 0)
    args = dict(hydrograph=hydro, base_length_m=8, base_width_m=5,
                side_slope_ratio=4, max_depth_m=1.2, vertical_k_mm_per_hr=100,
                horizontal_k_mm_per_hr=10, design_drain_time_hours=4,
                soil_moderation_factor=1, initial_moisture_deficit=0.2,
                capillary_suction_head_m=0.15, specific_yield=0.15,
                surface_level_m_ahd=10, design_gwl_m_ahd=9.8,
                base_aquifer_level_m_ahd=0, use_clogged_layer=False,
                clogged_k_m_per_day=None, clogged_thickness_m=None)
    default = route_through_basin(**args)
    assert default == route_through_basin(**args, mound_rise_alpha=0)
    permissive = route_through_basin(**args, mound_rise_alpha=1)
    assert max(permissive.mound_height_m) > max(default.mound_height_m)
    assert max(permissive.depth_m) < max(default.depth_m)
    for result in (default, permissive):
        for i, inflow in enumerate(result.cumulative_inflow_m3):
            assert result.storage_volume_m3[i] >= -1e-6
            assert inflow == pytest.approx(result.storage_volume_m3[i] + result.cumulative_infiltration_m3[i],
                                           abs=2e-6)

    dry_rates = [0.001] * 6 + [0.0] * 30
    dry = HydrographResult(AEP.AEP_5, 180, 1, dry_rates, 5, max(dry_rates),
                           sum(dry_rates) * 300, 0)
    result = route_through_basin(**{**args, "hydrograph": dry, "vertical_k_mm_per_hr": 10},
                                 mound_rise_alpha=1)
    assert min(result.storage_volume_m3) >= -1e-6
    assert result.cumulative_infiltration_m3[-1] <= result.cumulative_inflow_m3[-1] + 1e-6
