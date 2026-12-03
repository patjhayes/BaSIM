from __future__ import annotations

import json
from pathlib import Path

import pytest

from soakhydro.application.clogging import run_clogging_analysis
from soakhydro.application.design import run_design_analysis
from soakhydro.config import DEFAULT_DURATIONS_MIN
from soakhydro.models.common import AEP
from soakhydro.pipeline import DataRepository
from src.api.schemas import CloggingAnalysisRequest, DesignAnalysisRequest


FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "gah_baseline"


def _fixture(name: str) -> dict:
    with (FIXTURE_DIR / name).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _json_normalize(payload: dict) -> dict:
    return json.loads(json.dumps(payload))


def test_design_result_matches_basim_baseline() -> None:
    actual = run_design_analysis(_fixture("design_request.json"))

    assert _json_normalize(actual) == _fixture("design_result.json")


def test_clogging_result_matches_basim_baseline() -> None:
    actual = run_clogging_analysis(_fixture("clogging_request.json"))

    assert _json_normalize(actual) == _fixture("clogging_result.json")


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
def test_first_flush_is_independent_and_uses_upper_middle_peak_response(stage_storage) -> None:
    request = _fixture("design_request.json")
    if stage_storage:
        request.update({
            "geometry_mode": "stage_storage",
            "stage_storage": [
                {"elevation_m_ahd": 20, "area_m2": 10},
                {"elevation_m_ahd": 21, "area_m2": 20},
            ],
        })
    main = run_design_analysis(request)
    with_first_flush = run_design_analysis(
        DesignAnalysisRequest.model_validate({**request, "first_flush_calculation": True}).model_dump()
    )
    expected = run_design_analysis({
        **request, "aep_percentages": [63.2], "design_aep_percent": 63.2,
        "durations_minutes": [60], "pattern_rank": 5,
    })
    first = with_first_flush.pop("first_flush")
    assert with_first_flush == main
    response = expected["model_runs"][0]["depth_summary"]
    depths = expected["basin_routing_depths"][60]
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