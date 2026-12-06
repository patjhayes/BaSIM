from __future__ import annotations

import json
from pathlib import Path

import pytest

from soakhydro.application.clogging import run_clogging_analysis
from soakhydro.application.common import select_model_critical
from soakhydro.application.design import DesignRequest, run_design_analysis
from soakhydro.config import DEFAULT_DURATIONS_MIN
from soakhydro.models.common import AEP
from soakhydro.models.results import HydrographResult, SoakwellTimeSeries
from soakhydro.pipeline import DataRepository
from src.api.schemas import CloggingAnalysisRequest, DesignAnalysisRequest


FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "gah_baseline"


def _fixture(name: str) -> dict:
    with (FIXTURE_DIR / name).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _json_normalize(payload: dict) -> dict:
    return json.loads(json.dumps(payload))


def _assert_baseline_with_dry_tail_correction(actual, expected, path="", last=False):
    if isinstance(expected, dict):
        assert actual.keys() == expected.keys(), path
        for key in expected:
            _assert_baseline_with_dry_tail_correction(actual[key], expected[key], f"{path}/{key}")
    elif isinstance(expected, list):
        assert len(actual) == len(expected), path
        for index, (current, baseline) in enumerate(zip(actual, expected)):
            _assert_baseline_with_dry_tail_correction(
                current, baseline, f"{path}[{index}]", index == len(expected) - 1
            )
    elif actual != expected:
        # The old router could infiltrate slightly more than the water available
        # on the final dry timestep when batter footprint scaling was active.
        summary = path.endswith("/total_infiltration_m3")
        tail = last and any(field in path for field in (
            "basin_routing_cum_infil", "basin_routing_infil",
            "cumulative_infiltration_m3", "storage_volume_m3",
            "infiltration_rate_m_per_day",
        ))
        assert summary or tail, path
        assert actual == pytest.approx(expected, abs=0.006), path


def test_design_result_matches_basim_baseline() -> None:
    actual = run_design_analysis(_fixture("design_request.json"))

    balance = actual.pop("basin_routing_balance")
    assert set(balance) == set(actual["basin_routing_depths"])
    for duration, events in balance.items():
        assert set(events) == set(actual["basin_routing_depths"][duration])
    _assert_baseline_with_dry_tail_correction(_json_normalize(actual), _fixture("design_result.json"))


def test_fifth_highest_depth_and_drawdown_are_selected_independently() -> None:
    routed = {}
    for duration in (60, 120):
        events = []
        for pattern in range(1, 11):
            depth = pattern + (10 if duration == 60 else 0)
            drain = 11 - pattern + (10 if duration == 120 else 0)
            hydrograph = HydrographResult(AEP.AEP_5, duration, pattern, [0], 1, 0, 0, 0)
            series = SoakwellTimeSeries(
                timestep_minutes=1,
                time_minutes=[duration + drain - 1, duration + drain],
                depth_m=[depth, 0],
            )
            events.append((depth, hydrograph, series))
        routed[duration] = events

    depth, _, drawdown, _ = select_model_critical(routed, pattern_rank=5)
    assert (depth.duration_minutes, depth.pattern_rank) == (60, 6)
    assert (drawdown.duration_minutes, drawdown.pattern_rank) == (120, 5)


def test_standard_design_defaults_to_fifth_highest() -> None:
    request = _fixture("design_request.json")
    request.pop("pattern_rank")
    request["durations_minutes"] = [60]
    api_request = DesignAnalysisRequest.model_validate(request).model_dump()
    direct = run_design_analysis(DesignRequest.model_validate(request))
    through_api = run_design_analysis(api_request)
    explicit = run_design_analysis({**request, "pattern_rank": 5})
    assert direct["model_runs"] == explicit["model_runs"]
    assert through_api["model_runs"] == explicit["model_runs"]


