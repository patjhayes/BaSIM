"""Exploratory flat-rate versus BaSIM comparisons; not design validation.

All numerical site inputs are annotated in CASES below. Rainfall and catchment
inputs are deliberately illustrative where the source does not identify a
corresponding basin-specific hydrograph or groundwater level.
"""
from __future__ import annotations

import csv
import json
import math
from pathlib import Path
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
STUDY = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from src.soakhydro.hydraulics.basin_geometry import StageStorageGeometry, StageStoragePoint
from src.soakhydro.hydraulics.routing import route_through_basin
from src.soakhydro.hydrology.engine import get_timestep
from src.soakhydro.hydrology.hyetograph import hyetograph_from_pattern
from src.soakhydro.models.common import AEP, DesignRainfall, TemporalPattern
from src.soakhydro.models.results import HydrographResult


def source(value, citation):
    return {"value": value, "provenance": f"[SOURCE: {citation}]"}


def assumed(value, reason):
    return {"value": value, "provenance": f"[ASSUMED: {reason}]"}


CASES = {
    "case1": {
        "title": "Carabooda Basin A — indicative deep sand",
        "base_area_m2": source(5910, "Carabooda PDF p.39, Table 6 (0.591 ha)"),
        "catchment_ha": source(17.68, "Carabooda PDF p.39, Table 6, effective impervious area"),
        "depth_m": source(1.0, "Carabooda PDF p.39, text following Table 6"),
        "slope": source(6.0, "Carabooda PDF p.39, basin-design assumptions"),
        "flat_k_m_day": source(8.0, "Carabooda PDF p.39; Nedlands PDF p.38"),
        "soil_k_m_day": assumed(15.0, "upper end of regional Spearwood range (Carabooda PDF p.23), not a Basin A measurement"),
        "invert_m_ahd": assumed(10.0, "arbitrary common vertical datum; actual Basin A invert not tabulated"),
        "gwl_m_ahd": assumed(3.0, "illustrative 7 m clearance below invert, not a paired Basin A groundwater observation"),
        "aquifer_base_m_ahd": assumed(-20.0, "illustrative aquifer base, not specified for Basin A"),
        "aspect_ratio": assumed(1.5, "area-preserving rectangular footprint; Basin A dimensions not provided"),
    },
    "case2": {
        "title": "Rockingham PB1 — hypothetical shallow groundwater",
        "base_area_m2": source(790, "Rockingham PDF p.30, Table 7-6, assumed infiltration area"),
        "catchment_ha": assumed(4.0, "illustrative effective impervious area; PB1-specific catchment not identified"),
        "depth_m": assumed(1.0, "illustrative basin depth; PB1-specific geometry not provided"),
        "slope": assumed(4.0, "illustrative batter slope; PB1-specific geometry not provided"),
        "flat_k_m_day": source(2.0, "Rockingham PDF p.30, basin assumptions"),
        "soil_k_m_day": assumed(2.0, "equal to the published model rate; not a measured PB1 soil conductivity"),
        "invert_m_ahd": assumed(10.0, "arbitrary vertical datum; PB1 invert not supplied"),
        "gwl_m_ahd": assumed(9.7, "hypothetical 0.3 m clearance; not a verified PB1 groundwater level"),
        "aquifer_base_m_ahd": assumed(0.0, "illustrative aquifer base; not specified for PB1"),
        "aspect_ratio": assumed(1.5, "area-preserving rectangular footprint; PB1 dimensions not provided"),
    },
    "case3": {
        "title": "Treeby FMA c2 — source-informed model",
        "base_area_m2": source(144, "Treeby PDF p.114, c2 PCSump stage table"),
        "catchment_ha": source(2.539, "Treeby PDF pp.113–114: 1.488 lots + 0.1 drainage + 0.24 POS + 0.711 road"),
        "depth_m": source(1.0, "Treeby PDF p.114: maximum level 29.53 minus invert 28.53 m AHD"),
        "slope": source(6.0, "Treeby PDF p.114, c2 PCSump geometry"),
        "flat_k_m_day": source(5.0, "Treeby PDF p.114, assumed saturated conductivity"),
        "soil_k_m_day": source(5.0, "Treeby PDF p.114, assumed saturated conductivity"),
        "invert_m_ahd": source(28.53, "Treeby PDF p.114, c2 stage table"),
        "gwl_m_ahd": source(27.0, "Treeby PDF p.114, c2 design groundwater level"),
        "aquifer_base_m_ahd": source(-20.0, "Treeby PDF p.114, c2 PCSump input"),
        "aspect_ratio": source(20.5 / 7.0, "Treeby PDF p.114, c2 base length 20.5 m and width 7 m"),
        "lot_area_ha": source(1.488, "Treeby PDF p.113, c2 catchment table"),
        "drainage_area_ha": source(0.1, "Treeby PDF p.113, c2 catchment table"),
        "pos_area_ha": source(0.24, "Treeby PDF p.114, c2 catchment table"),
        "road_area_ha": source(0.711, "Treeby PDF p.114, c2 catchment table"),
        "lot_initial_loss_mm": source(15, "Treeby PDF p.113, c2 catchment table"),
        "lot_continuing_loss_mm_h": source(5, "Treeby PDF p.113, c2 catchment table"),
        "drainage_runoff_fraction": source(0.9, "Treeby PDF p.113, 10% proportional loss"),
        "pos_runoff_fraction": source(0.1, "Treeby PDF p.114, 90% proportional loss"),
        "road_runoff_fraction": source(0.9, "Treeby PDF p.114, 10% proportional loss"),
        "hantush_area_m2": assumed(144, "use the published floor area as the fixed representative footprint"),
    },
}
COMMON = {
    "specific_yield": assumed(0.2, "representative drainable porosity; Treeby aquifer storage coefficient is 0.2 (PDF p.114), not necessarily identical"),
    "moisture_deficit": assumed(0.2, "illustrative effective Green-Ampt deficit; not supplied consistently"),
    "suction_m": assumed(0.15, "illustrative Green-Ampt suction; Treeby PCSump field is blank"),
    "horizontal_to_vertical_k": assumed(3.0, "illustrative anisotropy; sensitivity varies 1, 3, 5"),
    "soil_moderation": assumed(1.0, "avoid applying an unreported moderation factor to already selected comparison rates"),
    "clogged_k_m_day": assumed(0.1, "illustrative clogged skin, not measured at any cited site"),
    "clogged_thickness_m": assumed(0.1, "illustrative clogged skin, not measured at any cited site"),
    "drawdown_hours": assumed(4.0, "routing horizon extends to ten times this period; censored when not drained"),
    "pattern": assumed("three synthetic uniform, front-loaded, and back-loaded patterns",
                       "not official ARR temporal patterns; production hyetograph generator used"),
    "pattern_weights": assumed({"uniform": [1] * 10, "front": [4, 3, 2, 1, 1, 1, 1, 1, 1, 1],
                                "back": [1, 1, 1, 1, 1, 1, 1, 2, 3, 4]}, "ten equal-time bins, normalized"),
    "rainfall_transfer": assumed("Treeby 1% AEP depths applied to all cases",
                                 "illustrative cross-site transfer, not local design rainfall"),
    "runoff_c1_c2": assumed(1.0, "instantaneous runoff from effective impervious area; PB1 catchment itself is hypothetical"),
}
RAINFALL_MM = {
    15: assumed(24.0, "illustrative extrapolation; Treeby table begins at 30 minutes"),
    **{duration: source(depth, "Treeby PDF p.113, 1% AEP rainfall table") for duration, depth in
       [(30, 34.3), (60, 44.5), (120, 58.3), (180, 68.8), (360, 91.6),
        (720, 118), (1440, 144), (2880, 163), (4320, 173)]},
}
PATTERNS = COMMON["pattern_weights"]["value"]
STAGES = [
    (28.53, 144, 0), (28.98, 317, 104),
    (28.9801, 861, 105), (29.53, 1307, 701),
]


