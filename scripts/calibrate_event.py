"""Observed-event calibration of the GAH-3D router. See scripts/README.md."""

from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from datetime import datetime
import json
import math
from pathlib import Path
import re
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from scipy.optimize import differential_evolution, minimize

from soakhydro.hydraulics.basin_geometry import StageStorageGeometry, StageStoragePoint
from soakhydro.hydraulics.routing import route_through_basin
from soakhydro.models.common import AEP
from soakhydro.models.results import HydrographResult


PARAMETERS = {
    "vertical_k_mm_per_hr", "horizontal_k_mm_per_hr", "specific_yield",
    "clogged_k_m_per_day", "batter_clogged_k_m_per_day", "runoff_coefficient",
    "mound_rise_alpha",
}
DISCLAIMER = "For software research and validation purposes only — not for design, operational, or calibration reliance."


@dataclass
class Event:
    name: str
    role: str
    start: datetime
    end: datetime
    step_minutes: float
    observed_times: np.ndarray
    observed_stage: np.ndarray
    baseline_stage: float | None
    baseline_anchor: str
    forcing_kind: str
    forcing_times: np.ndarray
    forcing_values: np.ndarray
    forcing_options: dict[str, Any]
    removed_missing: int
    corrected_spikes: int

    @property
    def duration_minutes(self) -> float:
        return (self.end - self.start).total_seconds() / 60.0


def _read_config(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        if path.suffix.lower() == ".json":
            config = json.load(handle)
        elif path.suffix.lower() in (".yaml", ".yml"):
            import yaml
            config = yaml.safe_load(handle)
        else:
            raise ValueError("Config must be a JSON or YAML file.")
    if not isinstance(config, dict):
        raise ValueError("Config must contain an object.")
    return config


def _timestamp(value: str, fmt: str | None = None) -> datetime:
    value = value.strip()
    try:
        return datetime.strptime(value, fmt) if fmt else datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"Invalid timestamp {value!r}.") from exc


def _minutes(value: datetime, origin: datetime) -> float:
    try:
        return (value - origin).total_seconds() / 60.0
    except TypeError as exc:
        raise ValueError("Timestamps must consistently use time zones or consistently omit them.") from exc


def _path(base: Path, value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else base / path


def _finite(value: Any, name: str) -> float:
    try:
        number = float(value)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"{name} must be a finite number.") from exc
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number.")
    return number


def _read_series(
    base: Path, options: dict[str, Any], value_column: str, origin: datetime,
    *, allow_missing: bool = False,
) -> tuple[np.ndarray, np.ndarray, int]:
    path = _path(base, options["path"])
    time_column = options.get("timestamp_column", "timestamp")
    fmt = options.get("timestamp_format")
    times: list[float] = []
    values: list[float] = []
    missing = 0
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames or time_column not in reader.fieldnames or value_column not in reader.fieldnames:
            raise ValueError(f"{path}: expected columns {time_column!r} and {value_column!r}.")
        for line, row in enumerate(reader, 2):
            time = _minutes(_timestamp(row[time_column], fmt), origin)
            raw = row[value_column]
            if raw is None or not raw.strip():
                if allow_missing:
                    missing += 1
                    continue
                raise ValueError(f"{path}:{line}: missing {value_column}.")
            times.append(time)
            values.append(_finite(raw, f"{path}:{line} {value_column}"))
    if len(times) < 2:
        raise ValueError(f"{path}: at least two valid readings are required.")
    order = np.argsort(times)
    t = np.asarray(times, dtype=float)[order]
    v = np.asarray(values, dtype=float)[order]
    if np.any(np.diff(t) <= 0):
        raise ValueError(f"{path}: duplicate timestamps are not allowed.")
    return t, v, missing


