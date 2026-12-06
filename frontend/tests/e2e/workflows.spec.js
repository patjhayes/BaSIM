import { test, expect } from "@playwright/test";
import { installBrowserShims } from "../support/browser-shims.js";
import { demResponse, designResult, syntheticAscii } from "../support/fixtures.js";

async function setup(page, { error, tutorial = false, design = designResult } = {}) {
  const calls = [];
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  page.on("console", message => {
    if (message.type() !== "error") return;
    if (error && message.text().includes(`server responded with a status of ${error.status}`)) return;
    errors.push(message.text());
  });
  await page.addInitScript(installBrowserShims);
  await page.route("**/*", async route => {
    const url = new URL(route.request().url());
    if (url.hostname !== "127.0.0.1") {
      await route.fulfill({ status: 200, contentType: url.pathname.endsWith(".css") ? "text/css" : "application/javascript", body: "" });
    } else {
      await route.continue();
    }
  });
  await page.route("**/api/**", async route => {
    const request = route.request();
    const url = new URL(request.url());
    let response;
    let status = 200;
    if (url.pathname === "/api/spatial/dem-inspect") {
      response = { detected_crs: null, requires_selection: true };
    } else if (url.pathname === "/api/spatial/dem-overlay") {
      response = {
        overlay_url: "data:image/png;base64,AA==",
        bounds_wgs84: [[-32, 115], [-31, 116]], crs: "EPSG:7850",
        resolution_m: 2, min_elev_mAHD: 10, max_elev_mAHD: 12,
        grid_metadata: { name: "GDA2020 / MGA zone 50", datum: "GDA2020", scale_factor: 0.9996, warnings: [] },
      };
    } else if (url.pathname === "/api/basin/extract-dem") {
      const body = request.postData();
      const value = name => body.match(new RegExp(`name="${name}"\\r\\n\\r\\n([^\\r]+)`))?.[1];
      const base = Number(value("base_slice_pct"));
      const crest = Number(value("crest_elevation_m_ahd") || 12);
      calls.push({ type: "dem", base, crest });
      response = demResponse({ base, crest });
    } else if (url.pathname === "/api/analyses/design") {
      calls.push({ type: "design", body: request.postDataJSON() });
      status = error?.status || 200;
      response = error?.body || { job_id: "job-1", status: "queued" };
    } else if (url.pathname.endsWith("/events")) {
      response = { events: [], next: 0 };
    } else if (url.pathname === "/api/jobs/job-1") {
      response = { status: "completed" };
    } else if (url.pathname === "/api/jobs/job-1/result") {
      response = design;
    } else if (url.pathname === "/api/soil-profiles") {
      response = [{ name: "Sand", specific_yield: 0.27 }];
    } else if (url.pathname === "/api/soil-landscape") {
      response = {
        soil_landscape: {
          unit_name: "EnvGeol S7 phase",
          unit_symbol: "211Sp__S7",
          unit_description: "SAND",
          system: "211Sp",
          mapping_project: "Perth Metro Region Environmental Geology",
          mapping_reliability: "Low data quality, midscale or imprecise mapping",
        },
      };
    } else {
      throw new Error(`Unexpected API request: ${url.pathname}`);
    }
    await route.fulfill({ status, json: response });
  });
  await page.route("**/static/LGA/*.geojson", route =>
    route.fulfill({ json: { type: "FeatureCollection", features: [] } }));
  await page.goto(tutorial ? "/?tutorial=1" : "/");
  await page.locator("#inp-kh").fill("2");
  return { calls, errors };
}

