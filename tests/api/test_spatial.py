import base64
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from src.api.dem_upload_limit import DemUploadLimitMiddleware
from src.api.legal import require_current_eula
from src.api.routes import spatial as spatial_route
from src.api.routes.spatial import router
from src.soakhydro.hydraulics.spatial_profile import sample_profile_locations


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
    assert result["vertical_datum"].startswith("as supplied by DEM")


def test_profile_endpoint_validates_points_and_returns_sampled_data(monkeypatch):
    expected = {"samples": [{"distance_m": 0.0}], "outside_groundwater_coverage": True}
    calls = []

    def fake_build(points, filename, content, epsg):
        calls.append((points, filename, content, epsg))
        return expected

    monkeypatch.setattr(spatial_route, "build_profile", fake_build)
    points = [[115.86, -31.95], [115.87, -31.96]]
    with TestClient(_app()) as client:
        response = client.post("/api/spatial/sample-profile", data={"points": json.dumps(points)})
        invalid = client.post("/api/spatial/sample-profile", data={"points": "not-json"})
    assert response.status_code == 200
    assert response.json() == expected
    assert calls == [(points, None, None, 7850)]
    assert invalid.status_code == 422


def test_profile_locations_are_bounded_and_interpolated():
    points = sample_profile_locations([[115.86, -31.95], [115.861, -31.951]])
    assert 50 <= len(points) <= 100
    assert points[0]["distance_m"] == 0
    assert points[-1]["distance_m"] > 100
    with_duplicate = sample_profile_locations([
        [115.86, -31.95], [115.86, -31.95], [115.861, -31.951],
    ])
    assert with_duplicate[-1]["distance_m"] == pytest.approx(points[-1]["distance_m"])
    with pytest.raises(ValueError, match="between 2 and 20"):
        sample_profile_locations([[115.86, -31.95]])
    with pytest.raises(ValueError, match="longer than zero"):
        sample_profile_locations([[115.86, -31.95], [115.86, -31.95]])
