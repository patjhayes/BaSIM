const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const root = path.resolve(__dirname, "..");
const source = fs.readFileSync(path.join(root, "public", "static", "app.js"), "utf8");
const section = source.slice(source.indexOf("// --- LGA Boundaries ---"), source.indexOf("fetch('/static/LGA/"));
const geojson = JSON.parse(fs.readFileSync(path.join(root, "public", "static", "LGA", "LGATE_233_WA_GDA2020.geojson"), "utf8"));

function render(name) {
  const box = { style: {}, innerHTML: "" };
  const context = {
    document: { getElementById: () => box },
    marker: { getLatLng: () => ({}) },
    leafletPip: { pointInLayer: () => name ? [{ feature: { properties: { name } } }] : [] },
  };
  vm.runInNewContext(`${section}\nlgaGeoJsonLayer = {}; updateLgaWarning();`, context);
  return box;
}

test("known councils show the matching official guidance and its scope", () => {
  const box = render("SWAN, CITY OF");
  assert.equal(box.style.display, "block");
  assert.match(box.innerHTML, /City Of Swan/);
  assert.match(box.innerHTML, /swan\.wa\.gov\.au.*stormwater-drainage-design/);
  assert.match(box.innerHTML, /Property or residential guidance may not apply/);
});

test("unknown councils are not represented as having no guidance", () => {
  const box = render("YALGOO, SHIRE OF");
  assert.equal(box.style.display, "block");
  assert.match(box.innerHTML, /has not yet been verified/);
  assert.doesNotMatch(box.innerHTML, /href=/);
  assert.equal(render(null).style.display, "none");
});

test("each mapped LGA is identified and each listed resource belongs to the map", () => {
  const names = new Set(geojson.features.map(feature => feature.properties.name));
  for (const name of names) {
    const box = render(name);
    assert.equal(box.style.display, "block", name);
  }
  const guidance = vm.runInNewContext(`${section}\nlgaPopupData;`, {});
  const normalized = new Set([...names].map(name => {
    const parts = name.split(", ");
    return parts.length === 2 ? `${parts[1]} ${parts[0]}` : name;
  }));
  for (const [name, [url]] of Object.entries(guidance)) {
    assert.ok(normalized.has(name), name);
    assert.equal(new URL(url).protocol, "https:");
  }
});