test("tutorial covers the input and results walkthrough without submitting or exporting", async ({ page }) => {
  const { calls, errors } = await setup(page, { tutorial: true });
  const titles = [];
  const unavailable = [];
  for (let i = 0; i < 150; i++) {
    const title = await page.locator("#tutorial-title").textContent();
    titles.push(title);
    const error = await page.locator("#tutorial-error").textContent();
    if (error) unavailable.push(title);
    if (title === "Tutorial complete") break;
    await page.locator("#tutorial-next").click();
    await expect(page.locator("#tutorial-title")).not.toHaveText(title);
  }
  expect(titles).toContain("Box width");
  expect(titles).toContain("DEM coordinate system");
  expect(titles).toContain("Example design summary");
  expect(titles).toContain("Final clogged thickness");
  expect(titles.at(-1)).toBe("Tutorial complete");
  expect(unavailable).toEqual([]);
  expect(calls.filter(call => call.type === "design" || call.type === "clogging")).toEqual([]);
  await expect(page.locator("#results-container")).toBeVisible();
  await expect(page.locator("#inp-kh")).toHaveValue("6");
  await expect(page.locator("#inp-kv")).toHaveValue("1.2");
  await expect(page.locator("#inp-first-flush")).not.toBeChecked();
  await expect(page.locator("#duration-grid input:checked")).toHaveCount(1);
  await expect(page.locator('#duration-grid input[value="30"]')).toBeChecked();
  await expect(page.locator("#inp-basin-side-infil")).toBeChecked();
  await expect(page.locator("#table-results-summary tbody tr")).toHaveCount(2);
  page.once("dialog", dialog => dialog.accept());
  await page.locator("#btn-report").click();
  expect(errors).toEqual([]);
});

test("tutorial can be skipped and restarted without leaving demonstration mode", async ({ page }) => {
  const { calls, errors } = await setup(page, { tutorial: true });
  await page.getByLabel("First Flush Calculation").check();
  await page.locator("#tutorial-skip").click();
  await expect(page.locator("#tutorial-panel")).toBeHidden();
  await page.locator("#tutorial-restart").click();
  await expect(page.locator("#tutorial-title")).toHaveText("Welcome to BaSIM");
  await page.locator("#btn-run").click();
  await expect(page.locator("#results-container")).toBeVisible();
  await expect(page.locator("#inp-aeps")).toHaveValue("10");
  await expect(page.locator('#duration-grid input[value="30"]')).toBeChecked();
  await page.locator('.tab-btn[data-tab="tab-clogging"]').click();
  page.once("dialog", dialog => dialog.accept());
  await page.locator("#tab-clogging").getByRole("button", { name: "Run Analysis" }).click();
  expect(calls.filter(call => call.type === "design" || call.type === "clogging")).toEqual([]);
  expect(errors).toEqual([]);
});

test("tutorial is isolated from an existing design tab", async ({ page, context }) => {
  const original = await setup(page);
  await page.locator("#inp-project-name").fill("My unfinished project");
  await expect(page.locator("#tutorial-link")).toHaveAttribute("target", "_blank");
  await expect(page.locator("#tutorial-link")).toHaveAttribute("href", "/index.html?tutorial=1");
  const tutorialPage = await context.newPage();
  const tutorial = await setup(tutorialPage, { tutorial: true });
  await tutorialPage.locator("#btn-run").click();
  await expect(tutorialPage.locator("#results-container")).toBeVisible();
  await expect(page.locator("#inp-project-name")).toHaveValue("My unfinished project");
  await expect(page.locator("#results-container")).toBeHidden();
  expect(original.calls).toEqual([]);
  expect(tutorial.calls.filter(call => call.type === "design")).toEqual([]);
  expect([...original.errors, ...tutorial.errors]).toEqual([]);
});

test("tutorial controls remain usable on mobile and can be dismissed with Escape", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  const { errors } = await setup(page, { tutorial: true });
  await page.locator("#tutorial-next").click();
  await expect(page.locator("#tutorial-title")).toHaveText("Project name");
  const panel = await page.locator("#tutorial-panel").boundingBox();
  expect(panel.x).toBeGreaterThanOrEqual(0);
  expect(panel.x + panel.width).toBeLessThanOrEqual(375);
  await page.keyboard.press("Escape");
  await expect(page.locator("#tutorial-panel")).toBeHidden();
  expect(errors).toEqual([]);
});

test("tutorial reports a missing example instead of showing stale results or submitting", async ({ page }) => {
  const { calls } = await setup(page, { tutorial: true });
  await page.route("**/static/tutorial-design-result.json", route => route.fulfill({ status: 404 }));
  const dialog = page.waitForEvent("dialog");
  const click = page.locator("#btn-run").click();
  const alert = await dialog;
  expect(alert.message()).toContain("Could not load the tutorial example");
  await alert.accept();
  await click;
  await expect(page.locator("#results-container")).toBeHidden();
  expect(calls.filter(call => call.type === "design")).toEqual([]);
});

async function inputSlider(page, selector, value) {
  await page.locator(selector).evaluate((element, next) => {
    element.value = String(next);
    element.dispatchEvent(new Event("input", { bubbles: true }));
  }, value);
}