def _geometry(config: dict[str, Any], base: Path) -> tuple[StageStorageGeometry | None, dict[str, float]]:
    mode = config.get("mode", "trapezoidal")
    if mode == "trapezoidal":
        dimensions = {name: _finite(config[name], name) for name in
                      ("base_length_m", "base_width_m", "side_slope_ratio", "max_depth_m", "surface_level_m_ahd")}
        if any(dimensions[name] <= 0 for name in ("base_length_m", "base_width_m", "max_depth_m")):
            raise ValueError("Basin length, width, and depth must be positive.")
        if dimensions["side_slope_ratio"] < 0:
            raise ValueError("Side slope must be nonnegative.")
        return None, dimensions
    if mode not in ("stage_storage", "dem"):
        raise ValueError("Geometry mode must be trapezoidal, stage_storage, or dem.")
    points = []
    with _path(base, config["stage_storage_csv"]).open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames or not {"elevation_m_ahd", "area_m2"} <= set(reader.fieldnames):
            raise ValueError("Stage-storage CSV requires elevation_m_ahd and area_m2 columns.")
        for row in reader:
            points.append(StageStoragePoint(
                _finite(row["elevation_m_ahd"], "elevation_m_ahd"),
                _finite(row["area_m2"], "area_m2"),
                _finite(row["volume_m3"], "volume_m3") if row.get("volume_m3") else None,
                _finite(row["wetted_area_m2"], "wetted_area_m2") if row.get("wetted_area_m2") else None,
            ))
    geometry = StageStorageGeometry(
        points, _finite(config.get("aspect_ratio", 1.5), "aspect_ratio"),
        config.get("effective_floor_m_ahd"), config.get("hantush_area_m2"),
    )
    return geometry, {
        "base_length_m": geometry.length_m, "base_width_m": geometry.width_m,
        "side_slope_ratio": 0.0, "max_depth_m": geometry.max_depth_m,
        "surface_level_m_ahd": geometry.invert_m_ahd,
    }


def _load_event(config: dict[str, Any], base: Path, invert: float) -> Event:
    name = config["name"]
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", name):
        raise ValueError("Event names must contain only letters, digits, underscores, and hyphens.")
    role = config.get("role", "calibration")
    if role not in ("calibration", "validation"):
        raise ValueError(f"{name}: role must be calibration or validation.")
    start, end = _timestamp(config["start"]), _timestamp(config["end"])
    duration = _minutes(end, start)
    step = _finite(config["timestep_minutes"], "timestep_minutes")
    if duration <= 0 or step <= 0 or not math.isclose(duration / step, round(duration / step), abs_tol=1e-8):
        raise ValueError(f"{name}: event duration must be a positive whole number of timesteps.")
    stage = config["stage"]
    column = stage.get("value_column", "level_m_ahd")
    if column not in ("level_m_ahd", "depth_m"):
        raise ValueError(f"{name}: stage value_column must be level_m_ahd or depth_m.")
    t, values, missing = _read_series(base, stage, column, start, allow_missing=True)
    offset = _finite(stage.get("datum_offset_m", 0), "datum_offset_m")
    values = values + offset + (invert if column == "depth_m" else 0.0)
    threshold = stage.get("spike_filter_threshold_m")
    corrected = 0
    if threshold is not None:
        threshold = _finite(threshold, "spike_filter_threshold_m")
        if threshold <= 0:
            raise ValueError("spike_filter_threshold_m must be positive.")
        original = values.copy()
        for i in range(1, len(values) - 1):
            expected = np.interp(t[i], [t[i - 1], t[i + 1]], [original[i - 1], original[i + 1]])
            if abs(original[i] - expected) > threshold and abs(original[i - 1] - original[i + 1]) <= threshold:
                values[i] = expected
                corrected += 1
    baseline_options = config.get("baseline", {})
    anchor = baseline_options.get("anchor", "none")
    if anchor not in ("none", "initial_depth", "design_gwl", "both"):
        raise ValueError(f"{name}: invalid baseline anchor.")
    baseline = None
    if anchor != "none":
        window = _finite(baseline_options.get("window_minutes", 60), "baseline window")
        if window < 0:
            raise ValueError("Baseline window must be nonnegative.")
        selected = values[(t >= -window) & (t <= 0)]
        if not len(selected):
            raise ValueError(f"{name}: no pre-event baseline readings in the configured window.")
        baseline = float(np.median(selected))
    mask = (t >= 0) & (t <= duration)
    if np.count_nonzero(mask) < 2:
        raise ValueError(f"{name}: at least two observed stages are required within the event.")
    forcing = config["inflow"]
    kind = forcing["type"]
    if kind not in ("hydrograph", "rainfall"):
        raise ValueError(f"{name}: inflow type must be hydrograph or rainfall.")
    value_column = forcing.get("value_column", "discharge_cms" if kind == "hydrograph" else "rainfall_mm")
    ft, fv, _ = _read_series(base, forcing, value_column, start)
    if np.any(fv < 0):
        raise ValueError(f"{name}: inflow or rainfall cannot be negative.")
    if kind == "hydrograph":
        if ft[0] > 0 or ft[-1] < duration:
            raise ValueError(f"{name}: hydrograph must cover the entire event; extrapolation is not allowed.")
    else:
        interval = _finite(forcing["sample_interval_minutes"], "sample_interval_minutes")
        if interval <= 0 or not np.allclose(np.diff(ft), interval, rtol=0, atol=1e-6):
            raise ValueError(f"{name}: rainfall timestamps must be regularly spaced at sample_interval_minutes.")
        if ft[0] - interval > 1e-8 or ft[-1] < duration - 1e-8:
            raise ValueError(f"{name}: rainfall intervals must cover the entire event.")
        if _finite(forcing["catchment_area_ha"], "catchment_area_ha") <= 0:
            raise ValueError("catchment_area_ha must be positive.")
        if _finite(forcing.get("initial_loss_mm", 0), "initial_loss_mm") < 0:
            raise ValueError("initial_loss_mm must be nonnegative.")
        if _finite(forcing.get("time_of_concentration_min", 0), "time_of_concentration_min") < 0:
            raise ValueError("time_of_concentration_min must be nonnegative.")
    return Event(name, role, start, end, step, t[mask], values[mask], baseline, anchor,
                 kind, ft, fv, forcing, missing, corrected)


