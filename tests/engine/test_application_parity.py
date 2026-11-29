from __future__ import annotations

import json
from pathlib import Path

from soakhydro.application.clogging import run_clogging_analysis
from soakhydro.application.design import run_design_analysis
from soakhydro.config import DEFAULT_DURATIONS_MIN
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