from __future__ import annotations

from pathlib import Path

import pytest

from soakhydro.models.common import AEP, Coordinate
from soakhydro.pipeline import DataRepository, create_sample_project
from soakhydro.services.arr import ARRDataHubClient
from soakhydro.utils.cache import SimpleCache


def test_parse_ifd_table_loads_bundled_sample(tmp_path):
    import json

    sample_path = Path(__file__).resolve().parents[2] / "sample_data" / "arr_ifd.json"
    table = json.loads(sample_path.read_text(encoding="utf-8"))

    results = ARRDataHubClient._parse_ifd_table(
        table,
        durations=(30, 60),
        ae_ps=(AEP.AEP_10, AEP.AEP_5),
    )

    assert {(item.aep, item.duration_minutes) for item in results} == {
        (AEP.AEP_10, 30),
        (AEP.AEP_10, 60),
        (AEP.AEP_5, 30),
        (AEP.AEP_5, 60),
    }
    assert all(item.depth_mm > 0 for item in results)
    assert all(item.intensity_mm_per_hr > 0 for item in results)


def test_parse_ifd_table_ignores_unsupported_aep_columns():
    # The 2026 Data Hub schema includes extra AEP columns (e.g. 39.35%,
    # 18.13%) that are not part of BaSIM's supported AEP set; these must be
    # silently skipped rather than raising.
    table = {
        "index": [30, 60],
        "columns": [63.2, 39.35, 10.0, 18.13],
        "data": [
            [13.1, 16.0, 22.1, 21.0],
            [17.0, 20.0, 28.3, 27.0],
        ],
    }
    results = ARRDataHubClient._parse_ifd_table(
        table, durations=(30, 60), ae_ps=(AEP.AEP_10,)
    )
    assert {(item.aep, item.duration_minutes) for item in results} == {
        (AEP.AEP_10, 30),
        (AEP.AEP_10, 60),
    }


def test_parse_ifd_table_supports_rare_events():
    aeps = (
        AEP.AEP_63_2,
        AEP.AEP_0_5,
        AEP.AEP_0_2,
        AEP.AEP_0_1,
        AEP.AEP_0_05,
    )
    table = {
        "index": [60],
        "columns": [100.0, 99.8, 98.2, 95.0, 86.5, 63.2, 0.5, 0.2, 0.1, 0.05],
        "data": [[1.0] * 10],
    }

    results = ARRDataHubClient._parse_ifd_table(table, durations=(60,), ae_ps=aeps)

    assert {item.aep for item in results} == set(aeps)
    assert len(results) == len(aeps)
    assert AEP.AEP_0_05.to_label() == "0.05%"
    assert AEP.AEP_63_2.to_label() == "63.2%"


@pytest.mark.parametrize("percent", [99.999385579, 99.752124, 98.168436, 95.021293, 86.466472])
def test_unsupported_very_frequent_aep_is_rejected(percent):
    with pytest.raises(ValueError, match="Unsupported AEP"):
        AEP.from_percent(percent)


def test_fetch_design_rainfalls_uses_cached_layers(tmp_path, monkeypatch):
    cache = SimpleCache(tmp_path / "cache")
    client = ARRDataHubClient(cache=cache)
    coordinate = Coordinate(latitude=-31.9505, longitude=115.8605)

    layers = {
        "RecIFD": {
            "Default Current (2030) Baseline": {
                "index": [30, 60],
                "columns": [10.0, 5.0],
                "data": [[22.1, 25.3], [28.3, 32.5]],
            }
        }
    }
    cache.save(client._layers_cache_key(coordinate), layers)

    def _fail_download(*args, **kwargs):
        raise AssertionError("Should not hit the network when the layers cache is warm")

    monkeypatch.setattr(client, "_download_layers", _fail_download)

    results = client.fetch_design_rainfalls(
        coordinate, durations=(30, 60), ae_ps=(AEP.AEP_10, AEP.AEP_5)
    )
    assert len(results) == 4


def test_first_flush_uses_frequent_patterns_only(tmp_path, monkeypatch):
    import io
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "Test_AllStats.csv",
            "Event ID,AEP (source) (%),Region\n"
            + "".join(f"F{i},50,Test\n" for i in range(10))
            + "R,63.2,Test\n",
        )
        archive.writestr(
            "Test_Increments.csv",
            "Event ID,Duration,Timestep,Region,AEP Window,Increment\n"
            + "".join(f"F{i},60,60,Test,Frequent,100\n" for i in range(10))
            + "R,60,60,Test,Rare,100\n",
        )
    client = ARRDataHubClient(cache=SimpleCache(tmp_path / "cache"))
    monkeypatch.setattr(client, "_fetch_layers", lambda coordinate: {"PointTP": {"url": "test"}})
    monkeypatch.setattr(client, "_download_zip", lambda url: buffer.getvalue())
    patterns = client.fetch_first_flush_temporal_patterns(Coordinate(-31.95, 115.86))
    selected = patterns[(AEP.AEP_63_2, 60)]
    assert len(selected) == 10
    assert {p.metadata["event_id"] for p in selected} == {f"F{i}" for i in range(10)}


def test_first_flush_live_data_failure_does_not_use_bundled_samples(monkeypatch):
    repo = DataRepository(use_live_data=True, allow_sample_fallback=False, first_flush=True)

    def fail(*args, **kwargs):
        raise RuntimeError("Data Hub unavailable")

    monkeypatch.setattr(repo.arr_client, "fetch_first_flush_temporal_patterns", fail)
    with pytest.raises(RuntimeError, match="Unable to fetch live ARR temporal patterns"):
        repo.fetch_temporal_patterns(create_sample_project())
    monkeypatch.setattr(repo.arr_client, "fetch_design_rainfalls", fail)
    with pytest.raises(RuntimeError, match="Unable to fetch live ARR design rainfall"):
        repo.fetch_design_rainfalls(create_sample_project())
