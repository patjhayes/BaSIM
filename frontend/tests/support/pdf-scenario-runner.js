import { jsPDF } from "jspdf";
import { applyPlugin } from "jspdf-autotable";
import { createApp } from "./dom.js";

applyPlugin(jsPDF);
const chunks = [];
for await (const chunk of process.stdin) chunks.push(chunk);
const scenarios = JSON.parse(Buffer.concat(chunks).toString("utf8"));
async function generateScenario(scenario) {
const app = await createApp({
  designResult: scenario.design,
  cloggingResult: scenario.clogging,
  demPayload: scenario.dem,
  externalHydrographs: scenario.request.external_hydrographs,
});
const { window, document } = app;
const get = id => document.getElementById(id);
const set = (id, value) => { get(id).value = String(value); };
const request = scenario.request;
const png = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4//8/AAX+Av4N70a4AAAAAElFTkSuQmCC";
const imageBounds = [];
const warnings = [];
let pdf;
const pdfs = [];
window.console.warn = (...args) => warnings.push(args.join(" "));
window.HTMLCanvasElement.prototype.toDataURL = () => png;
window.Chart.prototype.toBase64Image = function () {
  if (scenario.rerunWithAlpha && this.canvas?.id === "median-depth-chart" &&
      !get("tab-design").classList.contains("active")) return "data:,";
  return png;
};
window.URL.createObjectURL = () => "blob:test";
window.URL.revokeObjectURL = () => {};
window.HTMLAnchorElement.prototype.click = () => {};
class CapturePDF extends jsPDF {
  constructor(options) {
    super(options);
    const addImage = this.addImage.bind(this);
    this.addImage = (...args) => {
      const [, , x, y, width, height] = args;
      imageBounds.push({ x, y, width, height,
        pageWidth: this.internal.pageSize.getWidth(), pageHeight: this.internal.pageSize.getHeight() });
      return addImage(...args);
    };
    this.save = () => {
      pdf = Buffer.from(this.output("arraybuffer")).toString("base64");
      pdfs.push(pdf);
    };
  }
}
window.jspdf = { jsPDF: CapturePDF };

set("inp-project-name", request.project_name);
set("inp-kv", request.vertical_k_mm_per_hr * 24 / 1000);
set("inp-kh", request.horizontal_k_mm_per_hr * 24 / 1000);
set("inp-surface-lvl", request.surface_level_m_ahd);
set("inp-design-gwl", request.design_gwl_m_ahd);
set("inp-base-aquifer-lvl", request.base_aquifer_level_m_ahd);
set("inp-initial-depth", request.initial_depth_m || 0);
set("inp-mound-rise-alpha", request.mound_rise_alpha ?? 0);
if (scenario.dem) {
  window.setGeometryMode("dem");
  set("dem-epsg", 7850);
  Object.defineProperty(get("dem-file"), "files", {
    configurable: true, value: [new window.File(["test"], "basin.asc")],
  });
  await window.demFileChanged();
  await window.extractSelectedDem();
  if (!get("dem-status").textContent.startsWith("DEM extracted.") &&
      !get("dem-status").textContent.startsWith("Warning:")) throw new Error(get("dem-status").textContent);
} else {
  set("inp-basin-length", request.basin_base_length_m);
  set("inp-basin-width", request.basin_base_width_m);
  set("inp-basin-side-slope", request.basin_side_slope_ratio);
  set("inp-basin-depth", request.basin_max_depth_m);
}
get("inp-basin-side-infil").checked = request.basin_side_infil_enabled;
get("inp-basin-use-clogged").checked = request.basin_use_clogged_layer;
set("inp-clogging-mode", request.clogging_mode || "uniform");
if (request.basin_use_clogged_layer) {
  set("inp-basin-clogged-k", request.basin_clogged_k_m_per_day);
  set("inp-basin-clogged-thickness", request.basin_clogged_thickness_m);
  if (request.clogging_mode === "separate") {
    set("inp-batter-clogged-k", request.batter_clogged_k_m_per_day);
    set("inp-batter-clogged-thickness", request.batter_clogged_thickness_m);
  }
}
window.updateBasinCloggedInputs();
if (request.hydraulic_structures?.length) {
  get("inp-structures-enabled").checked = true;
  window._getBasimStructures().push(...request.hydraulic_structures);
}
if (request.external_hydrographs?.length) {
  document.querySelector('input[name="inflow-source"][value="external"]').checked = true;
  Object.defineProperty(get("inp-external-hydrographs"), "files", {
    configurable: true, value: [new window.File(["0,0"], "event_120m.csv")],
  });
} else {
  get("inp-first-flush").checked = !!request.first_flush_calculation;
  get("inp-first-flush").dispatchEvent(new window.Event("change", { bubbles: true }));
}
if (scenario.rerunWithAlpha) {
  set("inp-mound-rise-alpha", 0);
  await window.runSimulation();
  window.generateReport();
  if (!pdf) throw new Error(`First report not saved: ${app.alerts.join("; ")}`);
  window.clearResults();
  set("inp-mound-rise-alpha", 0.5);
}
await window.runSimulation();
if (!scenario.skipMaintenance) await window.runCloggingAnalysis();
if (scenario.rerunWithAlpha) {
  document.querySelector('.tab-btn[data-tab="tab-clogging"]').click();
  pdf = null;
}
window.generateReport();
if (!pdf) throw new Error(`Report not saved: ${app.alerts.join("; ")}`);
if (app.alerts.length || app.errors.length) throw new Error(`Frontend errors: ${app.alerts} ${app.errors}`);
if (warnings.some(warning => warning.includes("chart image failed"))) throw new Error(warnings.join("; "));
const result = { pdf, pdfs, imageBounds, requests: app.requests, warnings };
app.close();
return result;
}
const results = [];
for (const scenario of scenarios) results.push(await generateScenario(scenario));
console.log(JSON.stringify(results));
