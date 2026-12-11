"""Unit and routing tests for the coupled upstream hydraulic structure."""

from __future__ import annotations

import math

import pytest

from src.soakhydro.hydraulics.upstream import (
    ConnectingPipe,
    Headwall,
    ParabolicOverflowWeir,
    UpstreamPit,
    UpstreamStructure,
)
from src.soakhydro.hydraulics.routing import route_through_basin
from src.soakhydro.models.common import AEP
from src.soakhydro.models.results import HydrographResult


def _structure(*, reverse: bool = True, sag_area: float = 10.0) -> UpstreamStructure:
    return UpstreamStructure(
        pit=UpstreamPit(
            invert_level_m_ahd=10.0,
            grate_level_m_ahd=10.5,
            inlet_count=1,
            grate_type="grated",
            sag_area_m2=sag_area,
        ),
        pipe=ConnectingPipe(
            diameter_mm=450,
            length_m=15,
            upstream_invert_m_ahd=10.0,
            downstream_invert_m_ahd=9.85,
            manning_n=0.013,
            allow_reverse_flow=reverse,
        ),
        headwall=Headwall(configuration="square_edge_headwall"),
        overflow_weir=ParabolicOverflowWeir(
            crest_level_m_ahd=10.45,
            discharge_coefficient=1.7,
            reference_top_width_m=20,
            reference_depth_m=0.3,
        ),
    )


def _hydrograph(peaks: list[float]) -> HydrographResult:
    return HydrographResult(
        aep=AEP.AEP_5,
        duration_minutes=len(peaks),
        pattern_rank=4,
        discharge_cms=peaks,
        timestep_minutes=1.0,
        peak_discharge_cms=max(peaks),
        runoff_volume_m3=sum(peaks) * 60.0,
        time_to_peak_minutes=0.0,
    )


def _route(hydrograph: HydrographResult, upstream=None) -> object:
    return route_through_basin(
        hydrograph=hydrograph,
        base_length_m=8,
        base_width_m=5,
        side_slope_ratio=4,
        max_depth_m=1.2,
        vertical_k_mm_per_hr=50,
        horizontal_k_mm_per_hr=200,
        design_drain_time_hours=24,
        soil_moderation_factor=0.5,
        initial_moisture_deficit=0.2,
        capillary_suction_head_m=0.15,
        specific_yield=0.25,
        surface_level_m_ahd=10.0,
        design_gwl_m_ahd=7.0,
        base_aquifer_level_m_ahd=0.0,
        use_clogged_layer=False,
        clogged_k_m_per_day=None,
        clogged_thickness_m=None,
        basin_side_infil_enabled=True,
        upstream_structure=upstream,
    )


def test_parabolic_weir_closed_form_and_h_squared():
    weir = ParabolicOverflowWeir(
        crest_level_m_ahd=10.0,
        discharge_coefficient=1.7,
        reference_top_width_m=20,
        reference_depth_m=0.3,
    )
    q05 = weir.free_discharge_m3s(10.5)
    q10 = weir.free_discharge_m3s(11.0)
    assert q10 == pytest.approx(4.0 * q05, rel=1e-9)

    expected = 1.7 * (3.0 * math.pi / 16.0) * 20 / math.sqrt(0.3) * 0.09
    assert weir.coefficient * 0.3 ** 2 == pytest.approx(expected, rel=1e-9)


def test_submerged_weir_reduces_discharge_smoothly():
    weir = ParabolicOverflowWeir(
        crest_level_m_ahd=10.0,
        discharge_coefficient=1.7,
        reference_top_width_m=20,
        reference_depth_m=0.3,
    )
    free = weir.discharge_m3s(10.5, 10.0)
    crest = weir.discharge_m3s(10.5, 10.0)
    submerged = weir.discharge_m3s(10.5, 10.25)
    fully_submerged = weir.discharge_m3s(10.5, 10.5)
    assert crest == pytest.approx(free)
    assert 0 < submerged < free
    assert fully_submerged == pytest.approx(0.0)


def test_free_discharge_pipe_and_full_capacity():
    pipe = ConnectingPipe(
        diameter_mm=450,
        length_m=15,
        upstream_invert_m_ahd=10.0,
        downstream_invert_m_ahd=9.85,
        manning_n=0.013,
    )
    d = 0.45
    area = math.pi * d * d / 4.0
    hydraulic_radius = d / 4.0
    slope = 0.15 / 15.0
    expected = (1.0 / 0.013) * area * hydraulic_radius ** (2.0 / 3.0) * math.sqrt(slope)
    assert pipe.full_pipe_capacity_m3s() == pytest.approx(expected, rel=1e-6)


def test_headwall_reverse_flow_is_smooth_and_directional():
    structure = _structure(reverse=True)
    below = structure.pipe_discharge_m3s(10.5, 10.5 - 0.05)[0]
    equal = structure.pipe_discharge_m3s(10.5, 10.5)[0]
    reverse = structure.pipe_discharge_m3s(10.5, 10.5 + 0.05)[0]
    assert below >= 0
    assert equal >= 0
    assert reverse < 0

    flap_closed = _structure(reverse=False)
    assert flap_closed.pipe_discharge_m3s(10.5, 10.8)[0] == 0.0


def test_dynamic_sag_routes_and_records_upstream_split():
    hydrograph = _hydrograph([0.0, 0.08, 0.12, 0.08, 0.0])
    structure_dict = {
        "enabled": True,
        "pit": {
            "invert_level_m_ahd": 10.0,
            "grate_level_m_ahd": 10.5,
            "inlet_count": 1,
            "grate_type": "grated",
            "sag_area_m2": 10,
            "storage_mode": "dynamic",
        },
        "pipe": {
            "diameter_mm": 450,
            "length_m": 15,
            "upstream_invert_m_ahd": 10.0,
            "downstream_invert_m_ahd": 9.85,
            "manning_n": 0.013,
            "allow_reverse_flow": False,
        },
        "headwall": {"configuration": "square_edge_headwall"},
        "overflow_weir": {
            "crest_level_m_ahd": 10.45,
            "discharge_coefficient": 1.7,
            "reference_top_width_m": 20,
            "reference_depth_m": 0.3,
        },
    }
    series = _route(hydrograph, structure_dict)
    assert len(series.upstream_pit_level_m_ahd) == len(series.time_minutes)
    assert any(q > 0 for q in series.upstream_pipe_flow_m3s)
    assert any(q >= 0 for q in series.upstream_weir_flow_m3s)
    dt_s = hydrograph.timestep_minutes * 60.0
    catchment_volume = sum(hydrograph.discharge_cms) * dt_s
    delivered_volume = sum(
        pipe_q + weir_q
        for pipe_q, weir_q in list(zip(
            series.upstream_pipe_flow_m3s,
            series.upstream_weir_flow_m3s,
        ))[:len(hydrograph.discharge_cms)]
    ) * dt_s
    sag_change = (
        series.upstream_sag_storage_m3[len(hydrograph.discharge_cms) - 1]
        - series.upstream_sag_storage_m3[0]
    )
    assert catchment_volume == pytest.approx(delivered_volume + sag_change, rel=1e-3, abs=1e-6)


def test_toggle_off_ignores_upstream_payload():
    hydrograph = _hydrograph([0.0, 0.05, 0.02, 0.0])
    off = _route(hydrograph, {"enabled": False})
    none = _route(hydrograph, None)
    assert off.storage_volume_m3 == pytest.approx(none.storage_volume_m3)
    assert off.depth_m == pytest.approx(none.depth_m)
    assert off.upstream_pit_level_m_ahd == []
