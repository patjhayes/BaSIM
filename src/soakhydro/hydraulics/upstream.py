"""Coupled upstream pit, pipe, headwall and parabolic road-verge weir hydraulics."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal, Optional

from scipy.optimize import brentq


G = 9.81


HEADWALL_PRESETS = {
    "square_edge_headwall": (0.50, 1.00),
    "grooved_end_headwall": (0.20, 1.00),
    "grooved_end_projecting": (0.20, 1.00),
    "projecting_from_fill": (0.90, 1.00),
    "mitered_to_fill_slope": (0.70, 1.00),
    "bevelled_1_to_1": (0.20, 0.70),
    "bevelled_1.5_to_1": (0.10, 0.50),
    "wingwalls_flared_30_75": (0.40, 0.50),
    "wingwalls_flared_18_33.7": (0.50, 0.70),
    "wingwalls_parallel_0": (0.70, 1.00),
}

GRATE_MULTIPLIERS = {
    "grated": 1.00,
    "combination": 1.15,
    "side_entry": 1.30,
    "kerb_inlet": 1.45,
    "custom": 1.00,
}


@dataclass(slots=True)
class UpstreamPit:
    invert_level_m_ahd: float
    grate_level_m_ahd: float
    inlet_count: int = 1
    grate_type: str = "grated"
    junction_loss_coefficient: Optional[float] = None
    sag_area_m2: float = 10.0
    storage_mode: Literal["dynamic", "quasi_steady"] = "dynamic"

    def __post_init__(self) -> None:
        if not math.isfinite(self.invert_level_m_ahd) or not math.isfinite(self.grate_level_m_ahd):
            raise ValueError("Pit levels must be finite.")
        if self.grate_level_m_ahd <= self.invert_level_m_ahd:
            raise ValueError("Pit grate level must be above the pit invert.")
        if self.inlet_count < 1:
            raise ValueError("Pit inlet_count must be at least 1.")
        if not math.isfinite(self.sag_area_m2) or self.sag_area_m2 < 0:
            raise ValueError("Pit sag_area_m2 must be finite and nonnegative.")
        if self.grate_type not in GRATE_MULTIPLIERS:
            raise ValueError("Unknown pit grate type.")
        if self.storage_mode not in ("dynamic", "quasi_steady"):
            raise ValueError("Unknown pit storage mode.")
        if self.junction_loss_coefficient is not None and (
            not math.isfinite(self.junction_loss_coefficient)
            or self.junction_loss_coefficient < 0
        ):
            raise ValueError("Pit junction_loss_coefficient must be finite and nonnegative.")

    def resolved_junction_loss_coefficient(self) -> float:
        if self.junction_loss_coefficient is not None:
            return self.junction_loss_coefficient
        inlet_count_factor = 0.50 + 0.25 * max(0, self.inlet_count - 1)
        return inlet_count_factor * GRATE_MULTIPLIERS[self.grate_type]

    def sag_storage_m3(self, water_level_m_ahd: float) -> float:
        if self.storage_mode == "quasi_steady":
            return 0.0
        depth = max(0.0, water_level_m_ahd - self.invert_level_m_ahd)
        return self.sag_area_m2 * depth


@dataclass(slots=True)
class ConnectingPipe:
    diameter_mm: float
    length_m: float
    upstream_invert_m_ahd: float
    downstream_invert_m_ahd: float
    manning_n: float = 0.013
    roughness_model: Literal["manning", "colebrook_white"] = "manning"
    colebrook_ks_mm: float = 0.6
    allow_reverse_flow: bool = True

    def __post_init__(self) -> None:
        if not 0 < self.diameter_mm:
            raise ValueError("Pipe diameter_mm must be positive.")
        if not math.isfinite(self.length_m) or self.length_m <= 0:
            raise ValueError("Pipe length_m must be positive.")
        if not math.isfinite(self.manning_n) or self.manning_n <= 0:
            raise ValueError("Pipe manning_n must be positive.")
        if not math.isfinite(self.colebrook_ks_mm) or self.colebrook_ks_mm < 0:
            raise ValueError("Pipe colebrook_ks_mm must be finite and nonnegative.")
        if self.roughness_model not in ("manning", "colebrook_white"):
            raise ValueError("Unknown pipe roughness model.")

    @property
    def diameter_m(self) -> float:
        return self.diameter_mm / 1000.0

    @property
    def area_m2(self) -> float:
        d = self.diameter_m
        return math.pi * d * d / 4.0

    @property
    def hydraulic_radius_full_m(self) -> float:
        return self.diameter_m / 4.0

    @property
    def slope(self) -> float:
        return (self.upstream_invert_m_ahd - self.downstream_invert_m_ahd) / self.length_m

    def full_pipe_capacity_m3s(self) -> float:
        sf = max(abs(self.slope), 1e-8)
        if self.roughness_model == "manning":
            return (1.0 / self.manning_n) * self.area_m2 * self.hydraulic_radius_full_m ** (2.0 / 3.0) * math.sqrt(sf)

        re = 1e6
        rel_roughness = (self.colebrook_ks_mm / 1000.0) / self.diameter_m
        friction_factor = 0.02
        for _ in range(12):
            friction_factor = 1.0 / (
                -2.0 * math.log10(rel_roughness / 3.7 + 2.51 / (re * math.sqrt(friction_factor)))
            ) ** 2
        sf = friction_factor * (1.0 / self.diameter_m)
        return self.area_m2 * math.sqrt(2.0 * G * sf * self.length_m / max(friction_factor, 1e-12))

    def open_channel_area_and_radius(self, depth_m: float) -> tuple[float, float]:
        d = self.diameter_m
        y = min(max(depth_m, 0.0), d)
        if y <= 1e-12:
            return 0.0, 0.0
        if y >= d:
            return self.area_m2, self.hydraulic_radius_full_m
        theta = 2.0 * math.acos(max(-1.0, min(1.0, 1.0 - 2.0 * y / d)))
        area = (d * d / 8.0) * (theta - math.sin(theta))
        perimeter = d * theta / 2.0
        radius = area / perimeter if perimeter > 0 else 0.0
        return area, radius

    def open_channel_capacity_m3s(self, depth_m: float) -> float:
        area, radius = self.open_channel_area_and_radius(depth_m)
        if area <= 0 or radius <= 0:
            return 0.0
        sf = abs(self.slope)
        if sf < 1e-8:
            sf = 1e-8
        return (1.0 / self.manning_n) * area * radius ** (2.0 / 3.0) * math.sqrt(sf)


@dataclass(slots=True)
class Headwall:
    configuration: str = "square_edge_headwall"
    entrance_loss_coefficient: Optional[float] = None
    exit_loss_coefficient: Optional[float] = None

    def __post_init__(self) -> None:
        if self.configuration not in HEADWALL_PRESETS:
            raise ValueError("Unknown headwall configuration.")
        for coefficient in (self.entrance_loss_coefficient, self.exit_loss_coefficient):
            if coefficient is not None and (not math.isfinite(coefficient) or coefficient < 0):
                raise ValueError("Headwall loss coefficients must be finite and nonnegative.")

    def coefficients(self) -> tuple[float, float]:
        ke, ko = HEADWALL_PRESETS[self.configuration]
        return (
            ke if self.entrance_loss_coefficient is None else self.entrance_loss_coefficient,
            ko if self.exit_loss_coefficient is None else self.exit_loss_coefficient,
        )


@dataclass(slots=True)
class ParabolicOverflowWeir:
    crest_level_m_ahd: float
    discharge_coefficient: float = 1.7
    reference_top_width_m: float = 20.0
    reference_depth_m: float = 0.3

    def __post_init__(self) -> None:
        if not math.isfinite(self.crest_level_m_ahd):
            raise ValueError("Weir crest_level_m_ahd must be finite.")
        if not math.isfinite(self.discharge_coefficient) or self.discharge_coefficient <= 0:
            raise ValueError("Weir discharge_coefficient must be positive.")
        if not math.isfinite(self.reference_top_width_m) or self.reference_top_width_m <= 0:
            raise ValueError("Weir reference_top_width_m must be positive.")
        if not math.isfinite(self.reference_depth_m) or self.reference_depth_m <= 0:
            raise ValueError("Weir reference_depth_m must be positive.")

    @property
    def coefficient(self) -> float:
        return (
            self.discharge_coefficient
            * (3.0 * math.pi / 16.0)
            * self.reference_top_width_m
            / math.sqrt(self.reference_depth_m)
        )

    def free_discharge_m3s(self, pit_level_m_ahd: float) -> float:
        head = max(0.0, pit_level_m_ahd - self.crest_level_m_ahd)
        return self.coefficient * head * head

    def discharge_m3s(self, pit_level_m_ahd: float, tailwater_level_m_ahd: float) -> float:
        q_free = self.free_discharge_m3s(pit_level_m_ahd)
        if q_free <= 0:
            return 0.0
        head = max(0.0, pit_level_m_ahd - self.crest_level_m_ahd)
        submergence_head = max(0.0, tailwater_level_m_ahd - self.crest_level_m_ahd)
        if submergence_head <= 0:
            return q_free
        ratio = submergence_head / max(head, 1e-9)
        ratio = min(max(ratio, 0.0), 1.0)
        factor = max(0.0, 1.0 - ratio ** 1.5) ** 0.385
        return q_free * factor


@dataclass(slots=True)
class UpstreamStepResult:
    pit_level_m_ahd: float
    pipe_flow_m3s: float
    weir_flow_m3s: float
    pipe_velocity_m_s: float
    pipe_full_capacity_m3s: float
    pipe_regime: str
    sag_storage_m3: float
    reverse_flow_m3s: float
    surcharge_depth_m: float
    tailwater_submergence_m: float


@dataclass(slots=True)
class UpstreamStructure:
    pit: UpstreamPit
    pipe: ConnectingPipe
    headwall: Headwall
    overflow_weir: ParabolicOverflowWeir
    enabled: bool = True

    def pipe_discharge_m3s(
        self,
        pit_level_m_ahd: float,
        tailwater_level_m_ahd: float,
    ) -> tuple[float, str, float]:
        d = self.pipe.diameter_m
        a = self.pipe.area_m2
        q_full = self.pipe.full_pipe_capacity_m3s()
        head_inlet = max(0.0, pit_level_m_ahd - self.pipe.upstream_invert_m_ahd)
        if head_inlet <= 1e-9:
            return 0.0, "dry", q_full

        ku = self.pit.resolved_junction_loss_coefficient()
        ke, ko = self.headwall.coefficients()
        if tailwater_level_m_ahd > pit_level_m_ahd:
            delta_reverse = tailwater_level_m_ahd - pit_level_m_ahd
            if not self.pipe.allow_reverse_flow:
                return 0.0, "flap_closed", q_full
            friction_factor = (
                2.0 * G * self.pipe.manning_n * self.pipe.manning_n * self.pipe.length_m
                / self.pipe.hydraulic_radius_full_m ** (4.0 / 3.0)
            )
            denominator = ku + ke + ko + friction_factor
            q_reverse = a * math.sqrt(
                max(2.0 * G * delta_reverse / max(denominator, 1e-12), 0.0)
            )
            sign_blend = 0.5 + 0.5 * math.tanh(
                (tailwater_level_m_ahd - pit_level_m_ahd) / 0.02
            )
            q_reverse *= sign_blend
            q_reverse = min(q_reverse, q_full)
            return -q_reverse, "reverse", q_full

        cd = 0.62
        q_inlet = cd * a * math.sqrt(2.0 * G * head_inlet)
        driving_head = max(pit_level_m_ahd - tailwater_level_m_ahd, 0.0)
        friction_factor = (
            2.0 * G * self.pipe.manning_n * self.pipe.manning_n * self.pipe.length_m
            / self.pipe.hydraulic_radius_full_m ** (4.0 / 3.0)
        )
        denominator = ku + ke + ko + friction_factor
        q_outlet = a * math.sqrt(
            max(2.0 * G * driving_head / max(denominator, 1e-12), 0.0)
        )
        p = 6.0
        if q_inlet <= 1e-12:
            q_governed = q_outlet
        elif q_outlet <= 1e-12:
            q_governed = q_inlet
        else:
            q_governed = (q_inlet ** (-p) + q_outlet ** (-p)) ** (-1.0 / p)

        depth = max(0.0, head_inlet)
        if depth < d:
            q_governed_open = self.pipe.open_channel_capacity_m3s(depth)
            if depth <= 0.95 * d:
                q_governed = min(q_governed, q_governed_open)
            else:
                fraction = (depth - 0.95 * d) / (0.10 * d)
                fraction = min(max(fraction, 0.0), 1.0)
                smooth = fraction * fraction * (3.0 - 2.0 * fraction)
                q_governed = (
                    (1.0 - smooth) * q_governed_open
                    + smooth * min(q_governed, q_full)
                )

        q_governed = min(q_governed, q_full)
        if driving_head <= 1e-9:
            regime = "zero_gradient"
        elif tailwater_level_m_ahd > self.pipe.downstream_invert_m_ahd + d:
            regime = "outlet_submerged"
        elif q_inlet < q_outlet:
            regime = "inlet_control"
        else:
            regime = "outlet_control"
        if depth < d:
            regime = "open_channel_" + regime
        return q_governed, regime, q_full

    def solve_head(
        self,
        inflow_m3s: float,
        tailwater_level_m_ahd: float,
        dt_s: float,
        previous_sag_storage_m3: float,
    ) -> UpstreamStepResult:
        inflow_m3s = max(0.0, float(inflow_m3s))
        dt_s = max(0.0, float(dt_s))

        def residual(pit_level: float) -> float:
            pipe_q, _, _ = self.pipe_discharge_m3s(pit_level, tailwater_level_m_ahd)
            weir_q = self.overflow_weir.discharge_m3s(pit_level, tailwater_level_m_ahd)
            outflow = pipe_q + weir_q
            sag = self.pit.sag_storage_m3(pit_level)
            if self.pit.storage_mode == "dynamic":
                return sag - previous_sag_storage_m3 - dt_s * (inflow_m3s - outflow)
            return inflow_m3s - outflow

        lower = min(
            self.pit.invert_level_m_ahd - 0.5,
            tailwater_level_m_ahd - 0.5,
        )
        upper = max(
            self.pit.grate_level_m_ahd + 1.0,
            tailwater_level_m_ahd + 0.5,
            self.pipe.upstream_invert_m_ahd + self.pipe.diameter_m + 0.5,
        )
        f_lower = residual(lower)
        f_upper = residual(upper)
        for _ in range(12):
            if f_lower * f_upper <= 0:
                break
            lower -= 0.25
            upper += 0.5
            f_lower = residual(lower)
            f_upper = residual(upper)

        if f_lower * f_upper <= 0:
            pit_level = brentq(residual, lower, upper, xtol=1e-7, rtol=1e-9, maxiter=60)
        else:
            # Bisection fallback is deliberately bounded and conservative.
            for _ in range(60):
                midpoint = 0.5 * (lower + upper)
                if residual(midpoint) > 0:
                    upper = midpoint
                else:
                    lower = midpoint
            pit_level = 0.5 * (lower + upper)

        pipe_q, regime, q_full = self.pipe_discharge_m3s(pit_level, tailwater_level_m_ahd)
        weir_q = self.overflow_weir.discharge_m3s(pit_level, tailwater_level_m_ahd)
        velocity = abs(pipe_q) / self.pipe.area_m2
        surcharge = max(0.0, pit_level - self.pit.grate_level_m_ahd)
        tailwater_submergence = max(
            0.0,
            tailwater_level_m_ahd - self.pipe.downstream_invert_m_ahd - self.pipe.diameter_m,
        )
        return UpstreamStepResult(
            pit_level_m_ahd=pit_level,
            pipe_flow_m3s=pipe_q,
            weir_flow_m3s=weir_q,
            pipe_velocity_m_s=velocity,
            pipe_full_capacity_m3s=q_full,
            pipe_regime=regime,
            sag_storage_m3=self.pit.sag_storage_m3(pit_level),
            reverse_flow_m3s=max(0.0, -pipe_q),
            surcharge_depth_m=surcharge,
            tailwater_submergence_m=tailwater_submergence,
        )


def build_upstream_structure(payload: dict) -> UpstreamStructure:
    pit_payload = payload.get("pit", {})
    pipe_payload = payload.get("pipe", {})
    headwall_payload = payload.get("headwall", {})
    weir_payload = payload.get("overflow_weir", {})

    pit = UpstreamPit(
        invert_level_m_ahd=pit_payload["invert_level_m_ahd"],
        grate_level_m_ahd=pit_payload["grate_level_m_ahd"],
        inlet_count=int(pit_payload.get("inlet_count", 1)),
        grate_type=str(pit_payload.get("grate_type", "grated")),
        junction_loss_coefficient=pit_payload.get("junction_loss_coefficient"),
        sag_area_m2=float(pit_payload.get("sag_area_m2", 10.0)),
        storage_mode=pit_payload.get("storage_mode", "dynamic"),
    )

    upstream_invert = pipe_payload.get("upstream_invert_m_ahd")
    downstream_invert = pipe_payload.get("downstream_invert_m_ahd")
    if upstream_invert is None:
        upstream_invert = pit.invert_level_m_ahd
    if downstream_invert is None:
        downstream_invert = pit.invert_level_m_ahd - float(pipe_payload.get("slope", 0.01)) * float(pipe_payload["length_m"])

    pipe = ConnectingPipe(
        diameter_mm=float(pipe_payload["diameter_mm"]),
        length_m=float(pipe_payload["length_m"]),
        upstream_invert_m_ahd=float(upstream_invert),
        downstream_invert_m_ahd=float(downstream_invert),
        manning_n=float(pipe_payload.get("manning_n", 0.013)),
        roughness_model=pipe_payload.get("roughness_model", "manning"),
        colebrook_ks_mm=float(pipe_payload.get("colebrook_ks_mm", 0.6)),
        allow_reverse_flow=bool(pipe_payload.get("allow_reverse_flow", True)),
    )
    headwall = Headwall(
        configuration=str(headwall_payload.get("configuration", "square_edge_headwall")),
        entrance_loss_coefficient=headwall_payload.get("entrance_loss_coefficient"),
        exit_loss_coefficient=headwall_payload.get("exit_loss_coefficient"),
    )
    weir = ParabolicOverflowWeir(
        crest_level_m_ahd=float(weir_payload["crest_level_m_ahd"]),
        discharge_coefficient=float(weir_payload.get("discharge_coefficient", 1.7)),
        reference_top_width_m=float(weir_payload.get("reference_top_width_m", 20.0)),
        reference_depth_m=float(weir_payload.get("reference_depth_m", 0.3)),
    )
    return UpstreamStructure(pit=pit, pipe=pipe, headwall=headwall, overflow_weir=weir)
