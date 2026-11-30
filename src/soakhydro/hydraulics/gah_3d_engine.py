"""
================================================================================
VERSION CONTROL
================================================================================
File: gah_3d_engine.py
Version: 1.3.1
Date: 2026-10-27
v1.3.1: Green-Ampt ponding head fixed to (psi + h)*dtheta/F (was
        psi*dtheta + h, which overstated the head boost by 1/dtheta).
Description: BaSIM Engine — Infiltration Routing + Hydraulic Structures

Built on the validated GAH-3D engine (phase 7 v1.2.0, phase 4 mechanics):
  Green-Ampt descending front + Hantush 3D groundwater mound, with the
  fixed-capacity overflow-reservoir vadose coupling and the back-calculation
  mound throttle (mound_rise_alpha=0 default, peak-preserving).

Divergence from the validated GAH-3D engine:
  The BaSIM Engine adds hydraulic outflow structures (weirs, culverts, grated
  pits) that extract water from the SURFACE storage. These operate AFTER
  infiltration in the routing mass balance:
      stored = inflow - infiltration - structure_outflow
  The infiltration + Hantush mounding mechanics are UNCHANGED — the structures
  do not touch the vadose-zone state (F, Z_f) or the mound (H_m). This
  preserves the phase 4 validation chain: the GAH-3D mechanics remain
  validated vs FiPy Richards; the structures are a surface-balance add-on.

See structures.py for the weir/culvert/pit outflow calculators and the
rock-lining design tool.
================================================================================
"""

import numpy as np
from scipy.special import erf


class _HistoryList(list):
    """Keep the original mutable list interface while detecting external edits."""

    def __init__(self, values, changed):
        super().__init__(values)
        self._changed = changed

    def _mutate(method):
        def mutate(self, *args, **kwargs):
            result = method(self, *args, **kwargs)
            if hasattr(self, "_changed"):
                self._changed()
            return result
        return mutate

    append = _mutate(list.append)
    extend = _mutate(list.extend)
    insert = _mutate(list.insert)
    pop = _mutate(list.pop)
    remove = _mutate(list.remove)
    clear = _mutate(list.clear)
    reverse = _mutate(list.reverse)
    sort = _mutate(list.sort)
    __setitem__ = _mutate(list.__setitem__)
    __delitem__ = _mutate(list.__delitem__)
    __iadd__ = _mutate(list.__iadd__)
    __imul__ = _mutate(list.__imul__)


def _history_property(name):
    def get(instance):
        return getattr(instance, "_" + name)

    def set_(instance, values):
        if values is getattr(instance, "_" + name, None):
            instance._mark_history_dirty()
            return
        setattr(instance, "_" + name, _HistoryList(values, instance._mark_history_dirty))
        instance._mark_history_dirty()

    return property(get, set_)


