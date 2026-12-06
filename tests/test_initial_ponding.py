import math

import numpy as np
import pytest
from pydantic import ValidationError
from scipy.special import erf

from src.api.schemas import CloggingAnalysisRequest, DesignAnalysisRequest
from src.soakhydro.application.clogging import run_clogging_analysis
from src.soakhydro.application.common import summarise_timeseries
from src.soakhydro.application.design import _water_balance_series
from src.soakhydro.application.design import run_design_analysis
from src.soakhydro.hydraulics.basin_geometry import StageStorageGeometry, StageStoragePoint
from src.soakhydro.hydraulics.gah_3d_engine import GAH3D_Basin
from src.soakhydro.hydraulics import routing
from src.soakhydro.hydraulics.routing import basin_storage_m3_at_depth, route_through_basin
from src.soakhydro.models.common import AEP
from src.soakhydro.models.results import HydrographResult, SoakwellTimeSeries


def hydrograph(flows=(0.0, 0.03, 0.03, 0.0)):
    return HydrographResult(
        aep=AEP.AEP_5, duration_minutes=20, pattern_rank=4,
        discharge_cms=list(flows), timestep_minutes=5,
        peak_discharge_cms=max(flows), runoff_volume_m3=sum(flows) * 300,
        time_to_peak_minutes=10,
    )


def inputs():
    return dict(
        hydrograph=hydrograph(), base_length_m=8, base_width_m=5,
        side_slope_ratio=4, max_depth_m=1.2, vertical_k_mm_per_hr=50,
        horizontal_k_mm_per_hr=250, design_drain_time_hours=4,
        soil_moderation_factor=0.5, initial_moisture_deficit=0.2,
        capillary_suction_head_m=0.15, specific_yield=0.25,
        surface_level_m_ahd=10, design_gwl_m_ahd=7, base_aquifer_level_m_ahd=0,
        use_clogged_layer=False, clogged_k_m_per_day=None,
        clogged_thickness_m=None, basin_side_infil_enabled=True,
    )


def test_zero_initial_depth_is_identical():
    assert route_through_basin(**inputs()) == route_through_basin(**inputs(), initial_depth_m=0)


@pytest.mark.parametrize(("initial_depth", "design_gwl"), [(0.0, 7.0), (0.4, 7.0), (0.0, 10.4)])
def test_water_balance_chart_series_aligns_intervals_and_preserves_volume(initial_depth, design_gwl):
    args = inputs()
    args["design_gwl_m_ahd"] = design_gwl
    args["hydraulic_structures"] = [
        {"type": "weir", "weir_crest_level_m_ahd": 10.1,
         "weir_length_m": 0.05, "weir_lining": "concrete"},
    ]
    result = route_through_basin(**args, initial_depth_m=initial_depth)
    balance = _water_balance_series(args["hydrograph"], result)
    times, storage = balance["time_minutes"], balance["storage_m3"]
    assert times[0] == 0
    assert storage[0] == pytest.approx(result.initial_storage_m3)
    assert len(times) == len(storage) == len(balance["inflow_cms"]) + 1
    assert len(balance["infiltration_cms"]) == len(balance["structure_outflow_cms"]) == len(times) - 1
    assert sum(balance["structure_outflow_cms"]) > 0
    for i, dt in enumerate(np.diff(times) * 60):
        assert storage[i + 1] - storage[i] == pytest.approx(
            dt * (balance["inflow_cms"][i] - balance["infiltration_cms"][i]
                  - balance["structure_outflow_cms"][i]), abs=3e-6)
    assert storage[-1] == pytest.approx(result.storage_volume_m3[-1])


def test_water_balance_preserves_sub_millionth_minute_intervals():
    h = hydrograph(flows=(0.0, 0.0))
    h.timestep_minutes = 0.0000001
    series = SoakwellTimeSeries(
        timestep_minutes=h.timestep_minutes, storage_volume_m3=[0.0, 0.0],
        cumulative_infiltration_m3=[0.0, 0.0], structure_outflow_m3=[0.0, 0.0],
    )
    assert _water_balance_series(h, series)["time_minutes"] == [0.0, 0.0000001, 0.0000002]


