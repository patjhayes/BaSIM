import base64
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
import numpy as np
import pytest
from pyproj import Transformer
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

from src.api.dem_upload_limit import DemUploadLimitMiddleware
from src.api.legal import require_current_eula
from src.api.routes.spatial import router
from src.api.main import app as main_app


def _app():
    app = FastAPI()
    app.add_middleware(DemUploadLimitMiddleware)
    app.include_router(router)
    app.dependency_overrides[require_current_eula] = lambda: {"id": "test"}
    return app


def test_dem_overlay_endpoint_returns_bounded_png_and_geographic_bounds():
    content = (
        b"ncols 3\nnrows 3\nxllcorner 390000\nyllcorner 6400000\n"
        b"cellsize 10\nNODATA_value -9999\n10 11 12\n11 12 13\n12 13 14\n"
    )
    with TestClient(_app()) as client:
        response = client.post(
            "/api/spatial/dem-overlay",
            files={"file": ("basin.asc", content)},
            data={"epsg": "7850"},
        )
    assert response.status_code == 200
    result = response.json()
    assert result["bounds_wgs84"][0][0] < result["bounds_wgs84"][1][0]
    assert result["bounds_wgs84"][0][1] < result["bounds_wgs84"][1][1]
    assert result["resolution_m"] == pytest.approx(10, rel=0.1)
    image = base64.b64decode(result["overlay_url"].split(",", 1)[1])
    assert image.startswith(b"\x89PNG\r\n\x1a\n")
    with MemoryFile(image) as memory, memory.open() as dataset:
        assert dataset.width <= 1024 and dataset.height <= 1024
    assert result["vertical_datum"].startswith("as supplied by DEM")


def test_overlay_resolution_uses_local_ground_distance_outside_wa():
    with MemoryFile() as memory:
        with memory.open(driver="GTiff", width=3, height=3, count=1, dtype="float32",
                         crs="EPSG:28356", transform=from_origin(304743, 6238221.5, 1, 1)) as raster:
            raster.write(np.arange(9, dtype="float32").reshape(3, 3), 1)
        content = memory.read()
    with TestClient(_app()) as client:
        response = client.post("/api/spatial/dem-overlay", files={"file": ("dem.tif", content)})
    assert response.status_code == 200
    result = response.json()
    assert result["resolution_m"] == pytest.approx(1, rel=0.001)
    assert 150 < result["bounds_wgs84"][0][1] < 151
    assert -34 < result["bounds_wgs84"][0][0] < -33


def test_profile_sampling_api_is_available():
    paths = {route.path for route in main_app.routes}
    assert "/api/spatial/dem-overlay" in paths
    assert "/api/spatial/sample-profile" in paths


def _tiff(crs):
    with MemoryFile() as memory:
        with memory.open(driver="GTiff", width=3, height=3, count=1, dtype="float32",
                         nodata=-9999, crs=crs, transform=from_origin(390000, 6400030, 10, 10)) as raster:
            raster.write(np.array([[1, 2, 3], [4, -9999, 6], [7, 8, 9]], dtype="float32"), 1)
        return memory.read()


def test_inspection_requires_explicit_crs_and_override_is_used_everywhere():
    content = _tiff(None)
    grid = json.dumps({"mode": "standard", "epsg": 7850})
    with TestClient(_app()) as client:
        inspection = client.post("/api/spatial/dem-inspect", files={"file": ("dem.tif", content)})
        assert inspection.json()["requires_selection"]
        missing = client.post("/api/spatial/dem-overlay", files={"file": ("dem.tif", content)})
        assert missing.status_code == 422
        overlay = client.post("/api/spatial/dem-overlay", files={"file": ("dem.tif", content)},
                              data={"grid_config": grid})
        assert overlay.status_code == 200
        assert overlay.json()["grid_metadata"]["name"] == "GDA2020 / MGA zone 50"
        coords = Transformer.from_crs(7850, 4326, always_xy=True)
        points = [coords.transform(390005, 6400025), coords.transform(390025, 6400005)]
        profile = client.post("/api/spatial/sample-profile", files={"file": ("dem.tif", content)},
                              data={"grid_config": grid, "points": json.dumps(points), "count": 3})
        assert profile.status_code == 200
        assert [x["elevation_m"] for x in profile.json()["samples"]] == [1, None, 9]
        outside = [coords.transform(389990, 6400025), coords.transform(390005, 6400025)]
        profile = client.post("/api/spatial/sample-profile", files={"file": ("dem.tif", content)},
                              data={"grid_config": grid, "points": json.dumps(outside), "count": 2})
        assert [x["elevation_m"] for x in profile.json()["samples"]] == [None, 1]
        assert client.post("/api/spatial/sample-profile", files={"file": ("dem.tif", content)},
                           data={"grid_config": grid, "points": "[[0, 0], [180, 0]]"}).status_code == 422