def value(mapping, key):
    return mapping[key]["value"]


def geometry(case_id):
    case = CASES[case_id]
    area, ratio = value(case, "base_area_m2"), value(case, "aspect_ratio")
    length, width = math.sqrt(area * ratio), math.sqrt(area / ratio)
    if case_id == "case3":
        geom = StageStorageGeometry(
            [StageStoragePoint(elevation, area, volume) for elevation, area, volume in STAGES],
            aspect_ratio=ratio, effective_floor_m_ahd=value(case, "invert_m_ahd"),
            hantush_area_m2=value(case, "hantush_area_m2"),
        )
    else:
        geom = None
    return length, width, geom


def hydrograph(case_id, duration, pattern_name):
    dt = math.gcd(duration, get_timestep(duration))
    weights = np.asarray(PATTERNS[pattern_name], dtype=float)
    fractions = np.cumsum(weights / weights.sum())
    depth = value(RAINFALL_MM, duration)
    rainfall = DesignRainfall(duration, AEP.AEP_1, depth, depth * 60 / duration)
    pattern = TemporalPattern(duration, 1, fractions)
    hyeto = hyetograph_from_pattern(pattern, rainfall, dt)
    if not math.isclose(sum(hyeto.depths_mm), depth, abs_tol=1e-9):
        raise ValueError(f"Rainfall is not conserved for {duration} minutes")
    flows = []
    case = CASES[case_id]
    initial_loss = value(case, "lot_initial_loss_mm") if case_id == "case3" else 0.0
    for mm in hyeto.depths_mm:
        if case_id == "case3":
            # Treeby PDF pp.113–114: lot initial/continuing losses and
            # proportional losses for road, POS, and drainage.
            taken = min(initial_loss, mm)
            initial_loss -= taken
            lot_excess = max(0.0, mm - taken - value(case, "lot_continuing_loss_mm_h") * dt / 60)
            pervious = (value(case, "road_area_ha") * value(case, "road_runoff_fraction")
                        + value(case, "pos_area_ha") * value(case, "pos_runoff_fraction")
                        + value(case, "drainage_area_ha") * value(case, "drainage_runoff_fraction"))
            runoff_m3 = (value(case, "lot_area_ha") * lot_excess + pervious * mm) * 10
        else:
            runoff_m3 = value(CASES[case_id], "catchment_ha") * mm * 10
        flows.append(runoff_m3 / (dt * 60))
    return HydrographResult(
        aep=AEP.AEP_1, duration_minutes=duration, pattern_rank=1,
        discharge_cms=flows, timestep_minutes=dt, peak_discharge_cms=max(flows),
        runoff_volume_m3=sum(flows) * dt * 60, time_to_peak_minutes=(np.argmax(flows) + 1) * dt,
    )


