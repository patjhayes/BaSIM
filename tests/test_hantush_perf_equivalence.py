"""Compare the optimized engine against the original Hantush convolution."""

import inspect
import pickle
import textwrap

import numpy as np
import pytest
from scipy.special import erf

from src.soakhydro.hydraulics import gah_3d_engine
from src.soakhydro.hydraulics.gah_3d_engine import GAH3D_Basin


# The pre-optimization convolution and throttling logic; the surrounding
# Green-Ampt and state-update code is shared so this isolates the change.
REFERENCE_CONVOLUTION = """
self._ensure_capacity(self._n_steps + 1)
t_arr = np.array(self.t_history + [self.time])
R_arr = np.array(self.R_history + [w_tent])
L_arr = np.array(self.L_history + [L_eff])
W_arr = np.array(self.W_history + [W_eff])
taus = np.maximum(self.time - t_arr, 1e-8)
denom = np.sqrt(4.0 * self.alpha * taus)
kernel = erf((L_arr / 2.0) / denom) * erf((W_arr / 2.0) / denom)
H_tent = np.sum(R_arr * kernel) * (dt / self.Sy)
H_cap = h if L <= 1e-9 else L + self.mound_rise_alpha * h
if L <= 1e-9 and mound_fits_surface is not None:
    past_sum = np.sum(np.array(self.R_history) * kernel[:-1]) if self.R_history else 0.0
    area_ratio = (L_eff * W_eff) / (self.L * self.W)
    def mound_for(recharge):
        return (past_sum + recharge * kernel[-1]) * dt / self.Sy
    if not mound_fits_surface(0.0, mound_for(0.0)):
        raise ValueError("Surface water is below the existing groundwater mound.")
    if mound_fits_surface(w_tent * area_ratio, H_tent):
        R = w_tent
    else:
        lower, upper = 0.0, w_tent
        for _ in range(40):
            mid = (lower + upper) / 2.0
            if mound_fits_surface(mid * area_ratio, mound_for(mid)):
                lower = mid
            else:
                upper = mid
        R = lower
    f_actual_capped = R
    H_m_new = mound_for(R)
elif H_tent > H_cap:
    if len(self.R_history) > 0:
        past_sum = np.sum(np.array(self.R_history) * kernel[:-1])
    else:
        past_sum = 0.0
    K_N = kernel[-1]
    if K_N > 1e-12:
        R_max = (H_cap * self.Sy / dt - past_sum) / K_N
    else:
        R_max = 0.0
    if L <= 1e-9 and R_max < -1e-15:
        raise ValueError("Surface head is below the existing groundwater mound; coupled surface storage is required.")
    R = min(w_tent, max(0.0, R_max))
    if L > 1e-9 and z_wf < L:
        f_actual_capped = R + vol_needed / dt
    else:
        f_actual_capped = R
    f_actual_capped = max(0.0, min(f_actual_capped, f_actual))
    H_m_new = H_cap
else:
    R = w_tent
    f_actual_capped = f_actual
    H_m_new = H_tent
"""


def _reference_step():
    source = textwrap.dedent(inspect.getsource(GAH3D_Basin.step))
    start = source.index("    # ---- 3. Hantush")
    end = source.index("    # ---- 4. Commit state")
    source = source[:start] + textwrap.indent(REFERENCE_CONVOLUTION.strip(), "    ") + "\n\n" + source[end:]
    namespace = {"np": np, "erf": erf}
    exec(compile(source, "<original Hantush convolution>", "exec"), namespace)
    return namespace["step"]


class ReferenceBasin(GAH3D_Basin):
    step = _reference_step()


