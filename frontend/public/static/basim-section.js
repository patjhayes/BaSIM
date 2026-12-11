/**
 * basim-section.js — BaSIM Engine 2D Section + Plan (HTML5 Canvas)
 *
 * Replaces the former Three.js 3D geometric view. Renders two interactive,
 * live-updating 2D drawings of the basin:
 *
 *   Cross-section (long axis): trapezoidal excavation with batters, ground
 *     surface, invert, vadose (soil) zone, design groundwater level, saturated
 *     zone, base aquifer level, and any hydraulic structures at their levels.
 *   Plan (top-down): base footprint + top-of-batter outline + structures.
 *
 * Both drawings update live from the input fields BEFORE a run (design mode).
 * After a run, the section additionally shows the critical (peak) ponded water
 * level and the peak groundwater mound (static — no animation).
 *
 * Public API (kept function names used by app.js):
 *   initSection2D()            — set up canvases (idempotent)
 *   updateSceneFromInputs()    — redraw both drawings from current inputs
 *   attach2DInputListeners()   — live two-way binding on geometry/gw inputs
 *   renderResults2D(data)      — overlay peak water + mound from a run
 *   setDesign2D()              — clear results overlay (back to design mode)
 */

// ── Palette ────────────────────────────────────────────────────────────────
const SEC_SKY = "#f5f8fc";
const SEC_EARTH = "#dccaa6";
const SEC_EARTH_EDGE = "#a8895b";
const SEC_SAT = "rgba(37,99,235,0.14)";     // saturated zone tint
const SEC_GWL = "#2563eb";                    // groundwater level line
const SEC_WATER = "rgba(59,130,246,0.55)";   // ponded water
const SEC_WATER_EDGE = "#2563eb";
const SEC_MOUND = "rgba(96,165,250,0.45)";   // groundwater mound
const SEC_SURFACE = "#6b8e5a";                // ground surface line
const SEC_INK = "#334155";                    // basin outline / annotations
const SEC_MUTED = "#64748b";
const SEC_AQUIFER = "#8a6d3b";                // base aquifer line
const SEC_WEIR = "#8b4513";
const SEC_CULVERT = "#4b5563";
const SEC_PIT = "#374151";

// ── Module state ─────────────────────────────────────────────────────────
let _sec2dInitialised = false;
let _sec2dDesignMode = true;
let _sec2dPeakDepth = 0.0;   // peak ponded depth above invert (m)
let _sec2dPeakMound = 0.0;   // peak mound height above GWL (m)
let _sec2dPeakPitLevel = null;

// ── Input helpers ────────────────────────────────────────────────────────
function _s2num(id, fallback) {
  const el = document.getElementById(id);
  if (!el || el.value === "") return fallback;
  const v = parseFloat(el.value);
  return isNaN(v) ? fallback : v;
}

function _readGeometry() {
  const g = {
    baseLength: _s2num("inp-basin-length", 8),
    baseWidth: _s2num("inp-basin-width", 5),
    sideSlope: _s2num("inp-basin-side-slope", 4),   // 1:X (X horizontal per 1 vertical)
    maxDepth: _s2num("inp-basin-depth", 1.2),
    invertAHD: _s2num("inp-surface-lvl", 10.0),
    gwlAHD: _s2num("inp-design-gwl", 7.0),
    baseAquiferAHD: _s2num("inp-base-aquifer-lvl", 0.0),
  };
  g.surfaceAHD = g.invertAHD + g.maxDepth;
  g.topLength = g.baseLength + 2 * g.sideSlope * g.maxDepth;
  g.topWidth = g.baseWidth + 2 * g.sideSlope * g.maxDepth;
  return g;
}

function _getStructures() {
  if (typeof window._getBasimStructures === "function") {
    const enabled = document.getElementById("inp-structures-enabled");
    if (!enabled || !enabled.checked) return [];
    return window._getBasimStructures() || [];
  }
  return [];
}

function _getUpstreamStructure() {
  const enabled = document.getElementById("inp-upstream-enabled");
  if (!enabled || !enabled.checked) return null;
  return {
    pitInvert: _s2num("inp-upstream-pit-invert", 10.0),
    grateLevel: _s2num("inp-upstream-grate-level", 10.5),
    pipeUpInvert: _s2num("inp-upstream-pipe-up-invert", 10.0),
    pipeDownInvert: _s2num("inp-upstream-pipe-down-invert", 9.85),
    pipeDiameter: _s2num("inp-upstream-pipe-diameter", 450) / 1000,
    headwall: document.getElementById("inp-upstream-headwall")?.value || "square_edge_headwall",
    crest: _s2num("inp-upstream-weir-crest", 10.45),
  };
}

// ── Canvas setup (DPR-aware) ──────────────────────────────────────────────
function _setupCanvas(canvas, cssHeight) {
  const dpr = window.devicePixelRatio || 1;
  const cssWidth = Math.max(240, Math.floor(canvas.getBoundingClientRect().width || canvas.clientWidth || 400));
  canvas.width = Math.floor(cssWidth * dpr);
  canvas.height = Math.floor(cssHeight * dpr);
  canvas.style.height = cssHeight + "px";
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  return { ctx, w: cssWidth, h: cssHeight };
}