def flat_route(hydro, case_id):
    case = CASES[case_id]
    length, width, geom = geometry(case_id)
    slope = value(case, "slope")
    dt = hydro.timestep_minutes * 60
    k = value(case, "flat_k_m_day") / 86400
    max_steps = len(hydro.discharge_cms) + math.ceil(10 * value(COMMON, "drawdown_hours") * 3600 / dt)
    stored = infiltration = inflow = 0.0
    times, depths, stores = [], [], []
    from src.soakhydro.hydraulics.routing import basin_depth_m_from_storage
    for i in range(max_steps):
        area = value(case, "base_area_m2")
        addition = hydro.discharge_cms[i] * dt if i < len(hydro.discharge_cms) else 0
        inflow += addition
        actual = min(stored + addition, k * area * dt)
        stored += addition - actual
        infiltration += actual
        d = geom.depth(stored) if geom else basin_depth_m_from_storage(
            stored, length, width, slope, value(case, "depth_m"))
        times.append((i + 1) * hydro.timestep_minutes)
        depths.append(d)
        stores.append(stored)
        if i >= len(hydro.discharge_cms) and stored < 1e-9:
            break
    return {"time": times, "depth": depths, "storage": stores, "mound": [0.0] * len(times),
            "inflow": inflow, "infiltration": infiltration, "residual": inflow - infiltration - stored}