def test_alpha_does_not_change_groundwater_connected_routing():
    args = {**inputs(), "design_gwl_m_ahd": 10.4}
    assert route_through_basin(**args, mound_rise_alpha=0) == route_through_basin(**args, mound_rise_alpha=1)


def test_perched_initial_storage_and_mass_balance_with_structure():
    args = inputs()
    args.update(
        hydrograph=hydrograph((0.0, 0.0)),
        use_clogged_layer=True, clogged_k_m_per_day=0.5, clogged_thickness_m=0.1,
        hydraulic_structures=[{"type": "weir", "weir_crest_level_m_ahd": 10.1,
                               "weir_length_m": 0.05, "weir_lining": "concrete"}],
    )
    result = route_through_basin(**args, initial_depth_m=0.4)
    assert result.depth_m[0] == 0.4
    assert result.depth_m[-1] == 0
    assert all(a >= b for a, b in zip(result.depth_m, result.depth_m[1:]))
    assert result.initial_storage_m3 == pytest.approx(basin_storage_m3_at_depth(8, 5, 4, 0.4))
    for i, inflow in enumerate(result.cumulative_inflow_m3):
        assert result.initial_storage_m3 + inflow == pytest.approx(
            result.storage_volume_m3[i] + result.cumulative_infiltration_m3[i]
            + result.cumulative_structure_outflow_m3[i], abs=2e-6)


@pytest.mark.parametrize("with_outlet", [False, True])
def test_connected_sump_retains_equilibrium_and_mound(with_outlet, monkeypatch):
    args = inputs()
    engines = []

    def create_engine(*args, **kwargs):
        engine = GAH3D_Basin(*args, **kwargs)
        engines.append(engine)
        return engine

    monkeypatch.setattr(routing, "GAH3D_Basin", create_engine)
    args["design_gwl_m_ahd"] = 10.4
    if with_outlet:
        args["hydraulic_structures"] = [
            {"type": "weir", "weir_crest_level_m_ahd": 10,
             "weir_length_m": 0.1, "weir_lining": "concrete"},
        ]
    result = route_through_basin(**args)
    assert result.depth_m[0] == 0.4
    assert max(result.depth_m) > 0.4
    assert 0.4 <= result.depth_m[-1] < max(result.depth_m)
    peak = result.depth_m.index(max(result.depth_m))
    assert all(a >= b for a, b in zip(result.depth_m[peak:], result.depth_m[peak + 1:]))
    assert max(result.mound_height_m) > 0
    assert all(d >= 0.4 and m <= d - 0.4 + 0.00011
               for d, m in zip(result.depth_m, result.mound_height_m))
    assert all(math.isfinite(x) and x >= 0 for x in result.infiltration_rate_m_per_day)
    engine = engines[0]
    taus = np.maximum(engine.time - np.asarray(engine.t_history), 1e-8)
    denom = np.sqrt(4 * engine.alpha * taus)
    kernel = erf(np.asarray(engine.L_history) / 2 / denom) * erf(
        np.asarray(engine.W_history) / 2 / denom)
    assert engine.H_m == pytest.approx(
        np.dot(engine.R_history, kernel) * 300 / engine.Sy, abs=1e-12)
    for i, inflow in enumerate(result.cumulative_inflow_m3):
        assert result.initial_storage_m3 + inflow == pytest.approx(
            result.storage_volume_m3[i] + result.cumulative_infiltration_m3[i]
            + result.cumulative_structure_outflow_m3[i], abs=2e-6)
    if with_outlet:
        assert result.cumulative_structure_outflow_m3[-1] > 0
    summary = summarise_timeseries(result, 20, 20, 4, 1_000)
    assert summary["reached_equilibrium"] is False


