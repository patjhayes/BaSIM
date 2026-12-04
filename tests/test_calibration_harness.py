import csv
import json
from datetime import datetime, timedelta

import numpy as np
import pytest

from scripts import calibrate_event as calibration
from src.soakhydro.hydraulics.routing import route_through_basin
from src.soakhydro.models.common import AEP
from src.soakhydro.models.results import HydrographResult


def write_series(path, column, values, start=datetime(2025, 1, 1), step=5):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["timestamp", column])
        for i, value in enumerate(values):
            writer.writerow([(start + timedelta(minutes=i * step)).isoformat(), value])


@pytest.fixture
def twin(tmp_path):
    n = 48
    step = 5
    node_rates = np.zeros(n + 1)
    node_rates[2:10] = [0.005, 0.015, 0.03, 0.04, 0.04, 0.03, 0.015, 0.005]
    rates = (node_rates[:-1] + node_rates[1:]) / 2
    hydro = HydrographResult(AEP.AEP_5, n * step, 1, rates.tolist(), step,
                             float(max(rates)), float(sum(rates) * step * 60), 30)
    routed = route_through_basin(
        hydro, 8, 5, 4, 1.2, 50, 250, 4, 0.5, 0.2, 0.15, 0.25, 10, 7, 0,
        True, 0.18, 0.1, True,
    )
    rng = np.random.default_rng(42)
    observed = 10 + np.array([0] + routed.depth_m[:n]) + rng.normal(0, 0.0003, n + 1)
    write_series(tmp_path / "stage.csv", "level_m_ahd", observed)
    write_series(tmp_path / "flow.csv", "discharge_cms", node_rates)
    event = {
        "name": "storm", "role": "calibration", "start": "2025-01-01T00:00:00",
        "end": "2025-01-01T04:00:00", "timestep_minutes": step,
        "stage": {"path": "stage.csv"}, "inflow": {"type": "hydrograph", "path": "flow.csv"},
    }
    config = {
        "geometry": {"mode": "trapezoidal", "base_length_m": 8, "base_width_m": 5,
                     "side_slope_ratio": 4, "max_depth_m": 1.2, "surface_level_m_ahd": 10},
        "routing": {"design_gwl_m_ahd": 7, "base_aquifer_level_m_ahd": 0,
                    "design_drain_time_hours": 4, "soil_moderation_factor": 0.5,
                    "initial_moisture_deficit": 0.2, "capillary_suction_head_m": 0.15,
                    "use_clogged_layer": True, "clogging_mode": "uniform",
                    "clogged_thickness_m": 0.1},
        "parameters": {"vertical_k_mm_per_hr": {"value": 50},
                       "horizontal_k_mm_per_hr": {"value": 250},
                       "specific_yield": {"value": 0.25},
                       "clogged_k_m_per_day": {"value": 0.5, "free": True, "bounds": [0.04, 0.8]}},
        "events": [event],
    }
    return config


def test_twin_fit_outputs_and_blind_validation(tmp_path, twin):
    twin["events"].append({**twin["events"][0], "name": "second"})
    twin["events"].append({**twin["events"][0], "name": "heldout", "role": "validation"})
    output = tmp_path / "fit"
    summary = calibration.run(twin, tmp_path, "optimize", output)
    assert summary["best_parameters"]["clogged_k_m_per_day"] == pytest.approx(0.18, rel=0.1)
    assert set(summary["events"]) == {"storm", "second"}
    assert all(item["metrics"]["nse"] > 0.95 for item in summary["events"].values())
    for name in ("storm", "second"):
        assert (output / f"{name}_fit.png").stat().st_size > 0
        with (output / f"{name}_comparison.csv").open() as handle:
            rows = list(csv.DictReader(handle))
        assert len(rows) == 49
        assert set(rows[0]) == {"time_minutes", "obs_stage_m", "sim_stage_m", "residual_m",
                                "mound_height_m", "inflow_cms"}
        assert float(rows[0]["sim_stage_m"]) == 10
    saved = json.loads((output / "calibration_summary.json").read_text(encoding="utf-8"))
    assert saved["best_parameters"] == summary["best_parameters"]
    twin["events"][0]["stage"] = {"path": "nonexistent.csv"}
    validation = calibration.run(twin, tmp_path, "validate", tmp_path / "validation", output / "best_params.json")
    assert set(validation["events"]) == {"heldout"}
    assert validation["best_parameters"] == summary["best_parameters"]
    assert validation["optimization"] is None