def basim_route(hydro, case_id, mode="clean", kh_ratio=3, sy=0.2):
    case = CASES[case_id]
    length, width, geom = geometry(case_id)
    kv = value(case, "soil_k_m_day") * 1000 / 24
    result = route_through_basin(
        hydrograph=hydro, base_length_m=length, base_width_m=width,
        side_slope_ratio=value(case, "slope"), max_depth_m=value(case, "depth_m"),
        vertical_k_mm_per_hr=kv, horizontal_k_mm_per_hr=kv * kh_ratio,
        design_drain_time_hours=value(COMMON, "drawdown_hours"),
        soil_moderation_factor=value(COMMON, "soil_moderation"),
        initial_moisture_deficit=value(COMMON, "moisture_deficit"),
        capillary_suction_head_m=value(COMMON, "suction_m"), specific_yield=sy,
        surface_level_m_ahd=value(case, "invert_m_ahd"), design_gwl_m_ahd=value(case, "gwl_m_ahd"),
        base_aquifer_level_m_ahd=value(case, "aquifer_base_m_ahd"),
        use_clogged_layer=mode != "clean",
        clogged_k_m_per_day=value(COMMON, "clogged_k_m_day") if mode != "clean" else None,
        clogged_thickness_m=value(COMMON, "clogged_thickness_m") if mode != "clean" else None,
        basin_side_infil_enabled=True, geometry=geom, clogging_mode="base_only" if mode == "base_only" else "uniform",
        strict_water_balance=True,
    )
    residual = (result.initial_storage_m3 + result.cumulative_inflow_m3[-1] -
                result.storage_volume_m3[-1] - result.cumulative_infiltration_m3[-1] -
                result.cumulative_structure_outflow_m3[-1])
    if any(not math.isfinite(x) or x < 0 for x in result.storage_volume_m3):
        raise ValueError(f"{case_id} {mode}: invalid surface storage")
    # Dry-start routing labels the first post-step state at t=0; report end-of-step times.
    times = [t + hydro.timestep_minutes for t in result.time_minutes]
    return {"time": times, "depth": result.depth_m, "storage": result.storage_volume_m3,
            "mound": result.mound_height_m, "inflow": result.cumulative_inflow_m3[-1],
            "infiltration": result.cumulative_infiltration_m3[-1], "residual": residual}


def metrics(series, hydro):
    peak = max(series["depth"])
    after_storm = len(hydro.discharge_cms) - 1
    drained = next((t / 60 for t, depth in zip(series["time"][after_storm:], series["depth"][after_storm:])
                    if depth <= 1e-4), None)
    return {"peak_depth_m": peak, "peak_storage_m3": max(series["storage"]),
            "peak_mound_m": max(series["mound"]), "empty_time_hours_since_start": drained,
            "mass_residual_m3": series["residual"]}


