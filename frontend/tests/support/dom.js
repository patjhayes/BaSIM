import fs from "node:fs";
import path from "node:path";
import { JSDOM } from "jsdom";
import { installBrowserShims } from "./browser-shims.js";
import { demResponse, designResult as defaultDesignResult } from "./fixtures.js";

const root = path.resolve(import.meta.dirname, "../..");
const html = fs.readFileSync(path.join(root, "index.html"), "utf8")
  .replace(/<script\b[^>]*>[\s\S]*?<\/script>/gi, "");
const app = fs.readFileSync(path.join(root, "public/static/app.js"), "utf8");
const section = fs.readFileSync(path.join(root, "public/static/basim-section.js"), "utf8");

export async function createApp({ submissionError, designResult = defaultDesignResult,
  cloggingResult, demPayload, externalHydrographs } = {}) {
  const dom = new JSDOM(html, { url: "http://localhost/", runScripts: "dangerously", pretendToBeVisual: true });
  const { window } = dom;
  const requests = [];
  const strokes = [];
  const alerts = [];
  const errors = [];
  window.addEventListener("error", event => errors.push(event.error || event.message));
  window.console.error = (...args) => errors.push(args.join(" "));
  window.alert = message => alerts.push(message);
  window.confirm = () => true;
  window.HTMLCanvasElement.prototype.getContext = function () {
    const canvas = this;
    const target = { canvas, stroke() { strokes.push({ id: canvas.id, color: this.strokeStyle, dash: this.dash }); },
      setLineDash(dash) { this.dash = dash; }, measureText: text => ({ width: text.length * 6 }) };
    return new Proxy(target, { get: (obj, key) => key in obj ? obj[key] : () => {} });
  };
  window.eval(`(${installBrowserShims.toString()})()`);
  window.fetch = async (url, options = {}) => {
    const address = String(url);
    const ok = data => ({ ok: true, status: 200, json: async () => data });
    if (address.includes("/api/spatial/dem-inspect")) {
      const file = options.body.get("file");
      requests.push({ type: "dem-inspect", file: file.name });
      return ok(file.name.endsWith(".asc")
        ? { detected_crs: null, requires_selection: true }
        : { detected_crs: "GDA2020 / MGA zone 50", requires_selection: false });
    }
    if (address.includes("/api/basin/extract-dem")) {
      const base = Number(options.body.get("base_slice_pct"));
      const crest = Number(options.body.get("crest_elevation_m_ahd") || 12);
      requests.push({ type: "dem", base, crest, file: options.body.get("file").name,
        grid: JSON.parse(options.body.get("grid_config") || "null") });
      return ok(demPayload || demResponse({ base, crest }));
    }
    if (address.includes("/api/spatial/dem-overlay")) {
      requests.push({ type: "dem-overlay", file: options.body.get("file").name,
        grid: JSON.parse(options.body.get("grid_config") || "null") });
      return ok({
        overlay_url: "data:image/png;base64,AA==",
        bounds_wgs84: [[-32, 115], [-31, 116]], crs: "EPSG:7850",
        resolution_m: 2, min_elev_mAHD: 10, max_elev_mAHD: 12,
        grid_metadata: { name: "GDA2020 / MGA zone 50", datum: "GDA2020", scale_factor: 0.9996, warnings: [] },
      });
    }
    if (address.endsWith("/api/analyses/design")) {
      requests.push({ type: "design", body: JSON.parse(options.body) });
      return submissionError
        ? { ok: false, status: submissionError.status, json: async () => submissionError.body }
        : ok({ job_id: "design", status: "queued" });
    }
    if (address.endsWith("/api/analyses/clogging")) {
      requests.push({ type: "clogging", body: JSON.parse(options.body) });
      return ok({ job_id: "clogging", status: "queued" });
    }
    if (address.endsWith("/api/analyses/external-hydrographs/preview"))
      return ok({ hydrographs: externalHydrographs || [] });
    if (address.includes("/events?")) return ok({ events: [], next: 0 });
    if (address.endsWith("/api/jobs/design") || address.endsWith("/api/jobs/clogging"))
      return ok({ status: "completed" });
    if (address.endsWith("/api/jobs/design/result")) return ok(designResult);
    if (address.endsWith("/api/jobs/clogging/result")) return ok(cloggingResult);
    if (address.includes("/api/soil-profiles")) return ok([{ name: "Sand", specific_yield: 0.27 }]);
    if (address.includes("/api/soil-landscape")) {
      return ok({
        soil_landscape: {
          unit_name: "EnvGeol S7 phase",
          unit_symbol: "211Sp__S7",
          unit_description: "SAND - pale and olive yellow, medium to coarse-grained",
          system: "211Sp",
          mapping_project: "Perth Metro Region Environmental Geology",
          mapping_reliability: "Low data quality, midscale or imprecise mapping",
        },
      });
    }
    if (address.includes("/Environment/MapServer/WMSServer") && address.includes("REQUEST=GetFeatureInfo")) {
      window.__dwerIdentifyRequests.push(address);
      return ok({
        type: "FeatureCollection",
        features: [{ properties: { contour: "5" } }],
      });
    }
    if (address.includes("/static/LGA/")) return ok({ type: "FeatureCollection", features: [] });
    throw new Error(`Unexpected fetch: ${address}`);
  };
  window.eval(section);
  window.eval(app);
  if (window.document.readyState === "loading") {
    await new Promise(resolve => window.document.addEventListener("DOMContentLoaded", resolve, { once: true }));
  }
  await Promise.resolve();
  return { window, document: window.document, requests, strokes, alerts, errors, close: () => window.close() };
}