def _forcing(event: Event, parameters: dict[str, float]) -> tuple[np.ndarray, np.ndarray]:
    n = round(event.duration_minutes / event.step_minutes)
    edges = np.arange(n + 1, dtype=float) * event.step_minutes
    if event.forcing_kind == "hydrograph":
        # Integrate the piecewise-linear hydrograph, including interior knots.
        rates = []
        for a, b in zip(edges[:-1], edges[1:]):
            knots = event.forcing_times[(event.forcing_times > a) & (event.forcing_times < b)]
            x = np.concatenate(([a], knots, [b]))
            y = np.interp(x, event.forcing_times, event.forcing_values)
            rates.append(float(np.sum((y[:-1] + y[1:]) * np.diff(x) / 2) / (b - a)))
        return np.asarray(rates), np.zeros(n)
    coefficient = _finite(parameters.get("runoff_coefficient", event.forcing_options.get("runoff_coefficient")), "runoff_coefficient")
    if not 0 <= coefficient <= 1:
        raise ValueError("runoff_coefficient must lie between 0 and 1.")
    interval = float(event.forcing_options["sample_interval_minutes"])
    rainfall = np.zeros(n)
    for t, depth in zip(event.forcing_times, event.forcing_values):
        left, right = t - interval, t
        indices = np.flatnonzero((edges[:-1] < right) & (edges[1:] > left))
        for i in indices:
            rainfall[i] += depth * max(0.0, min(edges[i + 1], right) - max(edges[i], left)) / interval
    remaining_loss = float(event.forcing_options.get("initial_loss_mm", 0))
    reservoir = 0.0
    tau = float(event.forcing_options.get("time_of_concentration_min", 0)) * 60
    dt = event.step_minutes * 60
    area = float(event.forcing_options["catchment_area_ha"]) * 10000
    rates = []
    for depth in rainfall:
        loss = min(depth, remaining_loss)
        remaining_loss -= loss
        volume = (depth - loss) / 1000 * area * coefficient
        if tau > 0:
            decay = math.exp(-dt / tau)
            next_storage = reservoir * decay + (volume / dt) * tau * (1 - decay)
            outflow = reservoir + volume - next_storage
            reservoir = next_storage
        else:
            outflow = volume
        rates.append(max(0.0, outflow / dt))
    return np.asarray(rates), rainfall


