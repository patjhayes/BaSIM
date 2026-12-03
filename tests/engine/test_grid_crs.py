import math

import numpy as np
import pytest
from pyproj import CRS, Transformer
from rasterio import Affine
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

from src.soakhydro.hydraulics.dem_extractor import extract_dem
from src.soakhydro.hydraulics.grid_crs import GridConfig, parse_meridian, resolve_grid


@pytest.mark.parametrize("preset,code", [
    ("PCG2020", 8031), ("PCG94", 10464), ("BCG2020", 8016), ("BCG94", 10451),
    ("ALB2020", 8013), ("ALB94", 10448), ("GCG2020", 8023), ("GCG94", 10456),
])
def test_project_grid_uses_published_epsg_definition(preset, code):
    grid = resolve_grid(GridConfig(mode="preset", preset=preset), None, None)
    assert grid.crs.equals(CRS.from_epsg(code))


@pytest.mark.parametrize("datum,epsg", [("GDA2020", 7844), ("GDA94", 4283), ("AGD84", 4203), ("WGS84", 4326)])
def test_custom_tm_preserves_datum_and_central_meridian(datum, epsg):
    grid = resolve_grid(GridConfig(mode="custom", datum=datum, central_meridian="115°45'00\"E",
                                  scale_factor=0.9996, false_easting=500000,
                                  false_northing=10000000), None, None)
    assert grid.crs.geodetic_crs.equals(CRS.from_epsg(epsg))
    transformer = Transformer.from_crs(grid.crs.geodetic_crs, grid.crs, always_xy=True)
    assert transformer.transform(115.75, 0) == pytest.approx((500000, 10000000))
    for notation in ("115°45'00\"E", "115:45:00 E", "115 45 00", "115.75"):
        assert parse_meridian(notation) == 115.75


@pytest.mark.parametrize("meridian", ["116°60'00\"E", "181", "-115E", "nan", "anything"])
def test_invalid_meridian_is_rejected(meridian):
    with pytest.raises(ValueError):
        parse_meridian(meridian)


def test_anchor_rotation_preserves_geometry_and_places_anchor():
    config = GridConfig(mode="custom", datum="GDA2020", central_meridian="117",
                        scale_factor=0.9996, false_easting=500000, false_northing=10000000,
                        anchor={"easting": 100, "northing": 200, "longitude": 115.86,
                                "latitude": -31.95, "rotation_deg": 37})
    resolved = resolve_grid(config, None, None)
    original = from_origin(100, 203, 1, 1)
    placed = resolved.affine(original)
    expected = Transformer.from_crs(4326, resolved.crs, always_xy=True).transform(115.86, -31.95)
    assert placed * (0, 3) == pytest.approx(expected, abs=1e-6)
    assert abs(placed.determinant) == pytest.approx(abs(original.determinant))
    data = np.array([[2, 2, 2], [2, 0, 2], [2, 2, 2]], dtype="float32")
    with MemoryFile() as memory:
        with memory.open(driver="GTiff", width=3, height=3, count=1, dtype="float32",
                         crs="EPSG:7850", transform=original) as raster:
            raster.write(data, 1)
        content = memory.read()
    before = extract_dem("basin.tif", content, 4, base_slice_pct=50)
    after = extract_dem("basin.tif", content, 4, base_slice_pct=50, grid_config=config)
    for a, b in zip(before["stage_storage"], after["stage_storage"]):
        assert b["volume_m3"] == pytest.approx(a["volume_m3"])
        assert b["area_m2"] == pytest.approx(a["area_m2"])
    assert after["centroid_x"] != before["centroid_x"]


def test_project_grid_metadata_warns_on_extent_and_height():
    grid = resolve_grid(GridConfig(mode="preset", preset="PCG2020"), None, None)
    metadata = grid.metadata((114, -33, 115, -32), 200)
    assert math.isfinite(metadata["scale_factor"])
    assert any("area of use" in warning for warning in metadata["warnings"])
    assert any("height limit" in warning for warning in metadata["warnings"])


def test_agd84_accuracy_warning_is_present():
    grid = resolve_grid(GridConfig(mode="custom", datum="AGD84", central_meridian="117",
                                   scale_factor=0.9996, false_easting=500000,
                                   false_northing=10000000), None, None)
    assert any("AGD84 transformations may be approximate" in warning
               for warning in grid.metadata((115, -32, 116, -31), 10)["warnings"])
