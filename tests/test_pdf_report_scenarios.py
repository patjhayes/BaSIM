"""Exercise the browser PDF generator with real GAH-3D scenario results."""

import base64
import io
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from pypdf import PdfReader

from src.api.schemas import CloggingAnalysisRequest, DesignAnalysisRequest
from src.soakhydro.application.clogging import run_clogging_analysis
from src.soakhydro.application.design import run_design_analysis
from src.soakhydro.hydraulics.dem_extractor import extract_dem


ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
NAMES = ("greenfield", "dem", "uniform", "base_only", "separate", "connected_outlet", "first_flush")


def _dem():
    rows = [[2] * 10 for _ in range(10)]
    for row in range(1, 9):
        for col in range(1, 9):
            rows[row][col] = 0 if row in (4, 5) and col in (4, 5) else 1
    content = (b"ncols 10\nnrows 10\nxllcorner 100\nyllcorner 200\ncellsize 1\n" +
               "\n".join(" ".join(map(str, row)) for row in rows).encode())
    return extract_dem("basin.asc", content, epsg=7850, crest_elevation_m_ahd=3, base_slice_pct=10)


def _scenario(name):
    external = [{
        "filename": "event_120m.csv", "duration_minutes": 120,
        "timestep_minutes": 30, "time_minutes": [0, 30, 60, 90],
        "discharge_cms": [0, 0.005, 0.005, 0], "source_format": "csv", "flow_column": "flow",
    }]
    request = {
        "project_name": f"PDF {name}", "basin_base_length_m": 8, "basin_base_width_m": 5,
        "basin_side_slope_ratio": 4, "basin_max_depth_m": 1.2,
        "surface_level_m_ahd": 10, "design_gwl_m_ahd": 7, "base_aquifer_level_m_ahd": 0,
        "vertical_k_mm_per_hr": 50, "horizontal_k_mm_per_hr": 200,
        "initial_moisture_deficit": 0.2, "capillary_suction_head_m": 0.15,
        "specific_yield": 0.25, "design_drain_time_hours": 4,
        "initial_depth_m": 0, "basin_side_infil_enabled": True,
        "mound_rise_alpha": 0.65 if name == "greenfield" else 0,
        "basin_use_clogged_layer": False, "clogging_mode": "uniform",
        "external_hydrographs": external,
    }
    dem = None
    if name == "first_flush":
        request.update(
            external_hydrographs=[], first_flush_calculation=True,
            aep_percentages=[63.2], durations_minutes=[60], design_aep_percent=63.2,
        )
    if name == "dem":
        dem = _dem()
        assert len(dem["warnings"]) == 2
        request.update(
            geometry_mode="stage_storage", stage_storage=dem["stage_storage"],
            aspect_ratio=dem["aspect_ratio"], effective_floor_m_ahd=dem["z_eff"],
            hantush_area_m2=dem["base_area_m2"], surface_level_m_ahd=dem["z_min"],
            design_gwl_m_ahd=-1, base_aquifer_level_m_ahd=-10,
            basin_base_length_m=None, basin_base_width_m=None,
            basin_side_slope_ratio=None, basin_max_depth_m=None,
        )
    if name in ("uniform", "base_only", "separate"):
        request.update(basin_use_clogged_layer=True, clogging_mode=name,
                       basin_clogged_k_m_per_day=0.05, basin_clogged_thickness_m=0.06)
    if name == "separate":
        request.update(batter_clogged_k_m_per_day=0.03, batter_clogged_thickness_m=0.04)
    if name == "connected_outlet":
        request.update(
            design_gwl_m_ahd=10.4, initial_depth_m=0.6,
            hydraulic_structures=[{"type": "weir", "name": "Test weir",
                                   "weir_crest_level_m_ahd": 10.1,
                                   "weir_length_m": 0.05, "weir_lining": "concrete"}],
        )
    design = run_design_analysis(DesignAnalysisRequest.model_validate(request).model_dump())
    maintenance = CloggingAnalysisRequest.model_validate({
        **request, "latitude": -31.95, "longitude": 115.86,
        "catchments": [{}] if name == "first_flush" else [],
        "design_aep_percent": 63.2 if name == "first_flush" else 5,
        "critical_duration_minutes": 60 if name == "first_flush" else 120,
        "critical_pattern_rank": 5 if name == "first_flush" else 4,
        "clogging_years": 1, "final_k_cl_m_per_day": 0.1, "final_l_cl_m": 0.1,
    })
    clogging = run_clogging_analysis(maintenance.model_dump())
    return {"request": request, "design": design, "clogging": clogging, "dem": dem}


@pytest.fixture(scope="module")
def reports():
    node = shutil.which("node")
    if not node:
        pytest.fail("Node.js is required for PDF tests; run npm ci in frontend first.")
    scenarios = [_scenario(name) for name in NAMES]
    scenarios.append({**scenarios[0], "skipMaintenance": True})
    scenarios.append({**scenarios[NAMES.index("first_flush")], "rerunWithAlpha": True})
    process = subprocess.run(
        [node, str(FRONTEND / "tests" / "support" / "pdf-scenario-runner.js")],
        input=json.dumps(scenarios, allow_nan=False), text=True, capture_output=True,
        cwd=FRONTEND, timeout=180, check=False,
    )
    assert process.returncode == 0, f"PDF runner failed:\n{process.stderr}\n{process.stdout}"
    return dict(zip((*NAMES, "without_maintenance", "two_reports"), zip(scenarios, json.loads(process.stdout))))