def _validate_parameters(parameters: dict[str, Any], routing: dict[str, Any]) -> dict[str, float]:
    unknown = set(parameters) - PARAMETERS
    if unknown:
        raise ValueError(f"Unknown parameters: {', '.join(sorted(unknown))}.")
    values = {name: _finite(value, name) for name, value in parameters.items()}
    for name in ("vertical_k_mm_per_hr", "specific_yield"):
        if name not in values or values[name] <= 0:
            raise ValueError(f"{name} must be provided and positive.")
    if values["specific_yield"] > 1:
        raise ValueError("specific_yield must not exceed 1.")
    for name in ("horizontal_k_mm_per_hr", "clogged_k_m_per_day", "batter_clogged_k_m_per_day"):
        if name in values and values[name] <= 0:
            raise ValueError(f"{name} must be positive.")
    if "runoff_coefficient" in values and not 0 <= values["runoff_coefficient"] <= 1:
        raise ValueError("runoff_coefficient must lie between 0 and 1.")
    if values.get("mound_rise_alpha", 0) < 0:
        raise ValueError("mound_rise_alpha must be nonnegative.")
    mode = routing.get("clogging_mode", "uniform")
    if mode not in ("uniform", "base_only", "separate"):
        raise ValueError("Invalid clogging_mode.")
    if routing.get("use_clogged_layer", False):
        if "clogged_k_m_per_day" not in values or _finite(routing.get("clogged_thickness_m"), "clogged_thickness_m") <= 0:
            raise ValueError("Active clogging requires base conductivity and positive thickness.")
    if mode == "separate":
        if "batter_clogged_k_m_per_day" not in values or _finite(routing.get("batter_clogged_thickness_m"), "batter_clogged_thickness_m") <= 0:
            raise ValueError("Separate clogging requires batter conductivity and positive thickness.")
    return values