test("mound rise slider is visible, updates its value and submits it", async ({ page }) => {
  const { calls, errors } = await setup(page);
  const slider = page.locator("#inp-mound-rise-alpha");
  await expect(slider).toBeVisible();
  await expect(slider).toHaveValue("0");
  await inputSlider(page, "#inp-mound-rise-alpha", 0.65);
  await expect(page.locator("#mound-rise-alpha-value")).toHaveText("0.65");
  await page.locator("#btn-run").click();
  await expect(page.locator("#results-container")).toBeVisible();
  expect(calls.find(call => call.type === "design").body.mound_rise_alpha).toBe(0.65);
  await expect(slider).toBeDisabled();
  expect(errors).toEqual([]);
});

test("downloads a report from another results tab when the design chart is unavailable", async ({ page }) => {
  const { errors } = await setup(page);
  await page.addScriptTag({ path: "node_modules/jspdf/dist/jspdf.umd.min.js" });
  await page.addScriptTag({ path: "node_modules/jspdf-autotable/dist/jspdf.plugin.autotable.min.js" });
  await page.evaluate(() => {
    window.Chart.prototype.toBase64Image = function () {
      if (this.canvas?.id === "median-depth-chart" &&
          !document.getElementById("tab-design").classList.contains("active")) return "data:,";
      return this.canvas.toDataURL("image/png");
    };
  });
  await page.locator("#btn-run").click();
  await expect(page.locator("#results-container")).toBeVisible();
  await page.locator('.tab-btn[data-tab="tab-soakperf"]').click();
  const download = page.waitForEvent("download");
  await page.locator("#btn-report").click();
  expect((await download).suggestedFilename()).toMatch(/\.pdf$/i);
  expect(errors).toEqual([]);
});

test("reports PDF generation errors instead of failing silently", async ({ page }) => {
  const { errors } = await setup(page);
  await page.evaluate(() => {
    window.jspdf = { jsPDF: class { constructor() { throw new Error("PDF test failure"); } } };
  });
  await page.locator("#btn-run").click();
  await expect(page.locator("#results-container")).toBeVisible();
  const dialog = page.waitForEvent("dialog");
  const click = page.locator("#btn-report").click();
  const alert = await dialog;
  expect(alert.message()).toContain("Report generation failed");
  await alert.accept();
  await click;
  expect(errors.some(message => message.includes("PDF test failure"))).toBe(true);
});

test("storm choices align labels left and controls right at desktop and mobile widths", async ({ page }) => {
  const { errors } = await setup(page);
  for (const width of [1440, 375]) {
    await page.setViewportSize({ width, height: 900 });
    const rows = await page.locator("label.storm-choice").evaluateAll(labels => labels.map(row => {
      const text = row.querySelector("span").getBoundingClientRect();
      const control = row.querySelector("input").getBoundingClientRect();
      return { textRight: text.right, controlLeft: control.left, controlRight: control.right,
        verticalDifference: Math.abs((text.top + text.height / 2) - (control.top + control.height / 2)) };
    }));
    expect(rows).toHaveLength(3);
    for (const row of rows) {
      expect(row.textRight).toBeLessThanOrEqual(row.controlLeft);
      expect(row.verticalDifference).toBeLessThan(1);
    }
    const rightEdges = rows.map(row => row.controlRight);
    expect(Math.max(...rightEdges) - Math.min(...rightEdges)).toBeLessThan(1);
  }
  await page.getByText("Route uploaded inflow hydrographs").click();
  await expect(page.getByLabel("Route uploaded inflow hydrographs")).toBeChecked();
  await expect(page.locator("#inp-first-flush")).toBeDisabled();
  await page.getByText("Generate runoff from ARR/BoM rainfall").click();
  await page.getByText("First Flush Calculation", { exact: true }).click();
  await expect(page.locator("#inp-first-flush")).toBeChecked();
  expect(errors).toEqual([]);
});

