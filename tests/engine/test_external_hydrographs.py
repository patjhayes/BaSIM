from __future__ import annotations

import pytest

from pydantic import ValidationError
from src.api.schemas import CloggingAnalysisRequest, DesignAnalysisRequest
from soakhydro.application.clogging import run_clogging_analysis
from soakhydro.application.design import run_design_analysis
from soakhydro.external_hydrographs import (
    duration_from_filename,
    parse_csv_hydrograph,
    parse_ts1_hydrograph,
)


@pytest.mark.parametrize(
    ("filename", "expected_minutes"),
    [
        ("event_30m.csv", 30),
        ("event_0030M.csv", 30),
        ("model_24h.ts1", 1_440),
        ("model_00024H.ts1", 1_440),
    ],
)
def test_duration_from_filename_accepts_leading_zero_variants(filename, expected_minutes):
    assert duration_from_filename(filename) == expected_minutes


@pytest.mark.parametrize("filename", ["event.csv", "0m.csv", "30m_1h.csv"])
def test_duration_from_filename_rejects_missing_zero_or_ambiguous_values(filename):
    with pytest.raises(ValueError, match="exactly one positive duration"):
        duration_from_filename(filename)


def test_csv_hydrograph_normalises_hours_and_litres_per_second():
    hydrograph = parse_csv_hydrograph(
        "inflow_002h.csv",
        b"time,flow\n0,0\n0.5,1000\n1,0\n",
        time_column="time",
        flow_column="flow",
        time_unit="hours",
        flow_unit="L/s",
    )

    assert hydrograph["duration_minutes"] == 120
    assert hydrograph["timestep_minutes"] == 30
    assert hydrograph["discharge_cms"] == [0.0, 1.0, 0.0]
    assert hydrograph["volume_m3"] == 1800.0


def test_ts1_hydrograph_uses_declared_units():
    hydrograph = parse_ts1_hydrograph(
        "run_0030m.ts1",
        b"! TUFLOW export\nTime (min),Flow (L/s)\n0,0\n15,500\n30,0\n",
    )

    assert hydrograph["duration_minutes"] == 30
    assert hydrograph["timestep_minutes"] == 15
    assert hydrograph["discharge_cms"] == [0.0, 0.5, 0.0]


def test_parser_rejects_uneven_time_steps():
    with pytest.raises(ValueError, match="evenly spaced"):
        parse_csv_hydrograph(
            "run_30m.csv",
            b"time,flow\n0,0\n10,1\n25,0\n",
            time_column="time",
            flow_column="flow",
            time_unit="minutes",
            flow_unit="m3/s",
        )


def _external_hydrographs():
    return [
        {
            "filename": "small_0030m.csv",
            "duration_minutes": 30,
            "timestep_minutes": 15.0,
            "time_minutes": [0.0, 15.0, 30.0],
            "discharge_cms": [0.0, 0.1, 0.0],
            "source_format": "csv",
            "flow_column": "flow",
        },
        {
            "filename": "large_001h.csv",
            "duration_minutes": 60,
            "timestep_minutes": 30.0,
            "time_minutes": [0.0, 30.0, 60.0],
            "discharge_cms": [0.0, 0.3, 0.0],
            "source_format": "csv",
            "flow_column": "flow",
        },
    ]


def _basin_inputs():
    return {
        "basin_base_length_m": 8.0,
        "basin_base_width_m": 5.0,
        "basin_side_slope_ratio": 4.0,
        "basin_max_depth_m": 1.2,
        "vertical_k_mm_per_hr": 50.0,
        "horizontal_k_mm_per_hr": None,
        "design_drain_time_hours": 24.0,
        "soil_moderation_factor": 0.5,
        "initial_moisture_deficit": 0.2,
        "capillary_suction_head_m": 0.15,
        "specific_yield": 0.25,
        "surface_level_m_ahd": 10.0,
        "design_gwl_m_ahd": 7.0,
        "base_aquifer_level_m_ahd": 0.0,
        "basin_side_infil_enabled": True,
    }