def _simulate(
    event: Event, geometry: StageStorageGeometry | None, dimensions: dict[str, float],
    routing: dict[str, Any], parameters: dict[str, float],
) -> dict[str, Any]:
    rates, rainfall = _forcing(event, parameters)
    dt = event.step_minutes
    gwl = _finite(routing["design_gwl_m_ahd"], "design_gwl_m_ahd")
    initial_depth = _finite(routing.get("initial_depth_m", 0), "initial_depth_m")
    if event.baseline_stage is not None:
        if event.baseline_anchor in ("design_gwl", "both"):
            gwl = event.baseline_stage
        if event.baseline_anchor in ("initial_depth", "both"):
            initial_depth = max(0.0, event.baseline_stage - dimensions["surface_level_m_ahd"])
    aquifer_base = _finite(routing["base_aquifer_level_m_ahd"], "base_aquifer_level_m_ahd")
    if gwl <= aquifer_base:
        raise ValueError(f"{event.name}: design groundwater level must be above the aquifer base.")
    deficit = _finite(routing["initial_moisture_deficit"], "initial_moisture_deficit")
    suction = _finite(routing["capillary_suction_head_m"], "capillary_suction_head_m")
    moderation = _finite(routing.get("soil_moderation_factor", 1), "soil_moderation_factor")
    if not 0 < deficit <= 1 or suction < 0 or moderation <= 0:
        raise ValueError("Moisture deficit must be in (0, 1], suction nonnegative, and moderation positive.")
    hydrograph = HydrographResult(
        aep=AEP.AEP_5, duration_minutes=max(1, round(event.duration_minutes)),
        pattern_rank=1, discharge_cms=rates.tolist(), timestep_minutes=dt,
        peak_discharge_cms=float(np.max(rates)),
        runoff_volume_m3=float(np.sum(rates) * dt * 60),
        time_to_peak_minutes=(int(np.argmax(rates)) + 0.5) * dt,
    )
    result = route_through_basin(
        hydrograph=hydrograph, **dimensions,
        vertical_k_mm_per_hr=parameters["vertical_k_mm_per_hr"],
        horizontal_k_mm_per_hr=parameters.get("horizontal_k_mm_per_hr"),
        design_drain_time_hours=_finite(routing.get("design_drain_time_hours", 24), "design_drain_time_hours"),
        soil_moderation_factor=moderation, initial_moisture_deficit=deficit,
        capillary_suction_head_m=suction, specific_yield=parameters["specific_yield"],
        design_gwl_m_ahd=gwl, base_aquifer_level_m_ahd=aquifer_base,
        use_clogged_layer=routing.get("use_clogged_layer", False),
        clogged_k_m_per_day=parameters.get("clogged_k_m_per_day"),
        clogged_thickness_m=routing.get("clogged_thickness_m"),
        basin_side_infil_enabled=routing.get("basin_side_infil_enabled", True),
        geometry=geometry, clogging_mode=routing.get("clogging_mode", "uniform"),
        batter_clogged_k_m_per_day=parameters.get("batter_clogged_k_m_per_day"),
        batter_clogged_thickness_m=routing.get("batter_clogged_thickness_m"),
        initial_depth_m=initial_depth,
        mound_rise_alpha=parameters.get("mound_rise_alpha", 0.0),
    )
    # Legacy dry-start routing labels each completed step at its start time.
    # Standing-water routing instead includes a genuine initial sample at t=0.
    initial = max(initial_depth, max(0.0, gwl - dimensions["surface_level_m_ahd"]))
    if initial > 0:
        sim_times = np.arange(len(result.depth_m), dtype=float) * dt
        sim_depth = np.asarray(result.depth_m, dtype=float)
        mound = np.asarray(result.mound_height_m, dtype=float)
    else:
        sim_times = np.arange(len(result.depth_m) + 1, dtype=float) * dt
        sim_depth = np.concatenate(([0.0], np.asarray(result.depth_m, dtype=float)))
        mound = np.concatenate(([0.0], np.asarray(result.mound_height_m, dtype=float)))
    if sim_times[-1] + 1e-6 < event.duration_minutes:
        raise ValueError(f"{event.name}: routing stopped before the event ended.")
    simulated_stage = sim_depth + dimensions["surface_level_m_ahd"]
    obs_sim = np.interp(event.observed_times, sim_times, simulated_stage)
    obs_mound = np.interp(event.observed_times, sim_times, mound)
    return {
        "times": sim_times, "stage": simulated_stage, "mound": mound,
        "obs_sim": obs_sim, "obs_mound": obs_mound, "rates": rates,
        "rainfall": rainfall, "gwl": gwl, "initial_depth": initial,
    }


def metrics(event: Event, simulation: dict[str, Any]) -> dict[str, float | None]:
    obs = event.observed_stage
    sim = simulation["obs_sim"]
    residual = sim - obs
    obs_peak_index = int(np.argmax(obs))
    stage_mask = simulation["times"] <= event.duration_minutes + 1e-8
    stage = simulation["stage"][stage_mask]
    times = simulation["times"][stage_mask]
    sim_peak_index = int(np.argmax(stage))
    peak_error = float(stage[sim_peak_index] - obs[obs_peak_index])
    denominator = float(np.sum((obs - np.mean(obs)) ** 2))
    recession = residual[obs_peak_index + 1:]
    return {
        "rmse_m": float(np.sqrt(np.mean(residual ** 2))),
        "mae_m": float(np.mean(np.abs(residual))),
        "recession_rmse_m": float(np.sqrt(np.mean(recession ** 2))) if len(recession) else None,
        "nse": float(1 - np.sum(residual ** 2) / denominator) if denominator > 0 else None,
        "peak_stage_error_m": peak_error,
        "peak_stage_error_percent": float(100 * peak_error / abs(obs[obs_peak_index])) if obs[obs_peak_index] != 0 else None,
        "time_to_peak_error_minutes": float(times[sim_peak_index] - event.observed_times[obs_peak_index]),
        "final_residual_error_m": float(residual[-1]),
    }


