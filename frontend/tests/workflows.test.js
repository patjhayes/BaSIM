import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { fireEvent, waitFor as testingWaitFor, within } from "@testing-library/dom";
import userEvent from "@testing-library/user-event";
import { createApp } from "./support/dom.js";
import { designResult, syntheticAscii } from "./support/fixtures.js";

let app;
let user;
const el = id => app.document.getElementById(id);
const setValue = (id, value) => fireEvent.input(el(id), { target: { value: String(value) } });
const requests = type => app.requests.filter(request => request.type === type);
const waitFor = (callback, options = {}) => testingWaitFor(callback, { container: app.document, ...options });

beforeEach(async () => {
  app = await createApp();
  user = userEvent.setup({ document: app.document });
  setValue("inp-kh", 2);
});

afterEach(() => {
  const errors = [...app.errors];
  app.close();
  expect(errors).toEqual([]);
});

async function run() {
  await user.click(el("btn-run"));
  await waitFor(() => expect(el("results-container").style.display).toBe("block"));
  return requests("design").at(-1).body;
}

describe("DEM extraction", () => {
  it("draws all overlays, debounces both sliders, updates metrics and clears non-blocking warnings", async () => {
    await user.click(app.document.querySelector('input[name="geometry-mode"][value="dem"]'));
    setValue("dem-epsg", 7850);
    await user.upload(el("dem-file"), new app.window.File([syntheticAscii], "basin.asc", { type: "text/plain" }));
    await waitFor(() => expect(el("dem-crs-drawer").open).toBe(true));
    expect(requests("dem")).toHaveLength(0);
    await user.click(within(el("dem-geometry")).getByRole("button", { name: "Extract / refresh DEM" }));
    await waitFor(() => expect(el("dem-status").textContent).toBe("DEM extracted."));
    await waitFor(() => expect(requests("dem-overlay")).toHaveLength(1));
    expect(el("map-elevation-source").textContent).toContain("User DEM (2.0m)");
    expect(requests("dem")).toHaveLength(1);
    expect(requests("dem")[0]).toMatchObject({ file: "basin.asc", base: 10, crest: 12 });
    expect(requests("dem")[0].grid).toEqual({ mode: "standard", epsg: 7850 });
    expect(el("dem-grid-status").textContent).toContain("GDA2020");
    expect(el("dem-grid-status").textContent).toContain("0.9996");
    expect(el("dem-grid-status").textContent).toContain("Verify grid extent.");
    const legend = within(app.document.querySelector(".dem-legend"));
    expect(legend.getByText("Crest contour")).toBeTruthy();
    expect(legend.getByText("Selected base contour")).toBeTruthy();
    expect(legend.getByText("PCA equivalent rectangle")).toBeTruthy();
    const demStrokes = app.strokes.filter(stroke => stroke.id === "dem-canvas");
    expect(demStrokes.map(stroke => stroke.color)).toEqual(expect.arrayContaining(["#00ffff", "#fff500", "#e600b5"]));
    expect(demStrokes.find(stroke => stroke.color === "#e600b5").dash).toEqual([6, 4]);
    expect(el("dem-warnings").hidden).toBe(false);
    expect(el("dem-warning-list").textContent).toContain("Coarse vertical resolution");
    expect(el("dem-warning-list").textContent).toContain("less than 10%");
    expect(el("btn-run").disabled).toBe(false);
    expect(el("dem-summary").textContent).toContain("Max depth 2.00 m");
    expect(el("dem-summary").textContent).toContain("Equivalent 4.00 × 1.00 m");
    expect(el("dem-summary").textContent).toContain("Max volume 24.50");

    setValue("dem-base-slider", 41);
    setValue("dem-base-slider", 47);
    await waitFor(() => expect(requests("dem")).toHaveLength(2), { timeout: 2000 });
    expect(requests("dem").at(-1)).toMatchObject({ base: 47, crest: 12 });
    await waitFor(() => expect(el("dem-warnings").hidden).toBe(true));
    expect(el("dem-summary").textContent).toContain("Equivalent 7.75 × 1.94 m");
    expect(el("dem-summary").textContent).toContain("Max volume 24.50");

    setValue("dem-crest-slider", 12.5);
    await waitFor(() => expect(requests("dem")).toHaveLength(3), { timeout: 2000 });
    expect(requests("dem").at(-1)).toMatchObject({ base: 47, crest: 12.5 });
    await waitFor(() => expect(el("dem-summary").textContent).toContain("Max depth 2.50 m"));
    expect(el("dem-summary").textContent).toContain("Max volume 32.00");
    expect(el("trapezoidal-slope").contains(el("inp-initial-depth"))).toBe(false);
    setValue("inp-initial-depth", 0.4);
    setValue("inp-design-gwl", 12.5);
    await user.click(el("btn-run"));
    expect(requests("design")).toHaveLength(0);
    expect(app.alerts).toContain("Design groundwater level must be below the basin crest.");
    setValue("inp-design-gwl", 7);
    const body = await run();
    expect(body).toMatchObject({
      geometry_mode: "stage_storage", initial_depth_m: 0.4,
      effective_floor_m_ahd: 10.25, hantush_area_m2: 15,
    });
    expect(body.stage_storage).toHaveLength(2);
  });

  it("uses detected CRS unless explicitly overridden and re-extracts with the chosen project grid", async () => {
    await user.click(app.document.querySelector('input[name="geometry-mode"][value="dem"]'));
    await user.upload(el("dem-file"), new app.window.File(["dem"], "basin.tif"));
    await waitFor(() => expect(requests("dem-overlay")).toHaveLength(1));
    expect(requests("dem")[0].grid).toBeNull();
    expect(el("dem-crs-detected").textContent).toContain("GDA2020");
    fireEvent.change(el("dem-crs-mode"), { target: { value: "preset" } });
    fireEvent.change(el("dem-preset"), { target: { value: "BCG94" } });
    await user.click(within(el("dem-geometry")).getByRole("button", { name: "Extract / refresh DEM" }));
    await waitFor(() => expect(requests("dem-overlay")).toHaveLength(2));
    expect(requests("dem").at(-1).grid).toEqual({ mode: "preset", preset: "BCG94" });
    expect(requests("dem-overlay").at(-1).grid).toEqual({ mode: "preset", preset: "BCG94" });
  });

  it("submits a custom TM definition with a rotated local anchor", async () => {
    await user.click(app.document.querySelector('input[name="geometry-mode"][value="dem"]'));
    await user.upload(el("dem-file"), new app.window.File(["dem"], "basin.asc"));
    await waitFor(() => expect(el("dem-crs-drawer").open).toBe(true));
    fireEvent.change(el("dem-crs-mode"), { target: { value: "custom" } });
    setValue("dem-meridian", "115:45:00 E");
    await user.click(el("dem-anchor-enabled"));
    setValue("dem-anchor-e", 100);
    setValue("dem-anchor-n", 200);
    setValue("dem-anchor-lat", -31.95);
    setValue("dem-anchor-lon", 115.86);
    setValue("dem-anchor-rotation", 37);
    await user.click(within(el("dem-geometry")).getByRole("button", { name: "Extract / refresh DEM" }));
    await waitFor(() => expect(requests("dem-overlay")).toHaveLength(1));
    expect(requests("dem").at(-1).grid).toMatchObject({
      mode: "custom", datum: "GDA2020", central_meridian: "115:45:00 E",
      anchor: { easting: 100, northing: 200, latitude: -31.95, longitude: 115.86, rotation_deg: 37 },
    });
  });
});