// world (metres) → pixel transform at TRUE 1:1 scale (equal x/y metres-per-
// pixel, centred). No vertical exaggeration, so batter slopes are drawn at the
// exact side-slope entered by the user and the section is geometrically faithful.
function _makeTransform(w, h, xMin, xMax, yMin, yMax, pad) {
  const availW = Math.max(1, w - 2 * pad.l);
  const availH = Math.max(1, h - pad.t - pad.b);
  const spanX = Math.max(1e-6, xMax - xMin);
  const spanY = Math.max(1e-6, yMax - yMin);
  const s = Math.min(availW / spanX, availH / spanY);   // single scale for both axes
  const offL = pad.l + (availW - spanX * s) / 2;         // centre horizontally
  const offB = pad.b + (availH - spanY * s) / 2;         // centre vertically
  return {
    x: (x) => offL + (x - xMin) * s,
    y: (y) => h - offB - (y - yMin) * s,
    sx: s, sy: s,
  };
}

// ── Public: init ──────────────────────────────────────────────────────────
function initSection2D() {
  if (_sec2dInitialised) return;
  const sec = document.getElementById("section-canvas");
  const plan = document.getElementById("plan-canvas");
  if (!sec || !plan) return;
  _sec2dInitialised = true;
}

// ── Section drawing ────────────────────────────────────────────────────────
function _drawSection() {
  const canvas = document.getElementById("section-canvas");
  if (!canvas) return;
  const { ctx, w, h } = _setupCanvas(canvas, 320);
  if (document.getElementById("inp-geometry-mode")?.value !== "trapezoidal") {
    _drawStagePreview(ctx, w, h, false);
    return;
  }
  const g = _readGeometry();

  // World extents: include base aquifer up to just above the ground surface.
  const halfTop = g.topLength / 2;
  const xMin = -halfTop - 2.0;
  const xMax = halfTop + 2.0;
  const yTopWorld = g.surfaceAHD + Math.max(0.4, g.maxDepth * 0.35);
  const yBotWorld = Math.min(g.baseAquiferAHD, g.gwlAHD - 0.3);
  const pad = { l: 54, t: 14, b: 26 };
  const T = _makeTransform(w, h, xMin, xMax, yBotWorld, yTopWorld, pad);

  // Background (sky / open air above ground)
  ctx.fillStyle = SEC_SKY;
  ctx.fillRect(0, 0, w, h);

  // Earth block (full width, from bottom up to the ground surface)
  ctx.fillStyle = SEC_EARTH;
  ctx.fillRect(T.x(xMin), T.y(g.surfaceAHD), T.x(xMax) - T.x(xMin), T.y(yBotWorld) - T.y(g.surfaceAHD));

  // Saturated zone tint (below GWL, full width)
  ctx.fillStyle = SEC_SAT;
  ctx.fillRect(T.x(xMin), T.y(g.gwlAHD), T.x(xMax) - T.x(xMin), T.y(yBotWorld) - T.y(g.gwlAHD));

  // Carve out the basin void (trapezoid) back to sky colour
  ctx.beginPath();
  ctx.moveTo(T.x(-g.baseLength / 2), T.y(g.invertAHD));
  ctx.lineTo(T.x(g.baseLength / 2), T.y(g.invertAHD));
  ctx.lineTo(T.x(halfTop), T.y(g.surfaceAHD));
  ctx.lineTo(T.x(-halfTop), T.y(g.surfaceAHD));
  ctx.closePath();
  ctx.fillStyle = SEC_SKY;
  ctx.fill();

  // Ground surface line
  ctx.strokeStyle = SEC_SURFACE;
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(T.x(xMin), T.y(g.surfaceAHD));
  ctx.lineTo(T.x(-halfTop), T.y(g.surfaceAHD));
  ctx.moveTo(T.x(halfTop), T.y(g.surfaceAHD));
  ctx.lineTo(T.x(xMax), T.y(g.surfaceAHD));
  ctx.stroke();

  // ── Results overlay: ponded water (drawn inside the void, below surface) ──
  if (!_sec2dDesignMode && _sec2dPeakDepth > 0.001) {
    const wd = Math.min(_sec2dPeakDepth, g.maxDepth);
    const waterAHD = g.invertAHD + wd;
    const halfWaterTop = (g.baseLength + 2 * g.sideSlope * wd) / 2;
    ctx.beginPath();
    ctx.moveTo(T.x(-g.baseLength / 2), T.y(g.invertAHD));
    ctx.lineTo(T.x(g.baseLength / 2), T.y(g.invertAHD));
    ctx.lineTo(T.x(halfWaterTop), T.y(waterAHD));
    ctx.lineTo(T.x(-halfWaterTop), T.y(waterAHD));
    ctx.closePath();
    ctx.fillStyle = SEC_WATER;
    ctx.fill();
    ctx.strokeStyle = SEC_WATER_EDGE;
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(T.x(-halfWaterTop), T.y(waterAHD));
    ctx.lineTo(T.x(halfWaterTop), T.y(waterAHD));
    ctx.stroke();
  }

  // Basin outline (batters + floor)
  ctx.strokeStyle = SEC_INK;
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(T.x(-halfTop), T.y(g.surfaceAHD));
  ctx.lineTo(T.x(-g.baseLength / 2), T.y(g.invertAHD));
  ctx.lineTo(T.x(g.baseLength / 2), T.y(g.invertAHD));
  ctx.lineTo(T.x(halfTop), T.y(g.surfaceAHD));
  ctx.stroke();

  // ── Groundwater mound (results overlay) ──
  if (!_sec2dDesignMode && _sec2dPeakMound > 0.001) {
    const spread = Math.max(g.baseLength, 2.0) * 1.6;
    const peakAHD = g.gwlAHD + Math.min(_sec2dPeakMound, g.invertAHD - g.gwlAHD);
    ctx.beginPath();
    ctx.moveTo(T.x(-spread), T.y(g.gwlAHD));
    ctx.quadraticCurveTo(T.x(0), T.y(peakAHD + (peakAHD - g.gwlAHD)), T.x(spread), T.y(g.gwlAHD));
    ctx.closePath();
    ctx.fillStyle = SEC_MOUND;
    ctx.fill();
  }

  // Groundwater level line (full width)
  ctx.strokeStyle = SEC_GWL;
  ctx.lineWidth = 1.6;
  ctx.setLineDash([]);
  ctx.beginPath();
  ctx.moveTo(T.x(xMin), T.y(g.gwlAHD));
  ctx.lineTo(T.x(xMax), T.y(g.gwlAHD));
  ctx.stroke();
  _drawWaterTableTicks(ctx, T, xMin, xMax, g.gwlAHD);

  // Base aquifer line
  if (yBotWorld <= g.baseAquiferAHD + 1e-6) {
    ctx.strokeStyle = SEC_AQUIFER;
    ctx.lineWidth = 2;
    ctx.setLineDash([6, 3]);
    ctx.beginPath();
    ctx.moveTo(T.x(xMin), T.y(g.baseAquiferAHD));
    ctx.lineTo(T.x(xMax), T.y(g.baseAquiferAHD));
    ctx.stroke();
    ctx.setLineDash([]);
  }

  // Structures
  _drawSectionStructures(ctx, T, g);
  _drawUpstreamSection(ctx, T, g);

  // Level annotations (right-hand gutter)
  ctx.font = "10px Inter, sans-serif";
  ctx.textBaseline = "middle";
  _levelLabel(ctx, T, w, g.surfaceAHD, `Ground ${g.surfaceAHD.toFixed(2)}`, SEC_SURFACE);
  _levelLabel(ctx, T, w, g.invertAHD, `Invert ${g.invertAHD.toFixed(2)}`, SEC_INK);
  _levelLabel(ctx, T, w, g.gwlAHD, `GWL ${g.gwlAHD.toFixed(2)}`, SEC_GWL);
  if (yBotWorld <= g.baseAquiferAHD + 1e-6) {
    _levelLabel(ctx, T, w, g.baseAquiferAHD, `Aquifer ${g.baseAquiferAHD.toFixed(2)}`, SEC_AQUIFER);
  }

  // Zone labels
  ctx.fillStyle = SEC_MUTED;
  ctx.textAlign = "center";
  const vadoseMidAHD = (g.invertAHD + g.gwlAHD) / 2;
  if (g.invertAHD - g.gwlAHD > 0.4) {
    ctx.fillText("Vadose zone", T.x(-halfTop - 1.0), T.y(vadoseMidAHD));
  }
  ctx.fillStyle = SEC_GWL;
  ctx.fillText("Saturated", T.x(-halfTop - 1.0), T.y(g.gwlAHD - Math.max(0.4, (g.gwlAHD - yBotWorld) * 0.35)));
  ctx.textAlign = "start";

  // Title + true-scale batter-slope note
  ctx.fillStyle = SEC_INK;
  ctx.font = "600 11px Inter, sans-serif";
  ctx.textBaseline = "top";
  ctx.fillText("Cross-section (long axis)", pad.l, 2);
  ctx.fillStyle = SEC_MUTED;
  ctx.font = "9px Inter, sans-serif";
  ctx.textAlign = "end";
  if (w >= 420) {
    ctx.fillText(`Batter 1:${g.sideSlope} (V:H) · true scale`, w - 6, 2);
  }
  ctx.textAlign = "start";
}