def _write_event(
    output: Path, event: Event, simulation: dict[str, Any], scores: dict[str, float | None],
    parameters: dict[str, float],
) -> None:
    rates = simulation["rates"]
    indices = np.minimum((event.observed_times / event.step_minutes).astype(int), len(rates) - 1)
    with (output / f"{event.name}_comparison.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["time_minutes", "obs_stage_m", "sim_stage_m", "residual_m", "mound_height_m", "inflow_cms"])
        for i, t in enumerate(event.observed_times):
            writer.writerow([t, event.observed_stage[i], simulation["obs_sim"][i],
                             simulation["obs_sim"][i] - event.observed_stage[i],
                             simulation["obs_mound"][i], rates[indices[i]]])

    fig, axis = plt.subplots(figsize=(11, 6), constrained_layout=True)
    mask = simulation["times"] <= event.duration_minutes + 1e-8
    times = simulation["times"][mask]
    axis.plot(event.observed_times, event.observed_stage, "o-", color="#263238", markersize=3, linewidth=1, label="Observed stage")
    axis.plot(times, simulation["stage"][mask], color="#2563eb", linewidth=2, label="Simulated stage")
    axis.plot(times, simulation["gwl"] + simulation["mound"][mask], "--", color="#ea580c", linewidth=1.5, label="Groundwater mound")
    axis.axhline(simulation["gwl"], color="#6b7280", linestyle=":", label="Ambient GWL")
    axis.set(xlabel="Time since event start (minutes)", ylabel="Elevation (m AHD)", title=event.name)
    axis.grid(alpha=0.2)
    forcing_axis = axis.twinx()
    forcing = simulation["rainfall"] if event.forcing_kind == "rainfall" else rates
    forcing_axis.bar(np.arange(len(rates)) * event.step_minutes, forcing,
                     width=event.step_minutes, align="edge", color="#60a5fa", alpha=0.25)
    forcing_axis.set_ylabel("Rainfall (mm per timestep)" if event.forcing_kind == "rainfall" else "Inflow (m³/s)")
    forcing_axis.set_ylim(max(float(np.max(forcing)) * 3, 1e-9), 0)
    def show(value: float | None) -> str:
        return "n/a" if value is None else f"{value:.3f}"
    lines = [
        f"NSE: {show(scores['nse'])}", f"RMSE: {show(scores['rmse_m'])} m",
        f"Recession RMSE: {show(scores['recession_rmse_m'])} m",
        f"Peak error: {show(scores['peak_stage_error_m'])} m",
    ]
    lines.extend(f"{name}: {value:.4g}" for name, value in parameters.items())
    axis.text(0.02, 0.96, "\n".join(lines), transform=axis.transAxes, va="top", fontsize=8,
              bbox={"facecolor": "white", "edgecolor": "#cbd5e1", "alpha": 0.92})
    axis.legend(loc="lower right", fontsize=8)
    fig.text(0.5, 0.002, DISCLAIMER, ha="center", fontsize=7, color="#64748b")
    fig.savefig(output / f"{event.name}_fit.png", dpi=250)
    plt.close(fig)


def run(config: dict[str, Any], config_dir: Path, mode: str, output: Path,
        params_path: Path | None = None, global_search: bool = False) -> dict[str, Any]:
    """Run selected events and write their comparisons and calibration summary."""
    if mode not in ("single", "optimize", "validate"):
        raise ValueError("Mode must be single, optimize, or validate.")
    if mode == "validate" and params_path is None:
        raise ValueError("Validation requires --params.")
    if mode != "validate" and params_path is not None:
        raise ValueError("--params is only used in validate mode.")
    if global_search and mode != "optimize":
        raise ValueError("--global-search is only used in optimize mode.")
    geometry, dimensions = _geometry(config["geometry"], config_dir)
    routing = config["routing"]
    parameter_config = config["parameters"]
    if not isinstance(parameter_config, dict):
        raise ValueError("parameters must be an object.")
    alpha_spec = parameter_config.get("mound_rise_alpha", {"value": 0.0})
    alpha_bounds = alpha_spec.get("bounds", [0.0, 1.0])
    if not isinstance(alpha_bounds, (list, tuple)) or len(alpha_bounds) != 2:
        raise ValueError("mound_rise_alpha: specify [min, max] bounds.")
    alpha_bounds = [_finite(x, "mound_rise_alpha bounds") for x in alpha_bounds]
    if alpha_bounds[0] < 0 or alpha_bounds[0] >= alpha_bounds[1]:
        raise ValueError("mound_rise_alpha: bounds must be nonnegative and increasing.")
    if mode == "validate":
        assert params_path is not None
        with params_path.open(encoding="utf-8") as handle:
            saved = json.load(handle)
        if not isinstance(saved, dict) or not isinstance(saved.get("best_parameters"), dict):
            raise ValueError("Parameter file must contain a best_parameters object.")
        expected = set(parameter_config)
        saved_parameters = dict(saved["best_parameters"])
        if "mound_rise_alpha" not in expected:
            if saved_parameters.get("mound_rise_alpha", 0.0) != 0.0:
                raise ValueError("Saved mound_rise_alpha requires a matching configured parameter.")
            saved_parameters.pop("mound_rise_alpha", None)
        if set(saved_parameters) != expected:
            raise ValueError("Saved parameters must exactly match all configured parameter names.")
        parameters = _validate_parameters(saved_parameters, routing)
    else:
        parameters = _validate_parameters({name: spec["value"] for name, spec in parameter_config.items()}, routing)
    parameters.setdefault("mound_rise_alpha", 0.0)
    if not alpha_bounds[0] <= parameters["mound_rise_alpha"] <= alpha_bounds[1]:
        raise ValueError("mound_rise_alpha: bounds must contain the selected value.")
    event_configs = config["events"]
    if not isinstance(event_configs, list) or not event_configs:
        raise ValueError("events must be a nonempty list.")
    names = [entry["name"] for entry in event_configs]
    if len(set(names)) != len(names):
        raise ValueError("Event names must be unique.")
    for entry in event_configs:
        if entry.get("role", "calibration") not in ("calibration", "validation"):
            raise ValueError(f"{entry['name']}: role must be calibration or validation.")
    role = "validation" if mode == "validate" else "calibration"
    events = [_load_event(entry, config_dir, dimensions["surface_level_m_ahd"])
              for entry in event_configs if entry.get("role", "calibration") == role]
    if not events:
        raise ValueError(f"No {role} events configured.")

    optimization = config.get("optimization", {})
    objective_name = optimization.get("objective", "rmse")
    if objective_name not in ("rmse", "rmse_plus_peak"):
        raise ValueError("optimization objective must be rmse or rmse_plus_peak.")
    peak_weight = _finite(optimization.get("peak_weight", 1), "peak_weight")
    if peak_weight < 0:
        raise ValueError("peak_weight must be nonnegative.")

    def evaluate(candidate: dict[str, float]) -> float:
        _validate_parameters(candidate, routing)
        values = []
        for event in events:
            score = metrics(event, _simulate(event, geometry, dimensions, routing, candidate))
            rmse = score["rmse_m"]
            peak = score["peak_stage_error_m"]
            assert rmse is not None and peak is not None
            values.append(rmse + (peak_weight * abs(peak) if objective_name == "rmse_plus_peak" else 0))
        return float(np.mean(values))

    fit_details = None
    if mode == "optimize":
        free = [name for name, spec in parameter_config.items() if spec.get("free", False)]
        if not free:
            raise ValueError("Optimization requires at least one free parameter.")
        bounds = []
        for name in free:
            spec = parameter_config[name]
            raw = spec.get("bounds", alpha_bounds if name == "mound_rise_alpha" else None)
            if not isinstance(raw, (list, tuple)) or len(raw) != 2:
                raise ValueError(f"{name}: specify [min, max] bounds.")
            low, high = (_finite(x, f"{name} bounds") for x in raw)
            if low >= high or not low <= parameters[name] <= high:
                raise ValueError(f"{name}: bounds must be increasing and contain the initial value.")
            for value in (low, high):
                _validate_parameters({**parameters, name: value}, routing)
            bounds.append((low, high))
        if "runoff_coefficient" in free and not any(event.forcing_kind == "rainfall" for event in events):
            raise ValueError("Free runoff_coefficient requires a rainfall calibration event.")
        if "clogged_k_m_per_day" in free and not routing.get("use_clogged_layer", False):
            raise ValueError("Free base clogging conductivity requires active clogging.")
        if "batter_clogged_k_m_per_day" in free and (
            not routing.get("use_clogged_layer", False) or routing.get("clogging_mode") != "separate"
        ):
            raise ValueError("Free batter clogging conductivity requires active separate clogging.")

        def objective(x: np.ndarray) -> float:
            return evaluate({**parameters, **dict(zip(free, map(float, x)))})

        max_iterations = int(optimization.get("max_iterations", 300))
        if max_iterations < 1:
            raise ValueError("max_iterations must be positive.")
        if global_search:
            result = differential_evolution(objective, bounds, seed=int(optimization.get("seed", 0)),
                                            maxiter=max_iterations, polish=True)
        else:
            result = minimize(objective, [parameters[name] for name in free], method="Powell",
                              bounds=bounds, options={"maxiter": max_iterations})
        if not result.success:
            raise RuntimeError(f"Optimization failed: {result.message}")
        parameters.update(dict(zip(free, map(float, result.x))))
        fit_details = {"method": "differential_evolution" if global_search else "Powell",
                       "objective": objective_name, "value": float(result.fun),
                       "evaluations": int(result.nfev), "message": str(result.message)}

    warnings = []
    if mode == "optimize" and alpha_spec.get("free", False):
        sensitive = False
        for event in events:
            low_sim = _simulate(event, geometry, dimensions, routing,
                                {**parameters, "mound_rise_alpha": alpha_bounds[0]})
            high_sim = _simulate(event, geometry, dimensions, routing,
                                 {**parameters, "mound_rise_alpha": alpha_bounds[1]})
            if not np.array_equal(low_sim["obs_sim"], high_sim["obs_sim"]):
                sensitive = True
                break
        if not sensitive:
            warnings.append(
                "mound_rise_alpha has no detectable effect on simulated stage at observation times "
                "between its bounds, at the router's output precision. The cap may not activate, "
                "and alpha may not be identifiable; this comparison does not prove either."
            )

    results = {}
    simulations = {}
    for event in events:
        simulation = _simulate(event, geometry, dimensions, routing, parameters)
        simulations[event.name] = simulation
        results[event.name] = {
            "role": event.role, "metrics": metrics(event, simulation),
            "baseline_stage_m_ahd": event.baseline_stage,
            "ambient_gwl_m_ahd": simulation["gwl"],
            "initial_depth_m": simulation["initial_depth"],
            "missing_stage_readings": event.removed_missing,
            "corrected_stage_spikes": event.corrected_spikes,
        }
    summary = {
        "mode": mode, "best_parameters": parameters, "optimization": fit_details,
        "mound_rise_alpha_settings": {
            "value": parameters["mound_rise_alpha"],
            "free": bool(alpha_spec.get("free", False)),
            "bounds": alpha_bounds,
        },
        "warnings": warnings,
        "events": results,
        "mean_rmse_m": float(np.mean([item["metrics"]["rmse_m"] for item in results.values()])),
        "disclaimer": DISCLAIMER,
    }
    output.mkdir(parents=True, exist_ok=True)
    for event in events:
        _write_event(output, event, simulations[event.name], results[event.name]["metrics"], parameters)
    with (output / "calibration_summary.json").open("w", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2, allow_nan=False)
        handle.write("\n")
    with (output / "best_params.json").open("w", encoding="utf-8") as handle:
        json.dump({"best_parameters": parameters,
                   "mound_rise_alpha_settings": summary["mound_rise_alpha_settings"]},
                  handle, indent=2, allow_nan=False)
        handle.write("\n")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--mode", choices=("single", "optimize", "validate"), required=True)
    parser.add_argument("--params", type=Path, help="Best-parameter JSON for validation")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--global-search", action="store_true")
    args = parser.parse_args(argv)
    try:
        summary = run(_read_config(args.config), args.config.resolve().parent, args.mode,
                      args.output_dir, args.params, args.global_search)
    except (ValueError, KeyError, OSError, RuntimeError) as exc:
        parser.exit(2, f"Calibration error: {exc}\n")
    print(f"{args.mode}: mean RMSE = {summary['mean_rmse_m']:.4f} m; outputs in {args.output_dir}")
    for warning in summary["warnings"]:
        print(f"Warning: {warning}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