test("first flush locks and runs only the 1 EY one-hour storm", async ({ page }) => {
  const { calls, errors } = await setup(page);
  await page.locator("#inp-aeps").selectOption("10");
  await page.getByLabel("First Flush Calculation").check();
  await expect(page.locator("#inp-aeps")).toHaveValue("63.2");
  await expect(page.locator("#inp-aeps")).toBeDisabled();
  await expect(page.locator('#duration-grid input[value="60"]')).toBeChecked();
  await expect(page.locator("#duration-toggle-all")).toBeDisabled();
  await expect(page.locator("#duration-grid input:checked")).toHaveCount(1);
  await expect(page.locator("#duration-grid input:not(:disabled)")).toHaveCount(0);
  await page.getByLabel("First Flush Calculation").uncheck();
  await expect(page.locator("#inp-aeps")).toHaveValue("10");
  await expect(page.locator("#inp-aeps")).toBeEnabled();
  await expect(page.locator("#duration-grid input:checked")).toHaveCount(2);
  await page.getByLabel("First Flush Calculation").check();
  await page.locator("#btn-run").click();
  await expect(page.locator("#results-container")).toBeVisible();
  expect(calls.find(call => call.type === "design").body).toMatchObject({
    first_flush_calculation: true, aep_percentages: [63.2], design_aep_percent: 63.2,
    durations_minutes: [60], pattern_rank: 5,
  });
  expect(errors).toEqual([]);
});

test("DEM upload shows real canvas overlays, live slider values and non-blocking warnings", async ({ page }) => {
  const { calls, errors } = await setup(page);
  await page.getByLabel("DEM Upload").check();
  await page.locator("#dem-file").setInputFiles({ name: "basin.asc", mimeType: "text/plain", buffer: Buffer.from(syntheticAscii) });
  await expect(page.locator("#dem-crs-drawer")).toHaveAttribute("open", "");
  await page.locator("#dem-epsg").selectOption("7850");
  await page.getByRole("button", { name: "Extract / refresh DEM" }).click();
  await expect(page.locator("#dem-status")).toHaveText("DEM extracted.");
  await expect(page.locator(".dem-legend")).toContainText("Crest contour");
  await expect(page.locator(".dem-legend")).toContainText("Selected base contour");
  await expect(page.locator(".dem-legend")).toContainText("PCA equivalent rectangle");
  expect(await page.evaluate(() => window.__demStrokes)).toEqual(expect.arrayContaining(["#00ffff", "#fff500", "#e600b5"]));
  await expect(page.locator("#dem-warnings")).toBeVisible();
  await expect(page.locator("#btn-run")).toBeEnabled();
  await expect(page.locator("#dem-summary")).toContainText("Max depth 2.00 m");
  await inputSlider(page, "#dem-base-slider", 47);
  await expect.poll(() => calls.filter(call => call.type === "dem").length).toBe(2);
  await expect(page.locator("#dem-warnings")).toBeHidden();
  await expect(page.locator("#dem-summary")).toContainText("Equivalent 7.75 × 1.94 m");
  await inputSlider(page, "#dem-crest-slider", 12.5);
  await expect.poll(() => calls.at(-1)).toMatchObject({ type: "dem", base: 47, crest: 12.5 });
  await expect(page.locator("#dem-summary")).toContainText("Max depth 2.50 m");
  await expect(page.locator("#inp-initial-depth")).toBeVisible();
  await page.locator("#inp-initial-depth").fill("0.4");
  await page.locator("#btn-run").click();
  await expect(page.locator("#results-container")).toBeVisible();
  expect(calls.find(call => call.type === "design").body).toMatchObject({
    geometry_mode: "stage_storage", initial_depth_m: 0.4, hantush_area_m2: 15,
  });
  expect(errors).toEqual([]);
});

test("DEM map remains available when the pseudo-base needs adjustment", async ({ page }) => {
  const { errors } = await setup(page);
  await page.route("**/api/basin/extract-dem", async route => {
    const body = route.request().postData();
    const base = Number(body.match(/name="base_slice_pct"\r\n\r\n([^\r]+)/)?.[1]);
    const result = demResponse({ base });
    if (base < 40) {
      await route.fulfill({ status: 422, json: { detail: {
        message: "At least three flooded cells are required. Increase the pseudo-base depth slider.",
        preview: result.preview, z_min: result.z_min, spill_elevation_m_ahd: result.z_crest,
      } } });
    } else {
      await route.fulfill({ json: result });
    }
  });
  await page.getByLabel("DEM Upload").check();
  await page.locator("#dem-file").setInputFiles({
    name: "basin.asc", mimeType: "text/plain", buffer: Buffer.from(syntheticAscii),
  });
  await expect(page.locator("#dem-crs-drawer")).toHaveAttribute("open", "");
  await page.getByRole("button", { name: "Extract / refresh DEM" }).click();
  await expect(page.locator("#dem-status")).toContainText("Increase the pseudo-base depth slider");
  await expect(page.locator("#map-elevation-source")).toContainText("User DEM");
  await expect(page.locator("#dem-base-slider")).toBeEnabled();
  await inputSlider(page, "#dem-base-slider", 40);
  await expect(page.locator("#dem-status")).toHaveText("DEM extracted.");
  await expect(page.locator("#dem-summary")).toContainText("Equivalent");
  expect(errors.filter(message => !message.includes("server responded with a status of 422"))).toEqual([]);
});