describe("regional map layers", () => {
  it("provides attributed layers without the profile tool or CartoDB", () => {
    const mapLayerNames = app.document.querySelector(".leaflet-control-layers").textContent;
    expect(mapLayerNames).toContain("Aerial — Esri World Imagery");
    expect(mapLayerNames).toContain("Street — OpenStreetMap");
    expect(mapLayerNames).toContain("DPIRD 2 m contours");
    expect(mapLayerNames).toContain("DWER 2019 max water-table contours (1 m, DWER-100)");
    expect(mapLayerNames).toContain("DWER 2019 max water-table raster (DWER-102)");
    expect(mapLayerNames).toContain("DPIRD Best Available soil-landscape (DPIRD-027)");
    expect(mapLayerNames).not.toContain("WA Soil Type");
    expect(mapLayerNames).not.toContain("CartoDB");
    expect(app.document.getElementById("draw-profile-line")).toBeNull();
    const attribution = app.document.querySelector(".leaflet-control-attribution").textContent;
    expect(attribution).toContain("Tiles © Esri");
    expect(attribution).not.toContain("DWER");
    expect(attribution).not.toContain("DPIRD");
    expect(attribution).not.toContain("CARTO");
  });

  it("uses the DWER contour WMS layer and shows a descriptive soil summary", async () => {
    const dwerContourLayer = app.window.__wmsLayerConfigs.find(config =>
      config.url.includes("/Environment/MapServer/WMSServer") && config.options.layers === "46");
    expect(dwerContourLayer).toBeTruthy();
    expect(app.window.__wmsLayerConfigs.some(config => config.options.layers === "44")).toBe(true);
    expect(dwerContourLayer.options.attribution).toContain("DWER-100");

    await waitFor(() => expect(el("site-soil-landscape").textContent).toContain("SAND - pale"));
    expect(el("site-soil-landscape-detail").textContent).toContain("EnvGeol S7 phase");
    expect(el("site-soil-landscape-detail").textContent).toContain("Reliability:");

    app.window.__map.trigger("overlayadd", { layer: dwerContourLayer.layer });
    app.window.__map.trigger("click", { latlng: { lat: -31.95, lng: 115.86 } });
    await waitFor(() => expect(app.window.__lastMapPopupContent).toContain("5 m AHD"));
    expect(app.window.__dwerIdentifyRequests[0]).toContain("QUERY_LAYERS=46");
  });
});

