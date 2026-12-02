from __future__ import annotations

import math

import numpy as np
import pytest
from rasterio.io import MemoryFile
from rasterio import Affine
from rasterio.transform import from_origin

from soakhydro.hydraulics.dem_extractor import extract_dem
from soakhydro.hydraulics.basin_geometry import StageStorageGeometry, StageStoragePoint
from soakhydro.hydraulics.routing import route_through_basin
from soakhydro.application.common import summarise_timeseries
from soakhydro.models.common import AEP
from soakhydro.models.results import HydrographResult


COARSE_WARNING = (
    "Coarse vertical resolution detected (whole-metre elevation steps). "
    "Fine slider adjustments may jump abruptly; use a sub-decimetre DEM for detailed design."
)
SMALL_BASE_WARNING = (
    "Selected pseudo-base is very small relative to the basin footprint (<10% of crest area). "
    "Verify the dashed rectangle covers the primary infiltrating floor so groundwater mounding "
    "is not artificially concentrated."
)


def _trapezoid_tiff(angle=37, crs="EPSG:7850", transform=None):
    size, cell = 430, 0.1
    axis = (np.arange(size) + 0.5 - size / 2) * cell
    x, y = np.meshgrid(axis, axis)
    theta = math.radians(angle)
    along = x * math.cos(theta) + y * math.sin(theta)
    across = -x * math.sin(theta) + y * math.cos(theta)
    grid = 10 + np.maximum.reduce([
        np.zeros_like(x), (np.abs(along) - 10) / 4, (np.abs(across) - 5) / 4
    ])
    with MemoryFile() as memory:
        with memory.open(
            driver="GTiff", width=size, height=size, count=1, dtype="float64",
            crs=crs, transform=transform or from_origin(500000, 6500000, cell, cell),
        ) as dataset:
            dataset.write(grid, 1)
        return memory.read()


def test_rotated_trapezoid_extracts_analytic_slices_and_pseudo_base_pca():
    extracted = extract_dem("basin.tif", _trapezoid_tiff(), 11.5)
    for index in (10, 25, 40, 50):
        row = extracted["stage_storage"][index]
        h = row["elevation_m_ahd"] - 10
        area = (20 + 8 * h) * (10 + 8 * h)
        volume = 200 * h + 4 * 30 * h**2 + (4 / 3) * 16 * h**3
        wetted = 200 + (area - 200) * math.sqrt(1 + 1 / 16)
        assert row["area_m2"] == pytest.approx(area, rel=0.02)
        assert row["volume_m3"] == pytest.approx(volume, rel=0.02)
        assert row["wetted_area_m2"] == pytest.approx(wetted, rel=0.02)
    assert extracted["aspect_ratio"] == pytest.approx(21.2 / 11.2, rel=0.01)
    assert extracted["orientation_deg"] == pytest.approx(-37, abs=0.1)
    assert extracted["centroid_x"] == pytest.approx(500021.5, abs=0.01)
    assert extracted["centroid_y"] == pytest.approx(6499978.5, abs=0.01)
    assert extracted["length_eq_m"] * extracted["width_eq_m"] == pytest.approx(
        extracted["base_area_m2"]
    )
    geometry = StageStorageGeometry(
        [StageStoragePoint(**row) for row in extracted["stage_storage"]],
        extracted["aspect_ratio"], extracted["z_eff"], extracted["base_area_m2"],
    )
    assert geometry.max_storage_m3 == pytest.approx(extracted["max_volume_m3"])
    assert geometry.length_m == pytest.approx(extracted["length_eq_m"])


def test_pca_centroid_and_angle_use_rotated_geotiff_transform():
    transform = from_origin(500000, 6500000, 0.1, 0.1) * Affine.rotation(17)
    extracted = extract_dem("basin.tif", _trapezoid_tiff(transform=transform), 11.5)
    x, y = transform * (215, 215)
    assert extracted["centroid_x"] == pytest.approx(x, abs=0.01)
    assert extracted["centroid_y"] == pytest.approx(y, abs=0.01)
    assert extracted["orientation_deg"] == pytest.approx(-54, abs=0.1)
    assert extracted["aspect_ratio"] == pytest.approx(21.2 / 11.2, rel=0.01)