function _drawWaterTableTicks(ctx, T, xMin, xMax, gwlAHD) {
  // small downward ticks below the GWL line (standard water-table symbol)
  ctx.strokeStyle = SEC_GWL;
  ctx.lineWidth = 1;
  const y0 = T.y(gwlAHD);
  const step = (T.x(xMax) - T.x(xMin)) / 14;
  for (let px = T.x(xMin) + step; px < T.x(xMax); px += step) {
    ctx.beginPath();
    ctx.moveTo(px, y0);
    ctx.lineTo(px - 3, y0 + 4);
    ctx.stroke();
  }
}

function _levelLabel(ctx, T, w, ahd, text, color) {
  const py = T.y(ahd);
  ctx.fillStyle = color;
  ctx.textAlign = "end";
  ctx.fillText(text, w - 6, py);
  ctx.textAlign = "start";
  // leader tick
  ctx.strokeStyle = color;
  ctx.lineWidth = 0.75;
  ctx.beginPath();
  ctx.moveTo(w - 52, py);
  ctx.lineTo(w - 46, py);
  ctx.stroke();
}

function _drawUpstreamSection(ctx, T, g) {
  const u = _getUpstreamStructure();
  if (!u) return;
  const pitCx = -g.topLength / 2 - 1.25;
  const pitW = 1.0;

  ctx.save();
  ctx.fillStyle = "rgba(55,65,81,0.35)";
  ctx.strokeStyle = SEC_PIT;
  ctx.lineWidth = 1.5;
  ctx.fillRect(T.x(pitCx - pitW / 2), T.y(u.grateLevel),
    pitW * T.sx, T.y(u.pitInvert) - T.y(u.grateLevel));
  ctx.strokeRect(T.x(pitCx - pitW / 2), T.y(u.grateLevel),
    pitW * T.sx, T.y(u.pitInvert) - T.y(u.grateLevel));

  ctx.strokeStyle = SEC_CULVERT;
  ctx.lineWidth = Math.max(3, u.pipeDiameter * T.sy);
  ctx.beginPath();
  ctx.moveTo(T.x(pitCx), T.y((u.pipeUpInvert + u.pipeDiameter / 2)));
  ctx.lineTo(T.x(-g.baseLength / 2), T.y((u.pipeDownInvert + u.pipeDiameter / 2)));
  ctx.stroke();

  ctx.strokeStyle = SEC_WEIR;
  ctx.lineWidth = 2;
  ctx.setLineDash([5, 3]);
  ctx.beginPath();
  ctx.moveTo(T.x(pitCx + pitW), T.y(u.crest));
  ctx.lineTo(T.x(g.baseLength / 2), T.y(u.crest));
  ctx.stroke();
  ctx.setLineDash([]);

  ctx.fillStyle = SEC_INK;
  ctx.font = "9px Inter, sans-serif";
  ctx.fillText(`Pit invert ${u.pitInvert.toFixed(2)} m AHD`, T.x(pitCx - pitW), T.y(u.pitInvert) - 4);
  ctx.fillText(`Grate ${u.grateLevel.toFixed(2)} m AHD`, T.x(pitCx - pitW), T.y(u.grateLevel) - 5);
  ctx.fillText(`Verge crest ${u.crest.toFixed(2)} m AHD`, T.x(g.baseLength / 2 + 0.15), T.y(u.crest) - 4);

  if (_sec2dPeakPitLevel !== null) {
    ctx.strokeStyle = "#dc2626";
    ctx.lineWidth = 2;
    ctx.setLineDash([3, 2]);
    ctx.beginPath();
    ctx.moveTo(T.x(pitCx - 1), T.y(_sec2dPeakPitLevel));
    ctx.lineTo(T.x(g.baseLength / 2), T.y(_sec2dPeakPitLevel));
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = "#dc2626";
    ctx.fillText(`Peak HGL ${_sec2dPeakPitLevel.toFixed(2)} m AHD`,
      T.x(pitCx - 1), T.y(_sec2dPeakPitLevel) - 4);
  }
  ctx.restore();
}