class GAH3D_Basin:
    """
    BaSIM Engine — infiltration + mounding core.

    (Class name kept as GAH3D_Basin for import compatibility; this IS the
    BaSIM Engine. See module docstring for the validation-chain rationale.)

    Couples the descending unsaturated wetting front (Green-Ampt) with the
    ascending saturated groundwater mound beneath a rectangular basin footprint
    (Hantush, 1967). Hydraulic outflow structures (weirs, culverts, grated pits)
    are handled by the caller on the surface storage — they do not enter this
    class. See structures.py.
    """
    def __init__(self, Ks, psi, Sy, b, L, W, D_gw, Kh=None, k_cl=None, l_cl=None,
                 slope=0.0, enable_batters=False, theta_deficit=None,
                 mound_rise_alpha=0.0, k_cl_batter=None, l_cl_batter=None,
                 clog_batters=True):
        """
        Initialize the GAH-3D Basin parameters.

        Parameters:
        Ks   : Saturated Hydraulic Conductivity (m/s)
        psi  : Effective Capillary Drive (m) -- Warrick (1974) integral of kr
        Sy   : Specific Yield / drainable porosity used by the Hantush mound (-)
        b    : Aquifer saturated thickness (m)
        L    : Length of rectangular basin (m)
        W    : Width of rectangular basin (m)
        D_gw : Initial depth to groundwater table (m)
        Kh   : Optional horizontal hydraulic conductivity (m/s). Defaults to Ks.
        k_cl : Optional clogged layer hydraulic conductivity (m/s)
        l_cl : Optional clogged layer thickness (m)
        k_cl_batter, l_cl_batter: Optional separate batter conductivity and thickness.
        clog_batters: Apply clogging to batters; False leaves them clean.
        slope         : Side slope (H:V) e.g., 3.0 for 3H:1V
        enable_batters: Boolean to turn on/off dynamic footprint expansion
        theta_deficit : Vadose-zone moisture deficit (dtheta) for the Green-Ampt
            wetting front and the unsaturated storage capacity. Defaults to Sy
            (single-porosity, matching the phase 4 GAH-2D baseline). The split
            (dtheta for the front, Sy for the mound) is the more general form.
        mound_rise_alpha: Permitted mound rise above the basin bottom, as a
            fraction of the ponded depth (target cap = D_gw + alpha*h_pond).
            alpha=0.0 (DEFAULT, peak-preserving): mound pinned at the basin
            bottom once it reaches it; recharge damped to the lateral-drainage
            (Hantush) rate; conservative recession. Matches the phase 4 shipped
            default. alpha>0 lets the mound rise into the ponded column for a
            faster recession at the cost of a lower peak.
        """
        self.Ks = Ks
        self.psi = psi
        self.Sy = Sy
        # Green-Ampt porosity (dtheta): fillable porosity of the unsaturated
        # column above the water table. Distinct from Sy (drainable porosity
        # used by the Hantush mound). Defaults to Sy when not supplied, which
        # reproduces the phase 4 GAH-2D single-porosity formulation exactly.
        self.theta_deficit = theta_deficit if (theta_deficit is not None and theta_deficit > 0) else Sy
        self.b = b
        self.Kh = Kh if Kh is not None else Ks
        self.T = self.Kh * self.b
        self.L = L
        self.W = W
        self.D_gw = D_gw
        self.k_cl = k_cl
        self.l_cl = l_cl
        if (k_cl_batter is None) != (l_cl_batter is None):
            raise ValueError("Both batter clogging conductivity and thickness are required.")
        if k_cl_batter is not None and (
            not np.isfinite(k_cl_batter) or k_cl_batter <= 0
            or not np.isfinite(l_cl_batter) or l_cl_batter <= 0
        ):
            raise ValueError("Batter clogging conductivity and thickness must be finite and positive.")
        if not clog_batters and k_cl_batter is not None:
            raise ValueError("Separate batter clogging cannot be combined with clean batters.")
        self.k_cl_batter = k_cl_batter
        self.l_cl_batter = l_cl_batter
        self.clog_batters = clog_batters
        self.slope = slope
        self.enable_batters = enable_batters
        self.mound_rise_alpha = mound_rise_alpha

        # Aquifer diffusivity (uses Sy -- the drainable porosity for the mound)
        self.alpha = self.T / self.Sy

        # State variables
        self.Z_f = 0.0      # Wetting front depth (m) -- derived from F / dtheta
        self.H_m = 0.0      # Mound height above initial water table (m)
        self.time = 0.0     # Simulation time (s)

        # Cumulative infiltration into the vadose zone (m of water per unit
        # area, UNBOUNDED). This is the phase 4 GAH-2D state variable F: the
        # wetting-front depth is z_wf = F / dtheta, and the vadose column's
        # FIXED capacity is D_gw * dtheta. The mound throttles the infiltration
        # FLUX (via the saturated GA gradient and the Hantush back-calculation)
        # but does NOT shrink the vadose storage capacity -- this is the key
        # difference from the phase 10 web-app engine, whose mound-coupled
        # capacity (D_gw - H_m)*dtheta requires an upstream logistic-blend
        # throttle instead. The fixed-capacity + back-calc pairing is
        # mass-conserving by construction (F = deficit_filled + cum_recharge)
        # and avoids the squeeze/exfiltration feedback that a mound-coupled
        # capacity would create under a back-calculation throttle.
        self.F = 0.0

        # History arrays for the Hantush time-superposition (convolution)
        self._history_dirty = False
        self._t_history = _HistoryList([], self._mark_history_dirty)
        self._R_history = _HistoryList([], self._mark_history_dirty)
        self._L_history = _HistoryList([], self._mark_history_dirty)
        self._W_history = _HistoryList([], self._mark_history_dirty)
        self._capacity = 1024
        self._times = np.empty(self._capacity, dtype=np.float64)
        self._recharge = np.empty(self._capacity, dtype=np.float64)
        self._lengths = np.empty(self._capacity, dtype=np.float64)
        self._widths = np.empty(self._capacity, dtype=np.float64)
        self._lags = np.empty(self._capacity, dtype=np.float64)
        self._scratch_tau = np.empty(self._capacity, dtype=np.float64)
        self._scratch_kernel = np.empty(self._capacity, dtype=np.float64)
        self._scratch_width = np.empty(self._capacity, dtype=np.float64)
        self._n_steps = 0
        self._first_nonzero_r = None
        self._lag_count = 0
        self._cache_valid = True
        self._cache_dt = None
        self._cache_parameters = (self.L, self.W, self.alpha)
        self._cached_current_kernel = None

        # Mass-balance accumulators (phase 4 subsurface identity:
        # F = deficit_filled + cum_recharge, exact by construction)
        self.cum_inflow = 0.0     # cumulative infiltration entering the soil (= F)
        self.cum_recharge = 0.0   # cumulative recharge reaching the water table (m)

    t_history = _history_property("t_history")
    R_history = _history_property("R_history")
    L_history = _history_property("L_history")
    W_history = _history_property("W_history")

    def _mark_history_dirty(self):
        self._history_dirty = True

    def _ensure_capacity(self, needed):
        if needed <= self._capacity:
            return
        capacity = max(needed, self._capacity * 2)
        for name in ("_times", "_recharge", "_lengths", "_widths", "_lags",
                     "_scratch_tau", "_scratch_kernel", "_scratch_width"):
            old = getattr(self, name)
            new = np.empty(capacity, dtype=np.float64)
            new[:len(old)] = old
            setattr(self, name, new)
        self._capacity = capacity

    def _sync_history(self):
        if not self._history_dirty:
            return
        histories = (self.t_history, self.R_history, self.L_history, self.W_history)
        n = len(histories[0])
        if any(len(history) != n for history in histories):
            raise ValueError("Hantush history lists must have equal lengths.")
        self._ensure_capacity(n + 1)
        for buffer, history in zip(
                (self._times, self._recharge, self._lengths, self._widths), histories):
            buffer[:n] = history
        self._n_steps = n
        nonzero = np.flatnonzero(self._recharge[:n])
        self._first_nonzero_r = int(nonzero[0]) if nonzero.size else None
        self._cache_valid = False
        self._history_dirty = False

    def _hantush_sum(self, dt, L_eff, W_eff):
        """Return the previous recharge sum and current-step kernel."""
        self._sync_history()
        n = self._n_steps
        self._ensure_capacity(n + 1)
        if self._cache_dt is None:
            self._cache_dt = dt
        # Integer seconds retain exact accumulated timestamps in float64.
        if (dt != self._cache_dt or dt <= 0 or not float(dt).is_integer()
                or self.time != (n + 1) * dt or self.time > 2**53
                or L_eff != self.L or W_eff != self.W
                or (self.L, self.W, self.alpha) != self._cache_parameters):
            self._cache_valid = False
        if self._cache_valid and self._cached_current_kernel is not None:
            current_kernel = self._cached_current_kernel
        else:
            denom = np.sqrt(4.0 * self.alpha * 1e-8)
            current_kernel = erf((L_eff / 2.0) / denom) * erf((W_eff / 2.0) / denom)
            if self._cache_valid:
                self._cached_current_kernel = current_kernel
        first = self._first_nonzero_r
        if first is None:
            return 0.0, current_kernel
        if self._cache_valid:
            lag = n - first
            if self._lag_count < lag:
                denom = np.sqrt(4.0 * self.alpha * (lag * dt))
                self._lags[lag - 1] = erf((self.L / 2.0) / denom) * erf((self.W / 2.0) / denom)
                self._lag_count = lag
            return float(np.dot(self._recharge[first:n], self._lags[:lag][::-1])), current_kernel
        count = n - first
        denom = self._scratch_tau[:count]
        kernel = self._scratch_kernel[:count]
        width = self._scratch_width[:count]
        np.subtract(self.time, self._times[first:n], out=denom)
        np.maximum(denom, 1e-8, out=denom)
        np.multiply(4.0 * self.alpha, denom, out=denom)
        np.sqrt(denom, out=denom)
        np.divide(self._lengths[first:n], 2.0, out=kernel)
        np.divide(kernel, denom, out=kernel)
        erf(kernel, out=kernel)
        np.divide(self._widths[first:n], 2.0, out=width)
        np.divide(width, denom, out=width)
        erf(width, out=width)
        np.multiply(kernel, width, out=kernel)
        return float(np.dot(self._recharge[first:n], kernel)), current_kernel

    def _clogged_potential(self, fp, h, L_eff, W_eff, surface_area_m2):
        if self.clog_batters and self.k_cl_batter is None:
            f_potential = fp
            if self.k_cl is not None and self.l_cl is not None and self.l_cl > 0:
                if self.enable_batters:
                    base_term = self.L * self.W * (h + self.l_cl) / self.l_cl
                    side_term = 2.0 * h * (self.L + self.W) * np.sqrt(1.0 + self.slope**2) * (0.5 * h + self.l_cl) / self.l_cl
                    corner_term = 4.0 * (h**2) * self.slope * np.sqrt(1.0 + self.slope**2) * (h / 3.0 + self.l_cl) / self.l_cl
                    f_clogged = self.k_cl * (base_term + side_term + corner_term) / (L_eff * W_eff)
                else:
                    f_clogged = self.k_cl * (h + self.l_cl) / self.l_cl
                f_potential = min(f_potential, f_clogged)
            if surface_area_m2 is not None:
                f_potential *= surface_area_m2 / (self.L * self.W)
            return f_potential

        base_area = self.L * self.W
        if surface_area_m2 is not None:
            base_area = min(surface_area_m2, base_area)
            side_area = max(0.0, surface_area_m2 - base_area)
            corner_area = 0.0
        elif self.enable_batters:
            gradient = np.sqrt(1.0 + self.slope**2)
            side_area = 2.0 * h * (self.L + self.W) * gradient
            corner_area = 4.0 * h**2 * self.slope * gradient
        else:
            side_area = corner_area = 0.0
        base_flux = fp
        if self.k_cl is not None and self.l_cl is not None and self.l_cl > 0:
            base_flux = min(fp, self.k_cl * (h + self.l_cl) / self.l_cl)
        side_flux = corner_flux = fp
        if self.clog_batters and self.k_cl_batter is not None:
            side_flux = min(fp, self.k_cl_batter * (0.5 * h + self.l_cl_batter) / self.l_cl_batter)
            corner_flux = min(fp, self.k_cl_batter * (h / 3.0 + self.l_cl_batter) / self.l_cl_batter)
        return (base_area * base_flux + side_area * side_flux + corner_area * corner_flux) / (L_eff * W_eff)

    def predict_potential_infil(self, dt, current_ponding_depth, surface_area_m2=None):
        """
        Predict the soil's POTENTIAL infiltration capacity (m/s) for this step
        WITHOUT modifying any state. The caller must cap this to the available
        surface water (ponded + inflow during the step) before committing via
        update_state(). This split mirrors the phase 10 web-app engine and is
        essential for mass conservation: the engine advances its vadose/mound
        state on the ACTUAL (capped) flux, not the uncapped potential.

        Returns:
        f_potential_base : Potential infiltration flux (m/s), per unit BASE area.
        """
        h = current_ponding_depth

        # Effective (batter-expanded) footprint for this step
        if self.enable_batters and self.slope > 0:
            L_eff = self.L + 2.0 * h * self.slope
            W_eff = self.W + 2.0 * h * self.slope
        else:
            L_eff = self.L
            W_eff = self.W

        # ---- Phase 4 GAH-2D mechanics ported to the 3D rectangular kernel ----
        dtheta = self.theta_deficit
        L = self.D_gw                       # static water-table depth (phase 4 "L")
        F_old = self.F                      # cumulative infiltration (phase 4 "F")
        z_wf = F_old / dtheta if dtheta > 0 else 0.0

        # ---- 1. Green-Ampt potential flux (descending front) ----------------
        if L <= 1e-9:
            fp = self.Ks if h > self.H_m else 0.0
        elif z_wf >= L:
            # Saturated connection: the mound throttles via the Darcy gradient
            # from the ponded surface through the saturated column to the water
            # table. fp = Ks * (L + h - H_m) / L. (Phase 4 fp_sat, with the
            # ponding head h included -- phase 4 uses SH, the same quantity.)
            fp = self.Ks * (L + h - self.H_m) / L
            fp = max(0.0, fp)
        else:
            # Unsaturated Green-Ampt with ponding head: the suction (psi) and
            # ponded depth (h) both act over the moisture deficit, so
            # fp = Ks*(1 + (psi + h)*dtheta/F).
            if F_old <= 1e-10:
                fp = 1.0e9       # infinite initial suction (phase 4: fp = 1000)
            else:
                fp = self.Ks * (1.0 + (self.psi + h) * dtheta / F_old)
        f_potential = self._clogged_potential(fp, h, L_eff, W_eff, surface_area_m2)

        # Flux expressed per unit BASE area so the caller's (f * L * W * dt)
        # equals the true 3D volumetric infiltration through the footprint.
        f_potential_base = f_potential * (L_eff * W_eff) / (self.L * self.W)
        return f_potential_base

    def step(self, dt, current_ponding_depth, available_water_depth=None,
             surface_area_m2=None, limit_available_to_base=False,
             mound_fits_surface=None):
        """
        Advance the simulation by one time step.

        This is the phase 4 GAH-2D mechanics -- GA capacity, available-water
        limit, vadose breakthrough (fixed capacity), Hantush 3D mound
        convolution, and the back-calculation mound throttle -- ported to the
        3D rectangular kernel, executed in a single consistent pass so that
        the available-water cap and the mound throttle never conflict (the
        circular-dependency pitfall of a predict/update split).

        Parameters:
        dt : Time step duration (s)
        current_ponding_depth : Transient surface ponding depth (m)
        available_water_depth : Total water depth available to infiltrate this
            step (m) = ponded depth + inflow depth (q_in*dt/area). If None,
            self-limits to the ponded depth h only (constant-ponding tests).
        surface_area_m2 : Optional infiltrating area for a fixed equivalent
            rectangle. The potential flux is scaled to its reference area
            before applying the available-water and mound limits.
        limit_available_to_base : Enforce the water limit after footprint scaling.
        mound_fits_surface : For a connected sump, tests whether the surface
            volume remaining after a base-area flux can contain a given mound.

        Returns:
        f_actual_base : Actual infiltration flux (m/s) per unit BASE area,
            already capped to available water AND mound-throttled. The caller's
            (f * L * W * dt) equals the true 3D volumetric infiltration.
        """
        self.time += dt
        h = current_ponding_depth

        # Effective (batter-expanded) footprint for this step
        if self.enable_batters and self.slope > 0:
            L_eff = self.L + 2.0 * h * self.slope
            W_eff = self.W + 2.0 * h * self.slope
        else:
            L_eff = self.L
            W_eff = self.W

        # ---- Phase 4 GAH-2D mechanics ported to the 3D rectangular kernel ----
        dtheta = self.theta_deficit
        L = self.D_gw                       # static water-table depth (phase 4 "L")
        F_old = self.F                      # cumulative infiltration (phase 4 "F")
        z_wf = F_old / dtheta if dtheta > 0 else 0.0
        col_capacity = 0.0 if L <= 1e-9 else L * dtheta

        # ---- 1. Green-Ampt potential flux (descending front) ----------------
        if L <= 1e-9:
            fp = self.Ks if h > self.H_m else 0.0
        elif z_wf >= L:
            # Saturated connection: the mound throttles via the Darcy gradient
            # from the ponded surface through the saturated column to the water
            # table. fp = Ks * (L + h - H_m) / L. (Phase 4 fp_sat, with the
            # ponding head h included -- phase 4 uses SH, the same quantity.)
            fp = self.Ks * (L + h - self.H_m) / L
            fp = max(0.0, fp)
        else:
            # Unsaturated Green-Ampt with ponding head: the suction (psi) and
            # ponded depth (h) both act over the moisture deficit, so
            # fp = Ks*(1 + (psi + h)*dtheta/F).
            if F_old <= 1e-10:
                fp = 1.0e9       # infinite initial suction (phase 4: fp = 1000)
            else:
                fp = self.Ks * (1.0 + (self.psi + h) * dtheta / F_old)
        f_potential = self._clogged_potential(fp, h, L_eff, W_eff, surface_area_m2)

        # ---- 1b. Available-water limit (phase 4: f = min(fp, avail_water)) ---
        # Cap the potential to the water actually on the surface this step.
        if available_water_depth is not None:
            f_avail = available_water_depth / dt
        else:
            f_avail = h / dt if h > 0 else 0.0
        if limit_available_to_base or L <= 1e-9 or not self.clog_batters or self.k_cl_batter is not None:
            f_avail *= (self.L * self.W) / (L_eff * W_eff)
        f_actual = min(f_potential, f_avail)

        # ---- 2. Vadose breakthrough (phase 4 volume balance, fixed capacity) -
        # Before breakthrough (z_wf < L): infiltration first fills the remaining
        # vadose capacity; only the overflow becomes recharge. After
        # breakthrough (z_wf >= L): all infiltration becomes recharge.
        if L > 1e-9 and z_wf < L:
            vol_needed = col_capacity - F_old            # remaining vadose capacity
            vol_infiltrated = f_actual * dt
            if vol_infiltrated > vol_needed:
                w_tent = (vol_infiltrated - vol_needed) / dt
            else:
                w_tent = 0.0
        else:
            w_tent = f_actual

        # ---- 3. Hantush 3D ascending mound (linear rectangular kernel) -------
        # Convolution including the current step's tentative recharge so the
        # tentative mound can be evaluated and, if it exceeds the cap, the
        # limiting recharge back-calculated. This is the phase 4 GAH-2D
        # back-calculation throttle, ported to the linear Hantush kernel where
        # the inversion is trivial (the kernel is linear in R).
        past_sum, K_N = self._hantush_sum(dt, L_eff, W_eff)
        H_tent = (past_sum + w_tent * K_N) * (dt / self.Sy)

        # Mound cap: basin bottom (L = D_gw) plus the permitted rise
        # (alpha * h_pond). Phase 4: mound_target = L + alpha * SH.
        # alpha=0 (default) = peak-preserving hard cap (mound pinned at the
        # basin bottom; recharge damped to the lateral-drainage rate).
        H_cap = h if L <= 1e-9 else L + self.mound_rise_alpha * h

        if L <= 1e-9 and mound_fits_surface is not None:
            area_ratio = (L_eff * W_eff) / (self.L * self.W)

            def mound_for(recharge):
                return (past_sum + recharge * K_N) * dt / self.Sy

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
            # Back-calculate the recharge rate that holds the mound at the cap.
            # Linear kernel: H_cap = (dt/Sy) * (past_sum + R_max * K_N)
            #   past_sum = sum of (R_j * K_j) over all PREVIOUS steps (j < N)
            #   K_N      = kernel value for the current step
            if K_N > 1e-12:
                R_max = (H_cap * self.Sy / dt - past_sum) / K_N
            else:
                R_max = 0.0
            if L <= 1e-9 and R_max < -1e-15:
                raise ValueError("Surface head is below the existing groundwater mound; coupled surface storage is required.")
            R = min(w_tent, max(0.0, R_max))

            # Reduce the surface flux to match the capped recharge (phase 4):
            #   pre-breakthrough:  f = R + vol_needed/dt  (fill remaining column + capped recharge)
            #   post-breakthrough: f = R                  (all infiltration -> recharge)
            # f_actual_capped <= f_actual holds because R <= w_tent.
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

        # ---- 4. Commit state + history --------------------------------------
        # NOTE: self.F and cum_recharge are per FOOTPRINT area (L_eff*W_eff);
        # cum_inflow is per BASE area (L*W) so the caller's mass balance
        # (cum_in * area_base = V_final + cum_inflow * area_base) closes exactly.
        f_actual_base = f_actual_capped * (L_eff * W_eff) / (self.L * self.W)
        self.F += f_actual_capped * dt             # cumulative infiltration per footprint area (unbounded)
        self.cum_inflow += f_actual_base * dt       # cumulative infiltration per BASE area
        self.Z_f = min(self.F / dtheta, L)         # wetting-front depth (capped at water table)
        self.H_m = H_m_new
        n = self._n_steps
        self._times[n], self._recharge[n] = self.time, R
        self._lengths[n], self._widths[n] = L_eff, W_eff
        self._n_steps += 1
        if self._first_nonzero_r is None and R != 0:
            self._first_nonzero_r = n
        list.append(self.t_history, self.time)
        list.append(self.R_history, R)
        list.append(self.L_history, L_eff)
        list.append(self.W_history, W_eff)
        self.cum_recharge += R * dt                 # recharge per footprint area (matches Hantush kernel)

        return f_actual_base