def test_ascii_requires_epsg_reprojects_geographic_grid_and_respects_nodata():
    content = (b"ncols 3\nnrows 3\nxllcorner 500000\nyllcorner 6500000\n"
               b"cellsize 1\nNODATA_value -9999\n2 2 2\n2 0 2\n2 2 -9999\n")
    with pytest.raises(ValueError, match="EPSG"):
        extract_dem("grid.asc", content)
    geographic = (b"ncols 3\nnrows 3\nxllcorner 115.8\nyllcorner -32.0\n"
                  b"cellsize 0.001\nNODATA_value -9999\n2 2 2\n2 0 2\n2 2 -9999\n")
    projected = extract_dem(
        "grid.asc", geographic, crest_elevation_m_ahd=4, epsg=4326, base_slice_pct=50,
    )
    assert 300_000 < projected["centroid_x"] < 700_000
    assert 6_000_000 < projected["centroid_y"] < 7_000_000
    extracted = extract_dem("grid.asc", content, epsg=7850, crest_elevation_m_ahd=4, base_slice_pct=50)
    assert extracted["stage_storage"][-1]["area_m2"] == 8
    assert extracted["max_volume_m3"] == 18
    assert extracted["preview"]["elevations"][-1][-1] is None


def test_default_crest_uses_lowest_perimeter():
    content = (b"ncols 4\nnrows 4\nxllcorner 0\nyllcorner 0\ncellsize 1\n"
               b"3 3 2 3\n3 0 0 3\n3 0 0 3\n3 3 3 3\n")
    extracted = extract_dem("grid.asc", content, epsg=7850)
    assert extracted["z_crest"] == 2
    assert extracted["aspect_ratio"] == pytest.approx(1)


def test_seeded_untrimmed_basin_excludes_lower_external_terrain():
    grid = np.zeros((8, 8))
    grid[1:7, 1:7] = 5
    grid[2:6, 2:6] = 1.8
    grid[3:5, 3:5] = 1
    content = (b"ncols 8\nnrows 8\nxllcorner 100\nyllcorner 200\ncellsize 1\n" +
               "\n".join(" ".join(map(str, row)) for row in grid).encode())
    with pytest.raises(ValueError, match="Click the DEM"):
        extract_dem("grid.asc", content, epsg=7850)
    result = extract_dem("grid.asc", content, epsg=7850, seed_row=2, seed_col=2)
    assert result["z_min"] == 1
    assert result["z_crest"] == 5
    assert result["stage_storage"][-1]["area_m2"] == 16
    assert result["max_volume_m3"] == pytest.approx(54.4)
    assert result["base_area_m2"] == 4
    assert result["z_eff"] == 1
    assert sum(row.count("1") for row in result["preview"]["crest_mask"]) == 16
    assert result["preview"]["base_mask"] == [
        "00000000", "00000000", "00000000", "00011000",
        "00011000", "00000000", "00000000", "00000000",
    ]
    wider = extract_dem("grid.asc", content, epsg=7850, seed_row=2, seed_col=2, base_slice_pct=50)
    assert wider["base_area_m2"] == 16
    assert wider["z_eff"] == pytest.approx(1.6)
    assert wider["preview"]["base_mask"] == wider["preview"]["crest_mask"]


def _ascii_grid(grid):
    rows, cols = grid.shape
    header = f"ncols {cols}\nnrows {rows}\nxllcorner 100\nyllcorner 200\ncellsize 1\n"
    return (header + "\n".join(" ".join(map(str, row)) for row in grid)).encode()


def test_base_mask_and_concentration_warning_update_with_slice():
    grid = np.full((10, 10), 2.0)
    grid[1:9, 1:9] = 1.0
    grid[4:6, 4:6] = 0.0
    content = _ascii_grid(grid)
    narrow = extract_dem("basin.asc", content, 3, 7850, 10)
    wide = extract_dem("basin.asc", content, 3, 7850, 50)
    assert narrow["base_area_m2"] == 4
    assert sum(row.count("1") for row in narrow["preview"]["base_mask"]) == 4
    assert wide["base_area_m2"] == 64
    assert sum(row.count("1") for row in wide["preview"]["base_mask"]) == 64
    assert narrow["preview"]["base_mask"] != wide["preview"]["base_mask"]
    assert narrow["preview"]["crest_mask"] == wide["preview"]["crest_mask"]
    assert narrow["warnings"] == [COARSE_WARNING, SMALL_BASE_WARNING]
    assert wide["warnings"] == [COARSE_WARNING]

    exactly_ten_percent = np.ones((4, 10))
    exactly_ten_percent[1:3, 1:3] = 0
    boundary = extract_dem("basin.asc", _ascii_grid(exactly_ten_percent), 2, 7850, 10)
    assert boundary["base_area_m2"] / boundary["stage_storage"][-1]["area_m2"] == 0.1
    assert SMALL_BASE_WARNING not in boundary["warnings"]


@pytest.mark.parametrize(
    ("low", "high", "warns"),
    [(0.0, 1.0, True), (0.25, 0.75, True), (0.25, 0.74, False)],
)
def test_coarse_vertical_resolution_warning(low, high, warns):
    grid = np.full((4, 4), high)
    grid[1:3, 1:3] = low
    result = extract_dem("basin.asc", _ascii_grid(grid), high + 1, 7850, 10)
    assert (COARSE_WARNING in result["warnings"]) is warns