function _drawSectionStructures(ctx, T, g) {
  const structures = _getStructures();
  if (!structures.length) return;
  const halfTop = g.topLength / 2;

  structures.forEach((s, i) => {
    if (s.type === "weir") {
      const crest = s.weir_crest_level_m_ahd != null ? s.weir_crest_level_m_ahd : g.surfaceAHD - 0.2;
      // crest overflow line across the basin + a block at the right edge
      ctx.strokeStyle = SEC_WEIR;
      ctx.lineWidth = 1.5;
      ctx.setLineDash([4, 3]);
      ctx.beginPath();
      ctx.moveTo(T.x(-g.baseLength / 2), T.y(crest));
      ctx.lineTo(T.x(g.baseLength / 2), T.y(crest));
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = SEC_WEIR;
      const bw = Math.max(4, 0.25 * T.sx);
      ctx.fillRect(T.x(g.baseLength / 2) - bw, T.y(crest), bw, T.y(g.invertAHD) - T.y(crest));
      _structLabel(ctx, T, g.baseLength / 2, crest, `Weir ${crest.toFixed(2)}`, SEC_WEIR, i);
    } else if (s.type === "culvert") {
      const inv = s.culvert_invert_level_m_ahd != null ? s.culvert_invert_level_m_ahd : g.invertAHD + 0.1;
      const dia = (s.culvert_diameter_mm || 450) / 1000.0;
      const cx = T.x(g.baseLength / 2 - 0.4);
      const cy = T.y(inv + dia / 2);
      const rx = Math.max(4, (dia / 2) * T.sx);
      const ry = Math.max(4, (dia / 2) * T.sy);
      ctx.strokeStyle = SEC_CULVERT;
      ctx.fillStyle = "rgba(75,85,99,0.25)";
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.ellipse(cx, cy, rx, ry, 0, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
      _structLabel(ctx, T, g.baseLength / 2 - 0.4, inv + dia, `Culvert ${inv.toFixed(2)}`, SEC_CULVERT, i);
    } else if (s.type === "grated_pit") {
      const inlet = s.pit_inlet_level_m_ahd != null ? s.pit_inlet_level_m_ahd : g.surfaceAHD - 0.3;
      const len = s.pit_length_m || 0.6;
      const halfL = (len / 2) * T.sx;
      ctx.fillStyle = SEC_PIT;
      // riser from invert to inlet
      ctx.fillRect(T.x(0) - Math.max(3, halfL), T.y(inlet), Math.max(6, halfL * 2), T.y(g.invertAHD) - T.y(inlet));
      // grate cap
      ctx.fillStyle = SEC_INK;
      ctx.fillRect(T.x(0) - Math.max(4, halfL + 1), T.y(inlet) - 2, Math.max(8, halfL * 2 + 2), 3);
      _structLabel(ctx, T, 0, inlet, `Pit ${inlet.toFixed(2)}`, SEC_PIT, i);
    }
  });
}

function _structLabel(ctx, T, xWorld, ahd, text, color, i) {
  ctx.fillStyle = color;
  ctx.font = "9px Inter, sans-serif";
  ctx.textAlign = "center";
  ctx.textBaseline = "bottom";
  ctx.fillText(text, T.x(xWorld), T.y(ahd) - 4 - (i % 2) * 11);
  ctx.textAlign = "start";
  ctx.textBaseline = "middle";
}

// ── Plan drawing ────────────────────────────────────────────────────────────
function _drawPlan() {
  const canvas = document.getElementById("plan-canvas");
  if (!canvas) return;
  const { ctx, w, h } = _setupCanvas(canvas, 320);
  if (document.getElementById("inp-geometry-mode")?.value !== "trapezoidal") {
    _drawStagePreview(ctx, w, h, true);
    return;
  }
  const g = _readGeometry();

  const halfTopL = g.topLength / 2;
  const halfTopW = g.topWidth / 2;
  const xMin = -halfTopL - 1.5;
  const xMax = halfTopL + 1.5;
  const yMin = -halfTopW - 1.5;
  const yMax = halfTopW + 1.5;
  const pad = { l: 18, t: 22, b: 26 };
  const T = _makeTransform(w, h, xMin, xMax, yMin, yMax, pad);

  ctx.fillStyle = SEC_SKY;
  ctx.fillRect(0, 0, w, h);

  // Batter zone (between top-of-batter and base) — earth tint
  ctx.fillStyle = "rgba(220,202,166,0.55)";
  ctx.fillRect(T.x(-halfTopL), T.y(halfTopW), (halfTopL * 2) * T.sx, (halfTopW * 2) * T.sy);

  // Base footprint (inner rectangle) — open basin floor
  ctx.fillStyle = "#eef4fb";
  ctx.fillRect(T.x(-g.baseLength / 2), T.y(g.baseWidth / 2),
    g.baseLength * T.sx, g.baseWidth * T.sy);

  // Water footprint at peak (results overlay)
  if (!_sec2dDesignMode && _sec2dPeakDepth > 0.001) {
    const wd = Math.min(_sec2dPeakDepth, g.maxDepth);
    const wl = g.baseLength + 2 * g.sideSlope * wd;
    const ww = g.baseWidth + 2 * g.sideSlope * wd;
    ctx.fillStyle = SEC_WATER;
    ctx.fillRect(T.x(-wl / 2), T.y(ww / 2), wl * T.sx, ww * T.sy);
  }

  _drawPlanOutline(ctx, w, g, T, halfTopL, halfTopW, pad);
}

function _drawStagePreview(ctx, w, h, curves) {
    ctx.fillStyle = SEC_SKY;
    ctx.fillRect(0, 0, w, h);
    let g;
    try {
      g = window.getStageGeometry();
    } catch (e) {
      ctx.fillStyle = SEC_INK;
      ctx.font = "12px sans-serif";
      ctx.fillText("Enter a valid table or extract a DEM to preview.", 12, 30);
      return;
    }
    ctx.font = "600 11px sans-serif";
    ctx.fillStyle = SEC_INK;
    ctx.fillText(curves ? "Stage-area and stage-storage" : "Equivalent section (schematic)", 12, 16);
    if (curves) {
      const left = 60, right = w - 24, top = 38, bottom = h - 55;
      const x = value => left + value * (right - left);
      const y = z => bottom - (z - g.invert) / (g.crest - g.invert) * (bottom - top);
      ctx.strokeStyle = SEC_INK;
      ctx.beginPath(); ctx.moveTo(left, top); ctx.lineTo(left, bottom); ctx.lineTo(right, bottom); ctx.stroke();
      const maxArea = g.completed[g.completed.length - 1].area_m2;
      const maxVolume = g.completed[g.completed.length - 1].volume_m3;
      [[ "area_m2", maxArea, "#2563eb" ], [ "volume_m3", maxVolume, "#b45309" ]].forEach(([key, max, color]) => {
        ctx.strokeStyle = color; ctx.lineWidth = 2; ctx.beginPath();
        g.completed.forEach((row, i) => {
          const px = x(row[key] / max), py = y(row.elevation_m_ahd);
          if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
        });
        ctx.stroke();
      });
      ctx.font = "10px sans-serif"; ctx.fillStyle = SEC_INK;
      ctx.fillText(`${g.crest.toFixed(2)} m AHD`, 4, top);
      ctx.fillText(`${g.invert.toFixed(2)} m AHD`, 4, bottom);
      ctx.fillStyle = "#2563eb"; ctx.fillText(`Area: 0–${maxArea.toFixed(1)} m²`, left, h - 32);
      ctx.fillStyle = "#b45309"; ctx.fillText(`Volume: 0–${maxVolume.toFixed(1)} m³`, left, h - 16);
      return;
    }
    const gwl = _s2num("inp-design-gwl", 7);
    const pond = g.invert + _sec2dPeakDepth;
    const mound = gwl + _sec2dPeakMound;
    const span = Math.max(g.crest - Math.min(gwl, g.invert), 0.5);
    const yMin = Math.min(gwl, g.invert) - span * 0.12;
    const yMax = Math.max(g.crest, gwl, _sec2dDesignMode ? g.crest : pond,
      _sec2dDesignMode ? gwl : mound) + span * 0.12;
    const halfWidth = Math.max(Math.sqrt(g.completed[g.completed.length - 1].area_m2 * g.ratio) / 2, 1);
    const left = 12, right = Math.max(left + 45, w - 130), top = 36, bottom = h - 36;
    const T = {
      x: x => left + (x + halfWidth * 1.4) / (halfWidth * 2.8) * (right - left),
      y: y => bottom - (y - yMin) / (yMax - yMin) * (bottom - top),
    };
    ctx.fillStyle = SEC_EARTH;
    ctx.fillRect(left, T.y(g.crest), right - left, bottom - T.y(g.crest));
    ctx.fillStyle = SEC_SKY;
    ctx.beginPath();
    g.completed.forEach((row, i) => {
      const half = Math.sqrt(row.area_m2 * g.ratio) / 2;
      if (!i) ctx.moveTo(T.x(-half), T.y(row.elevation_m_ahd));
      else ctx.lineTo(T.x(-half), T.y(row.elevation_m_ahd));
    });
    [...g.completed].reverse().forEach(row =>
      ctx.lineTo(T.x(Math.sqrt(row.area_m2 * g.ratio) / 2), T.y(row.elevation_m_ahd)));
    ctx.closePath(); ctx.fill(); ctx.strokeStyle = SEC_INK; ctx.stroke();
    if (!_sec2dDesignMode && _sec2dPeakMound > 0) {
      ctx.beginPath();
      ctx.moveTo(T.x(-halfWidth * 1.3), T.y(gwl));
      ctx.quadraticCurveTo(T.x(0), T.y(gwl + 2 * _sec2dPeakMound),
        T.x(halfWidth * 1.3), T.y(gwl));
      ctx.closePath(); ctx.fillStyle = SEC_MOUND; ctx.fill();
    }
    if (!_sec2dDesignMode && _sec2dPeakDepth > 0) {
      const waterZ = Math.min(pond, g.crest);
      const below = g.completed.filter(row => row.elevation_m_ahd < waterZ);
      const upper = g.completed.find(row => row.elevation_m_ahd >= waterZ);
      const lower = below[below.length - 1] || g.completed[0];
      const area = upper && upper !== lower
        ? lower.area_m2 + (upper.area_m2 - lower.area_m2) *
          (waterZ - lower.elevation_m_ahd) / (upper.elevation_m_ahd - lower.elevation_m_ahd)
        : lower.area_m2;
      const waterRows = [...below, { elevation_m_ahd: waterZ, area_m2: area }];
      if (pond > g.crest) waterRows.push({ elevation_m_ahd: pond, area_m2: area });
      ctx.beginPath();
      waterRows.forEach((row, i) => {
        const x = T.x(-Math.sqrt(row.area_m2 * g.ratio) / 2);
        if (i === 0) ctx.moveTo(x, T.y(row.elevation_m_ahd));
        else ctx.lineTo(x, T.y(row.elevation_m_ahd));
      });
      [...waterRows].reverse().forEach(row =>
        ctx.lineTo(T.x(Math.sqrt(row.area_m2 * g.ratio) / 2), T.y(row.elevation_m_ahd)));
      ctx.closePath(); ctx.fillStyle = SEC_WATER; ctx.fill();
    }
    const levels = [
      { z: g.crest, color: SEC_SURFACE, label: "Crest" },
      { z: g.effectiveFloor, color: "#92400e", label: "Zeff" },
      { z: gwl, color: SEC_GWL, label: "Design GWL" },
    ];
    if (!_sec2dDesignMode) {
      levels.push({ z: pond, color: "#0891b2", label: "Peak pond" },
        { z: mound, color: "#7c3aed", label: "Peak mound" });
    }
    levels.sort((a, b) => T.y(a.z) - T.y(b.z));
    const positions = levels.map((level, i) =>
      Math.max(T.y(level.z), top + i * 14));
    for (let i = positions.length - 1; i >= 0; i--) {
      positions[i] = Math.min(positions[i], bottom - (positions.length - 1 - i) * 14);
    }
    levels.forEach(({ z, color, label }, i) => {
      ctx.strokeStyle = color; ctx.setLineDash([4, 3]); ctx.beginPath();
      ctx.moveTo(T.x(-halfWidth * 1.25), T.y(z)); ctx.lineTo(T.x(halfWidth * 1.25), T.y(z)); ctx.stroke();
      ctx.setLineDash([]); ctx.beginPath(); ctx.moveTo(right, T.y(z));
      ctx.lineTo(right + 5, positions[i]); ctx.stroke();
      ctx.fillStyle = color; ctx.font = "10px sans-serif";
      ctx.fillText(`${label} ${z.toFixed(2)}`, right + 7, positions[i] + 3);
    });
    ctx.fillStyle = SEC_MUTED; ctx.font = "10px sans-serif";
    ctx.fillText("Vertical exaggeration; peak levels may occur at different times.", 12, h - 12);
}

function _drawDemHeatmap() {
  if (document.getElementById("inp-geometry-mode")?.value !== "dem") return;
  const canvas = document.getElementById("dem-canvas");
  if (!canvas) return;
  const { ctx, w, h } = _setupCanvas(canvas, 320);
  ctx.fillStyle = SEC_SKY;
  ctx.fillRect(0, 0, w, h);
  ctx.font = "600 11px sans-serif";
  ctx.fillStyle = SEC_INK;
  ctx.fillText("DEM elevation preview (downsampled)", 12, 16);
  const preview = window.getDemPreview?.();
  if (!preview) {
    ctx.font = "12px sans-serif";
    ctx.fillText("Extract a DEM to preview elevations.", 12, 30);
    return;
  }
  const grid = preview.elevations;
  const rows = grid.length, cols = grid[0].length;
  const scale = Math.min((w - 30) / cols, (h - 65) / rows);
  const left = (w - cols * scale) / 2, top = 27;
  const range = preview.max_elevation - preview.min_elevation;
  grid.forEach((row, i) => row.forEach((value, j) => {
    if (value === null) return;
    const t = range > 0 ? (value - preview.min_elevation) / range : 0;
    ctx.fillStyle = `rgb(${Math.round(30 + 205 * t)}, ${Math.round(100 + 75 * t)}, ${Math.round(175 - 140 * t)})`;
    ctx.fillRect(left + j * scale, top + i * scale, Math.ceil(scale), Math.ceil(scale));
  }));
  const overlay = window.getDemOverlay?.();
  if (overlay) {
    const pixel = scale / preview.step;
    const drawContour = (mask, color, width) => {
      if (!mask) return;
      const inside = (r, c) => r >= 0 && r < preview.rows && c >= 0 && c < preview.cols && mask[r][c] === "1";
      ctx.strokeStyle = color; ctx.lineWidth = width; ctx.beginPath();
      for (let r = 0; r < preview.rows; r++) {
        for (let c = 0; c < preview.cols; c++) {
          if (!inside(r, c)) continue;
          const x = left + c * pixel, y = top + r * pixel;
          if (!inside(r - 1, c)) { ctx.moveTo(x, y); ctx.lineTo(x + pixel, y); }
          if (!inside(r + 1, c)) { ctx.moveTo(x, y + pixel); ctx.lineTo(x + pixel, y + pixel); }
          if (!inside(r, c - 1)) { ctx.moveTo(x, y); ctx.lineTo(x, y + pixel); }
          if (!inside(r, c + 1)) { ctx.moveTo(x + pixel, y); ctx.lineTo(x + pixel, y + pixel); }
        }
      }
      ctx.stroke();
    };
    drawContour(preview.crest_mask, "#00ffff", 3.5);
    drawContour(preview.base_mask, "#fff500", 1.5);
    const [a, b, x0, d, e, y0] = preview.transform;
    const det = a * e - b * d;
    const toPixel = (x, y) => ({
      x: left + (e * (x - x0) - b * (y - y0)) / det * pixel,
      y: top + (-d * (x - x0) + a * (y - y0)) / det * pixel,
    });
    const theta = overlay.orientation_deg * Math.PI / 180;
    const ux = Math.cos(theta), uy = Math.sin(theta);
    const corners = [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([l, s]) => toPixel(
      overlay.centroid_x + l * overlay.length_eq_m / 2 * ux - s * overlay.width_eq_m / 2 * uy,
      overlay.centroid_y + l * overlay.length_eq_m / 2 * uy + s * overlay.width_eq_m / 2 * ux,
    ));
    ctx.strokeStyle = "#e600b5"; ctx.lineWidth = 2; ctx.setLineDash([6, 4]);
    ctx.beginPath(); corners.forEach((p, i) => i ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y));
    ctx.closePath(); ctx.stroke(); ctx.setLineDash([]);
  }
  ctx.fillStyle = "#ff2d55";
  ctx.beginPath();
  ctx.arc(left + (preview.seed_col + 0.5) * scale / preview.step,
    top + (preview.seed_row + 0.5) * scale / preview.step, 3, 0, 2 * Math.PI);
  ctx.fill();
  ctx.font = "10px sans-serif";
  ctx.fillStyle = SEC_INK;
  ctx.fillText(`Elevation: ${preview.min_elevation.toFixed(2)}–${preview.max_elevation.toFixed(2)} m AHD`, 12, h - 12);
}