@pytest.mark.parametrize("name", NAMES)
def test_scenario_pdf_contains_real_result_and_fits_page(name, reports):
    scenario, report = reports[name]
    content = base64.b64decode(report["pdf"], validate=True)
    assert content.startswith(b"%PDF-") and len(content) > 2000
    reader = PdfReader(io.BytesIO(content), strict=True)
    assert len(reader.pages) >= 3
    text = "\n".join(page.extract_text() for page in reader.pages)
    assert not re.search(r"\b(?:NaN|undefined|None|null)\b", text)
    assert "GAH-3D Basin Design Report" in text
    assert "Event mass balance" in text
    assert "7. Clogging Assessment (Maintenance Planning)" in text
    assert "Maintenance Planning was not run" not in text
    assert "Mound rise factor (alpha)" in text
    if name == "greenfield":
        assert "0.65" in text
    summary = scenario["design"]["model_runs"][0]["depth_summary"]
    assert f'{summary["peak_depth_m"]:.3f}' in text
    assert f'{summary["max_storage_m3"]:.2f}' in text
    assert f'{summary["drain_time_hours"]:.2f}' in text
    assert len(report["imageBounds"]) >= (6 if name == "dem" else 5)
    for image in report["imageBounds"]:
        assert image["x"] >= 40 and image["y"] >= 40
        assert image["x"] + image["width"] <= image["pageWidth"] - 40 + 0.01
        assert image["y"] + image["height"] <= image["pageHeight"] - 40 + 0.01
    if name in ("greenfield", "dem", "connected_outlet"):
        assert "Clean Soil" in text
    if name == "dem":
        assert "DEM-derived stage-storage" in text
        assert "DEM grid" in text and "GDA2020 / MGA zone 50" in text
        assert "DEM horizontal datum" in text and "Grid central scale factor" in text
        for warning in scenario["dem"]["grid_metadata"]["warnings"]:
            assert warning in text.replace("\n", " ")
        assert "Equivalent Hantush L x W" in text
        assert "DEM guardrail warnings" in text
        for warning in scenario["dem"]["warnings"]:
            assert warning.split(".")[0] in text.replace("\n", " ")
        assert "Crest exceeds the connected spill elevation" in text
        assert f'{scenario["dem"]["max_volume_m3"]:.2f}' in text
    if name in ("uniform", "base_only", "separate"):
        assert "Clogged Design / Existing Condition" in text
        assert {"uniform": "Uniform (Base & Batters)", "base_only": "Base Only (Clean Batters)",
                "separate": "Separate Base & Batters"}[name] in text
        assert "0.05 m/day / 0.06 m" in text
    if name == "uniform":
        assert "Batter clogged K / thickness" in text
        assert text.count("0.05 m/day / 0.06 m") >= 2
    if name == "base_only":
        assert "Clean soil (no clogged layer)" in text
    if name == "separate":
        assert "0.03 m/day / 0.04 m" in text
    if name == "connected_outlet":
        assert "Groundwater-connected" in text
        assert "Ambient standing-water depth" in text and "0.40 m" in text
        assert "Specified initial water depth" in text and "0.6 m" in text
        assert "Test weir" in text
        series = scenario["design"]["model_runs"][0]["timeseries"]
        assert series["cumulative_structure_outflow_m3"][-1] > 0
        assert f'{series["cumulative_structure_outflow_m3"][-1]:.4f}' in text
    if name == "first_flush":
        first_flush = scenario["design"]["first_flush"]
        design_request = next(item["body"] for item in report["requests"] if item["type"] == "design")
        maintenance_request = next(item["body"] for item in report["requests"] if item["type"] == "clogging")
        assert design_request["aep_percentages"] == [63.2]
        assert design_request["durations_minutes"] == [60]
        assert design_request["pattern_rank"] == 5
        assert maintenance_request["first_flush_calculation"] is True
        assert maintenance_request["design_aep_percent"] == 63.2
        assert maintenance_request["critical_duration_minutes"] == 60
        assert maintenance_request["critical_pattern_rank"] == 5
        assert "First Flush Calculation - 1 EY, 1 hour" in text
        assert f'{first_flush["peak_water_level_m_ahd"]:.3f} m AHD' in text
        assert f'{first_flush["total_infiltration_m3"]:.2f} m3' in text
        assert "annual pollutant removal is not calculated" in text


def test_report_without_maintenance_marks_clogging_unassessed(reports):
    scenario, report = reports["without_maintenance"]
    reader = PdfReader(io.BytesIO(base64.b64decode(report["pdf"], validate=True)), strict=True)
    text = " ".join(page.extract_text() for page in reader.pages).replace("\n", " ")
    assert "GAH-3D Basin Design Report" in text
    assert "Maintenance Planning was not run." in text
    assert "End-of-life clogging performance has not been assessed in this report." in text
    assert f'{scenario["design"]["model_runs"][0]["depth_summary"]["peak_depth_m"]:.3f}' in text
    assert not any(item["type"] == "clogging" for item in report["requests"])


def test_report_after_clearing_and_rerunning_with_alpha(reports):
    _, report = reports["two_reports"]
    assert len(report["pdfs"]) == 2
    design_requests = [item["body"] for item in report["requests"] if item["type"] == "design"]
    maintenance_requests = [item["body"] for item in report["requests"] if item["type"] == "clogging"]
    assert [item["mound_rise_alpha"] for item in design_requests] == [0, 0.5]
    assert maintenance_requests[0]["mound_rise_alpha"] == 0.5
    texts = [
        " ".join(page.extract_text() for page in PdfReader(
            io.BytesIO(base64.b64decode(pdf, validate=True)), strict=True
        ).pages).replace("\n", " ")
        for pdf in report["pdfs"]
    ]
    assert "Maintenance Planning was not run." in texts[0]
    assert "Maintenance Planning was not run." not in texts[1]
    assert "Mound rise factor (alpha) 0.5" in texts[1]
    assert "Median peak ponded depth for each storm duration" in texts[1]
