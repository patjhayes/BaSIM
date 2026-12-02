from __future__ import annotations

from unittest.mock import Mock

from fastapi import HTTPException
import pytest
import requests

from src.api import main


def test_soil_landscape_returns_best_available_map_unit(monkeypatch) -> None:
    response = Mock()
    response.json.return_value = {
        "features": [{
            "attributes": {
                "mu_name": "EnvGeol S7 phase",
                "mu_symbol": "211Sp__S7",
                "mu_sum_des": "SAND - pale and olive yellow",
                "mu_system": "211Sp",
                "proj_name": "Perth Metro Region Environmental Geology",
                "proj_relia": "Low data quality, midscale or imprecise mapping",
            },
        }],
    }
    get = Mock(return_value=response)
    monkeypatch.setattr(main.requests, "get", get)

    result = main.soil_landscape(-31.95, 115.86)

    assert result == {
        "soil_landscape": {
            "unit_name": "EnvGeol S7 phase",
            "unit_symbol": "211Sp__S7",
            "unit_description": "SAND - pale and olive yellow",
            "system": "211Sp",
            "mapping_project": "Perth Metro Region Environmental Geology",
            "mapping_reliability": "Low data quality, midscale or imprecise mapping",
        },
    }
    request_url, = get.call_args.args
    request_params = get.call_args.kwargs["params"]
    assert request_url == main.SOIL_LANDSCAPE_QUERY_URL
    assert request_params["geometryType"] == "esriGeometryPoint"
    assert request_params["inSR"] == "4326"
    assert request_params["outFields"] == "mu_name,mu_symbol,mu_sum_des,mu_system,proj_name,proj_relia"
    assert request_params["f"] == "json"
    assert get.call_args.kwargs["timeout"] == 10
    response.raise_for_status.assert_called_once()


def test_soil_landscape_returns_none_when_location_is_unmapped(monkeypatch) -> None:
    response = Mock()
    response.json.return_value = {"features": []}
    monkeypatch.setattr(main.requests, "get", Mock(return_value=response))

    assert main.soil_landscape(-31.95, 115.86) == {"soil_landscape": None}


def test_soil_landscape_reports_upstream_failure(monkeypatch) -> None:
    monkeypatch.setattr(
        main.requests,
        "get",
        Mock(side_effect=requests.Timeout("upstream timeout")),
    )

    with pytest.raises(HTTPException) as error:
        main.soil_landscape(-31.95, 115.86)

    assert error.value.status_code == 502


def test_soil_landscape_reports_invalid_feature(monkeypatch) -> None:
    response = Mock()
    response.json.return_value = {"features": [{"attributes": {}}]}
    monkeypatch.setattr(main.requests, "get", Mock(return_value=response))

    with pytest.raises(HTTPException) as error:
        main.soil_landscape(-31.95, 115.86)

    assert error.value.status_code == 502
