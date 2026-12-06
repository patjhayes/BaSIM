import asyncio
from tempfile import TemporaryFile

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest

from src.api.routes.basin import require_current_eula, router
from src.api.auth_utils import get_current_user
from src.api.dem_upload_limit import DemUploadLimitMiddleware, MAX_DEM_REQUEST_BYTES
from src.soakhydro.hydraulics.dem_extractor import MAX_BYTES
from src.soakhydro.application.geometry import BasinGeometryRequest


def test_dem_endpoint_validates_and_returns_geometry():
    app = FastAPI()
    app.add_middleware(DemUploadLimitMiddleware)
    app.include_router(router)
    app.dependency_overrides[require_current_eula] = lambda: {"id": "test"}
    content = (b"ncols 3\nnrows 3\nxllcorner 500000\nyllcorner 6500000\n"
               b"cellsize 1\nNODATA_value -9999\n2 2 2\n2 0 2\n2 2 -9999\n")
    with TestClient(app) as client:
        rejected = client.post("/api/basin/extract-dem", files={"file": ("basin.asc", content)})
        assert rejected.status_code == 422
        too_small = client.post(
            "/api/basin/extract-dem", files={"file": ("basin.asc", content)},
            data={"epsg": "7850", "crest_elevation_m_ahd": "4"},
        )
        assert too_small.status_code == 422
        assert too_small.json()["detail"]["preview"]["rows"] == 3
        assert "Increase the pseudo-base depth slider" in too_small.json()["detail"]["message"]
        response = client.post(
            "/api/basin/extract-dem", files={"file": ("basin.asc", content)},
            data={"epsg": "7850", "crest_elevation_m_ahd": "4", "base_slice_pct": "50"},
        )
    assert response.status_code == 200
    result = response.json()
    assert result["z_min"] == 0
    assert result["z_eff"] == 1.75
    assert result["stage_storage"][-1]["volume_m3"] == 18
    assert result["preview"]["elevations"][-1][-1] is None
    assert result["preview"]["base_mask"] == ["111", "111", "110"]
    assert len(result["warnings"]) == 1
    assert result["warnings"][0].startswith("Coarse vertical resolution detected")
    inputs = dict(
        geometry_mode="stage_storage", stage_storage=result["stage_storage"],
        aspect_ratio=result["aspect_ratio"], effective_floor_m_ahd=result["z_eff"],
        hantush_area_m2=result["base_area_m2"],
        surface_level_m_ahd=result["z_min"],
    )
    request = BasinGeometryRequest(**inputs, design_gwl_m_ahd=1)
    geometry = request.stage_geometry()
    assert geometry.effective_floor_m_ahd == result["z_eff"]
    assert geometry.length_m == pytest.approx(result["length_eq_m"])
    assert geometry.wetted_area(4) == result["stage_storage"][-1]["wetted_area_m2"]
    BasinGeometryRequest(**inputs, design_gwl_m_ahd=result["z_eff"])
    with pytest.raises(ValidationError, match="below the basin crest"):
        BasinGeometryRequest(**inputs, design_gwl_m_ahd=result["z_crest"])


def test_dem_endpoint_requires_eula_and_enforces_file_limit():
    app = FastAPI()
    app.add_middleware(DemUploadLimitMiddleware)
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
        response = client.post(
            "/api/basin/extract-dem",
            files={"file": ("basin.asc", b"x" * MAX_BYTES)},
            data={"epsg": "7850"},
        )
        assert response.status_code == 422


@pytest.mark.parametrize("headers", [[], [(b"content-length", b"1")]])
def test_dem_request_limit_counts_stream_and_closes_temporary_file(monkeypatch, headers):
    files = []

    def temporary_file():
        file = TemporaryFile()
        files.append(file)
        return file

    monkeypatch.setattr("src.api.dem_upload_limit.TemporaryFile", temporary_file)
    called = False
    sent = []
    messages = iter([
        {"type": "http.request", "body": b"x" * MAX_DEM_REQUEST_BYTES, "more_body": True},
        {"type": "http.request", "body": b"x", "more_body": False},
    ])

    async def downstream(scope, receive, send):
        nonlocal called
        called = True

    async def receive():
        return next(messages)

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "method": "POST", "path": "/api/basin/extract-dem", "headers": headers}
    asyncio.run(DemUploadLimitMiddleware(downstream)(scope, receive, send))
    assert not called
    assert sent[0]["status"] == 413
    assert len(files) == 1 and files[0].closed


def test_dem_request_limit_replays_exact_limit_in_chunks():
    payload = b"x" * MAX_DEM_REQUEST_BYTES
    messages = iter([
        {"type": "http.request", "body": payload[:17], "more_body": True},
        {"type": "http.request", "body": payload[17:], "more_body": False},
    ])
    chunks = []

    async def downstream(scope, receive, send):
        while True:
            message = await receive()
            chunks.append(message["body"])
            if not message.get("more_body", False):
                break

    async def receive():
        return next(messages)

    async def send(message):
        raise AssertionError("Unexpected response")

    scope = {"type": "http", "method": "POST", "path": "/api/basin/extract-dem", "headers": []}
    asyncio.run(DemUploadLimitMiddleware(downstream)(scope, receive, send))
    assert b"".join(chunks) == payload
    assert len(chunks) > 1


def test_boundary_minimum_returns_preview_for_reseeding():
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[require_current_eula] = lambda: {"id": "test"}
    content = (b"ncols 6\nnrows 6\nxllcorner 100\nyllcorner 200\ncellsize 1\n"
               b"0 0 0 0 0 0\n0 5 5 5 5 0\n0 5 1 1 5 0\n"
               b"0 5 1 1 5 0\n0 5 5 5 5 0\n0 0 0 0 0 0\n")
    with TestClient(app) as client:
        initial = client.post("/api/basin/extract-dem", files={"file": ("basin.asc", content)},
                              data={"epsg": "7850"})
        assert initial.status_code == 422
        assert initial.json()["detail"]["preview"]["rows"] == 6
        selected = client.post("/api/basin/extract-dem", files={"file": ("basin.asc", content)},
                               data={"epsg": "7850", "seed_row": "2", "seed_col": "2",
                                     "base_slice_pct": "10"})
    assert selected.status_code == 200
    result = selected.json()
    assert result["z_crest"] == 5
    assert result["base_area_m2"] == 4
    assert sum(row.count("1") for row in result["preview"]["crest_mask"]) == 4


def test_dem_endpoint_updates_base_mask_and_warnings():
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[require_current_eula] = lambda: {"id": "test"}
    rows = [[2] * 10 for _ in range(10)]
    for row in range(1, 9):
        for col in range(1, 9):
            rows[row][col] = 0 if row in (4, 5) and col in (4, 5) else 1
    content = (b"ncols 10\nnrows 10\nxllcorner 100\nyllcorner 200\ncellsize 1\n" +
               "\n".join(" ".join(map(str, row)) for row in rows).encode())
    with TestClient(app) as client:
        results = []
        for percentage in (10, 50):
            response = client.post(
                "/api/basin/extract-dem", files={"file": ("basin.asc", content)},
                data={"epsg": "7850", "crest_elevation_m_ahd": "3",
                      "base_slice_pct": str(percentage)},
            )
            assert response.status_code == 200
            results.append(response.json())
    narrow, wide = results
    assert sum(row.count("1") for row in narrow["preview"]["base_mask"]) == 4
    assert sum(row.count("1") for row in wide["preview"]["base_mask"]) == 64
    assert len(narrow["warnings"]) == 2
    assert len(wide["warnings"]) == 1
    assert "pseudo-base" in narrow["warnings"][1]