describe("upstream hydraulic structure", () => {
  it("submits an enabled coupled upstream structure and sends null when disabled", async () => {
    await user.click(el("inp-upstream-enabled"));
    setValue("inp-upstream-pit-invert", 10.0);
    setValue("inp-upstream-grate-level", 10.5);
    setValue("inp-upstream-pipe-diameter", 450);
    setValue("inp-upstream-pipe-length", 15);
    setValue("inp-upstream-pipe-up-invert", 10.0);
    setValue("inp-upstream-pipe-down-invert", 9.85);
    setValue("inp-upstream-weir-crest", 10.45);
    const body = await run();
    expect(body.upstream_structure).toMatchObject({
      enabled: true,
      pit: { invert_level_m_ahd: 10.0, grate_level_m_ahd: 10.5, inlet_count: 1 },
      pipe: { diameter_mm: 450, length_m: 15, allow_reverse_flow: true },
      overflow_weir: { crest_level_m_ahd: 10.45 },
    });
  });
});

describe("primary clogging", () => {
  it("sends a clean run even when maintenance values exist", async () => {
    setValue("inp-clog-k", 0.02);
    const body = await run();
    expect(body.basin_use_clogged_layer).toBe(false);
    expect(body.clogging_mode).toBe("uniform");
    expect(el("run-condition-badge").textContent).toContain("Clean Soil");
    expect(el("design-summary")).toBeNull();
    expect(el("climate-scenario-badge").textContent).toContain("Historical");
    expect(el("tab-design").textContent).not.toContain("sizing recommendation");
    expect(el("table-results-summary").textContent).toContain("42.00");
    expect(el("table-results-summary").textContent).toContain("0.800");
    expect(el("table-results-summary").textContent).toContain("0.200");
    expect(el("table-results-summary").textContent).toContain("5.50");
    expect(app.window.__charts.length).toBeGreaterThanOrEqual(2);
  });

  it.each([
    ["uniform", false],
    ["base_only", false],
    ["separate", true],
  ])("sends %s mode and displays its run condition", async (mode, separate) => {
    await user.click(el("inp-basin-side-infil"));
    await user.click(el("inp-basin-use-clogged"));
    await user.selectOptions(el("inp-clogging-mode"), mode);
    setValue("inp-basin-clogged-k", 0.05);
    setValue("inp-basin-clogged-thickness", 0.06);
    expect(el("basin-batter-clogging").style.display === "none").toBe(!separate);
    if (separate) {
      setValue("inp-batter-clogged-k", 0.03);
      setValue("inp-batter-clogged-thickness", 0.04);
    }
    const body = await run();
    expect(body).toMatchObject({
      basin_use_clogged_layer: true, basin_side_infil_enabled: true,
      clogging_mode: mode, basin_clogged_k_m_per_day: 0.05, basin_clogged_thickness_m: 0.06,
    });
    if (separate) {
      expect(body).toMatchObject({ batter_clogged_k_m_per_day: 0.03, batter_clogged_thickness_m: 0.04 });
    } else {
      expect(body).not.toHaveProperty("batter_clogged_k_m_per_day");
      expect(body).not.toHaveProperty("batter_clogged_thickness_m");
    }
    expect(el("run-condition-badge").textContent).toContain("Clogged Design / Existing Condition");
    expect(el("run-condition-badge").textContent).toContain("Kc = 0.05");
    expect(el("clogging-start-condition").textContent).toContain("Clogged Design");
  });

  it("hides and disables batter-specific controls when side infiltration is off", async () => {
    await user.click(el("inp-basin-side-infil"));
    await user.click(el("inp-basin-use-clogged"));
    await user.selectOptions(el("inp-clogging-mode"), "separate");
    await user.click(el("inp-basin-side-infil"));
    expect(el("basin-clogging-mode-field").style.display).toBe("none");
    expect(el("basin-batter-clogging").style.display).toBe("none");
    expect(el("inp-batter-clogged-k").disabled).toBe(true);
    const body = await run();
    expect(body).toMatchObject({ basin_use_clogged_layer: true, basin_side_infil_enabled: false, clogging_mode: "uniform" });
    expect(body).not.toHaveProperty("batter_clogged_k_m_per_day");
  });
});