test("DEM section shows independent above-crest pond and connected mound peaks", async ({ page }) => {
  const summary = { ...designResult.model_runs[0].depth_summary, peak_depth_m: 2.3, peak_mound_height_m: 0.5 };
  const { errors } = await setup(page, { design: {
    ...designResult, model_runs: [{ ...designResult.model_runs[0], depth_summary: summary }],
  } });
  await page.getByLabel("DEM Upload").check();
  await page.locator("#dem-file").setInputFiles({ name: "basin.asc", mimeType: "text/plain", buffer: Buffer.from(syntheticAscii) });
  await page.getByRole("button", { name: "Extract / refresh DEM" }).click();
  await expect(page.locator("#dem-status")).toHaveText("DEM extracted.");
  await page.locator("#inp-design-gwl").fill("10.3");
  await page.evaluate(() => { window.__sectionFills = []; window.__sectionTexts = []; });
  await page.locator("#btn-run").click();
  await expect(page.locator("#results-container")).toBeVisible();
  const drawn = await page.evaluate(() => ({ fills: window.__sectionFills, texts: window.__sectionTexts }));
  expect(drawn.fills).toEqual(expect.arrayContaining(["rgba(96, 165, 250, 0.45)", "rgba(59, 130, 246, 0.55)"]));
  expect(drawn.texts.map(item => item.text)).toEqual(expect.arrayContaining(["Peak pond 12.30", "Peak mound 10.80"]));
  expect(drawn.texts.some(item => item.text.includes("different times"))).toBe(true);
  expect(errors).toEqual([]);
});

test("connected clogged design submits real inputs and displays results", async ({ page }) => {
  const { calls, errors } = await setup(page);
  await page.locator("#inp-surface-lvl").fill("10");
  await page.locator("#inp-design-gwl").fill("10.5");
  await page.locator("#inp-initial-depth").fill("0.7");
  await expect(page.locator("#groundwater-connected-notice")).toContainText("0.50 m above the basin invert");
  await page.locator("#inp-basin-side-infil").check();
  await page.locator("#inp-basin-use-clogged").check();
  await page.locator("#inp-clogging-mode").selectOption("separate");
  await page.locator("#inp-batter-clogged-k").fill("0.03");
  await page.locator("#inp-batter-clogged-thickness").fill("0.04");
  await page.locator("#btn-run").click();
  await expect(page.locator("#run-condition-badge")).toContainText("Separate Base & Batters");
  expect(calls.find(call => call.type === "design").body).toMatchObject({
    initial_depth_m: 0.7, design_gwl_m_ahd: 10.5, basin_use_clogged_layer: true,
    clogging_mode: "separate", batter_clogged_k_m_per_day: 0.03, batter_clogged_thickness_m: 0.04,
  });
  await expect(page.locator("#table-results-summary")).toContainText("42.00");
  await expect(page.locator("#table-results-summary")).toContainText("5.50");
  expect(await page.evaluate(() => window.__charts.length)).toBeGreaterThanOrEqual(2);
  expect(errors).toEqual([]);
});

test("shows backend validation errors without crashing", async ({ page }) => {
  const { errors } = await setup(page, {
    error: { status: 422, body: { detail: [{ msg: "Value error, invalid basin geometry", loc: ["body"] }] } },
  });
  const dialog = page.waitForEvent("dialog");
  const click = page.locator("#btn-run").click();
  const alert = await dialog;
  expect(alert.message()).toContain("invalid basin geometry");
  await alert.accept();
  await click;
  await expect(page.locator("#btn-run")).toBeEnabled();
  expect(errors).toEqual([]);
});