function selectDemSeed(event) {
  const preview = window.getDemPreview?.();
  if (!preview) return;
  const canvas = event.currentTarget, rect = canvas.getBoundingClientRect();
  const w = canvas.width / (window.devicePixelRatio || 1);
  const rows = preview.elevations.length, cols = preview.elevations[0].length;
  const scale = Math.min((w - 30) / cols, (320 - 65) / rows);
  const left = (w - cols * scale) / 2;
  const x = (event.clientX - rect.left) * w / rect.width;
  const y = (event.clientY - rect.top) * 320 / rect.height;
  const col = Math.floor((x - left) / scale), row = Math.floor((y - 27) / scale);
  if (row < 0 || row >= rows || col < 0 || col >= cols) return;
  if (preview.elevations[row][col] === null) {
    document.getElementById("dem-status").textContent = "Choose a valid elevation cell.";
    return;
  }
  requestDemSeed(row * preview.step, col * preview.step);
}

function _drawPlanOutline(ctx, w, g, T, halfTopL, halfTopW, pad) {
  // Top-of-batter outline (dashed)
  ctx.strokeStyle = SEC_EARTH_EDGE;
  ctx.lineWidth = 1.4;
  ctx.setLineDash([5, 3]);
  ctx.strokeRect(T.x(-halfTopL), T.y(halfTopW), (halfTopL * 2) * T.sx, (halfTopW * 2) * T.sy);
  ctx.setLineDash([]);

  // Base outline (solid)
  ctx.strokeStyle = SEC_INK;
  ctx.lineWidth = 2;
  ctx.strokeRect(T.x(-g.baseLength / 2), T.y(g.baseWidth / 2), g.baseLength * T.sx, g.baseWidth * T.sy);

  // Structures in plan
  _drawPlanStructures(ctx, T, g);

  // Dimension labels
  ctx.fillStyle = SEC_INK;
  ctx.font = "10px Inter, sans-serif";
  ctx.textAlign = "center";
  ctx.textBaseline = "top";
  ctx.fillText(`Base L = ${g.baseLength.toFixed(1)} m`, T.x(0), T.y(-g.baseWidth / 2) + 3);
  ctx.save();
  ctx.translate(T.x(-g.baseLength / 2) - 4, T.y(0));
  ctx.rotate(-Math.PI / 2);
  ctx.textBaseline = "bottom";
  ctx.fillText(`Base W = ${g.baseWidth.toFixed(1)} m`, 0, 0);
  ctx.restore();

  ctx.fillStyle = SEC_MUTED;
  ctx.font = "9px Inter, sans-serif";
  ctx.textAlign = "center";
  ctx.textBaseline = "bottom";
  ctx.fillText(`Top of batter ${g.topLength.toFixed(1)} × ${g.topWidth.toFixed(1)} m`, T.x(0), T.y(halfTopW) - 2);

  // Title + north arrow
  ctx.fillStyle = SEC_INK;
  ctx.font = "600 11px Inter, sans-serif";
  ctx.textAlign = "start";
  ctx.textBaseline = "top";
  ctx.fillText("Plan (top-down)", pad.l, 2);
  _drawNorthArrow(ctx, w - 20, 30);
}