@pytest.mark.parametrize("kind", [
    "constant", "connected", "variable_footprint", "variable_dt",
    "uniform", "base_only", "separate", "connected_surface",
])
def test_original_convolution_equivalence(kind):
    args = dict(Ks=0.0001, psi=0.15, Sy=0.25, b=10, L=8, W=5,
                D_gw=0.03, Kh=0.0002, theta_deficit=0.2)
    if kind in ("connected", "connected_surface"):
        args["D_gw"] = 0
    if kind in ("variable_footprint", "uniform", "base_only", "separate"):
        args.update(enable_batters=True, slope=4)
    if kind in ("uniform", "base_only", "separate", "connected"):
        args.update(k_cl=1e-5, l_cl=0.08)
    if kind == "base_only":
        args["clog_batters"] = False
    if kind == "separate":
        args.update(k_cl_batter=5e-6, l_cl_batter=0.15)
    optimized, reference = GAH3D_Basin(**args), ReferenceBasin(**args)
    maxima = []
    capped = False
    callback_calls = 0

    def surface_limit(flux, mound):
        nonlocal callback_calls
        callback_calls += 1
        return mound <= 0.4 - flux * 300 * 0.5

    for i in range(1150):
        dt = 301.0 if kind == "variable_dt" and i >= 550 else 300.0
        depth = 0.3 + 0.1 * np.sin(i / 50) if kind in ("variable_footprint", "uniform", "base_only", "separate") else 0.4
        if kind == "variable_footprint" and i < 300:
            depth = 0.0
        available = 0.0 if i < 10 else 1.0
        options = {}
        if kind == "constant":
            options["surface_area_m2"] = 60 + 10 * np.sin(i / 20)
        if kind == "connected_surface":
            options["mound_fits_surface"] = surface_limit
        a = optimized.step(dt, depth, available, **options)
        b = reference.step(dt, depth, available, **options)
        fields = ("H_m", "F", "Z_f", "cum_inflow", "cum_recharge")
        differences = [abs(getattr(optimized, name) - getattr(reference, name)) for name in fields]
        differences.append(abs(a - b))
        maxima.extend(differences)
        assert max(differences) < 1e-12
        assert abs(optimized.F - min(optimized.F, optimized.D_gw * optimized.theta_deficit)
                   - optimized.cum_recharge) < 1e-12
        capped |= optimized.D_gw > 0 and optimized.H_m == optimized.D_gw
        if i == 250 and kind in ("variable_dt", "variable_footprint"):
            assert optimized._cache_valid
    for name in ("t_history", "R_history", "L_history", "W_history"):
        a, b = getattr(optimized, name), getattr(reference, name)
        assert isinstance(a, list) and len(a) == len(b) == 1150
        np.testing.assert_allclose(a, b, atol=1e-12, rtol=0)
    if kind == "constant":
        assert optimized._cache_valid and capped
    if kind in ("variable_footprint", "variable_dt"):
        assert not optimized._cache_valid
    if kind == "connected_surface":
        assert callback_calls > 4 * 1150
    print(f"{kind}: max deviation {max(maxima):.17g}")
    assert max(maxima) < 1e-12


def test_mutable_public_histories_invalidate_cached_buffers():
    args = dict(Ks=0.0001, psi=0.15, Sy=0.25, b=10, L=8, W=5, D_gw=0)
    optimized, reference = GAH3D_Basin(**args), ReferenceBasin(**args)
    for _ in range(4):
        optimized.step(300, 1, 1)
        reference.step(300, 1, 1)
    optimized.R_history[1] *= 0.75
    reference.R_history[1] *= 0.75
    assert optimized.step(300, 1, 1) == pytest.approx(reference.step(300, 1, 1), abs=1e-15)
    assert optimized.H_m == pytest.approx(reference.H_m, abs=1e-15)
    assert not optimized._cache_valid


def test_fractional_timestep_uses_exact_timestamp_fallback():
    basin = GAH3D_Basin(Ks=0.0001, psi=0.15, Sy=0.25, b=10, L=8, W=5, D_gw=0)
    reference = ReferenceBasin(Ks=0.0001, psi=0.15, Sy=0.25, b=10, L=8, W=5, D_gw=0)
    for _ in range(200):
        assert abs(basin.step(0.1, 0.5, 1) - reference.step(0.1, 0.5, 1)) < 1e-12
        assert abs(basin.H_m - reference.H_m) < 1e-12
    assert not basin._cache_valid


def test_pickled_engine_preserves_history_and_mutation_tracking():
    basin = GAH3D_Basin(Ks=0.0001, psi=0.15, Sy=0.25, b=10, L=8, W=5, D_gw=0)
    for _ in range(10):
        basin.step(300, 0.5, 1)
    restored = pickle.loads(pickle.dumps(basin))
    restored.R_history[0] *= 0.5
    basin.R_history[0] *= 0.5
    assert restored.step(300, 0.5, 1) == basin.step(300, 0.5, 1)
    assert restored.H_m == basin.H_m


def test_constant_kernel_computes_only_new_lags(monkeypatch):
    calls = []

    def counted_erf(value, *args, **kwargs):
        calls.append(value)
        return erf(value, *args, **kwargs)

    monkeypatch.setattr(gah_3d_engine, "erf", counted_erf)
    basin = GAH3D_Basin(Ks=1e-8, psi=0.15, Sy=0.25, b=10, L=8, W=5, D_gw=0)
    for _ in range(5):
        basin.step(300, 0.5, 0)
    assert basin._first_nonzero_r is None and len(calls) == 2
    for _ in range(15):
        basin.step(300, 0.5, 1)
    assert basin._first_nonzero_r == 5
    assert len(calls) == 2 + 2 * 14
    assert all(np.ndim(value) == 0 for value in calls)
