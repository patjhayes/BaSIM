import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { fireEvent, waitFor as testingWaitFor, within } from "@testing-library/dom";
import userEvent from "@testing-library/user-event";
import { createApp } from "./support/dom.js";
import { syntheticAscii } from "./support/fixtures.js";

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
    await waitFor(() => expect(el("dem-status").textContent).toBe("DEM extracted."));
    await waitFor(() => expect(requests("dem-overlay")).toHaveLength(1));
    expect(el("map-elevation-source").textContent).toContain("User DEM (2.0m)");
    expect(requests("dem")).toHaveLength(1);
    expect(requests("dem")[0]).toMatchObject({ file: "basin.asc", base: 10, crest: 12 });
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

describe("primary clogging", () => {
  it("sends a clean run even when maintenance values exist", async () => {
    setValue("inp-clog-k", 0.02);
    const body = await run();
    expect(body.basin_use_clogged_layer).toBe(false);
    expect(body.clogging_mode).toBe("uniform");
    expect(el("run-condition-badge").textContent).toContain("Clean Soil");
    expect(el("design-summary").textContent).toContain("No sizing recommendation was calculated.");
    expect(el("design-summary").textContent).toContain("performance for the basin geometry you entered.");
    expect(el("design-summary").textContent).not.toContain("No basin design available.");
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
  it("submits a groundwater-connected initial depth and renders results and GWL chart line", async () => {
    setValue("inp-surface-lvl", 10);
    setValue("inp-design-gwl", 10.5);
    setValue("inp-initial-depth", 0.7);
    expect(el("groundwater-connected-notice").textContent).toContain("0.50 m above the basin invert");
    expect(el("groundwater-connected-notice").textContent).toContain("Groundwater-connected sump");
    const body = await run();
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