def run_study(output_dir=None, quick=False):
    durations = [60, 360] if quick else list(RAINFALL_MM)
    patterns = ["uniform"] if quick else list(PATTERNS)
    results = {}
    for case_id, case in CASES.items():
        print(f"Running {case_id}: {case['title']}", flush=True)
        sweeps = {name: [] for name in ("flat", "clean", "uniform", "base_only")}
        critical = None
        for duration in durations:
            best = {}
            for pattern in patterns:
                hydro = hydrograph(case_id, duration, pattern)
                routes = {"flat": flat_route(hydro, case_id)}
                for mode in ("clean", "uniform", "base_only"):
                    routes[mode] = basim_route(hydro, case_id, mode)
                for mode, series in routes.items():
                    m = metrics(series, hydro)
                    if abs(m["mass_residual_m3"]) >= 1e-4:
                        raise ValueError(f"{case_id} {duration} {pattern} {mode}: mass balance {m['mass_residual_m3']}")
                    if mode not in best or m["peak_storage_m3"] > best[mode]["peak_storage_m3"]:
                        best[mode] = {**m, "duration_minutes": duration, "pattern": pattern}
                if critical is None or max(routes["clean"]["storage"]) > critical["clean_peak"]:
                    critical = {"duration_minutes": duration, "pattern": pattern,
                                "clean_peak": max(routes["clean"]["storage"]),
                                "hydro": hydro, "routes": routes}
            for mode in sweeps:
                sweeps[mode].append(best[mode])
        assert critical is not None
        extremes = {mode: max(rows, key=lambda row: row["peak_storage_m3"]) for mode, rows in sweeps.items()}
        sensitivity = []
        for ratio in (1, 3, 5):
            for sy in (0.15, 0.25):
                series = basim_route(critical["hydro"], case_id, kh_ratio=ratio, sy=sy)
                m = metrics(series, critical["hydro"])
                if abs(m["mass_residual_m3"]) >= 1e-4:
                    raise ValueError(f"{case_id} sensitivity mass balance: {m['mass_residual_m3']}")
                sensitivity.append({"kh_kv": ratio, "specific_yield": sy, **m})
        flat_peak, clean_peak = extremes["flat"]["peak_storage_m3"], extremes["clean"]["peak_storage_m3"]
        clearance = value(case, "invert_m_ahd") - value(case, "gwl_m_ahd")
        mound_at_invert = next((t / 60 for t, mound in zip(critical["routes"]["clean"]["time"],
                                                          critical["routes"]["clean"]["mound"])
                                if mound >= clearance - 0.00005), None)
        results[case_id] = {
            "title": case["title"], "parameters": case, "sweeps": sweeps, "extremes": extremes,
            "peak_storage_difference_percent_of_clean": (flat_peak - clean_peak) / clean_peak * 100 if clean_peak else None,
            "sensitivity_on_clean_critical_event": sensitivity,
            "clean_critical_duration_minutes": critical["duration_minutes"],
            "clean_critical_pattern": critical["pattern"],
            "clean_critical_mound_at_invert_hours": mound_at_invert,
        }
        if output_dir is not None:
            plot_case(case_id, case, critical, sweeps, output_dir)
    summary = {
        "scope": "Exploratory synthetic-forcing method comparison; not design, calibration, or peer validation.",
        "common_inputs": COMMON, "rainfall_mm": RAINFALL_MM,
        "treeby_stage_storage": source(STAGES, "Treeby PDF p.114, c2 stage-area-volume table"),
        "cases": results,
        "published_cross_check": {
            "osborne_park_12d_m3": source(263, "Osborne Park PDF p.4, Table 4-5"),
            "melville_calculator_m3": source(277, "Osborne Park PDF p.4, Table 4-5"),
            "independently_reproduced": False,
            "reason": "The calculator workbook, full equations and rainfall input are not supplied.",
        },
    }
    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "summary_metrics.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        with (output_dir / "summary_table.csv").open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=["case", "method", "duration_minutes", "pattern",
                "peak_depth_m", "peak_storage_m3", "peak_mound_m", "empty_time_hours_since_start", "mass_residual_m3"])
            writer.writeheader()
            for case_id, result in results.items():
                for mode, row in result["extremes"].items():
                    writer.writerow({"case": case_id, "method": mode, **row})
        write_report(summary, output_dir.parent / "WA_LGA_COMPARATIVE_STUDY.md")
    return summary


def plot_case(case_id, case, critical, sweeps, output_dir):
    output_dir.mkdir(parents=True, exist_ok=True)
    invert = value(case, "invert_m_ahd")
    figure, (left, right) = plt.subplots(1, 2, figsize=(13, 5), constrained_layout=True)
    styles = {"flat": ("#444444", "-"), "clean": ("#1764aa", "-"),
              "uniform": ("#c64032", "-"), "base_only": ("#8a5ba5", "--")}
    for mode, (color, line) in styles.items():
        series = critical["routes"][mode]
        left.plot(np.asarray(series["time"]) / 60, invert + np.asarray(series["depth"]),
                  label=mode.replace("_", " "), color=color, linestyle=line)
    clean = critical["routes"]["clean"]
    left.plot(np.asarray(clean["time"]) / 60, value(case, "gwl_m_ahd") + np.asarray(clean["mound"]),
              color="#d58a27", linestyle=":", label="Clean groundwater mound")
    left.axhline(invert + value(case, "depth_m"), color="#555555", linestyle="--", label="Crest")
    left.set(xlabel="Time since storm start (h)", ylabel="Elevation (m AHD)",
             title=f"Clean critical: {critical['duration_minutes']} min / {critical['pattern']}")
    left.legend(fontsize=7)
    for mode, (color, line) in styles.items():
        rows = sweeps[mode]
        right.plot([r["duration_minutes"] / 60 for r in rows], [r["peak_storage_m3"] for r in rows],
                   label=mode.replace("_", " "), color=color, linestyle=line, marker="o", markersize=3)
    right.set_xscale("log")
    right.set(xlabel="Duration (h, log scale)", ylabel="Peak stored volume (m³)", title="Synthetic pattern envelope")
    right.legend(fontsize=7)
    figure.suptitle(case["title"] + " — illustrative only, not for design")
    figure.savefig(output_dir / f"{case_id}_comparison.png", dpi=160)
    plt.close(figure)