def test_generated_design_and_maintenance_forward_alpha(monkeypatch) -> None:
    from soakhydro.application import clogging, design

    seen = []
    for module in (design, clogging):
        original = module.route_through_basin

        def capture(*args, _original=original, **kwargs):
            seen.append(kwargs["mound_rise_alpha"])
            return _original(*args, **kwargs)

        monkeypatch.setattr(module, "route_through_basin", capture)
    design_request = {**_fixture("design_request.json"), "durations_minutes": [60],
                      "mound_rise_alpha": 0.75}
    run_design_analysis(DesignAnalysisRequest.model_validate(design_request).model_dump())
    design_count = len(seen)
    assert design_count > 0 and all(value == 0.75 for value in seen)
    maintenance_request = {**_fixture("clogging_request.json"), "mound_rise_alpha": 0.75,
                           "clogging_years": 1}
    run_clogging_analysis(CloggingAnalysisRequest.model_validate(maintenance_request).model_dump())
    assert len(seen) > design_count and all(value == 0.75 for value in seen)


def test_clogging_result_matches_basim_baseline() -> None:
    actual = run_clogging_analysis(_fixture("clogging_request.json"))

    _assert_baseline_with_dry_tail_correction(_json_normalize(actual), _fixture("clogging_result.json"))


def test_project_metadata_is_accepted_and_propagated() -> None:
    design_request = _fixture("design_request.json")
    design_request.update(
        {
            "project_name": "Harbour Basin Upgrade",
            "scenario_name": "Existing Conditions",
        }
    )
    design_contract = DesignAnalysisRequest.model_validate(design_request)
    design_result = run_design_analysis(design_contract.model_dump())

    clogging_request = _fixture("clogging_request.json")
    clogging_request.update(
        {
            "project_name": "Harbour Basin Upgrade",
            "scenario_name": "Year 10 Clogging",
        }
    )
    clogging_contract = CloggingAnalysisRequest.model_validate(clogging_request)

    assert design_result["project_name"] == "Harbour Basin Upgrade"
    assert design_result["scenario_name"] == "Existing Conditions"
    assert clogging_contract.project_name == "Harbour Basin Upgrade"
    assert clogging_contract.scenario_name == "Year 10 Clogging"


def test_clogging_year_zero_matches_equivalent_clean_design() -> None:
    clogging_request = _fixture("clogging_request.json")
    clogging_request["critical_pattern_rank"] = 5
    clogging_result = run_clogging_analysis(clogging_request)
    design_request = {
        "latitude": clogging_request["latitude"],
        "longitude": clogging_request["longitude"],
        "catchments": clogging_request["catchments"],
        "aep_percentages": [clogging_request["design_aep_percent"]],
        "durations_minutes": list(DEFAULT_DURATIONS_MIN),
        "design_aep_percent": clogging_request["design_aep_percent"],
        "pattern_rank": clogging_request["critical_pattern_rank"],
        "vertical_k_mm_per_hr": clogging_request["vertical_k_mm_per_hr"],
        "horizontal_k_mm_per_hr": clogging_request["horizontal_k_mm_per_hr"],
        "design_drain_time_hours": 72.0,
        "soil_moderation_factor": clogging_request["soil_moderation_factor"],
        "surface_level_m_ahd": clogging_request["surface_level_m_ahd"],
        "design_gwl_m_ahd": clogging_request["design_gwl_m_ahd"],
        "base_aquifer_level_m_ahd": clogging_request["base_aquifer_level_m_ahd"],
        "basin_base_length_m": clogging_request["basin_base_length_m"],
        "basin_base_width_m": clogging_request["basin_base_width_m"],
        "basin_side_slope_ratio": clogging_request["basin_side_slope_ratio"],
        "basin_max_depth_m": clogging_request["basin_max_depth_m"],
        "initial_moisture_deficit": clogging_request["initial_moisture_deficit"],
        "capillary_suction_head_m": clogging_request["capillary_suction_head_m"],
        "specific_yield": clogging_request["specific_yield"],
        "basin_side_infil_enabled": clogging_request["basin_side_infil_enabled"],
        "use_live_data": False,
    }
    design_result = run_design_analysis(design_request)

    clean_year = clogging_result["timeline"][0]
    clean_design = design_result["model_runs"][0]
    assert clean_year["depth_summary"] == clean_design["depth_summary"]
    assert clean_year["drawdown_summary"] == clean_design["drawdown_summary"]