def test_embedded_crs_override_changes_map_bounds():
    content = _tiff("EPSG:7850")
    with TestClient(_app()) as client:
        inspect = client.post("/api/spatial/dem-inspect", files={"file": ("dem.tif", content)})
        assert not inspect.json()["requires_selection"]
        embedded = client.post("/api/spatial/dem-overlay", files={"file": ("dem.tif", content)})
        override = client.post("/api/spatial/dem-overlay", files={"file": ("dem.tif", content)},
                               data={"grid_config": json.dumps({"mode": "preset", "preset": "BCG94"})})
    assert embedded.status_code == override.status_code == 200
    assert override.json()["grid_metadata"]["name"] == "BCG94"
    assert override.json()["bounds_wgs84"] != embedded.json()["bounds_wgs84"]


def test_rotated_anchor_profile_samples_in_native_pixels():
    content = _tiff(None)
    config = {"mode": "custom", "datum": "GDA2020", "central_meridian": "117",
              "scale_factor": 0.9996, "false_easting": 500000, "false_northing": 10000000,
              "anchor": {"easting": 390005, "northing": 6400025, "longitude": 115.86,
                         "latitude": -31.95, "rotation_deg": 37}}
    from src.soakhydro.hydraulics.grid_crs import GridConfig, resolve_grid
    resolved = resolve_grid(GridConfig.model_validate(config), None, None)
    affine = resolved.affine(from_origin(390000, 6400030, 10, 10))
    transformer = Transformer.from_crs(resolved.crs, 4326, always_xy=True)
    points = [transformer.transform(*(affine * (0.5, 0.5))),
              transformer.transform(*(affine * (2.5, 2.5)))]
    with TestClient(_app()) as client:
        result = client.post("/api/spatial/sample-profile", files={"file": ("dem.tif", content)},
                             data={"grid_config": json.dumps(config), "points": json.dumps(points), "count": 3})
        overlay = client.post("/api/spatial/dem-overlay", files={"file": ("dem.tif", content)},
                              data={"grid_config": json.dumps(config)})
    assert result.status_code == overlay.status_code == 200
    assert [point["elevation_m"] for point in result.json()["samples"]] == [1, None, 9]
    bounds = overlay.json()["bounds_wgs84"]
    assert bounds[0][0] < -31.95 < bounds[1][0]
    assert bounds[0][1] < 115.86 < bounds[1][1]


def test_profile_and_inspection_require_eula_and_enforce_file_limit():
    app = FastAPI()
    app.add_middleware(DemUploadLimitMiddleware)
    app.include_router(router)
    from src.api.auth_utils import get_current_user
    app.dependency_overrides[get_current_user] = lambda: {"id": "test"}
    with TestClient(app) as client:
        for path in ("/api/spatial/dem-inspect", "/api/spatial/sample-profile"):
            assert client.post(path, files={"file": ("dem.tif", b"x")},
                               data={"points": "[[115,-32],[115.001,-32]]"}).status_code == 428
        app.dependency_overrides[require_current_eula] = lambda: {"id": "test"}
        assert client.post("/api/spatial/sample-profile",
                           files={"file": ("dem.tif", b"x" * (5 * 1024 * 1024 + 1))},
                           data={"points": "[[115,-32],[115.001,-32]]"}).status_code == 413