def write_report(summary, report_path):
    lines = [
        "# WA LGA comparative methodology study",
        "",
        "**Research exploration only — not for design, operational or calibration reliance.**",
        "These calculations are not a critique or a reproduction of the published strategic plans.",
        "No predictions about actual basin performance can be made from these hypothetical inputs.",
        "",
        "## Executive summary",
        "",
        "All scenarios use synthetic temporal patterns and Treeby rainfall depths transferred across sites.",
        "Rockingham's PB1 groundwater, geometry and contributing catchment are **hypothetical**.",
        "Peak stored volume in a fixed basin is not the basin capacity required by an iterative design.",
        "Differences below are not claims of LGA over- or under-sizing.",
        "",
        "| Case | Flat peak storage (m³) | BaSIM clean peak storage (m³) | Difference vs clean |",
        "|---|---:|---:|---:|",
    ]
    for case_id, item in summary["cases"].items():
        f, c = item["extremes"]["flat"], item["extremes"]["clean"]
        delta = item["peak_storage_difference_percent_of_clean"]
        lines.append(f"| {case_id} | {f['peak_storage_m3']:.2f} | {c['peak_storage_m3']:.2f} | {delta:.1f}% |")
    lines += [
        "", "## Method and limitations", "",
        "The flat baseline infiltrates at a constant rate over the fixed base only;",
        "BaSIM includes its own batter/area scaling. Thus the comparison also includes",
        "a footprint difference; it does not isolate mounding alone.",
        "BaSIM routing uses the opt-in strict available-water cap to avoid a legacy",
        "variable-footprint timestep overdraw; the default application behavior is unchanged.",
        "No surface runoff routing delay is modelled. Carabooda and Rockingham use instantaneous runoff",
        "from effective impervious areas. Treeby uses the published c2 land-use losses",
        "with an explicitly simplified timestep loss calculation, not PCSump's runoff model.",
        "Synthetic temporal patterns are not official ARR patterns. Results are maxima over",
        "three patterns per duration. Discharge beyond the crest remains pooled, not lost.",
        "Emptying times are measured from storm start and are censored if not empty by the",
        "routing horizon. The rain, footing, clogging and parameter assumptions are not",
        "site-specific measurements. The existing software also uses differing ponded-area",
        "approximations for trapezoidal and stage-storage geometries.",
        "",
        "The Nedlands figure is a specified infiltration coefficient, not proof of a universal",
        "cap on measured conductivity. The Carabooda 8 m/day is a preliminary model input.",
        "The Rockingham addendum supplied is dated 2025, despite the requested filename.",
        "Its Table 7-6 does not link PB1 to an invert, groundwater level or hydrograph.",
        "Consequently a real PB1 mounding, overtopping or undersizing conclusion is unsupported.",
        "",
        "The Treeby PCSump output uses published rainfall and loss parameters but its exact",
        "temporal patterns, PCSump runoff transform and applicable drainage assumptions are",
        "not recreated. Its 698 m³ published c2 peak is therefore **not** a like-for-like",
        "validation target, and no peer-model performance delta is claimed. Clogging and suction",
        "fields in the supplied c2 output are blank; our clogging inputs are assumptions.",
        "",
        "Osborne Park reports 263 m³ from 12d and 277 m³ from a Melville calculator sensitivity",
        "(PDF p.4, Table 4-5). The actual calculator and its complete inputs are not supplied,",
        "so this is a source cross-reference, not an independently reproduced calculator run.",
        "",
        "## Common input provenance", "",
    ]
    for name, entry in summary["common_inputs"].items():
        lines.append(f"- **{name}**: {entry['value']} {entry['provenance']}")
    lines += ["", "### Rainfall depths (1% AEP)", ""]
    for duration, entry in summary["rainfall_mm"].items():
        lines.append(f"- {duration} min: {entry['value']} mm {entry['provenance']}")
    lines += ["", "## Case details", ""]
    for case_id, item in summary["cases"].items():
        lines += [f"### {item['title']}", "", f"![{case_id} comparison](results/{case_id}_comparison.png)", ""]
        lines.append("| Input | Value | Provenance |")
        lines.append("|---|---:|---|")
        for name, entry in item["parameters"].items():
            if name == "title":
                continue
            lines.append(f"| {name} | {entry['value']} | {entry['provenance']} |")
        lines += ["", "Each row uses that method's own peak-storage critical event, which may differ between methods.",
                  "", "| Method | Critical event (min / pattern) | Peak depth (m) | Peak volume (m³) | Peak mound (m) | Drain time from start (h) |",
                  "|---|---|---:|---:|---:|---:|"]
        for mode, row in item["extremes"].items():
            drain = f"{row['empty_time_hours_since_start']:.1f}" if row["empty_time_hours_since_start"] is not None else "not reached"
            lines.append(f"| {mode} | {row['duration_minutes']} / {row['pattern']} | {row['peak_depth_m']:.3f} | {row['peak_storage_m3']:.2f} | {row['peak_mound_m']:.3f} | {drain} |")
        depths = [row["peak_depth_m"] for row in item["sensitivity_on_clean_critical_event"]]
        lines += ["", f"Clean critical-event sensitivity peak depth: {min(depths):.3f}–{max(depths):.3f} m "
                  "(Kh/Kv = 1, 3, 5; Sy = 0.15, 0.25).",
                  "These assumed ranges do not establish robustness for a real site.", ""]
        crest = value(item["parameters"], "depth_m")
        lines.append(f"Clean peak above crest: {max(0, item['extremes']['clean']['peak_depth_m'] - crest):.3f} m "
                     "(pooled, not a modelled spill discharge).")
        pin = item["clean_critical_mound_at_invert_hours"]
        if pin is None:
            lines.append("Mound did not reach the invert in the selected clean critical event.")
        else:
            lines.append(f"Mound first reached the invert at approximately {pin:.2f} h in the selected clean critical event "
                         "(rounded solver output).")
        lines.append("")
    lines += [
        "## Evidence and reproducibility", "",
        "See [source evidence](extracted_evidence.md), [manifest](sources_manifest.json),",
        "[machine-readable results](results/summary_metrics.json), and",
        "[runner](run_comparative_study.py). Source PDFs are downloaded locally and excluded from git.",
        "Install the project's development requirements, then run `python studies/wa_lga_comparative/download_sources.py`,",
        "`python studies/wa_lga_comparative/extract_source_facts.py`, and",
        "`python studies/wa_lga_comparative/run_comparative_study.py` from the repository root.",
        "The runner and its smoke tests do not require network access or local source PDFs.",
        "The Treeby c2 stage-area-volume table is reproduced numerically in the results",
        "with provenance from PDF page 114. Closely spaced stage points retain the source",
        "table's abrupt area change; no inferred interpolation of missing shape is claimed.",
        "",
        "## Practitioner takeaways",
        "",
        "Use measured site-specific geometry, groundwater levels and conductivity when",
        "comparing methods, and assess both seasonal mounding and maintenance scenarios.",
        "The synthetic cases demonstrate sensitivity to those choices; they do not",
        "establish a universal safety factor or support changes to an LGA design policy.",
        "",
        "The 8 m/day equivalent-clogging calibration and definitive sizing percentages",
        "are not reported: they require a documented basin resizing procedure, matching",
        "forcing and a demonstrated parameter bracket. Do not treat peak-storage differences",
        "as a design-volume recommendation.",
    ]
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    run_study(STUDY / "results")