def test_generated_storms_use_stage_storage_geometry() -> None:
    request = _fixture("design_request.json")
    request.update({
        "geometry_mode": "stage_storage",
        "stage_storage": [
            {"elevation_m_ahd": 10, "area_m2": 10},
            {"elevation_m_ahd": 11, "area_m2": 20},
            {"elevation_m_ahd": 12, "area_m2": 30},
        ],
        "basin_base_length_m": None,
        "basin_base_width_m": None,
        "basin_side_slope_ratio": None,
        "basin_max_depth_m": None,
    })
    result = run_design_analysis(DesignAnalysisRequest.model_validate(request).model_dump())
    assert result["basin_geometry"]["max_storage_m3"] == 40
    assert result["basin_geometry"]["stage_storage"][1]["volume_m3"] == 15
    assert result["model_runs"]


@pytest.mark.parametrize("stage_storage", [False, True])
def test_first_flush_is_main_one_hour_one_ey_upper_middle_response(stage_storage) -> None:
    request = _fixture("design_request.json")
    if stage_storage:
        request.update({
            "geometry_mode": "stage_storage",
            "stage_storage": [
                {"elevation_m_ahd": 20, "area_m2": 10},
                {"elevation_m_ahd": 21, "area_m2": 20},
            ],
        })
    result = run_design_analysis(
        DesignAnalysisRequest.model_validate({**request, "first_flush_calculation": True}).model_dump()
    )
    first = result["first_flush"]
    response = result["model_runs"][0]["depth_summary"]
    assert set(result["basin_routing_depths"]) == {60}
    assert {(row["aep"], row["duration_minutes"]) for row in result["runoff_table"]} == {("63.2%", 60)}
    assert len(result["runoff_table"]) == 10
    depths = result["basin_routing_depths"][60]
    ranked = sorted(depths.items(), key=lambda item: max(item[1]), reverse=True)
    assert first["pattern_rank"] == ranked[4][0] == response["critical_pattern_rank"]
    assert first["peak_depth_m"] == response["peak_depth_m"]
    invert = 20 if stage_storage else 10
    assert first["peak_water_level_m_ahd"] == pytest.approx(invert + response["peak_depth_m"])
    assert first["total_infiltration_m3"] == response["total_infiltration_m3"]
    assert first["duration_minutes"] == 60 and first["aep_percent"] == 63.2


def test_first_flush_rejects_missing_ensemble_and_external_hydrographs(monkeypatch) -> None:
    request = _fixture("design_request.json")
    original = DataRepository.fetch_temporal_patterns

    def missing_first_flush(self, project):
        if project.settings.ae_ps == (AEP.AEP_63_2,):
            return {}
        return original(self, project)

    monkeypatch.setattr(DataRepository, "fetch_temporal_patterns", missing_first_flush)
    with pytest.raises(ValueError, match="requires all 10"):
        run_design_analysis({**request, "first_flush_calculation": True})
    with pytest.raises(ValueError, match="requires generated ARR rainfall"):
        run_design_analysis({**request, "first_flush_calculation": True, "external_hydrographs": [{}]})


def test_first_flush_with_one_hour_main_design():
    request = _fixture("design_request.json")
    result = run_design_analysis({**request, "durations_minutes": [60], "first_flush_calculation": True})
    assert set(result["basin_routing_depths"]) == {60}
    assert result["first_flush"]["duration_minutes"] == 60
    assert result["first_flush"]["peak_water_level_m_ahd"] >= request["surface_level_m_ahd"]
    assert result["first_flush"]["total_infiltration_m3"] >= 0


def test_first_flush_maintenance_uses_the_same_ensemble_and_response():
    request = _fixture("design_request.json")
    request.update(first_flush_calculation=True, design_drain_time_hours=72)
    design = run_design_analysis(request)
    maintenance = run_clogging_analysis({
        **request, "catchments": [{}], "design_aep_percent": 63.2,
        "critical_duration_minutes": 60, "critical_pattern_rank": 5,
        "clogging_years": 1, "final_k_cl_m_per_day": 0.1, "final_l_cl_m": 0.1,
    })
    assert maintenance["timeline"][0]["depth_summary"] == design["model_runs"][0]["depth_summary"]