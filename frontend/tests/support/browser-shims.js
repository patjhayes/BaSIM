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
    options: { crs: { project: value => ({ x: value.lng, y: value.lat }) } },
    setView() { return this; },
    on(events, callback) {
      events.split(/\s+/).forEach(event => { (this.handlers[event] ||= []).push(callback); });
      return this;
    },
    trigger(event, payload) { (this.handlers[event] || []).forEach(callback => callback(payload)); },
    removeLayer() {},
    getZoom() { return 11; },
    addControl(control) { document.getElementById("map").appendChild(control.onAdd()); },
    getSize() { return { x: 400, y: 340 }; },
    latLngToContainerPoint() { return { x: 200, y: 170 }; },
    fitBounds() {}, getBounds() {
      return { getWest: () => 115, getEast: () => 116, getSouth: () => -32, getNorth: () => -31 };
    },
  };
  window.__map = map;
  window.__dwerIdentifyRequests = [];
  const layer = () => ({
    addTo() { return this; }, on() { return this; }, setOpacity() { return this; },
    clearLayers() { return this; }, addData() { return this; }, bindTooltip() { return this; },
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
  window.__wmsLayerConfigs = [];
  tileLayer.wms = (url, options = {}) => {
    const wmsLayer = layer();
    window.__wmsLayerConfigs.push({ url, options, layer: wmsLayer });
    return wmsLayer;
  };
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
    popup: () => ({
      setLatLng() { return this; },
      setContent(content) { window.__lastMapPopupContent = content; return this; },
      openOn() { return this; },
    }),
    control: { layers: controlLayers },
    marker: () => ({ ...layer(), getLatLng: () => ({ lat: -31.9505, lng: 115.8605 }), setLatLng() {} }),
    geoJSON: () => layer(),
    imageOverlay: () => layer(),
    latLngBounds: bounds => bounds,
    Control: { extend: (definition) => class { onAdd() { return definition.onAdd(); } } },
    DomUtil: { create: (tag, className) => {
      const el = document.createElement(tag); el.className = className; return el;
    } },
    latLng: (lat, lng) => ({ lat, lng }),
  };
  window.leafletPip = { pointInLayer: () => [] };
  window.__charts = [];
  window.Chart = class {
    constructor(canvas, config) { this.canvas = canvas.canvas; window.__charts.push({ canvas, config }); }
    destroy() {}
  };
  window.__demStrokes = [];
  window.__sectionFills = [];
  window.__sectionTexts = [];
  if (window.CanvasRenderingContext2D) {
    const stroke = window.CanvasRenderingContext2D.prototype.stroke;
    const fill = window.CanvasRenderingContext2D.prototype.fill;
    const fillText = window.CanvasRenderingContext2D.prototype.fillText;
    window.CanvasRenderingContext2D.prototype.stroke = function (...args) {
      if (this.canvas.id === "dem-canvas") window.__demStrokes.push(this.strokeStyle);
      return stroke.apply(this, args);
    };
    window.CanvasRenderingContext2D.prototype.fill = function (...args) {
      if (this.canvas.id === "section-canvas") window.__sectionFills.push(this.fillStyle);
      return fill.apply(this, args);
    };
    window.CanvasRenderingContext2D.prototype.fillText = function (text, x, y, ...args) {
      if (this.canvas.id === "section-canvas") window.__sectionTexts.push({ text, x, y });
      return fillText.call(this, text, x, y, ...args);
    };
  }
}