describe("initial conditions and results", () => {
  it("uses the highlighted event's timing and separate, aligned axes", async () => {
    app.close();
    const balance = {
      time_minutes: [0, 10, 20, 30, 40], storage_m3: [0, 2, 4, 3, 0],
      inflow_cms: [0.1, 0.2, 0, 0], infiltration_cms: [0.01, 0.02, 0.03, 0.01],
      structure_outflow_cms: [0, 0.01, 0.02, 0],
    };
    app = await createApp({ designResult: {
      ...designResult,
      basin_geometry: { ...designResult.basin_geometry, invert_m_ahd: 11.95 },
      basin_routing_depths: { 60: { 3: [0.1, 0.9, 0.4, 0], 4: [0, 0.8, 0] } },
      basin_routing_mound: { 60: { 3: [0, 0.3, 0.2, 0], 4: [0, 0.2, 0] } },
      basin_routing_infil: { 60: { 3: [1, 45, 4, 0], 4: [0, 1, 0] } },
      basin_routing_cum_infil: { 60: { 3: [1, 2, 3, 4], 4: [0, 1, 2] } },
      basin_routing_balance: { 60: { 3: balance, 4: designResult.basin_routing_balance[60][4] } },
    } });
    user = userEvent.setup({ document: app.document });
    setValue("inp-kh", 2);
    await run();
    const chart = id => app.window.__charts.filter(item => item.canvas.canvas.id === id).at(-1).config;
    const depth = chart("dashboard-chart");
    expect(depth.data.datasets.find(dataset => dataset.label === "Pattern 3").data.map(point => point.x))
      .toEqual([10, 20, 30, 40]);
    expect(depth.options.scales.elevation.ticks.callback(0.6)).toBe("12.55");
    const dayScale = depth.options.scales.x;
    const dayTicks = { min: 0, max: 3000, ticks: [{ value: 0 }, { value: 1000 }, { value: 2000 }, { value: 3000 }] };
    dayScale.afterBuildTicks(dayTicks);
    expect(dayTicks.ticks.map(tick => tick.value)).toContain(1440);
    expect(dayTicks.ticks.map(tick => tick.value)).toContain(2880);
    expect(dayScale.ticks.callback(1440)).toBe("Day 1");
    const secondary = chart("dashboard-secondary-chart");
    expect(secondary.data.datasets.map(dataset => dataset.yAxisID)).toEqual(["y", "rate", "y1"]);
    const water = chart("dashboard-balance-chart");
    expect(water.options.plugins.title.text).toContain("pattern 3");
    expect(water.data.datasets[0].data.map(point => point.x)).toEqual([0, 10, 20, 30, 40]);
    expect(water.data.datasets[0].stepped).toBe("before");
    expect(water.data.datasets[2].data[1].y).toBe(0.01);
    expect(water.data.datasets[3].data.at(-1)).toEqual({ x: 40, y: 0 });
  });

  it("selects the matching uploaded hydrograph for the water balance", async () => {
    app.close();
    const balance = designResult.basin_routing_balance[60][4];
    app = await createApp({ designResult: {
      ...designResult, basin_routing_times: {},
      model_runs: [{ ...designResult.model_runs[0], depth_summary: {
        ...designResult.model_runs[0].depth_summary, critical_pattern_rank: 2, source_filename: "second.csv",
      } }],
      external_water_balance: [
        { filename: "first.csv", ...balance },
        { filename: "second.csv", ...balance, inflow_cms: [0, 0.5, 0] },
      ],
    } });
    user = userEvent.setup({ document: app.document });
    setValue("inp-kh", 2);
    await run();
    const chart = () => app.window.__charts.filter(item => item.canvas.canvas.id === "dashboard-balance-chart").at(-1).config;
    expect(el("dashboard-duration-select").value).toBe("1");
    expect(chart().options.plugins.title.text).toContain("second.csv");
    expect(chart().data.datasets[0].data[1].y).toBe(0.5);
    await user.selectOptions(el("dashboard-duration-select"), "0");
    expect(chart().options.plugins.title.text).toContain("first.csv");
  });

  it("initially displays the critical-depth duration and permits other selections", async () => {
    app.close();
    const times = { 10: [0, 10, 20], 60: [0, 30, 60], 120: [0, 60, 120] };
    const patterns = { 10: { 4: [0, 0.1, 0] }, 60: { 4: [0, 0.8, 0] }, 120: { 4: [0, 0.5, 0] } };
    app = await createApp({ designResult: {
      ...designResult,
      model_runs: [{ ...designResult.model_runs[0],
        drawdown_summary: { ...designResult.model_runs[0].drawdown_summary, critical_duration_minutes: 120 } }],
      basin_routing_times: times, basin_routing_depths: patterns,
      basin_routing_mound: patterns, basin_routing_infil: patterns, basin_routing_cum_infil: patterns,
    } });
    user = userEvent.setup({ document: app.document });
    setValue("inp-kh", 2);
    await run();
    const chartTitle = () => app.window.__charts.filter(chart =>
      chart.canvas.canvas.id === "dashboard-chart").at(-1).config.options.plugins.title.text;
    expect(el("dashboard-duration-select").value).toBe("60");
    expect(chartTitle()).toBe("Ponded Depth for 60 min Storm");
    await user.selectOptions(el("dashboard-duration-select"), "10");
    expect(chartTitle()).toBe("Ponded Depth for 10 min Storm");
    await user.click(within(el("tab-soakperf")).getByRole("button", { name: "Critical Drawdown" }));
    expect(el("dashboard-duration-select").value).toBe("120");
    expect(chartTitle()).toBe("Ponded Depth for 120 min Storm");
    await user.click(within(el("tab-soakperf")).getByRole("button", { name: "Critical Depth" }));
    expect(el("dashboard-duration-select").value).toBe("60");
    expect(chartTitle()).toBe("Ponded Depth for 60 min Storm");
  });

  it("uses the first available duration when critical-depth data is unavailable", async () => {
    app.close();
    app = await createApp({ designResult: {
      ...designResult,
      model_runs: [{ ...designResult.model_runs[0],
        depth_summary: { ...designResult.model_runs[0].depth_summary, critical_duration_minutes: 120 } }],
    } });
    user = userEvent.setup({ document: app.document });
    setValue("inp-kh", 2);
    await run();
    expect(el("dashboard-duration-select").value).toBe("60");
  });

  it("submits and locks the mound rise factor, then reuses it for maintenance", async () => {
    app.close();
    app = await createApp({ cloggingResult: { timeline: [] } });
    user = userEvent.setup({ document: app.document });
    setValue("inp-kh", 2);
    expect(el("inp-mound-rise-alpha").value).toBe("0");
    setValue("inp-mound-rise-alpha", 0.65);
    expect(el("mound-rise-alpha-value").textContent).toBe("0.65");
    const body = await run();
    expect(body.mound_rise_alpha).toBe(0.65);
    expect(body.pattern_rank).toBe(5);
    expect(el("run-condition-badge").textContent).toContain("mound rise factor = 0.65");
    expect(el("inp-mound-rise-alpha").disabled).toBe(true);
    await app.window.runCloggingAnalysis();
    expect(requests("clogging").at(-1).body).toMatchObject({
      mound_rise_alpha: 0.65, critical_pattern_rank: 5,
    });
    app.window.clearResults();
    expect(el("inp-mound-rise-alpha").disabled).toBe(false);
  });

  it("selects and locks the first-flush storm and submits its median ensemble", async () => {
    app.close();
    app = await createApp({ designResult: { ...designResult, first_flush: {
      pattern_rank: 7, peak_water_level_m_ahd: 10.321,
      peak_depth_m: 0.321, total_infiltration_m3: 12.34, warnings: [],
    } } });
    user = userEvent.setup({ document: app.document });
    setValue("inp-kh", 2);
    await user.selectOptions(el("inp-aeps"), "10");
    await user.click(el("inp-first-flush"));
    expect(el("inp-aeps").value).toBe("63.2");
    expect(el("inp-aeps").disabled).toBe(true);
    expect([...app.document.querySelectorAll("#duration-grid input:checked")].map(box => box.value)).toEqual(["60"]);
    expect([...app.document.querySelectorAll("#duration-grid input")].every(box => box.disabled)).toBe(true);
    expect(el("duration-toggle-all").disabled).toBe(true);
    app.window.toggleAllDurations();
    expect([...app.document.querySelectorAll("#duration-grid input:checked")].map(box => box.value)).toEqual(["60"]);
    const body = await run();
    expect(body.first_flush_calculation).toBe(true);
    expect(body.aep_percentages).toEqual([63.2]);
    expect(body.design_aep_percent).toBe(63.2);
    expect(body.pattern_rank).toBe(5);
    expect(body.durations_minutes).toEqual([60]);
    expect(app.document.querySelector('#duration-grid input[value="60"]').checked).toBe(true);
    expect(el("first-flush-summary").textContent).toContain("10.321 m AHD");
    expect(el("first-flush-summary").textContent).toContain("12.34 m³");
    app.window.clearResults();
    expect(el("inp-aeps").disabled).toBe(true);
    expect(el("duration-toggle-all").disabled).toBe(true);
    await user.click(el("inp-first-flush"));
    expect(el("inp-aeps").disabled).toBe(false);
    expect(el("inp-aeps").value).toBe("10");
    expect([...app.document.querySelectorAll("#duration-grid input:checked")].map(box => box.value)).toEqual(["30", "60"]);
    expect(el("duration-toggle-all").disabled).toBe(false);
  });

  it("requests a design duration when none is selected and first flush is off", async () => {
    for (const box of app.document.querySelectorAll("#duration-grid input:checked")) await user.click(box);
    await user.click(el("btn-run"));
    expect(requests("design")).toHaveLength(0);
    expect(app.alerts).toContain("Select at least one storm duration for the main design analysis.");
  });

  it("retains ARR AEP selections while excluding unsupported very-frequent events", async () => {
    const options = [...el("inp-aeps").options];
    expect(options.map(option => option.textContent)).toEqual(expect.arrayContaining([
      "1 EY (63.2%)",
      "1 in 200 (0.5%)", "1 in 500 (0.2%)",
      "1 in 1,000 (0.1%)", "1 in 2,000 (0.05%)",
    ]));
    expect(options.map(option => option.value)).toEqual([
      "63.2", "50", "20", "10", "5", "2", "1", "0.5", "0.2", "0.1", "0.05",
    ]);

    await user.selectOptions(el("inp-aeps"), "63.2");
    let body = await run();
    expect(body.aep_percentages).toEqual([63.2]);
    expect(body.design_aep_percent).toBe(63.2);

    app.window.clearResults();
    await user.selectOptions(el("inp-aeps"), "0.05");
    body = await run();
    expect(body.aep_percentages).toEqual([0.05]);
    expect(body.design_aep_percent).toBe(0.05);
  });

  it("runs and displays the first-flush event as the main analysis", async () => {
    app.close();
    app = await createApp({ designResult: {
      ...designResult, first_flush: {
        pattern_rank: 7, peak_water_level_m_ahd: 10.321,
        peak_depth_m: 0.321, total_infiltration_m3: 12.34, warnings: [],
      },
    } });
    user = userEvent.setup({ document: app.document });
    setValue("inp-kh", 2);
    await user.click(el("inp-first-flush"));
    const body = await run();
    expect(body.first_flush_calculation).toBe(true);
    expect(body.durations_minutes).toEqual([60]);
    expect(body.aep_percentages).toEqual([63.2]);
    expect(el("first-flush-summary").hidden).toBe(false);
    expect(el("first-flush-summary").textContent).toContain("pattern 7");
    expect(el("first-flush-summary").textContent).toContain("10.321 m AHD");
    expect(el("first-flush-summary").textContent).toContain("12.34 m³");
    expect(el("table-results-summary").textContent).toContain("42.00");
  });

  it("disables first flush for uploaded hydrographs and restores the choice on return", async () => {
    await user.selectOptions(el("inp-aeps"), "10");
    await user.click(el("inp-first-flush"));
    await user.click(app.document.querySelector('input[name="inflow-source"][value="external"]'));
    expect(el("inp-first-flush").disabled).toBe(true);
    expect(el("inp-aeps").value).toBe("10");
    expect(el("inp-aeps").disabled).toBe(false);
    await user.click(app.document.querySelector('input[name="inflow-source"][value="generated"]'));
    expect(el("inp-first-flush").disabled).toBe(false);
    expect(el("inp-first-flush").checked).toBe(true);
    expect(el("inp-aeps").value).toBe("63.2");
    expect(el("inp-aeps").disabled).toBe(true);
  });

  it("submits a groundwater-connected initial depth and renders results and GWL chart line", async () => {
    setValue("inp-surface-lvl", 10);
    setValue("inp-design-gwl", 10.5);
    setValue("inp-initial-depth", 0.7);
    expect(el("groundwater-connected-notice").textContent).toContain("0.50 m above the basin invert");
    expect(el("groundwater-connected-notice").textContent).toContain("Groundwater-connected sump");
    const body = await run();
    expect(body.first_flush_calculation).toBe(false);
    expect(el("first-flush-summary").hidden).toBe(true);
    expect(body).toMatchObject({ initial_depth_m: 0.7, design_gwl_m_ahd: 10.5, surface_level_m_ahd: 10 });
    const table = el("table-results-summary");
    expect(table.textContent).toContain("42.00");
    expect(table.textContent).toContain("0.800");
    expect(table.textContent).toContain("0.200");
    expect(table.textContent).toContain("5.50");
    expect(app.window.__charts.length).toBeGreaterThanOrEqual(2);
    const chart = app.window.__charts.find(item => item.config.options?.plugins?.annotation?.annotations?.ambientGwl);
    expect(chart.config.options.plugins.annotation.annotations.ambientGwl.yMin).toBe(0.5);
  });

  it.each([11.2, 11.3])("blocks groundwater at or above the crest (%s m) before submission", async (gwl) => {
    setValue("inp-surface-lvl", 10);
    setValue("inp-basin-depth", 1.2);
    setValue("inp-design-gwl", gwl);
    await user.click(el("btn-run"));
    expect(requests("design")).toHaveLength(0);
    expect(app.alerts).toContain("Design groundwater level must be below the basin crest.");
    expect(el("btn-run").disabled).toBe(false);
  });

  it.each([
    [422, { detail: [{ msg: "Value error, invalid basin geometry", loc: ["body"] }] }, "invalid basin geometry"],
    [500, { detail: "Server could not run the analysis." }, "Server could not run the analysis."],
  ])("shows an intelligible HTTP %s error without crashing", async (status, body, message) => {
    app.close();
    app = await createApp({ submissionError: { status, body } });
    user = userEvent.setup({ document: app.document });
    setValue("inp-kh", 2);
    await user.click(el("btn-run"));
    await waitFor(() => expect(app.alerts.join(" ")).toContain(message));
    expect(el("btn-run").disabled).toBe(false);
    expect(el("results-container").style.display).not.toBe("block");
  });
});