function _drawPlanStructures(ctx, T, g) {
  const structures = _getStructures();
  const upstream = _getUpstreamStructure();
  if (upstream) {
    const pitCx = -g.baseLength / 2 - 1.25;
    ctx.fillStyle = SEC_PIT;
    ctx.fillRect(T.x(pitCx - 0.5), T.y(0.5), 1.0 * T.sx, 1.0 * T.sy);
    ctx.strokeStyle = SEC_CULVERT;
    ctx.lineWidth = Math.max(3, upstream.pipeDiameter * T.sy);
    ctx.beginPath();
    ctx.moveTo(T.x(pitCx), T.y(0));
    ctx.lineTo(T.x(g.baseLength / 2), T.y(0));
    ctx.stroke();
    ctx.strokeStyle = SEC_WEIR;
    ctx.lineWidth = 4;
    ctx.beginPath();
    ctx.moveTo(T.x(g.baseLength / 2), T.y(-1));
    ctx.lineTo(T.x(g.baseLength / 2), T.y(1));
    ctx.stroke();
  }
  if (!structures.length) return;
  const xEdge = g.baseLength / 2;

  structures.forEach((s) => {
    if (s.type === "weir") {
      const len = s.weir_length_m || 2.0;
      ctx.strokeStyle = SEC_WEIR;
      ctx.lineWidth = 4;
      ctx.beginPath();
      ctx.moveTo(T.x(xEdge), T.y(-len / 2));
      ctx.lineTo(T.x(xEdge), T.y(len / 2));
      ctx.stroke();
    } else if (s.type === "culvert") {
      const dia = (s.culvert_diameter_mm || 450) / 1000.0;
      ctx.strokeStyle = SEC_CULVERT;
      ctx.lineWidth = Math.max(3, dia * T.sy);
      ctx.beginPath();
      ctx.moveTo(T.x(xEdge - 0.4), T.y(0));
      ctx.lineTo(T.x(g.topLength / 2 + 1.0), T.y(0));
      ctx.stroke();
    } else if (s.type === "grated_pit") {
      const len = s.pit_length_m || 0.6;
      const wid = s.pit_width_m || 0.6;
      ctx.fillStyle = SEC_PIT;
      ctx.fillRect(T.x(-len / 2), T.y(wid / 2), len * T.sx, wid * T.sy);
    }
  });
}

