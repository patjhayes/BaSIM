// External services are unavailable in these deterministic frontend tests.
export function installBrowserShims() {
  const config = { apiUrl: "", supabaseUrl: "https://example.invalid", supabaseAnonKey: "test-key" };
  Object.defineProperty(window, "BASIM_CONFIG", {
    configurable: true, get: () => config, set: () => {},
  });
  window.supabase = { createClient: () => ({
    auth: { getSession: async () => ({ data: { session: { access_token: "test-token" } } }) },
  }) };
  const map = {
    setView() { return this; }, on() { return this; }, removeLayer() {},
    getZoom() { return 11; },
    addControl(control) { document.getElementById("map").appendChild(control.onAdd()); },
  };
  const layer = () => ({ addTo() { return this; }, on() { return this; } });
  const tileLayer = () => layer();
  tileLayer.wms = () => layer();
  window.L = {
    map: () => map, tileLayer,
    marker: () => ({ ...layer(), getLatLng: () => ({ lat: -31.9505, lng: 115.8605 }), setLatLng() {} }),
    geoJSON: () => layer(),
    Control: { extend: (definition) => class { onAdd() { return definition.onAdd(); } } },
    DomUtil: { create: (tag, className) => {
      const el = document.createElement(tag); el.className = className; return el;
    } },
    DomEvent: { disableClickPropagation() {} },
    latLng: (lat, lng) => ({ lat, lng }),
  };
  window.leafletPip = { pointInLayer: () => [] };
  window.__charts = [];
  window.Chart = class {
    constructor(canvas, config) { window.__charts.push({ canvas, config }); }
    destroy() {}
  };
  window.__demStrokes = [];
  if (window.CanvasRenderingContext2D) {
    const stroke = window.CanvasRenderingContext2D.prototype.stroke;
    window.CanvasRenderingContext2D.prototype.stroke = function (...args) {
      if (this.canvas.id === "dem-canvas") window.__demStrokes.push(this.strokeStyle);
      return stroke.apply(this, args);
    };
  }
}
