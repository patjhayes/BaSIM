"""Deterministic adversarial routing and raster regression cases."""

import numpy as np
import pytest

from src.soakhydro.hydraulics.dem_extractor import extract_dem
from src.soakhydro.hydraulics.routing import route_through_basin
from src.soakhydro.models.common import AEP
from src.soakhydro.models.results import HydrographResult


def _cases():
    rng = np.random.default_rng(42)
    for i in range(50):
        yield {
            "index": i,
            "kv": float(np.exp(rng.uniform(np.log(0.5), np.log(500)))),
            "kh": float(np.exp(rng.uniform(np.log(0.5), np.log(500)))),
            "sy": float(rng.uniform(0.05, 0.40)),
            "deficit": float(rng.uniform(0.01, 0.40)),
            "base_k": float(np.exp(rng.uniform(np.log(0.001), np.log(10)))),
            "base_l": float(rng.uniform(0.005, 0.5)),
            "batter_k": float(np.exp(rng.uniform(np.log(0.001), np.log(10)))),
            "batter_l": float(rng.uniform(0.005, 0.5)),
            "depth": float(rng.uniform(0.8, 2.0)),
            "fraction": float(rng.uniform(0.1, 0.95)),
        }


@pytest.mark.parametrize("case", list(_cases()), ids=lambda c: f'case-{c["index"]:02}')
def test_seeded_routing_invariants(case):
    i = case["index"]
    mode = ("uniform", "base_only", "separate")[i % 3]
    start = ("dry", "perched", "connected")[(i // 3) % 3]
    dt = (1, 5, 30)[(i // 9) % 3]
    inflow = ([0.0] * 4, [0.0, 8.0, 0.0, 0.0], [0.0, 0.02, 0.01, 0.0])[(i // 2) % 3]
    hydrograph = HydrographResult(
        aep=AEP.AEP_5, duration_minutes=4 * dt, pattern_rank=4,
        discharge_cms=inflow, timestep_minutes=dt, peak_discharge_cms=max(inflow),
        runoff_volume_m3=sum(inflow) * dt * 60, time_to_peak_minutes=dt,
    )
    floor = 10.0
    groundwater = floor + case["fraction"] * case["depth"] if start == "connected" else 7.0
    initial = case["fraction"] * case["depth"] if start == "perched" else 0.0
    structures = [
        {"type": "weir", "weir_crest_level_m_ahd": 10.1, "weir_length_m": 0.05, "weir_lining": "concrete"},
        {"type": "culvert", "culvert_material": "RCP", "culvert_invert_level_m_ahd": 10.1,
         "culvert_diameter_mm": 300, "culvert_length_m": 10.0, "culvert_slope": 0.01},
        {"type": "grated_pit", "pit_inlet_level_m_ahd": 10.1, "pit_length_m": 0.6,
         "pit_width_m": 0.6, "pit_opening_ratio": 0.5},
    ] if i % 2 else []
    result = route_through_basin(
        hydrograph=hydrograph, base_length_m=8, base_width_m=5, side_slope_ratio=4,
        max_depth_m=case["depth"], vertical_k_mm_per_hr=case["kv"],
        horizontal_k_mm_per_hr=case["kh"], design_drain_time_hours=0.15,
        soil_moderation_factor=0.5, initial_moisture_deficit=case["deficit"],
        capillary_suction_head_m=0.15, specific_yield=case["sy"],
        surface_level_m_ahd=floor, design_gwl_m_ahd=groundwater,
        base_aquifer_level_m_ahd=0, use_clogged_layer=True,
        clogged_k_m_per_day=case["base_k"], clogged_thickness_m=case["base_l"],
        basin_side_infil_enabled=True, hydraulic_structures=structures, clogging_mode=mode,
        batter_clogged_k_m_per_day=case["batter_k"], batter_clogged_thickness_m=case["batter_l"],
        initial_depth_m=initial,
    )
    fields = (
        "time_minutes", "cumulative_inflow_m3", "storage_volume_m3", "depth_m",
        "cumulative_infiltration_m3", "cumulative_overflow_m3", "spill_flag",
        "mound_height_m", "infiltration_rate_m_per_day", "structure_outflow_m3",
        "cumulative_structure_outflow_m3",
    )
    arrays = [np.asarray(getattr(result, field)) for field in fields]
    assert len(arrays[0]) > 0 and all(len(a) == len(arrays[0]) for a in arrays)
    assert all(np.isfinite(a).all() for a in arrays)
    assert all((a >= 0).all() for a in arrays)
    if start == "connected":
        assert result.groundwater_connected
        assert np.all(np.asarray(result.depth_m) >= result.equilibrium_depth_m - 1e-4)
        assert np.all(np.asarray(result.mound_height_m) <=
                      np.asarray(result.depth_m) - result.equilibrium_depth_m + 1.1e-4)
    left = result.initial_storage_m3 + np.asarray(result.cumulative_inflow_m3)
    right = (np.asarray(result.storage_volume_m3) + np.asarray(result.cumulative_infiltration_m3)
             + np.asarray(result.cumulative_structure_outflow_m3))
    np.testing.assert_allclose(left, right, rtol=1e-7, atol=2e-6)
    if max(inflow) == 8.0 and not structures:
        assert any(result.spill_flag)


def _ascii(grid):
    rows, cols = grid.shape
    header = f"ncols {cols}\nnrows {rows}\nxllcorner 0\nyllcorner 0\ncellsize 1\nNODATA_value -9999\n"
    return (header + "\n".join(" ".join(map(str, row)) for row in grid)).encode()


@pytest.mark.parametrize("kind", ["nodata_border", "flat", "single_depression", "steep", "nan"])
def test_dem_adversarial_grids(kind):
    grid = np.full((8, 8), 2.0)
    grid[2:6, 2:6] = 0.0
    if kind == "nodata_border":
        grid[0, :] = grid[-1, :] = -9999
        grid[:, 0] = grid[:, -1] = -9999
    elif kind == "flat":
        grid[:] = 1
    elif kind == "single_depression":
        grid[:] = 2
        grid[4, 4] = 0
    elif kind == "steep":
        grid *= 1000
    elif kind == "nan":
        grid[3, 3] = np.nan
    errors = {
        "flat": "Crest must be above",
        "single_depression": "three flooded cells",
        "nan": "non-finite",
    }
    if kind in errors:
        with pytest.raises(ValueError, match=errors[kind]):
            extract_dem("basin.asc", _ascii(grid), epsg=7850)
        return
    result = extract_dem("basin.asc", _ascii(grid), epsg=7850)
    for row in result["stage_storage"]:
        assert all(np.isfinite(value) for value in row.values())
        assert row["area_m2"] >= 0 and row["volume_m3"] >= 0 and row["wetted_area_m2"] >= 0