def test_external_design_compares_every_uploaded_event():
    result = run_design_analysis(
        {**_basin_inputs(), "external_hydrographs": _external_hydrographs()}
    )

    assert result["climate_scenario_label"] == "External hydrographs"
    assert [row["source_filename"] for row in result["runoff_table"]] == [
        "small_0030m.csv",
        "large_001h.csv",
    ]
    assert result["model_runs"][0]["depth_summary"]["source_filename"] == "large_001h.csv"
    balances = result["external_water_balance"]
    assert [entry["filename"] for entry in balances] == ["small_0030m.csv", "large_001h.csv"]
    assert balances[1]["inflow_cms"][:3] == [0.0, 0.3, 0.0]
    assert len(balances[1]["storage_m3"]) == len(balances[1]["time_minutes"])


def test_external_clogging_preserves_controlling_event_provenance():
    result = run_clogging_analysis(
        {
            **_basin_inputs(),
            "latitude": -31.95,
            "longitude": 115.86,
            "catchments": [],
            "design_aep_percent": 5.0,
            "critical_duration_minutes": 60,
            "critical_pattern_rank": 1,
            "clogging_years": 1,
            "final_k_cl_m_per_day": 0.1,
            "final_l_cl_m": 0.1,
            "external_hydrographs": _external_hydrographs(),
        }
    )

    assert len(result["timeline"]) == 2
    assert result["timeline"][0]["source_filename"] == "large_001h.csv"


def test_separate_clogging_contract_design_and_maintenance(monkeypatch):
    from soakhydro.application import clogging

    skin = {
        "basin_use_clogged_layer": True,
        "basin_clogged_k_m_per_day": 0.02,
        "basin_clogged_thickness_m": 0.1,
        "clogging_mode": "separate",
        "batter_clogged_k_m_per_day": 0.3,
        "batter_clogged_thickness_m": 0.05,
    }
    inputs = {**_basin_inputs(), **skin, "external_hydrographs": _external_hydrographs()}
    design = run_design_analysis(DesignAnalysisRequest.model_validate(inputs).model_dump())
    maintenance = CloggingAnalysisRequest.model_validate({
        **inputs, "latitude": -31.95, "longitude": 115.86, "catchments": [],
        "design_aep_percent": 5, "critical_duration_minutes": 60,
        "critical_pattern_rank": 1, "clogging_years": 2,
        "final_k_cl_m_per_day": 0.005, "final_l_cl_m": 0.2,
    })
    calls = []
    route = clogging.route_through_basin

    def capture_route(**kwargs):
        calls.append(kwargs)
        return route(**kwargs)

    monkeypatch.setattr(clogging, "route_through_basin", capture_route)
    timeline = run_clogging_analysis(maintenance.model_dump())["timeline"]
    assert "Separate clogging active" in design["model_selection_reason"]
    assert design["basin_geometry"]["batter_clogged_k_m_per_day"] == 0.3
    assert timeline[0]["depth_summary"] == design["model_runs"][0]["depth_summary"]
    assert timeline[0]["drawdown_summary"] == design["model_runs"][0]["drawdown_summary"]
    assert [year["k_cl_m_per_day"] for year in timeline] == pytest.approx([0.02, 0.01, 0.005])
    assert [year["l_cl_m"] for year in timeline] == pytest.approx([0.1, 0.15, 0.2])
    assert all(call["batter_clogged_k_m_per_day"] == 0.3
               and call["batter_clogged_thickness_m"] == 0.05 for call in calls)
    with pytest.raises(ValidationError, match="Separate batter clogging"):
        DesignAnalysisRequest.model_validate({**inputs, "batter_clogged_thickness_m": None})


def test_explicit_uniform_clogging_matches_legacy_request():
    inputs = {**_basin_inputs(), "external_hydrographs": _external_hydrographs(),
              "basin_use_clogged_layer": True, "basin_clogged_k_m_per_day": 0.02,
              "basin_clogged_thickness_m": 0.1}
    assert run_design_analysis(inputs) == run_design_analysis({**inputs, "clogging_mode": "uniform"})