function _drawNorthArrow(ctx, cx, cy) {
  ctx.save();
  ctx.strokeStyle = SEC_INK;
  ctx.fillStyle = SEC_INK;
  ctx.lineWidth = 1.2;
  ctx.beginPath();
  ctx.moveTo(cx, cy - 10);
  ctx.lineTo(cx - 5, cy + 6);
  ctx.lineTo(cx, cy + 2);
  ctx.lineTo(cx + 5, cy + 6);
  ctx.closePath();
  ctx.fill();
  ctx.font = "9px Inter, sans-serif";
  ctx.textAlign = "center";
  ctx.textBaseline = "top";
  ctx.fillText("N", cx, cy + 7);
  ctx.restore();
}

// ── Public API ────────────────────────────────────────────────────────────
function updateSceneFromInputs() {
  if (!_sec2dInitialised) initSection2D();
  try {
    _drawSection();
    _drawPlan();
    _drawDemHeatmap();
  } catch (e) {
    console.warn("2D section/plan draw failed:", e);
  }
}

function setDesign2D() {
  _sec2dDesignMode = true;
  _sec2dPeakDepth = 0.0;
  _sec2dPeakMound = 0.0;
  _sec2dPeakPitLevel = null;
  updateSceneFromInputs();
}

function renderResults2D(data) {
  try {
    const runs = data && data.model_runs ? data.model_runs : [];
    if (runs.length && runs[0].depth_summary) {
      _sec2dPeakDepth = runs[0].depth_summary.peak_depth_m || 0.0;
      _sec2dPeakMound = runs[0].depth_summary.peak_mound_height_m || 0.0;
      _sec2dPeakPitLevel = runs[0].depth_summary?.upstream?.peak_pit_level_m_ahd ?? null;
      _sec2dDesignMode = false;
    }
  } catch (e) {
    console.warn("renderResults2D:", e);
  }
  updateSceneFromInputs();
}

