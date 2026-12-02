import base64

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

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
    assert result["vertical_datum"].startswith("as supplied by DEM")


def test_profile_sampling_route_is_removed_but_dem_overlay_remains():
    paths = {route.path for route in main_app.routes}
    assert "/api/spatial/dem-overlay" in paths
    assert "/api/spatial/sample-profile" not in paths