def test_alpha_external_design_and_maintenance_contract(monkeypatch):
    from soakhydro.application import clogging, design

    inputs = {**_basin_inputs(), "external_hydrographs": _external_hydrographs(),
              "mound_rise_alpha": 0.65}
    maintenance = {**inputs, "latitude": -31.95, "longitude": 115.86, "catchments": [],
                   "design_aep_percent": 5, "critical_duration_minutes": 60,
                   "critical_pattern_rank": 1, "clogging_years": 1,
                   "final_k_cl_m_per_day": 0.1, "final_l_cl_m": 0.1}
    for model, payload in ((DesignAnalysisRequest, inputs), (CloggingAnalysisRequest, maintenance)):
        assert model.model_validate(payload).model_dump()["mound_rise_alpha"] == 0.65
        assert model.model_validate({k: v for k, v in payload.items() if k != "mound_rise_alpha"}).mound_rise_alpha == 0
        for invalid in (-0.01, 1.01, float("nan")):
            with pytest.raises(ValidationError):
                model.model_validate({**payload, "mound_rise_alpha": invalid})
    seen = []
    for module in (design, clogging):
        original = module.route_through_basin

        def capture(*args, _original=original, **kwargs):
            seen.append(kwargs["mound_rise_alpha"])
            return _original(*args, **kwargs)

        monkeypatch.setattr(module, "route_through_basin", capture)
    run_design_analysis(DesignAnalysisRequest.model_validate(inputs).model_dump())
    run_clogging_analysis(CloggingAnalysisRequest.model_validate(maintenance).model_dump())
    assert len(seen) == 6 and all(value == 0.65 for value in seen)


def _stage_storage():
    return {
        "geometry_mode": "stage_storage",
        "stage_storage": [
            {"elevation_m_ahd": 10, "area_m2": 10},
            {"elevation_m_ahd": 11, "area_m2": 20},
            {"elevation_m_ahd": 12, "area_m2": 30},
        ],
        "aspect_ratio": 2,
    }


@pytest.mark.parametrize("hantush_area", [None, 12])
def test_stage_storage_api_to_design_and_maintenance(hantush_area):
    payload = {
        **_basin_inputs(), **_stage_storage(),
        "basin_base_length_m": None, "basin_base_width_m": None,
        "basin_side_slope_ratio": None, "basin_max_depth_m": None,
        "design_drain_time_hours": 72,
        "hantush_area_m2": hantush_area,
        "external_hydrographs": _external_hydrographs(),
    }
    contract = DesignAnalysisRequest.model_validate(payload)
    result = run_design_analysis(contract.model_dump())
    geometry = result["basin_geometry"]
    assert geometry["stage_storage"][-1]["volume_m3"] == 40
    assert geometry["effective_floor_m_ahd"] == pytest.approx(10.25)
    assert geometry["base_length_m"] * geometry["base_width_m"] == pytest.approx(hantush_area or 20)
    assert result["model_runs"][0]["depth_summary"]["spilled"]

    maintenance = CloggingAnalysisRequest.model_validate({
        **payload, "latitude": -31.95, "longitude": 115.86, "catchments": [],
        "design_aep_percent": 5, "critical_duration_minutes": 60,
        "critical_pattern_rank": 1, "clogging_years": 1,
        "final_k_cl_m_per_day": 0.1, "final_l_cl_m": 0.1,
    })
    maintenance_result = run_clogging_analysis(maintenance.model_dump())
    assert (maintenance_result["timeline"][0]["depth_summary"]
            == result["model_runs"][0]["depth_summary"])


@pytest.mark.parametrize("change", [
    {"design_gwl_m_ahd": 12},
    {"stage_storage": [{"elevation_m_ahd": 10, "area_m2": 10}]},
    {"stage_storage": [
        {"elevation_m_ahd": 10, "area_m2": 10},
        {"elevation_m_ahd": 9, "area_m2": 20},
    ]},
    {"aspect_ratio": 0},
])
def test_invalid_stage_storage_rejected_by_api_contract(change):
    with pytest.raises(ValidationError):
        DesignAnalysisRequest.model_validate({**_stage_storage(), **change})
