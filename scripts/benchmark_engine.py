"""Benchmark real routing workloads and optionally save/compare reference arrays.

Run from the repository root, for example:
    python scripts/benchmark_engine.py --save-reference baseline.npz
    python scripts/benchmark_engine.py --compare-reference baseline.npz
"""

from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
import platform
import sys
import time

import numpy as np
import scipy

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.soakhydro.hydraulics import routing
from src.soakhydro.hydraulics.basin_geometry import StageStorageGeometry, StageStoragePoint
from src.soakhydro.models.common import AEP
from src.soakhydro.models.results import HydrographResult


def _hydrograph(steps):
    # Several small storms with a recession, sampled over the complete window.
    minutes = np.arange(steps) * 5
    phase = minutes % (24 * 60)
    flows = np.where((phase >= 60) & (phase < 300), 0.025, 0.0).tolist()
    return HydrographResult(
        aep=AEP.AEP_5, duration_minutes=steps * 5, pattern_rank=4,
        discharge_cms=flows, timestep_minutes=5, peak_discharge_cms=max(flows),
        runoff_volume_m3=sum(flows) * 300, time_to_peak_minutes=60,
    )


def _route(kind, steps, vertical_k=50):
    recharge = []
    original = routing.GAH3D_Basin

    class RecordedBasin(original):
        def step(self, *args, **kwargs):
            flux = super().step(*args, **kwargs)
            recharge.append(self.cum_recharge)
            return flux

    geometry = None
    if kind in ("stage_storage", "connected"):
        geometry = StageStorageGeometry([
            StageStoragePoint(10, 40, 0), StageStoragePoint(10.6, 90, 39),
            StageStoragePoint(11.2, 150, 111),
        ], effective_floor_m_ahd=10)
    connected = kind == "connected"
    routing.GAH3D_Basin = RecordedBasin
    try:
        result = routing.route_through_basin(
            hydrograph=_hydrograph(steps), base_length_m=8, base_width_m=5,
            side_slope_ratio=4, max_depth_m=1.2, vertical_k_mm_per_hr=vertical_k,
            horizontal_k_mm_per_hr=250, design_drain_time_hours=0.01,
            soil_moderation_factor=0.5, initial_moisture_deficit=0.2,
            capillary_suction_head_m=0.15, specific_yield=0.25,
            surface_level_m_ahd=10, design_gwl_m_ahd=10.3 if connected else 9.8,
            base_aquifer_level_m_ahd=0, use_clogged_layer=connected,
            clogged_k_m_per_day=0.5 if connected else None,
            clogged_thickness_m=0.1 if connected else None,
            basin_side_infil_enabled=True, geometry=geometry,
        )
    finally:
        routing.GAH3D_Basin = original
    # Routing adds an initial sample for a groundwater-connected start.
    if len(recharge) + 1 == len(result.depth_m):
        recharge.insert(0, 0.0)
    assert len(recharge) == len(result.depth_m)
    return {
        "depth": np.asarray(result.depth_m),
        "mound": np.asarray(result.mound_height_m),
        "infiltration": np.asarray(result.infiltration_rate_m_per_day),
        "recharge": np.asarray(recharge),
    }


def benchmark(repeat):
    arrays = {}
    timings = {}
    samples = {}
    for kind in ("trapezoidal", "stage_storage", "connected", "calibration_batch"):
        samples[kind] = []
        for _ in range(repeat):
            start = time.perf_counter()
            runs = 50 if kind == "calibration_batch" else 1
            steps = 288 if kind == "calibration_batch" else 1440
            for i in range(runs):
                vertical_k = 40 + 0.4 * i if kind == "calibration_batch" else 50
                result = _route("trapezoidal" if kind == "calibration_batch" else kind, steps, vertical_k)
                arrays.update({f"{kind}_{i}_{key}": value for key, value in result.items()})
            samples[kind].append((time.perf_counter() - start) * 1000)
        timings[kind] = float(np.median(samples[kind]))
    return timings, samples, arrays


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--save-reference", type=Path)
    group.add_argument("--compare-reference", type=Path)
    parser.add_argument("--timings", type=Path, help="Write timings and maximum deviation as JSON.")
    parser.add_argument("--engine-file", type=Path, help="Benchmark an alternative engine source file.")
    parser.add_argument("--repeat", type=int, default=3, help="Timing samples per workload (default: 3).")
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat must be positive")
    if args.engine_file:
        spec = importlib.util.spec_from_file_location("benchmark_reference_engine", args.engine_file)
        if spec is None or spec.loader is None:
            raise ValueError(f"Cannot load engine from {args.engine_file}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        routing.GAH3D_Basin = module.GAH3D_Basin
    timings, samples, arrays = benchmark(args.repeat)
    deviation = None
    if args.save_reference:
        np.savez_compressed(args.save_reference, **arrays)
    if args.compare_reference:
        with np.load(args.compare_reference, allow_pickle=False) as reference:
            if set(reference.files) != set(arrays):
                raise ValueError("Reference output keys differ from current benchmark.")
            differences = []
            for key, actual in arrays.items():
                expected = reference[key]
                if actual.shape != expected.shape:
                    raise ValueError(f"{key}: shape differs ({actual.shape} versus {expected.shape}).")
                if not np.isfinite(actual).all() or not np.isfinite(expected).all():
                    raise ValueError(f"{key}: non-finite benchmark output.")
                differences.append(float(np.max(np.abs(actual - expected))))
            deviation = max(differences)
            if deviation >= 1e-12:
                raise AssertionError(f"Maximum difference {deviation:.17g} exceeds 1e-12.")
    summary = {
        "timings_ms": timings, "samples_ms": samples, "max_absolute_difference": deviation,
        "environment": {"python": platform.python_version(), "numpy": np.__version__,
                        "scipy": scipy.__version__, "platform": platform.platform()},
    }
    print(json.dumps(summary, indent=2))
    if args.timings:
        args.timings.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