if __name__ == "__main__":
    # Rapid Unit Verification Test
    print("Initializing GAH-3D Engine Verification...")

    Ks = 5e-5       # 50 mm/hr
    psi = 0.1       # 100 mm suction head
    Sy = 0.25       # 25% specific yield
    b = 10.0        # 10m aquifer thickness
    L = 20.0        # 20m long basin
    W = 10.0        # 10m wide basin
    D_gw = 3.0      # 3m depth to groundwater

    basin = GAH3D_Basin(Ks=Ks, psi=psi, Sy=Sy, b=b, L=L, W=W, D_gw=D_gw)

    dt = 60         # 1 minute time steps
    sim_hours = 12
    steps = int(sim_hours * 3600 / dt)

    current_ponding_depth = 0.5  # Constant half-meter ponding

    for i in range(steps):
        f = basin.step(dt, current_ponding_depth)

        if (i + 1) % 60 == 0:
            hr = (i + 1) / 60
            sep = max(0.0, D_gw - basin.H_m - basin.Z_f)
            print(f"Hr {hr:02.0f} | f: {f*3600*1000:6.1f} mm/hr | Z_f: {basin.Z_f:4.2f} m | "
                  f"H_m: {basin.H_m:4.2f} m | Sep: {sep:4.2f} m")

    # Mass-balance check (phase 4 subsurface identity: F = deficit_filled + cum_recharge)
    col_capacity = D_gw * basin.theta_deficit
    deficit_filled = min(basin.F, col_capacity)
    sub_resid = basin.F - (deficit_filled + basin.cum_recharge)
    print(f"\nSubsurface | F={basin.F:6.4f} m | deficit_filled={deficit_filled:6.4f} m | "
          f"recharge={basin.cum_recharge:6.4f} m | residual={sub_resid:.3e} m")
    print(f"Surface    | cum_inflow(base)={basin.cum_inflow:6.4f} m | residual={basin.cum_inflow - basin.F * (basin.L*basin.W)/(basin.L*basin.W):.3e} m")
    print("Verification complete.")