function attach2DInputListeners() {
  const ids = [
    "inp-basin-length", "inp-basin-width", "inp-basin-side-slope",
    "inp-basin-depth", "inp-surface-lvl", "inp-design-gwl", "inp-base-aquifer-lvl",
    "inp-upstream-enabled", "inp-upstream-pit-invert", "inp-upstream-grate-level",
    "inp-upstream-pipe-up-invert", "inp-upstream-pipe-down-invert",
    "inp-upstream-pipe-diameter", "inp-upstream-weir-crest",
  ];
  ids.forEach((id) => {
    const el = document.getElementById(id);
    if (el && !el._sec2dBound) {
      el.addEventListener("input", () => updateSceneFromInputs());
      el._sec2dBound = true;
    }
  });
}

// Export to global scope (plain script, no module system)
window.initSection2D = initSection2D;
window.updateSceneFromInputs = updateSceneFromInputs;
window.attach2DInputListeners = attach2DInputListeners;
window.renderResults2D = renderResults2D;
window.setDesign2D = setDesign2D;

// Self-initialise on load so the preview is live BEFORE the first run.
document.addEventListener("DOMContentLoaded", () => {
  initSection2D();
  attach2DInputListeners();
  updateSceneFromInputs();
});
window.addEventListener("resize", () => {
  if (_sec2dInitialised) updateSceneFromInputs();
});
