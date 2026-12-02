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
    handlers: {},
    options: { crs: { project: value => value } },
    setView() { return this; },
    on(events, callback) {
      events.split(/\s+/).forEach(event => { (this.handlers[event] ||= []).push(callback); });
      return this;
    },
    trigger(event, payload) { (this.handlers[event] || []).forEach(callback => callback(payload)); },
    removeLayer() {},
    getZoom() { return 11; },
    addControl(control) { document.getElementById("map").appendChild(control.onAdd()); },
    unproject() { return { lat: 0, lng: 0 }; }, fitBounds() {}, getBounds() {
      return { getWest: () => 115, getEast: () => 116, getSouth: () => -32, getNorth: () => -31 };
    },
  };
  window.__map = map;
  const layer = () => ({
    addTo() { return this; }, on() { return this; }, setOpacity() { return this; },
    clearLayers() { return this; }, addData() { return this; }, bindTooltip() { return this; },
    setLatLngs() { return this; },
  });
  const tileLayer = (url, options = {}) => {
    if (options.attribution && !document.querySelector(".leaflet-control-attribution")) {
      const attribution = document.createElement("div");
      attribution.className = "leaflet-control-attribution";
      attribution.innerHTML = options.attribution;
      document.getElementById("map").appendChild(attribution);
    }
    return layer();
  };
  tileLayer.wms = () => layer();
  const controlLayers = (baseLayers, overlays) => ({
    addTo() {
      const control = document.createElement("div");
      control.className = "leaflet-control-layers";
      control.textContent = [...Object.keys(baseLayers), ...Object.keys(overlays)].join(" ");
      document.getElementById("map").appendChild(control);
      return this;
    },
  });
  window.L = {
    map: () => map, tileLayer,
    control: { layers: controlLayers },
    marker: () => ({ ...layer(), getLatLng: () => ({ lat: -31.9505, lng: 115.8605 }), setLatLng() {} }),
    geoJSON: () => layer(),
    GridLayer: { extend: () => class { constructor(options) { this.options = options; } getTileSize() {
      const size = this.options.tileSize || 256; return { x: size, y: size };
    } addTo() { return this; } } },
    imageOverlay: () => layer(),
    latLngBounds: bounds => bounds,
    circleMarker: () => layer(),
    polyline: () => layer(),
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