def test_rainfall_volume_loss_and_lag(tmp_path, twin):
    write_series(tmp_path / "rain.csv", "rainfall_mm", [0, 2, 2, 0, 0, 0, 0, 0, 0])
    event_config = {**twin["events"][0], "end": "2025-01-01T00:40:00",
                    "inflow": {"type": "rainfall", "path": "rain.csv", "sample_interval_minutes": 5,
                               "catchment_area_ha": 1, "runoff_coefficient": 0.5,
                               "initial_loss_mm": 1}}
    event = calibration._load_event(event_config, tmp_path, 10)
    rates, rainfall = calibration._forcing(event, {})
    assert sum(rainfall) == pytest.approx(4)
    assert sum(rates) * 300 == pytest.approx(15)
    event.forcing_options["time_of_concentration_min"] = 5
    lagged, _ = calibration._forcing(event, {})
    assert lagged[0] < rates[0]
    assert 0 < sum(lagged) * 300 < 15
    assert sum(lagged) * 300 == pytest.approx(15, rel=0.003)


def test_irregular_geometry_baseline_and_stage_cleaning(tmp_path, twin):
    (tmp_path / "geometry.csv").write_text(
        "elevation_m_ahd,area_m2\n10,40\n11.2,100\n", encoding="utf-8")
    twin["geometry"] = {"mode": "dem", "stage_storage_csv": "geometry.csv",
                        "effective_floor_m_ahd": 10.1}
    twin["events"][0]["baseline"] = {"anchor": "initial_depth", "window_minutes": 0}
    twin["events"][0]["stage"]["spike_filter_threshold_m"] = 1
    summary = calibration.run(twin, tmp_path, "single", tmp_path / "single")
    assert summary["events"]["storm"]["initial_depth_m"] >= 0
    assert summary["events"]["storm"]["baseline_stage_m_ahd"] is not None


@pytest.mark.parametrize("initial,gwl,expected", [(0.4, 7, 10.4), (0, 10.3, 10.3)])
def test_standing_water_alignment(tmp_path, twin, initial, gwl, expected):
    twin["routing"]["initial_depth_m"] = initial
    twin["routing"]["design_gwl_m_ahd"] = gwl
    geometry, dimensions = calibration._geometry(twin["geometry"], tmp_path)
    event = calibration._load_event(twin["events"][0], tmp_path, 10)
    parameters = {key: value["value"] for key, value in twin["parameters"].items()}
    simulation = calibration._simulate(event, geometry, dimensions, twin["routing"], parameters)
    assert simulation["times"][0:2] == pytest.approx([0, 5])
    assert simulation["obs_sim"][0] == pytest.approx(expected)
    assert simulation["obs_sim"][1] == pytest.approx(simulation["stage"][1])


def test_single_spike_and_missing_observation_are_reported(tmp_path, twin):
    data = [10.0, 10.1, 15.0, 10.1, "", 10.0]
    write_series(tmp_path / "spike.csv", "level_m_ahd", data)
    event = {**twin["events"][0], "end": "2025-01-01T00:25:00",
             "stage": {"path": "spike.csv", "spike_filter_threshold_m": 0.5}}
    parsed = calibration._load_event(event, tmp_path, 10)
    assert parsed.removed_missing == 1
    assert parsed.corrected_spikes == 1
    assert parsed.observed_stage[2] == pytest.approx(10.1)


def test_rejects_extrapolation_and_invalid_parameter_file(tmp_path, twin):
    write_series(tmp_path / "short.csv", "discharge_cms", [0, 0])
    twin["events"][0]["inflow"]["path"] = "short.csv"
    with pytest.raises(ValueError, match="cover the entire event"):
        calibration.run(twin, tmp_path, "single", tmp_path / "single")
    twin["events"][0]["role"] = "validation"
    params = tmp_path / "params.json"
    params.write_text('{"best_parameters": {}}', encoding="utf-8")
    with pytest.raises(ValueError, match="exactly match"):
        calibration.run(twin, tmp_path, "validate", tmp_path / "validation", params)


def test_cli_yaml_and_global_optimization(tmp_path, twin):
    import yaml

    twin["events"][0]["end"] = "2025-01-01T00:40:00"
    twin["routing"]["design_drain_time_hours"] = 0.1
    twin["optimization"] = {"objective": "rmse_plus_peak", "peak_weight": 0.5,
                            "max_iterations": 100, "seed": 7}
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(twin), encoding="utf-8")
    output = tmp_path / "global"
    assert calibration.main(["--config", str(path), "--mode", "optimize",
                             "--global-search", "--output-dir", str(output)]) == 0
    summary = json.loads((output / "calibration_summary.json").read_text(encoding="utf-8"))
    assert summary["optimization"]["method"] == "differential_evolution"
    assert summary["optimization"]["objective"] == "rmse_plus_peak"