def test_smooth_float_dem_does_not_warn_of_coarse_resolution():
    result = extract_dem("basin.tif", _trapezoid_tiff(), 11.5)
    assert COARSE_WARNING not in result["warnings"]


@pytest.mark.parametrize("percentage", [0, 51, float("nan")])
def test_invalid_base_slice_percentage_is_rejected(percentage):
    content = b"ncols 2\nnrows 2\nxllcorner 0\nyllcorner 0\ncellsize 1\n0 0\n0 1\n"
    with pytest.raises(ValueError, match="between 1 and 50"):
        extract_dem("grid.asc", content, epsg=7850, base_slice_pct=percentage)


def test_geographic_tiff_is_reprojected_to_metric_grid():
    geographic_transform = from_origin(115.8, -31.9, 0.00001, 0.00001)
    result = extract_dem(
        "basin.tiff",
        _trapezoid_tiff(transform=geographic_transform, crs="EPSG:4326"),
        11.5,
    )
    assert 300_000 < result["centroid_x"] < 700_000
    assert 6_000_000 < result["centroid_y"] < 7_000_000


def test_missing_tiff_crs_requires_user_selection():
    with pytest.raises(ValueError, match="no embedded CRS"):
        extract_dem("basin.tiff", _trapezoid_tiff(crs=None), 11.5)


@pytest.mark.parametrize("content", [
    b"ncols 501\nnrows 2\nxllcorner 0\nyllcorner 0\ncellsize 1\n1 2",
    b"ncols 2\nnrows 2\nxllcorner 0\nyllcorner 0\ncellsize 1\n1 2 3",
])
def test_invalid_ascii_dimensions_are_rejected(content):
    with pytest.raises(ValueError):
        extract_dem("grid.asc", content, epsg=7850)


def test_oversized_file_is_rejected():
    with pytest.raises(ValueError, match="5 MB"):
        extract_dem("basin.asc", b"x" * (5 * 1024 * 1024 + 1), epsg=7850)


def test_nonfinite_undeclared_elevations_and_degenerate_pca_are_rejected():
    header = b"ncols 3\nnrows 3\nxllcorner 0\nyllcorner 0\ncellsize 1\n"
    with pytest.raises(ValueError, match="non-finite"):
        extract_dem("grid.asc", header + b"2 2 2\n2 nan 2\n2 2 2\n", 3, 7850)
    with pytest.raises(ValueError, match="span two dimensions"):
        extract_dem("grid.asc", header + b"2 2 2\n0 0 0\n2 2 2\n", 2, 7850)


def test_dem_and_trapezoidal_routing_have_comparable_peak_and_drain_time():
    extracted = extract_dem("basin.tif", _trapezoid_tiff(), 11.5)
    geometry = StageStorageGeometry(
        [StageStoragePoint(**row) for row in extracted["stage_storage"]],
        extracted["aspect_ratio"], extracted["z_eff"], extracted["base_area_m2"],
    )
    discharge = [0.1 * (i / 10 if i <= 10 else (20 - i) / 10) for i in range(20)]
    hydrograph = HydrographResult(
        aep=AEP.AEP_5, duration_minutes=60, pattern_rank=4,
        discharge_cms=discharge, timestep_minutes=5,
        peak_discharge_cms=max(discharge), runoff_volume_m3=sum(discharge) * 300,
        time_to_peak_minutes=55,
    )
    args = dict(
        hydrograph=hydrograph, base_length_m=20, base_width_m=10,
        side_slope_ratio=4, max_depth_m=1.5, vertical_k_mm_per_hr=50,
        horizontal_k_mm_per_hr=None, design_drain_time_hours=24,
        soil_moderation_factor=0.5, initial_moisture_deficit=0.2,
        capillary_suction_head_m=0.15, specific_yield=0.25,
        surface_level_m_ahd=10, design_gwl_m_ahd=7, base_aquifer_level_m_ahd=0,
        use_clogged_layer=False, clogged_k_m_per_day=None,
        clogged_thickness_m=None, basin_side_infil_enabled=True,
    )
    trapezoidal = route_through_basin(**args)
    irregular = route_through_basin(**{**args, "base_length_m": geometry.length_m,
                                       "base_width_m": geometry.width_m}, geometry=geometry)
    base = summarise_timeseries(trapezoidal, 100, 60, 4, 0)
    dem = summarise_timeseries(irregular, 100, 60, 4, 0)
    assert dem["peak_depth_m"] == pytest.approx(base["peak_depth_m"], rel=0.03)
    # A fixed 10% footprint is deliberately different from the expanding native footprint.
    assert dem["drain_time_hours"] == pytest.approx(base["drain_time_hours"], rel=0.20)
