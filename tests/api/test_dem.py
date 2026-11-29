from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest

from src.api.routes.basin import require_current_eula, router
from src.api.auth_utils import get_current_user
from src.soakhydro.application.geometry import BasinGeometryRequest


def test_dem_endpoint_validates_and_returns_geometry():
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[require_current_eula] = lambda: {"id": "test"}
    content = (b"ncols 3\nnrows 3\nxllcorner 500000\nyllcorner 6500000\n"
               b"cellsize 1\nNODATA_value -9999\n2 2 2\n2 0 2\n2 2 -9999\n")
    with TestClient(app) as client:
        rejected = client.post("/api/basin/extract-dem", files={"file": ("basin.asc", content)})
        assert rejected.status_code == 422
        response = client.post(
            "/api/basin/extract-dem", files={"file": ("basin.asc", content)},
            data={"epsg": "7850", "crest_elevation_m_ahd": "4"},
        )
    assert response.status_code == 200
    result = response.json()
    assert result["z_min"] == 0
    assert result["z_eff"] == 1.75
    assert result["stage_storage"][-1]["volume_m3"] == 18
    assert result["preview"]["elevations"][-1][-1] is None
    inputs = dict(
        geometry_mode="stage_storage", stage_storage=result["stage_storage"],
        aspect_ratio=result["aspect_ratio"], effective_floor_m_ahd=result["z_eff"],
        surface_level_m_ahd=result["z_min"],
    )
    request = BasinGeometryRequest(**inputs, design_gwl_m_ahd=1)
    geometry = request.stage_geometry()
    assert geometry.effective_floor_m_ahd == result["z_eff"]
    assert geometry.wetted_area(4) == result["stage_storage"][-1]["wetted_area_m2"]
    with pytest.raises(ValidationError, match="below the effective basin floor"):
        BasinGeometryRequest(**inputs, design_gwl_m_ahd=result["z_eff"])


def test_dem_endpoint_requires_eula_and_enforces_file_limit():
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_current_user] = lambda: {"id": "test"}
    with TestClient(app) as client:
        response = client.post("/api/basin/extract-dem", files={"file": ("basin.asc", b"test")})
        assert response.status_code == 428
        app.dependency_overrides[require_current_eula] = lambda: {"id": "test"}
        response = client.post(
            "/api/basin/extract-dem",
            files={"file": ("basin.asc", b"x" * (5 * 1024 * 1024 + 1))},
        )
        assert response.status_code == 413