def test_alpha_default_fixed_and_legacy_validation(tmp_path, twin, monkeypatch):
    import soakhydro.hydraulics.routing as routing

    original = routing.GAH3D_Basin
    seen = []

    def capture(*args, **kwargs):
        seen.append(kwargs["mound_rise_alpha"])
        return original(*args, **kwargs)

    monkeypatch.setattr(routing, "GAH3D_Basin", capture)
    geometry, dimensions = calibration._geometry(twin["geometry"], tmp_path)
    event = calibration._load_event(twin["events"][0], tmp_path, 10)
    params = {name: spec["value"] for name, spec in twin["parameters"].items()}
    implicit = calibration._simulate(event, geometry, dimensions, twin["routing"], params)
    explicit = calibration._simulate(event, geometry, dimensions, twin["routing"],
                                     {**params, "mound_rise_alpha": 0})
    np.testing.assert_array_equal(implicit["stage"], explicit["stage"])
    np.testing.assert_array_equal(implicit["mound"], explicit["mound"])
    seen.clear()
    default = calibration.run(twin, tmp_path, "single", tmp_path / "default")
    assert seen == [0.0]
    assert default["mound_rise_alpha_settings"] == {"value": 0.0, "free": False, "bounds": [0, 1]}
    twin["parameters"]["mound_rise_alpha"] = {"value": 0.4, "bounds": [0, 0.8]}
    fixed = calibration.run(twin, tmp_path, "single", tmp_path / "fixed")
    assert seen[-1] == 0.4
    assert fixed["best_parameters"]["mound_rise_alpha"] == 0.4
    saved = json.loads((tmp_path / "fixed" / "best_params.json").read_text(encoding="utf-8"))
    assert saved["mound_rise_alpha_settings"] == {"value": 0.4, "free": False, "bounds": [0, 0.8]}
    twin["events"][0]["role"] = "validation"
    del twin["parameters"]["mound_rise_alpha"]
    legacy = {key: value for key, value in default["best_parameters"].items()
              if key != "mound_rise_alpha"}
    path = tmp_path / "legacy.json"
    path.write_text(json.dumps({"best_parameters": legacy}), encoding="utf-8")
    validated = calibration.run(twin, tmp_path, "validate", tmp_path / "legacy", path)
    assert validated["best_parameters"]["mound_rise_alpha"] == 0
    assert seen[-1] == 0


def test_alpha_fit_and_engine_propagation(tmp_path, twin, monkeypatch):
    import soakhydro.hydraulics.routing as routing

    n = 144
    nodes = np.array([0] + [0.05] * 48 + [0.01] * 48 + [0.0] * 48)
    rates = (nodes[:-1] + nodes[1:]) / 2
    hydro = HydrographResult(AEP.AEP_5, n * 5, 1, rates.tolist(), 5,
                             float(max(rates)), float(sum(rates) * 300), 5)
    true_alpha = 0.4
    routed = route_through_basin(hydro, 8, 5, 4, 1.2, 100, 10, 4, 1, 0.2,
                                0.15, 0.15, 10, 9.8, 0, False, None, None,
                                mound_rise_alpha=true_alpha)
    write_series(tmp_path / "stage.csv", "level_m_ahd", 10 + np.array([0] + routed.depth_m[:n]))
    write_series(tmp_path / "flow.csv", "discharge_cms", nodes)
    twin["events"][0]["end"] = "2025-01-01T12:00:00"
    twin["routing"].update(design_gwl_m_ahd=9.8, soil_moderation_factor=1,
                           use_clogged_layer=False)
    twin["parameters"] = {
        "vertical_k_mm_per_hr": {"value": 100},
        "horizontal_k_mm_per_hr": {"value": 10},
        "specific_yield": {"value": 0.15},
        "mound_rise_alpha": {"value": 0.1, "free": True, "bounds": [0.1, 0.8]},
    }
    original = routing.GAH3D_Basin
    seen = []

    def capture(*args, **kwargs):
        seen.append(kwargs["mound_rise_alpha"])
        return original(*args, **kwargs)

    monkeypatch.setattr(routing, "GAH3D_Basin", capture)
    result = calibration.run(twin, tmp_path, "optimize", tmp_path / "fit-alpha")
    assert result["best_parameters"]["mound_rise_alpha"] == pytest.approx(true_alpha, abs=0.01)
    assert result["mound_rise_alpha_settings"]["bounds"] == [0.1, 0.8]
    assert result["warnings"] == []
    assert len(set(seen)) > 2
    assert result["best_parameters"]["mound_rise_alpha"] in seen
    twin["events"][0]["role"] = "validation"
    validated = calibration.run(twin, tmp_path, "validate", tmp_path / "validate-alpha",
                                tmp_path / "fit-alpha" / "best_params.json")
    assert validated["best_parameters"] == result["best_parameters"]
    assert seen[-1] == result["best_parameters"]["mound_rise_alpha"]


def test_alpha_unidentifiable_warning_and_bounds(tmp_path, twin):
    twin["parameters"]["mound_rise_alpha"] = {"value": 0, "free": True}
    twin["parameters"]["clogged_k_m_per_day"]["free"] = False
    result = calibration.run(twin, tmp_path, "optimize", tmp_path / "insensitive")
    assert "no detectable effect" in result["warnings"][0]
    assert result["mound_rise_alpha_settings"]["bounds"] == [0, 1]
    twin["parameters"]["mound_rise_alpha"]["bounds"] = [-1, 1]
    with pytest.raises(ValueError, match="nonnegative and increasing"):
        calibration.run(twin, tmp_path, "single", tmp_path / "invalid")