def test_saturated_engine_has_no_singular_gradient():
    basin = GAH3D_Basin(Ks=1e-5, psi=0.1, Sy=0.25, b=10,
                        L=8, W=5, D_gw=0)
    assert basin.predict_potential_infil(60, 0) == 0
    assert basin.predict_potential_infil(60, 0.2) > 0
    flux = basin.step(60, 0.2)
    assert flux > 0 and 0 < basin.H_m <= 0.2
    assert basin.cum_recharge == pytest.approx(basin.F)


def test_groundwater_at_invert_routes_without_initial_water():
    args = inputs()
    args["design_gwl_m_ahd"] = 10
    result = route_through_basin(**args)
    assert result.equilibrium_depth_m == 0
    assert max(result.depth_m) > 0
    assert all(math.isfinite(x) and x >= 0 for x in result.storage_volume_m3)


def test_irregular_equilibrium_uses_invert_and_actual_crest():
    args = inputs()
    args["geometry"] = StageStorageGeometry(
        [StageStoragePoint(10, 10), StageStoragePoint(12, 30)],
        effective_floor_m_ahd=11,
    )
    args["design_gwl_m_ahd"] = 11
    result = route_through_basin(**args)
    assert result.equilibrium_depth_m == 1
    assert result.depth_m[0] == 1
    assert result.initial_storage_m3 == pytest.approx(args["geometry"].storage(1))
    args["design_gwl_m_ahd"] = 10.5
    partially_submerged = route_through_basin(**args)
    assert partially_submerged.equilibrium_depth_m == 0.5
    assert not partially_submerged.groundwater_connected
    assert partially_submerged.depth_m[0] == 0.5
    args["design_gwl_m_ahd"] = 12
    with pytest.raises(ValueError, match="basin crest"):
        route_through_basin(**args)


@pytest.mark.parametrize("depth", [-1, 1.21, float("nan")])
def test_invalid_initial_depth_rejected(depth):
    with pytest.raises(ValueError, match="Initial water depth"):
        route_through_basin(**inputs(), initial_depth_m=depth)


def test_initial_ponding_api_and_maintenance_share_start_state():
    external = [{
        "filename": "event_120m.csv", "duration_minutes": 120,
        "timestep_minutes": 30, "time_minutes": [0, 30, 60, 90],
        "discharge_cms": [0, 0.03, 0.03, 0], "source_format": "csv", "flow_column": "flow",
    }]
    payload = {
        "basin_base_length_m": 8, "basin_base_width_m": 5, "basin_side_slope_ratio": 4,
        "basin_max_depth_m": 1.2, "surface_level_m_ahd": 10, "design_gwl_m_ahd": 10.4,
        "initial_depth_m": 0.6, "external_hydrographs": external,
        "vertical_k_mm_per_hr": 50, "initial_moisture_deficit": 0.2,
        "capillary_suction_head_m": 0.15, "specific_yield": 0.25,
        "design_drain_time_hours": 72,
    }
    design = run_design_analysis(DesignAnalysisRequest.model_validate(payload).model_dump())
    series = design["model_runs"][0]["timeseries"]
    assert series["depth_m"][0] == 0.6
    assert series["equilibrium_depth_m"] == pytest.approx(0.4)
    maintenance = CloggingAnalysisRequest.model_validate({
        **payload, "latitude": -31.95, "longitude": 115.86, "catchments": [],
        "design_aep_percent": 5, "critical_duration_minutes": 120, "critical_pattern_rank": 4,
        "clogging_years": 1, "final_k_cl_m_per_day": 0.1, "final_l_cl_m": 0.1,
    })
    timeline = run_clogging_analysis(maintenance.model_dump())["timeline"]
    assert timeline[0]["depth_summary"] == design["model_runs"][0]["depth_summary"]
    assert timeline[0]["timeseries"]["depth_m"][0] == 0.6
    assert "Initial water depth" in design["model_selection_reason"]
    assert any("lower bound" in warning for warning in design["warnings"])
    with pytest.raises(ValidationError, match="basin crest"):
        DesignAnalysisRequest.model_validate({**payload, "design_gwl_m_ahd": 11.2})
    with pytest.raises(ValidationError, match="Initial water depth"):
        DesignAnalysisRequest.model_validate({**payload, "initial_depth_m": 1.3})
