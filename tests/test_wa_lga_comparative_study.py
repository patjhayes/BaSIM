"""Offline checks for the illustrative comparative study."""

import json
import math

import pytest

from studies.wa_lga_comparative import run_comparative_study as study


@pytest.mark.parametrize("case_id", study.CASES)
def test_routes_conserve_runoff_and_report_end_of_step_times(case_id):
    hydro = study.hydrograph(case_id, 60, "front")
    flat = study.flat_route(hydro, case_id)
    routes = [flat] + [study.basim_route(hydro, case_id, mode)
                       for mode in ("clean", "uniform", "base_only")]
    for route in routes:
        assert route["inflow"] == pytest.approx(hydro.runoff_volume_m3, abs=1e-5)
        assert abs(route["residual"]) < 1e-4
        assert route["time"][0] == hydro.timestep_minutes
        assert all(math.isfinite(x) and x >= 0 for x in route["depth"])
        assert all(math.isfinite(x) and x >= 0 for x in route["storage"])


@pytest.mark.parametrize("duration", study.RAINFALL_MM)
def test_hydrograph_covers_entire_event(duration):
    hydro = study.hydrograph("case1", duration, "back")
    assert len(hydro.discharge_cms) * hydro.timestep_minutes == duration
    expected = study.value(study.CASES["case1"], "catchment_ha") * study.value(study.RAINFALL_MM, duration) * 10
    assert hydro.runoff_volume_m3 == pytest.approx(expected)


def test_quick_study_writes_labeled_reproducible_outputs(tmp_path):
    output = tmp_path / "results"
    result = study.run_study(output, quick=True)
    saved = json.loads((output / "summary_metrics.json").read_text(encoding="utf-8"))
    assert set(saved["cases"]) == set(study.CASES)
    assert result["published_cross_check"]["independently_reproduced"] is False
    case1 = result["cases"]["case1"]["extremes"]
    case2 = result["cases"]["case2"]["extremes"]
    # These are fixed-geometry illustrative trends, not verified sizing claims.
    assert case1["flat"]["peak_storage_m3"] > case1["clean"]["peak_storage_m3"]
    assert case2["clean"]["peak_storage_m3"] > case2["flat"]["peak_storage_m3"]
    assert case2["clean"]["peak_mound_m"] == pytest.approx(0.3, abs=1e-4)
    assert (output / "summary_table.csv").exists()
    for case_id in study.CASES:
        assert (output / f"{case_id}_comparison.png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
        for rows in saved["cases"][case_id]["sweeps"].values():
            assert len(rows) == 2
            assert all(abs(row["mass_residual_m3"]) < 1e-4 for row in rows)
    report = (tmp_path / "WA_LGA_COMPARATIVE_STUDY.md").read_text(encoding="utf-8")
    assert "not for design" in report
    assert "not** a like-for-like" in report
    assert "hypothetical" in report
    assert "[ASSUMED:" in report and "[SOURCE:" in report
