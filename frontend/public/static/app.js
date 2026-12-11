/* ── SoakSIM Dashboard — frontend logic ─────────────────────────────── */



    let simulationData = null;
    let lastSimRequest = null;   // exact body of the last /api/simulate run — reused by clogging so year 0 matches
    let resultsLocked = false;   // when true, design inputs are locked until results are cleared
    let basinSoilProfiles = {};
    const TUTORIAL_MODE = new URLSearchParams(window.location.search).get("tutorial") === "1";

    const APP_CONFIG = window.BASIM_CONFIG || {};
    const configuredValue = (value) =>
      value && !String(value).startsWith("%VITE_") ? String(value) : "";
    const API_BASE = configuredValue(APP_CONFIG.apiUrl).replace(/\/$/, "");
    const apiUrl = (path) => `${API_BASE}${path}`;

    // ── Supabase auth ────────────────────────────────────────────────────
    // The dashboard and its soil/data endpoints require a valid Supabase session.
    const SUPABASE_URL = configuredValue(APP_CONFIG.supabaseUrl);
    const SUPABASE_ANON_KEY = configuredValue(APP_CONFIG.supabaseAnonKey);
    const EULA_VERSION = "2026-09-02-placeholder";
    let supabaseClient = null;
    try {
      if (window.supabase && SUPABASE_URL && SUPABASE_ANON_KEY) {
        supabaseClient = window.supabase.createClient(SUPABASE_URL, SUPABASE_ANON_KEY);
      }
    } catch (err) {
      console.error("Supabase client init failed", err);
    }

    /** Returns the current access token, or null if not signed in. */
    async function getAccessToken() {
      if (!supabaseClient) return null;
      const { data } = await supabaseClient.auth.getSession();
      return data && data.session ? data.session.access_token : null;
    }

    /** Auth header for protected fetch calls, or an empty object. */
    async function authHeaders(extra = {}) {
      const token = await getAccessToken();
      const h = { ...extra };
      if (token) h["Authorization"] = `Bearer ${token}`;
      return h;
    }

    /** Gate the dashboard: redirect to login.html if no session. */
    async function requireSession() {
      if (!supabaseClient) {
        window.location.href = "./login.html?reason=configuration";
        return;
      }
      const token = await getAccessToken();
      if (!token) {
        window.location.href = "./login.html";
      }
    }

    /** Wire the Logout link to sign out and redirect. */
    function wireLogout() {
      const link = document.getElementById("auth-link");
      if (!link) return;
      link.addEventListener("click", async (e) => {
        e.preventDefault();
        if (supabaseClient) {
          try { await supabaseClient.auth.signOut(); } catch (err) { console.warn(err); }
        }
        window.location.href = "./login.html";
      });
    }

    // Run the session gate + logout wiring once the DOM is ready.
    document.addEventListener("DOMContentLoaded", () => {
      requireSession();
      wireLogout();
    });

    const BASIN_SOIL_DEFAULTS = {
      "Sand": { deficit: 0.20, suction: 0.10, specificYield: 0.27 },
      "Loamy Sand": { deficit: 0.19, suction: 0.12, specificYield: 0.25 },
      "Sandy Loam": { deficit: 0.18, suction: 0.14, specificYield: 0.20 },
      "Loam": { deficit: 0.17, suction: 0.16, specificYield: 0.13 },
      "Silt Loam": { deficit: 0.16, suction: 0.18, specificYield: 0.13 },
      "Silt": { deficit: 0.16, suction: 0.20, specificYield: 0.10 },
      "Sandy Clay Loam": { deficit: 0.15, suction: 0.20, specificYield: 0.13 },
      "Clay Loam": { deficit: 0.14, suction: 0.22, specificYield: 0.08 },
      "Silty Clay Loam": { deficit: 0.13, suction: 0.24, specificYield: 0.06 },
      "Sandy Clay": { deficit: 0.13, suction: 0.24, specificYield: 0.05 },
      "Silty Clay": { deficit: 0.12, suction: 0.26, specificYield: 0.04 },
      "Clay": { deficit: 0.12, suction: 0.28, specificYield: 0.03 },
    };

    function getStructureType() {
      return "basin";
    }

    function getStructureLabel(type) {
      return "Basin";
    }

    function addStageRow(values = ["", "", ""], refresh = true) {
      const tr = document.createElement("tr");
      values.forEach((value, index) => {
        const td = document.createElement("td");
        const input = document.createElement("input");
        input.type = "number";
        input.step = "any";
        input.value = value;
        input.setAttribute("aria-label", ["Elevation (m AHD)", "Area (m²)", "Volume (m³)"][index]);
        input.addEventListener("input", refreshStagePreview);
        td.appendChild(input);
        tr.appendChild(td);
      });
      const td = document.createElement("td");
      const remove = document.createElement("button");
      remove.type = "button";
      remove.textContent = "×";
      remove.setAttribute("aria-label", "Remove row");
      remove.addEventListener("click", () => { tr.remove(); refreshStagePreview(); });
      td.appendChild(remove);
      tr.appendChild(td);
      document.getElementById("stage-storage-rows").appendChild(tr);
      if (refresh) refreshStagePreview();
    }

    function stageGeometryFromInputs() {
      const ratio = Number(document.getElementById("inp-aspect-ratio").value);
      if (!Number.isFinite(ratio) || ratio <= 0) throw new Error("Aspect ratio must be positive.");
      const rows = Array.from(document.querySelectorAll("#stage-storage-rows tr")).map((tr, i) => {
        const values = Array.from(tr.querySelectorAll("input")).map(input => input.value.trim());
        if (!values[0] || !values[1]) throw new Error(`Row ${i + 1} needs an elevation and area.`);
        const row = { elevation_m_ahd: Number(values[0]), area_m2: Number(values[1]),
                      volume_m3: values[2] === "" ? null : Number(values[2]) };
        if (![row.elevation_m_ahd, row.area_m2, row.volume_m3 ?? 0].every(Number.isFinite))
          throw new Error(`Row ${i + 1} contains an invalid number.`);
        return row;
      });
      if (rows.length < 2 || rows.length > 1000) throw new Error("Enter between 2 and 1000 rows.");
      const completedVolumes = [];
      const completed = rows.map((row, i) => {
        const previous = i ? rows[i - 1] : null;
        if (row.area_m2 < 0 || (previous && (row.elevation_m_ahd <= previous.elevation_m_ahd || row.area_m2 < previous.area_m2)))
          throw new Error("Elevations must increase and areas must be nonnegative and nondecreasing.");
        const volume = row.volume_m3 === null
          ? (i ? completedVolumes[i - 1] + (previous.area_m2 + row.area_m2) * (row.elevation_m_ahd - previous.elevation_m_ahd) / 2 : 0)
          : row.volume_m3;
        if ((i === 0 && volume !== 0) || (i > 0 && volume <= completedVolumes[i - 1]))
          throw new Error("Storage must start at zero and increase strictly.");
        completedVolumes.push(volume);
        return { ...row, volume_m3: volume };
      });
      if (completed.at(-1).area_m2 <= 0) throw new Error("Crest area must be positive.");
      const invert = completed[0].elevation_m_ahd;
      const crest = completed.at(-1).elevation_m_ahd;
      const mid = (invert + crest) / 2;
      const upper = completed.findIndex(row => row.elevation_m_ahd >= mid);
      const a = completed[upper - 1], b = completed[upper];
      const fraction = (mid - a.elevation_m_ahd) / (b.elevation_m_ahd - a.elevation_m_ahd);
      const area = a.area_m2 + fraction * (b.area_m2 - a.area_m2);
      const volume = a.volume_m3 + fraction * (b.volume_m3 - a.volume_m3);
      if (area <= 0) throw new Error("Representative area must be positive.");
      const effectiveFloor = mid - volume / area;
      if (effectiveFloor < invert || effectiveFloor > crest)
        throw new Error("The table implies an invalid effective floor. Check its volumes.");
      return { rows, completed, ratio, invert, crest, effectiveFloor,
        length: Math.sqrt(area * ratio), width: Math.sqrt(area / ratio) };
    }

    let demExtraction = null;
    let demPreview = null;
    let demSeed = null;
    let demFile = null;
    let demRevision = 0;
    let demRefreshTimer = null;
    let demMapOverlay = null;
    let demMapOverlayFile = null;
    let demMapOverlayPendingFile = null;
    let demOverlayRevision = 0;
    let demGridMetadata = null;
    let demHasEmbeddedCrs = false;

    function showDemWarnings(warnings) {
      const list = document.getElementById("dem-warning-list");
      list.replaceChildren(...warnings.map(warning => {
        const item = document.createElement("li");
        item.textContent = warning;
        return item;
      }));
      document.getElementById("dem-warnings").hidden = warnings.length === 0;
    }

    function activeStageGeometry() {
      if (document.getElementById("inp-geometry-mode").value !== "dem")
        return stageGeometryFromInputs();
      if (!demExtraction) throw new Error("Extract a DEM before running the analysis.");
      return {
        rows: demExtraction.stage_storage,
        completed: demExtraction.stage_storage,
        ratio: demExtraction.aspect_ratio,
        invert: demExtraction.z_min,
        crest: demExtraction.z_crest,
        effectiveFloor: demExtraction.z_eff,
        hantushArea: demExtraction.base_area_m2,
        length: demExtraction.length_eq_m,
        width: demExtraction.width_eq_m,
      };
    }

    window.getStageGeometry = activeStageGeometry;
    window.getDemPreview = () => demPreview;
    window.getDemOverlay = () => demExtraction;

    function refreshStagePreview() {
      const error = document.getElementById("stage-storage-error");
      if (!error) return;
      try {
        const geometry = activeStageGeometry();
        error.textContent = "";
        document.getElementById("stage-invert-note").textContent =
          `${document.getElementById("inp-geometry-mode").value === "dem" ? "DEM" : "Table"} invert: ${geometry.invert.toFixed(2)} m AHD`;
      } catch (e) {
        error.textContent = e.message;
        document.getElementById("stage-invert-note").textContent =
          document.getElementById("inp-geometry-mode").value === "dem"
            ? "Extract a DEM to determine the invert." : "Enter a valid table to determine the invert.";
      }
      updateGroundwaterNotice();
      if (typeof updateSceneFromInputs === "function") updateSceneFromInputs();
    }

    function updateGroundwaterNotice() {
      const notice = document.getElementById("groundwater-connected-notice");
      const gwl = Number(document.getElementById("inp-design-gwl").value);
      let invert, floor;
      if (document.getElementById("inp-geometry-mode").value === "trapezoidal") {
        invert = floor = Number(document.getElementById("inp-surface-lvl").value);
      } else {
        try {
          const geometry = activeStageGeometry();
          invert = geometry.invert;
          floor = geometry.effectiveFloor;
        } catch (_) {
          notice.style.display = "none";
          return;
        }
      }
      if (Number.isFinite(gwl) && gwl >= invert) {
        const depth = Math.max(0, gwl - invert);
        notice.textContent = `Ambient water table is ${depth.toFixed(2)} m above the basin invert. The simulation starts at equilibrium standing water unless a higher initial depth is specified, and models storm recession above the water table.${gwl < floor ? " The water table is below the effective infiltrating floor." : " Groundwater-connected sump."}`;
        notice.style.display = "";
      } else {
        notice.style.display = "none";
      }
    }

    function setGeometryMode(mode) {
      document.getElementById("inp-geometry-mode").value = mode;
      changeGeometryMode();
    }

    let previousGeometryMode = "trapezoidal";
    function changeGeometryMode() {
      const mode = document.getElementById("inp-geometry-mode").value;
      if (mode !== previousGeometryMode) {
        document.getElementById("inp-basin-side-infil").checked = mode === "dem";
        previousGeometryMode = mode;
        updateBasinCloggedInputs();
      }
      const irregular = mode !== "trapezoidal";
      document.getElementById("trapezoidal-geometry").style.display = irregular ? "none" : "";
      document.getElementById("trapezoidal-slope").style.display = irregular ? "none" : "";
      document.getElementById("stage-storage-geometry").style.display = mode === "stage_storage" ? "" : "none";
      document.getElementById("dem-geometry").style.display = mode === "dem" ? "" : "none";
      document.getElementById("dem-preview-pane").style.display = mode === "dem" ? "" : "none";
      document.getElementById("stage-invert-note").style.display = irregular ? "" : "none";
      document.getElementById("inp-surface-lvl").style.display = irregular ? "none" : "";
      refreshStagePreview();
    }

    function invalidateDem(clearPreview = false) {
      clearTimeout(demRefreshTimer);
      demRevision++;
      demExtraction = null;
      updateGroundwaterNotice();
      showDemWarnings([]);
      if (clearPreview) {
        demPreview = null;
        demSeed = null;
        document.getElementById("dem-crest-slider").disabled = true;
        document.getElementById("dem-base-slider").disabled = true;
      }
      document.getElementById("dem-summary").textContent = "";
      document.getElementById("dem-grid-status").textContent = "";
      document.getElementById("dem-status").textContent = "Select or refresh the DEM to extract geometry.";
      document.getElementById("stage-invert-note").textContent = "Extract a DEM to determine the invert.";
      if (typeof updateSceneFromInputs === "function") updateSceneFromInputs();
    }

    function demDragOver(event) {
      event.preventDefault();
    }

    function demDrop(event) {
      event.preventDefault();
      if (resultsLocked) return;
      if (event.dataTransfer.files.length !== 1) {
        invalidateDem();
        document.getElementById("dem-status").textContent = "Drop exactly one DEM file.";
        return;
      }
      document.getElementById("dem-file").files = event.dataTransfer.files;
      demFileChanged();
    }

    async function demFileChanged() {
      const file = document.getElementById("dem-file").files[0];
      if (demFile && file !== demFile) document.getElementById("dem-crest").value = "";
      demFile = file;
      demHasEmbeddedCrs = false;
      clearDemMapOverlay();
      invalidateDem(true);
      const revision = demRevision;
      const detected = document.getElementById("dem-crs-detected");
      detected.textContent = "Inspecting DEM coordinate system…";
      if (!file) { detected.textContent = ""; return; }
      const form = new FormData();
      form.append("file", file);
      try {
        const response = await fetch(apiUrl("/api/spatial/dem-inspect"), {
          method: "POST", headers: await authHeaders(), body: form,
        });
        const payload = await response.json();
        if (revision !== demRevision || file !== demFile) return;
        if (!response.ok) throw new Error(typeof payload.detail === "string" ? payload.detail : "DEM inspection failed.");
        demHasEmbeddedCrs = !payload.requires_selection;
        detected.textContent = payload.detected_crs
          ? `Detected CRS: ${payload.detected_crs}${payload.requires_selection ? " (specify its grid)" : ""}`
          : "No usable CRS detected. Select the grid used by this DEM.";
        document.getElementById("dem-crs-mode").value = demHasEmbeddedCrs ? "embedded" : "standard";
        document.getElementById("dem-crs-drawer").open = !demHasEmbeddedCrs;
        demGridChanged();
        if (demHasEmbeddedCrs) extractSelectedDem();
      } catch (error) {
        if (revision === demRevision) detected.textContent = error.message;
      }
    }

    function demGridChanged() {
      const mode = document.getElementById("dem-crs-mode").value;
      for (const kind of ["standard", "preset", "custom"])
        document.getElementById(`dem-${kind}-fields`).hidden = mode !== kind;
      document.getElementById("dem-anchor-fields").hidden =
        mode !== "custom" || !document.getElementById("dem-anchor-enabled").checked;
      clearDemMapOverlay();
      invalidateDem(true);
    }

    function selectedDemGrid() {
      const mode = document.getElementById("dem-crs-mode").value;
      if (mode === "embedded") {
        if (!demHasEmbeddedCrs) throw new Error("Select the grid used by this DEM.");
        return null;
      }
      if (mode === "standard") return { mode, epsg: Number(document.getElementById("dem-epsg").value) };
      if (mode === "preset") return { mode, preset: document.getElementById("dem-preset").value };
      const number = id => {
        const value = document.getElementById(id).value.trim();
        if (!value || !Number.isFinite(Number(value))) throw new Error("Complete all custom grid and anchor fields.");
        return Number(value);
      };
      const meridian = document.getElementById("dem-meridian").value.trim();
      if (!meridian) throw new Error("Enter the central meridian.");
      const config = {
        mode, datum: document.getElementById("dem-datum").value, central_meridian: meridian,
        scale_factor: number("dem-scale"), false_easting: number("dem-false-easting"),
        false_northing: number("dem-false-northing"),
      };
      if (document.getElementById("dem-anchor-enabled").checked) config.anchor = {
        easting: number("dem-anchor-e"), northing: number("dem-anchor-n"),
        latitude: number("dem-anchor-lat"), longitude: number("dem-anchor-lon"),
        rotation_deg: number("dem-anchor-rotation"),
      };
      return config;
    }

    function demCrestInput() {
      const value = document.getElementById("dem-crest-slider").value;
      document.getElementById("dem-crest").value = value;
      document.getElementById("dem-crest-value").textContent = Number(value).toFixed(2);
      invalidateDem();
      demRefreshTimer = setTimeout(extractSelectedDem, 250);
    }

    function demBaseInput() {
      document.getElementById("dem-base-value").textContent = document.getElementById("dem-base-slider").value;
      invalidateDem();
      demRefreshTimer = setTimeout(extractSelectedDem, 250);
    }

    function requestDemSeed(row, col) {
      if (resultsLocked) return;
      demSeed = { row, col };
      document.getElementById("dem-crest").value = "";
      extractSelectedDem();
    }

    function updateDemControls(payload) {
      const slider = document.getElementById("dem-crest-slider");
      const min = payload.z_min;
      const max = Math.max(payload.preview.max_elevation, payload.z_crest ?? payload.spill_elevation_m_ahd);
      const step = Math.max((max - min) / 1000, 0.000001);
      slider.min = String(min + step);
      slider.max = String(Math.max(max, min + step));
      slider.step = "any";
      const crest = payload.z_crest ?? payload.spill_elevation_m_ahd;
      slider.value = String(Math.max(crest, min + step));
      document.getElementById("dem-crest-value").textContent = Number(slider.value).toFixed(2);
      slider.disabled = resultsLocked;
      document.getElementById("dem-base-slider").disabled = resultsLocked;
    }

    function clearDemMapOverlay() {
      demOverlayRevision++;
      demGridMetadata = null;
      if (demMapOverlay) map.removeLayer(demMapOverlay);
      demMapOverlay = null;
      demMapOverlayFile = null;
      demMapOverlayPendingFile = null;
      document.getElementById("map-elevation-source").textContent =
        "Elevation source: DPIRD 2 m contours";
      document.getElementById("dem-map-status").textContent = "";
    }

    function setDemMapOpacity(value) {
      const opacity = Math.max(0, Math.min(100, Number(value))) / 100;
      document.getElementById("dem-map-opacity-value").textContent = `${Math.round(opacity * 100)}%`;
      if (demMapOverlay) demMapOverlay.setOpacity(opacity);
    }

    async function addDemMapOverlay(file, gridConfig) {
      if (!file || demMapOverlayFile === file || demMapOverlayPendingFile === file) return;
      const revision = demOverlayRevision;
      demMapOverlayPendingFile = file;
      const status = document.getElementById("dem-map-status");
      status.textContent = "Preparing georeferenced map overlay…";
      const form = new FormData();
      form.append("file", file);
      if (gridConfig) form.append("grid_config", JSON.stringify(gridConfig));
      try {
        const response = await fetch(apiUrl("/api/spatial/dem-overlay"), {
          method: "POST", headers: await authHeaders(), body: form,
        });
        const payload = await response.json();
        if (!response.ok) throw new Error(typeof payload.detail === "string"
          ? payload.detail : `DEM map overlay failed (HTTP ${response.status}).`);
        if (file !== demFile || revision !== demOverlayRevision) return;
        demGridMetadata = payload.grid_metadata;
        if (demMapOverlay) map.removeLayer(demMapOverlay);
        const bounds = L.latLngBounds(payload.bounds_wgs84);
        demMapOverlay = L.imageOverlay(payload.overlay_url, bounds, {
          opacity: Number(document.getElementById("dem-map-opacity").value) / 100,
          crossOrigin: true,
        }).addTo(map);
        demMapOverlayFile = file;
        map.fitBounds(bounds, { padding: [20, 20], maxZoom: 18 });
        const resolution = Number(payload.resolution_m);
        const resolutionLabel = Number.isFinite(resolution) ? `${resolution.toFixed(1)}m` : "unknown resolution";
        document.getElementById("map-elevation-source").textContent = `Elevation source: User DEM (${resolutionLabel})`;
        status.textContent =
          `Map overlay ready (${demGridMetadata?.name || payload.crs}, ${demGridMetadata?.datum || "datum unknown"}, scale ${demGridMetadata?.scale_factor ?? "not specified"}, ${resolutionLabel}). Elevation range ${payload.min_elev_mAHD.toFixed(2)}–${payload.max_elev_mAHD.toFixed(2)} m; source vertical datum is not inferred, so confirm it is mAHD before use. ${(demGridMetadata?.warnings || []).join(" ")}`;
      } catch (error) {
        if (file === demFile && revision === demOverlayRevision) status.textContent = error.message;
      } finally {
        if (revision === demOverlayRevision && demMapOverlayPendingFile === file) demMapOverlayPendingFile = null;
      }
    }

    async function extractSelectedDem() {
      invalidateDem();
      const revision = demRevision;
      const status = document.getElementById("dem-status");
      try {
        const file = document.getElementById("dem-file").files[0];
        if (!file) throw new Error("Choose a DEM file first.");
        if (!/\.(tif|tiff|asc)$/i.test(file.name)) throw new Error("Choose a .tif, .tiff, or .asc file.");
        if (file.size > 5 * 1024 * 1024) throw new Error("DEM exceeds the 5 MB limit.");
        const gridConfig = selectedDemGrid();
        addDemMapOverlay(file, gridConfig);
        const crest = document.getElementById("dem-crest").value.trim();
        const form = new FormData();
        form.append("file", file);
        if (gridConfig) form.append("grid_config", JSON.stringify(gridConfig));
        if (crest) form.append("crest_elevation_m_ahd", crest);
        form.append("base_slice_pct", document.getElementById("dem-base-slider").value);
        if (demSeed) {
          form.append("seed_row", String(demSeed.row));
          form.append("seed_col", String(demSeed.col));
        }
        status.textContent = "Extracting DEM…";
        const response = await fetch(apiUrl("/api/basin/extract-dem"), {
          method: "POST", headers: await authHeaders(), body: form,
        });
        const payload = await response.json();
        if (revision !== demRevision) return;
        if (!response.ok) {
          if (payload.detail?.preview) {
            demPreview = payload.detail.preview;
            updateDemControls(payload.detail);
            updateSceneFromInputs();
          }
          throw new Error(typeof payload.detail === "string" ? payload.detail
            : payload.detail?.message || `DEM extraction failed (HTTP ${response.status}).`);
        }
        demExtraction = payload;
        demPreview = payload.preview;
        const grid = payload.grid_metadata;
        if (grid) document.getElementById("dem-grid-status").textContent =
          `Grid: ${grid.name} | Datum: ${grid.datum} | Scale factor: ${grid.scale_factor ?? "not specified"}. ${(grid.warnings || []).join(" ")}`;
        showDemWarnings(payload.warnings || []);
        updateDemControls(payload);
        const summary = document.getElementById("dem-summary");
        summary.textContent =
          `Zmin ${payload.z_min.toFixed(2)} m AHD | Crest ${payload.z_crest.toFixed(2)} m AHD | ` +
          `Zeff ${payload.z_eff.toFixed(2)} m AHD | Max depth ${(payload.z_crest - payload.z_min).toFixed(2)} m | Max volume ${payload.max_volume_m3.toFixed(2)} m³ | ` +
          `Equivalent ${payload.length_eq_m.toFixed(2)} × ${payload.width_eq_m.toFixed(2)} m | r ${payload.aspect_ratio.toFixed(3)} | θ ${payload.orientation_deg.toFixed(1)}°`;
        status.textContent = payload.z_crest > payload.spill_elevation_m_ahd
          ? `Warning: crest exceeds the connected spill elevation (${payload.spill_elevation_m_ahd.toFixed(2)} m AHD); external terrain may be included.`
          : "DEM extracted.";
        refreshStagePreview();
      } catch (e) {
        if (revision === demRevision) status.textContent = e.message;
      }
    }

    function importStageCsv() {
      try {
        const lines = document.getElementById("stage-csv").value.trim().split(/\r?\n/);
        if (/elevation/i.test(lines[0])) lines.shift();
        if (lines.length < 2 || lines.length > 1000) throw new Error("CSV must contain 2 to 1000 data rows.");
        const rows = lines.map((line, i) => {
          const columns = line.split(",").map(value => value.trim());
          if (columns.length < 2 || columns.length > 3 || !columns[0] || !columns[1] ||
              columns.some(value => value !== "" && !Number.isFinite(Number(value))))
            throw new Error(`Invalid CSV row ${i + 1}; expected elevation, area, optional volume.`);
          return [columns[0], columns[1], columns[2] || ""];
        });
        document.getElementById("stage-storage-rows").replaceChildren();
        rows.forEach(row => addStageRow(row, false));
        refreshStagePreview();
      } catch (e) {
        document.getElementById("stage-storage-error").textContent = e.message;
      }
    }

    async function uploadStageCsv(input) {
      const file = input.files[0];
      if (!file) return;
      try {
        if (file.size > 1024 * 1024) throw new Error("CSV exceeds the 1 MB limit.");
        document.getElementById("stage-csv").value = await file.text();
        importStageCsv();
      } catch (e) {
        document.getElementById("stage-storage-error").textContent = e.message;
      } finally {
        input.value = "";
      }
    }

    document.addEventListener("DOMContentLoaded", () => {
      addStageRow(["10", "10", "0"]);
      addStageRow(["11", "20", ""]);
      addStageRow(["12", "30", ""]);
    });
    // ── Hydraulic structures management ────────────────────────────────
    // The structures are stored in a global array; each is a plain object
    // matching the HydraulicStructureIn schema. The 3D scene reads them via
    // window._getBasimStructures.
    let basimStructures = [];
    window._getBasimStructures = function() { return basimStructures; };

    function toggleStructuresUI() {
      const enabled = document.getElementById("inp-structures-enabled").checked;
      document.getElementById("structures-config").style.display = enabled ? "" : "none";
      if (typeof updateSceneFromInputs === "function") updateSceneFromInputs();
    }

    function toggleUpstreamUI() {
      const enabled = document.getElementById("inp-upstream-enabled")?.checked;
      const config = document.getElementById("upstream-config");
      if (config) config.style.display = enabled ? "" : "none";
      if (typeof updateSceneFromInputs === "function") updateSceneFromInputs();
    }

    function optionalNumber(id) {
      const el = document.getElementById(id);
      if (!el || el.value === "") return null;
      const value = parseFloat(el.value);
      return Number.isFinite(value) ? value : null;
    }

    function getUpstreamForRequest() {
      const enabled = document.getElementById("inp-upstream-enabled");
      if (!enabled || !enabled.checked) return null;
      const pitInvert = optionalNumber("inp-upstream-pit-invert");
      const grateLevel = optionalNumber("inp-upstream-grate-level");
      const upstreamInvert = optionalNumber("inp-upstream-pipe-up-invert");
      const downstreamInvert = optionalNumber("inp-upstream-pipe-down-invert");
      const crest = optionalNumber("inp-upstream-weir-crest");
      if (![pitInvert, grateLevel, upstreamInvert, downstreamInvert, crest].every(Number.isFinite)) {
        alert("Complete all required upstream hydraulic structure levels before running.");
        throw new Error("Incomplete upstream hydraulic structure");
      }
      return {
        enabled: true,
        pit: {
          invert_level_m_ahd: pitInvert,
          grate_level_m_ahd: grateLevel,
          inlet_count: parseInt(document.getElementById("inp-upstream-inlet-count").value, 10) || 1,
          grate_type: document.getElementById("inp-upstream-grate-type").value,
          junction_loss_coefficient: optionalNumber("inp-upstream-ku"),
          sag_area_m2: parseFloat(document.getElementById("inp-upstream-sag-area").value) || 0,
          storage_mode: document.getElementById("inp-upstream-storage-mode").value,
        },
        pipe: {
          diameter_mm: parseFloat(document.getElementById("inp-upstream-pipe-diameter").value),
          length_m: parseFloat(document.getElementById("inp-upstream-pipe-length").value),
          upstream_invert_m_ahd: upstreamInvert,
          downstream_invert_m_ahd: downstreamInvert,
          roughness_model: document.getElementById("inp-upstream-roughness-model").value,
          manning_n: parseFloat(document.getElementById("inp-upstream-manning-n").value),
          colebrook_ks_mm: parseFloat(document.getElementById("inp-upstream-ks").value),
          allow_reverse_flow: !!document.getElementById("inp-upstream-reverse").checked,
        },
        headwall: {
          configuration: document.getElementById("inp-upstream-headwall").value,
          entrance_loss_coefficient: optionalNumber("inp-upstream-ke"),
          exit_loss_coefficient: optionalNumber("inp-upstream-ko"),
        },
        overflow_weir: {
          crest_level_m_ahd: crest,
          discharge_coefficient: parseFloat(document.getElementById("inp-upstream-cd").value),
          reference_top_width_m: parseFloat(document.getElementById("inp-upstream-weir-width").value),
          reference_depth_m: parseFloat(document.getElementById("inp-upstream-weir-href").value),
          submergence_model: "villemonte",
        },
      };
    }

    function addStructure() {
      const typeSelect = document.getElementById("inp-structure-type");
      const type = typeSelect.value;
      let geometry = null;
      if (document.getElementById("inp-geometry-mode").value !== "trapezoidal") {
        try { geometry = activeStageGeometry(); }
        catch (e) { alert(e.message); return; }
      }
      const invertAHD = geometry ? geometry.invert : (parseFloat(document.getElementById("inp-surface-lvl").value) || 10.0);
      const maxDepth = geometry ? geometry.crest - geometry.invert : (parseFloat(document.getElementById("inp-basin-depth").value) || 1.2);
      const surfaceAHD = invertAHD + maxDepth;

      let struct = { type: type, name: type.charAt(0).toUpperCase() + type.slice(1) + " " + (basimStructures.length + 1) };
      if (type === "weir") {
        struct.weir_crest_level_m_ahd = surfaceAHD - 0.2;
        struct.weir_length_m = 2.0;
        struct.weir_lining = "concrete";
      } else if (type === "culvert") {
        struct.culvert_material = "RCP";
        struct.culvert_diameter_mm = 450;
        struct.culvert_invert_level_m_ahd = invertAHD + 0.1;
        struct.culvert_length_m = 10.0;
        struct.culvert_slope = 0.01;
        struct.culvert_count = 1;
      } else if (type === "grated_pit") {
        struct.pit_inlet_level_m_ahd = surfaceAHD - 0.3;
        struct.pit_length_m = 0.6;
        struct.pit_width_m = 0.6;
        struct.pit_opening_ratio = 0.5;
      }
      basimStructures.push(struct);
      renderStructuresList();
      if (typeof updateSceneFromInputs === "function") updateSceneFromInputs();
    }

    function removeStructure(idx) {
      basimStructures.splice(idx, 1);
      renderStructuresList();
      if (typeof updateSceneFromInputs === "function") updateSceneFromInputs();
    }

    function updateStructureField(idx, field, value) {
      if (!basimStructures[idx]) return;
      const numFields = [
        "weir_crest_level_m_ahd", "weir_length_m",
        "culvert_diameter_mm", "culvert_invert_level_m_ahd", "culvert_length_m", "culvert_slope", "culvert_count",
        "culvert_width_mm", "culvert_height_mm",
        "pit_inlet_level_m_ahd", "pit_length_m", "pit_width_m", "pit_opening_ratio",
      ];
      basimStructures[idx][field] = numFields.includes(field) ? parseFloat(value) : value;
      if (typeof updateSceneFromInputs === "function") updateSceneFromInputs();
    }

    function renderStructuresList() {
      const container = document.getElementById("structures-list");
      if (!container) return;
      if (basimStructures.length === 0) {
        container.innerHTML = '<p style="font-size:.75rem;color:var(--muted);margin-top:.4rem">No structures added yet.</p>';
        return;
      }
      let html = "";
      basimStructures.forEach((s, i) => {
        let fields = "";
        if (s.type === "weir") {
          fields = `
            <div class="row"><div class="field"><label>Crest Level (m AHD)</label><input type="number" value="${s.weir_crest_level_m_ahd||''}" step="0.1" onchange="updateStructureField(${i},'weir_crest_level_m_ahd',this.value)"/></div>
            <div class="field"><label>Length (m)</label><input type="number" value="${s.weir_length_m||''}" step="0.1" min="0.1" onchange="updateStructureField(${i},'weir_length_m',this.value)"/></div>
            <div class="field"><label>Lining</label><select onchange="updateStructureField(${i},'weir_lining',this.value)"><option value="bare_earth"${s.weir_lining==='bare_earth'?' selected':''}>Bare Earth</option><option value="concrete"${s.weir_lining==='concrete'?' selected':''}>Concrete</option><option value="rock_lined"${s.weir_lining==='rock_lined'?' selected':''}>Rock Lined</option></select></div></div>`;
        } else if (s.type === "culvert") {
          const isRCBC = s.culvert_material === 'RCBC';
          fields = `
            <div class="row"><div class="field"><label>Material</label><select onchange="updateStructureField(${i},'culvert_material',this.value)"><option value="RCP"${s.culvert_material==='RCP'?' selected':''}>RCP</option><option value="PVC"${s.culvert_material==='PVC'?' selected':''}>PVC</option><option value="CSP"${s.culvert_material==='CSP'?' selected':''}>CSP</option><option value="RCBC"${s.culvert_material==='RCBC'?' selected':''}>RCBC</option></select></div>
            <div class="field" style="${isRCBC?'':'display:none'}"><label>Width (mm)</label><input type="number" value="${s.culvert_width_mm||600}" step="50" onchange="updateStructureField(${i},'culvert_width_mm',this.value)"/></div>
            <div class="field" style="${isRCBC?'':'display:none'}"><label>Height (mm)</label><input type="number" value="${s.culvert_height_mm||450}" step="50" onchange="updateStructureField(${i},'culvert_height_mm',this.value)"/></div>
            <div class="field" style="${isRCBC?'display:none':''}"><label>Diameter (mm)</label><input type="number" value="${s.culvert_diameter_mm||450}" step="25" onchange="updateStructureField(${i},'culvert_diameter_mm',this.value)"/></div>
            <div class="field"><label>Invert (m AHD)</label><input type="number" value="${s.culvert_invert_level_m_ahd||''}" step="0.1" onchange="updateStructureField(${i},'culvert_invert_level_m_ahd',this.value)"/></div></div>
            <div class="row"><div class="field"><label>Length (m)</label><input type="number" value="${s.culvert_length_m||10}" step="0.5" min="1" onchange="updateStructureField(${i},'culvert_length_m',this.value)"/></div>
            <div class="field"><label>Slope (m/m)</label><input type="number" value="${s.culvert_slope||0}" step="0.001" min="0" onchange="updateStructureField(${i},'culvert_slope',this.value)"/></div>
            <div class="field"><label>Barrels</label><input type="number" value="${s.culvert_count||1}" step="1" min="1" onchange="updateStructureField(${i},'culvert_count',this.value)"/></div></div>`;
        } else if (s.type === "grated_pit") {
          fields = `
            <div class="row"><div class="field"><label>Inlet Level (m AHD)</label><input type="number" value="${s.pit_inlet_level_m_ahd||''}" step="0.1" onchange="updateStructureField(${i},'pit_inlet_level_m_ahd',this.value)"/></div>
            <div class="field"><label>Length (m)</label><input type="number" value="${s.pit_length_m||0.6}" step="0.1" min="0.1" onchange="updateStructureField(${i},'pit_length_m',this.value)"/></div>
            <div class="field"><label>Width (m)</label><input type="number" value="${s.pit_width_m||0.6}" step="0.1" min="0.1" onchange="updateStructureField(${i},'pit_width_m',this.value)"/></div></div>
            <div class="row"><div class="field"><label>Opening Ratio (0-1)</label><input type="number" value="${s.pit_opening_ratio||0.5}" step="0.05" min="0.01" max="1" onchange="updateStructureField(${i},'pit_opening_ratio',this.value)"/></div></div>`;
        }
        html += `<div style="border:1px solid #e2e8f0;border-radius:6px;padding:.6rem;margin-bottom:.5rem">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:.4rem">
            <strong style="font-size:.82rem">${s.name}</strong>
            <button class="btn btn-outline btn-sm" style="color:#ef4444;border-color:#fca5a5" onclick="removeStructure(${i})">Remove</button>
          </div>${fields}</div>`;
      });
      container.innerHTML = html;
    }

    function getStructuresForRequest() {
      const enabled = document.getElementById("inp-structures-enabled");
      if (!enabled || !enabled.checked) return [];
      return basimStructures.map(s => ({ ...s }));
    }

    function updateResultTabLabels(type) {
      // Hardcoded to basin in HTML
    }

    function setBasinAdvancedInputEnabled(isEnabled) {
      const ids = ["inp-basin-deficit", "inp-basin-suction", "inp-basin-specific-yield"];
      ids.forEach((id) => {
        const el = document.getElementById(id);
        if (el) el.disabled = !isEnabled;
      });
    }

    function updateBasinCloggedInputs() {
      const useClogged = document.getElementById("inp-basin-use-clogged");
      const kInput = document.getElementById("inp-basin-clogged-k");
      const zInput = document.getElementById("inp-basin-clogged-thickness");
      if (!useClogged || !kInput || !zInput) return;
      const enabled = !!useClogged.checked;
      const side = document.getElementById("inp-basin-side-infil").checked;
      const mode = document.getElementById("inp-clogging-mode");
      const separate = enabled && side && mode.value === "separate";
      document.getElementById("basin-clogging-settings").style.display = enabled ? "" : "none";
      document.getElementById("basin-clogging-mode-field").style.display = side ? "" : "none";
      document.getElementById("basin-batter-clogging").style.display = separate ? "" : "none";
      kInput.disabled = resultsLocked || !enabled;
      zInput.disabled = resultsLocked || !enabled;
      mode.disabled = resultsLocked || !enabled || !side;
      document.getElementById("inp-batter-clogged-k").disabled = resultsLocked || !separate;
      document.getElementById("inp-batter-clogged-thickness").disabled = resultsLocked || !separate;
    }

    function applyBasinSoilDefaults(profileName) {
      const defaults = BASIN_SOIL_DEFAULTS[profileName] || BASIN_SOIL_DEFAULTS["Sand"];
      const profileFromApi = basinSoilProfiles[profileName] || null;

      const deficitInput = document.getElementById("inp-basin-deficit");
      const suctionInput = document.getElementById("inp-basin-suction");
      const specificYieldInput = document.getElementById("inp-basin-specific-yield");

      if (deficitInput) deficitInput.value = String(defaults.deficit);
      if (suctionInput) suctionInput.value = String(defaults.suction);
      if (specificYieldInput) {
        const sy = profileFromApi && Number.isFinite(profileFromApi.specific_yield)
          ? profileFromApi.specific_yield
          : defaults.specificYield;
        specificYieldInput.value = String(sy);
      }
    }

    function updateBasinAdvancedMode() {
      const modeSelect = document.getElementById("inp-basin-param-mode");
      const profileSelect = document.getElementById("inp-basin-soil-profile");
      const note = document.getElementById("basin-default-note");
      if (!modeSelect || !profileSelect) return;

      const isCustom = modeSelect.value === "custom";
      setBasinAdvancedInputEnabled(isCustom);

      if (note) {
        note.textContent = isCustom
          ? "Custom mode enabled. Enter project-specific Green-Ampt/Hantush values below."
          : "Using soil-type defaults. Switch to \"Specify custom values\" to edit manually.";
      }

      if (!isCustom) {
        applyBasinSoilDefaults(profileSelect.value);
      }
    }

    async function loadBasinSoilProfiles() {
      const profileSelect = document.getElementById("inp-basin-soil-profile");
      if (!profileSelect) return;

      const previousValue = profileSelect.value || "Sand";
      try {
        const resp = await fetch(apiUrl("/api/soil-profiles"), {
          headers: await authHeaders(),
        });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const profiles = await resp.json();
        basinSoilProfiles = {};

        if (Array.isArray(profiles) && profiles.length > 0) {
          profileSelect.innerHTML = "";
          profiles.forEach((p) => {
            basinSoilProfiles[p.name] = p;
            const option = document.createElement("option");
            option.value = p.name;
            option.textContent = p.name;
            profileSelect.appendChild(option);
          });
        }
      } catch (err) {
        console.warn("Failed to load basin soil profile defaults", err);
      }

      const optionValues = Array.from(profileSelect.options).map((opt) => opt.value);
      profileSelect.value = optionValues.includes(previousValue) ? previousValue : (optionValues[0] || "Sand");
      updateBasinAdvancedMode();
    }

    // ── Map setup ───────────────────────────────────────────────────────────
    const map = L.map("map").setView([-31.9505, 115.8605], 11);
    const aerialLayer = L.tileLayer(
      "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
      {
        maxZoom: 19,
        attribution: "Tiles © Esri — Source: Esri, Maxar, Earthstar Geographics, and the GIS User Community.",
      },
    ).addTo(map);
    const streetLayer = L.tileLayer(
      "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png",
      { maxZoom: 19, attribution: "&copy; OpenStreetMap contributors" },
    );

    // Soil Landscape Mapping - Best Available (DPIRD-027), served via SLIP WMS.
    // https://catalogue.data.wa.gov.au/dataset/soil-landscape-mapping-best-available
    const soilLandscapeWmsUrl =
      "https://public-services.slip.wa.gov.au/public/services/SLIP_Public_Services/Soil_Landscape/MapServer/WMSServer";
    const soilLandscapeLayer = L.tileLayer.wms(
      soilLandscapeWmsUrl,
      {
        layers: "16",
        format: "image/png",
        transparent: true,
        version: "1.3.0",
        opacity: 0.65,
        attribution: "DPIRD Best Available soil-landscape mapping (DPIRD-027) &copy; State of Western Australia (DPIRD), CC BY 4.0",
      },
    );

    const DPIRD_QUERY_URL =
      "https://public-services.slip.wa.gov.au/public/rest/services/SLIP_Public_Services/Terrain/MapServer/0/query";
    const contourLayer = L.geoJSON(null, {
      style: { color: "#a77a45", weight: 1.2, opacity: 0.78 },
      attribution: "DPIRD 2 Metre Contours &copy; State of Western Australia (DPIRD), CC BY 4.0",
      onEachFeature: (feature, layer) => {
        const elevation = feature.properties && feature.properties.elevation_m;
        if (Number.isFinite(Number(elevation))) {
          layer.bindTooltip(`${Number(elevation).toFixed(0)} mAHD`, {
            sticky: true, direction: "center", className: "contour-elevation-label",
          });
        }
      },
    });
    const DWER_WMS_URL =
      "https://public-services.slip.wa.gov.au/public/services/SLIP_Public_Services/Environment/MapServer/WMSServer";
    // WMS layer names differ from the ArcGIS REST layer IDs; 46 is DWER-100 contours.
    const groundwaterContoursLayer = L.tileLayer.wms(DWER_WMS_URL, {
      layers: "46",
      format: "image/png",
      transparent: true,
      version: "1.3.0",
      opacity: 0.9,
      attribution: "Gnangara–Jandakot 2019 max water-table contours (DWER-100) &copy; State of Western Australia (DWER); DWER Active Acceptance Licence applies",
    });
    const groundwaterRasterLayer = L.tileLayer.wms(DWER_WMS_URL, {
      layers: "44",
      format: "image/png",
      transparent: true,
      version: "1.3.0",
      opacity: 0.62,
      attribution: "Gnangara–Jandakot 2019 max water-table raster (DWER-102) &copy; State of Western Australia (DWER), CC BY 4.0",
    });
    const baseLayers = {
      "Aerial — Esri World Imagery": aerialLayer,
      "Street — OpenStreetMap": streetLayer,
    };
    const overlayLayers = {
      "DPIRD 2 m contours (zoom 14+)": contourLayer,
      "DWER 2019 max water-table contours (1 m, DWER-100)": groundwaterContoursLayer,
      "DWER 2019 max water-table raster (DWER-102)": groundwaterRasterLayer,
      "DPIRD Best Available soil-landscape (DPIRD-027)": soilLandscapeLayer,
    };
    L.control.layers(baseLayers, overlayLayers, { collapsed: true }).addTo(map);
    let groundwaterContoursVisible = false;
    let groundwaterIdentifyRequest = null;
    let groundwaterIdentifyRequestId = 0;
    map.on("overlayadd", event => {
      if (event.layer === groundwaterContoursLayer) groundwaterContoursVisible = true;
    });
    map.on("overlayremove", event => {
      if (event.layer === groundwaterContoursLayer) {
        groundwaterContoursVisible = false;
        if (groundwaterIdentifyRequest) groundwaterIdentifyRequest.abort();
      }
    });
    async function showGroundwaterContourValue(latlng) {
      if (groundwaterIdentifyRequest) groundwaterIdentifyRequest.abort();
      const requestId = ++groundwaterIdentifyRequestId;
      groundwaterIdentifyRequest = new AbortController();
      const bounds = map.getBounds();
      const northwest = map.options.crs.project(L.latLng(bounds.getNorth(), bounds.getWest()));
      const southeast = map.options.crs.project(L.latLng(bounds.getSouth(), bounds.getEast()));
      const size = map.getSize();
      const clickPoint = map.latLngToContainerPoint(latlng);
      const width = Math.max(1, Math.round(size.x));
      const height = Math.max(1, Math.round(size.y));
      const params = new URLSearchParams({
        SERVICE: "WMS",
        REQUEST: "GetFeatureInfo",
        VERSION: "1.3.0",
        LAYERS: "46",
        QUERY_LAYERS: "46",
        STYLES: "",
        CRS: "EPSG:3857",
        BBOX: `${northwest.x},${southeast.y},${southeast.x},${northwest.y}`,
        WIDTH: String(width),
        HEIGHT: String(height),
        I: String(Math.min(width - 1, Math.max(0, Math.floor(clickPoint.x)))),
        J: String(Math.min(height - 1, Math.max(0, Math.floor(clickPoint.y)))),
        INFO_FORMAT: "application/geo+json",
        FEATURE_COUNT: "1",
      });

      try {
        const response = await fetch(`${DWER_WMS_URL}?${params}`, {
          signal: groundwaterIdentifyRequest.signal,
        });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const data = await response.json();
        if (requestId !== groundwaterIdentifyRequestId) return;
        const feature = Array.isArray(data.features) ? data.features[0] : null;
        const value = feature && feature.properties && feature.properties.contour;
        const content = value != null && Number.isFinite(Number(value))
          ? `2019 max water-table contour: ${Number(value).toFixed(0)} m AHD`
          : "No contour at this point. Click directly on a contour line.";
        L.popup({ closeButton: true, autoClose: true })
          .setLatLng(latlng)
          .setContent(content)
          .openOn(map);
      } catch (error) {
        if (error.name !== "AbortError" && requestId === groundwaterIdentifyRequestId) {
          console.warn("Unable to identify DWER water-table contour", error);
          L.popup({ closeButton: true, autoClose: true })
            .setLatLng(latlng)
            .setContent("Unable to retrieve the contour value. Please try again.")
            .openOn(map);
        }
      } finally {
        if (requestId === groundwaterIdentifyRequestId) groundwaterIdentifyRequest = null;
      }
    }
    map.on("click", event => {
      if (groundwaterContoursVisible) showGroundwaterContourValue(event.latlng);
    });
    const ElevationSourceControl = L.Control.extend({
      options: { position: "bottomleft" },
      onAdd: function () {
        const container = L.DomUtil.create("div", "leaflet-control map-source-control");
        container.textContent = "Elevation source: DPIRD 2 m contours";
        container.id = "map-elevation-source";
        return container;
      },
    });
    map.addControl(new ElevationSourceControl());

    let contourRequest = null;
    let contourRequestId = 0;
    let contourRefreshTimer = null;
    let contoursVisible = false;
    async function refreshDpirdContours() {
      if (!contoursVisible || map.getZoom() < 14) {
        if (contourRequest) contourRequest.abort();
        contourRequestId += 1;
        contourLayer.clearLayers();
        return;
      }
      if (contourRequest) contourRequest.abort();
      contourRequest = new AbortController();
      const requestId = ++contourRequestId;
      const bounds = map.getBounds();
      const params = new URLSearchParams({
        where: "1=1",
        geometry: `${bounds.getWest()},${bounds.getSouth()},${bounds.getEast()},${bounds.getNorth()}`,
        geometryType: "esriGeometryEnvelope", inSR: "4326", outSR: "4326",
        outFields: "elevation_m", returnGeometry: "true", resultRecordCount: "2000",
        f: "geojson",
      });
      try {
        const response = await fetch(`${DPIRD_QUERY_URL}?${params}`, { signal: contourRequest.signal });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const data = await response.json();
        if (requestId !== contourRequestId) return;
        contourLayer.clearLayers();
        contourLayer.addData(data);
      } catch (error) {
        if (error.name !== "AbortError") console.warn("Unable to load DPIRD contours", error);
      }
    }
    function scheduleDpirdContours() {
      clearTimeout(contourRefreshTimer);
      contourRefreshTimer = setTimeout(refreshDpirdContours, 220);
    }
    map.on("overlayadd", event => {
      if (event.layer === contourLayer) {
        contoursVisible = true;
        scheduleDpirdContours();
      }
    });
    map.on("overlayremove", event => {
      if (event.layer === contourLayer) {
        contoursVisible = false;
        contourLayer.clearLayers();
        if (contourRequest) contourRequest.abort();
      }
    });
    map.on("moveend zoomend", scheduleDpirdContours);

    let soilInfoRequest = null;
    let soilInfoRequestId = 0;
    const soilLandscapeOutput = document.getElementById("site-soil-landscape");
    const soilLandscapeDetail = document.getElementById("site-soil-landscape-detail");

    async function updateSiteSoilLandscape(latlng) {
      const requestId = ++soilInfoRequestId;
      if (soilInfoRequest) soilInfoRequest.abort();
      soilLandscapeOutput.textContent = "Checking selected location…";
      soilLandscapeDetail.textContent = "";
      soilInfoRequest = new AbortController();

      try {
        const params = new URLSearchParams({
          lat: String(latlng.lat),
          lng: String(latlng.lng),
        });
        const response = await fetch(apiUrl(`/api/soil-landscape?${params}`), {
          headers: await authHeaders(),
          signal: soilInfoRequest.signal,
        });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const data = await response.json();
        if (requestId !== soilInfoRequestId) return;

        const unit = data.soil_landscape;
        if (!unit) {
          soilLandscapeOutput.textContent = "No DPIRD soil-landscape unit mapped at this location.";
          soilLandscapeDetail.textContent = "";
        } else {
          soilLandscapeOutput.textContent = unit.unit_description || unit.unit_name || "Soil landscape mapped.";
          soilLandscapeDetail.textContent = [
            [unit.unit_name, unit.unit_symbol].filter(Boolean).join(" — "),
            unit.mapping_project && `Survey: ${unit.mapping_project}`,
            unit.mapping_reliability && `Reliability: ${unit.mapping_reliability}`,
          ].filter(Boolean).join("\n");
        }
      } catch (err) {
        if (err.name !== "AbortError" && requestId === soilInfoRequestId) {
          soilLandscapeOutput.textContent = "Unable to retrieve soil landscape. Click the map to try again.";
          soilLandscapeDetail.textContent = "";
          console.warn("Failed to load DPIRD soil-landscape data for selected location", err);
        }
      } finally {
        if (requestId === soilInfoRequestId) soilInfoRequest = null;
      }
    }

    let marker = L.marker([-31.9505, 115.8605], { draggable: true }).addTo(map);

    marker.on("dragend", () => {
      if (resultsLocked) { marker.setLatLng([parseFloat(document.getElementById("inp-lat").value), parseFloat(document.getElementById("inp-lng").value)]); return; }
      const { lat, lng } = marker.getLatLng();
      document.getElementById("inp-lat").value = lat.toFixed(5);
      document.getElementById("inp-lng").value = lng.toFixed(5);
      updateSiteSoilLandscape(marker.getLatLng());
      updateLgaWarning();
    });

    map.on("click", (e) => {
      if (resultsLocked) return;
      marker.setLatLng(e.latlng);
      document.getElementById("inp-lat").value = e.latlng.lat.toFixed(5);
      document.getElementById("inp-lng").value = e.latlng.lng.toFixed(5);
      updateSiteSoilLandscape(e.latlng);
      updateLgaWarning();
    });

    document.getElementById("inp-basin-soil-profile").addEventListener("change", () => {
      const mode = document.getElementById("inp-basin-param-mode").value;
      if (mode !== "custom") {
        applyBasinSoilDefaults(document.getElementById("inp-basin-soil-profile").value);
      }
    });
    document.getElementById("inp-basin-param-mode").addEventListener("change", updateBasinAdvancedMode);
    document.getElementById("inp-mound-rise-alpha").addEventListener("input", (event) => {
      document.getElementById("mound-rise-alpha-value").textContent = Number(event.target.value).toFixed(2);
    });
    ["inp-design-gwl", "inp-surface-lvl"].forEach(id =>
      document.getElementById(id).addEventListener("input", updateGroundwaterNotice));
    const useCloggedEl = document.getElementById("inp-basin-use-clogged");
    if (useCloggedEl) useCloggedEl.addEventListener("change", updateBasinCloggedInputs);

    loadBasinSoilProfiles();
    updateBasinAdvancedMode();
    updateBasinCloggedInputs();
    updateGroundwaterNotice();
    updateClimateControls();

    const climateScenarioEl = document.getElementById("inp-cc-scenario");
    if (climateScenarioEl) {
      climateScenarioEl.addEventListener("change", updateClimateControls);
    }

    // Sync manual coord input → map
    ["inp-lat", "inp-lng"].forEach((id) => {
      document.getElementById(id).addEventListener("change", () => {
        const lat = parseFloat(document.getElementById("inp-lat").value);
        const lng = parseFloat(document.getElementById("inp-lng").value);
        if (!isNaN(lat) && !isNaN(lng)) {
          marker.setLatLng([lat, lng]);
          map.setView([lat, lng], map.getZoom(), { animate: false });
          updateSiteSoilLandscape(L.latLng(lat, lng));
          updateLgaWarning();
        }
      });
    });
    updateSiteSoilLandscape(marker.getLatLng());

    // ── Catchment management ────────────────────────────────────────────────
    var catchments = [
      {
        name: "Roof",
        area_ha: 0.05,
        slope: 0.01,
        paved_fraction: 0.95,
        supplementary_fraction: 0.0,
        grassed_fraction: 0.05,
        soil_type: 2,
        amc: 2,
        paved_additional_time_minutes: 0,
        supplementary_additional_time_minutes: 0,
        grassed_additional_time_minutes: 0,
        paved_flow_path_length_m: 15,
        supplementary_flow_path_length_m: 10,
        grassed_flow_path_length_m: 20,
        paved_flow_path_slope_pct: 1,
        supplementary_flow_path_slope_pct: 2,
        grassed_flow_path_slope_pct: 2,
        paved_n_star: 0.011,
        supplementary_n_star: 0.013,
        grassed_n_star: 0.25,
        paved_depression_storage_mm: 1.0,
        supplementary_depression_storage_mm: 1.0,
        grassed_depression_storage_mm: 5.0,
      },
    ];

    function renderCatchments() {
      const list = document.getElementById("catchments-list");
      list.innerHTML = "";
      catchments.forEach((c, i) => {
        const div = document.createElement("div");
        div.className = "catchment-entry";
        div.innerHTML = `
          ${catchments.length > 1 ? `<button class=\"remove-catch\" onclick=\"removeCatchment(${i})\">&times;</button>` : ""}
          <div class="row">
            <div class="field"><label>Name</label><input value="${c.name}" onchange="catchments[${i}].name=this.value" /></div>
            <div class="field"><label>Area (ha)</label><input type="number" value="${c.area_ha}" step="0.001" min="0.001" onchange="catchments[${i}].area_ha=+this.value" /></div>
          </div>
          <div class="row">
            <div class="field"><label>Slope</label><input type="number" value="${c.slope}" step="0.001" min="0.001" onchange="catchments[${i}].slope=+this.value" /></div>
          </div>
          <details style="margin-top:.3rem">
            <summary style="font-size:.78rem;cursor:pointer;color:var(--primary)">Surface fractions &amp; ILSAX parameters</summary>
            <div class="row" style="margin-top:.3rem">
              <div class="field"><label>Paved (DCIA)</label><input type="number" value="${c.paved_fraction}" step="0.05" min="0" max="1" onchange="catchments[${i}].paved_fraction=+this.value" /></div>
              <div class="field"><label>Supplementary</label><input type="number" value="${c.supplementary_fraction}" step="0.05" min="0" max="1" onchange="catchments[${i}].supplementary_fraction=+this.value" /></div>
              <div class="field"><label>Grassed</label><input type="number" value="${c.grassed_fraction}" step="0.05" min="0" max="1" onchange="catchments[${i}].grassed_fraction=+this.value" /></div>
            </div>
            <div class="row">
              <div class="field"><label>Soil type (1–4)</label>
                <select onchange="catchments[${i}].soil_type=+this.value">
                  <option value="1" ${c.soil_type==1?'selected':''}>1 — A (sandy)</option>
                  <option value="2" ${c.soil_type==2?'selected':''}>2 — B (sandy loam)</option>
                  <option value="3" ${c.soil_type==3?'selected':''}>3 — C (loam/clay)</option>
                  <option value="4" ${c.soil_type==4?'selected':''}>4 — D (clay)</option>
                </select>
              </div>
              <div class="field"><label>AMC (1–4)</label>
                <select onchange="catchments[${i}].amc=+this.value">
                  <option value="1" ${c.amc==1?'selected':''}>1 — Dry</option>
                  <option value="2" ${c.amc==2?'selected':''}>2 — Rather dry</option>
                  <option value="3" ${c.amc==3?'selected':''}>3 — Rather wet</option>
                  <option value="4" ${c.amc==4?'selected':''}>4 — Saturated</option>
                </select>
              </div>
            </div>
            <p style="font-size:.72rem;margin:.4rem 0 .2rem;color:#666;font-weight:600">Flow Path Parameters (Kinematic Wave)</p>
            <table style="width:100%;font-size:.72rem;border-collapse:collapse;margin-bottom:.3rem">
              <thead><tr style="text-align:left">
                <th style="padding:2px 4px"></th>
                <th style="padding:2px 4px">Paved</th>
                <th style="padding:2px 4px">Supplementary</th>
                <th style="padding:2px 4px">Grassed</th>
              </tr></thead>
              <tbody>
                <tr><td style="padding:2px 4px">Additional time (min)</td>
                  <td style="padding:2px"><input type="number" value="${c.paved_additional_time_minutes}" step="1" min="0" style="width:60px" onchange="catchments[${i}].paved_additional_time_minutes=+this.value" /></td>
                  <td style="padding:2px"><input type="number" value="${c.supplementary_additional_time_minutes}" step="1" min="0" style="width:60px" onchange="catchments[${i}].supplementary_additional_time_minutes=+this.value" /></td>
                  <td style="padding:2px"><input type="number" value="${c.grassed_additional_time_minutes}" step="1" min="0" style="width:60px" onchange="catchments[${i}].grassed_additional_time_minutes=+this.value" /></td>
                </tr>
                <tr><td style="padding:2px 4px">Flow path length (m)</td>
                  <td style="padding:2px"><input type="number" value="${c.paved_flow_path_length_m}" step="1" min="0" style="width:60px" onchange="catchments[${i}].paved_flow_path_length_m=+this.value" /></td>
                  <td style="padding:2px"><input type="number" value="${c.supplementary_flow_path_length_m}" step="1" min="0" style="width:60px" onchange="catchments[${i}].supplementary_flow_path_length_m=+this.value" /></td>
                  <td style="padding:2px"><input type="number" value="${c.grassed_flow_path_length_m}" step="1" min="0" style="width:60px" onchange="catchments[${i}].grassed_flow_path_length_m=+this.value" /></td>
                </tr>
                <tr><td style="padding:2px 4px">Flow path slope (%)</td>
                  <td style="padding:2px"><input type="number" value="${c.paved_flow_path_slope_pct}" step="0.5" min="0.01" style="width:60px" onchange="catchments[${i}].paved_flow_path_slope_pct=+this.value" /></td>
                  <td style="padding:2px"><input type="number" value="${c.supplementary_flow_path_slope_pct}" step="0.5" min="0.01" style="width:60px" onchange="catchments[${i}].supplementary_flow_path_slope_pct=+this.value" /></td>
                  <td style="padding:2px"><input type="number" value="${c.grassed_flow_path_slope_pct}" step="0.5" min="0.01" style="width:60px" onchange="catchments[${i}].grassed_flow_path_slope_pct=+this.value" /></td>
                </tr>
                <tr><td style="padding:2px 4px">Retardance n*</td>
                  <td style="padding:2px"><input type="number" value="${c.paved_n_star}" step="0.001" min="0.001" style="width:60px" onchange="catchments[${i}].paved_n_star=+this.value" /></td>
                  <td style="padding:2px"><input type="number" value="${c.supplementary_n_star}" step="0.001" min="0.001" style="width:60px" onchange="catchments[${i}].supplementary_n_star=+this.value" /></td>
                  <td style="padding:2px"><input type="number" value="${c.grassed_n_star}" step="0.001" min="0.001" style="width:60px" onchange="catchments[${i}].grassed_n_star=+this.value" /></td>
                </tr>
              </tbody>
            </table>
            <div class="row">
              <div class="field"><label>Paved DS (mm)</label><input type="number" value="${c.paved_depression_storage_mm}" step="0.5" min="0" onchange="catchments[${i}].paved_depression_storage_mm=+this.value" /></div>
              <div class="field"><label>Supp. DS (mm)</label><input type="number" value="${c.supplementary_depression_storage_mm}" step="0.5" min="0" onchange="catchments[${i}].supplementary_depression_storage_mm=+this.value" /></div>
              <div class="field"><label>Grass DS (mm)</label><input type="number" value="${c.grassed_depression_storage_mm}" step="0.5" min="0" onchange="catchments[${i}].grassed_depression_storage_mm=+this.value" /></div>
            </div>
          </details>
        `;
        list.appendChild(div);
      });
    }

    function addCatchment() {
      catchments.push({
        name: `Catchment ${catchments.length + 1}`,
        area_ha: 0.02,
        slope: 0.015,
        paved_fraction: 0.50,
        supplementary_fraction: 0.10,
        grassed_fraction: 0.40,
        soil_type: 2,
        amc: 2,
        paved_additional_time_minutes: 0,
        supplementary_additional_time_minutes: 0,
        grassed_additional_time_minutes: 0,
        paved_flow_path_length_m: 15,
        supplementary_flow_path_length_m: 10,
        grassed_flow_path_length_m: 20,
        paved_flow_path_slope_pct: 1,
        supplementary_flow_path_slope_pct: 2,
        grassed_flow_path_slope_pct: 2,
        paved_n_star: 0.011,
        supplementary_n_star: 0.013,
        grassed_n_star: 0.25,
        paved_depression_storage_mm: 1.0,
        supplementary_depression_storage_mm: 1.0,
        grassed_depression_storage_mm: 5.0,
      });
      renderCatchments();
    }

    function removeCatchment(i) {
      catchments.splice(i, 1);
      renderCatchments();
    }

    renderCatchments();

// ── Tabs ────────────────────────────────────────────────────────────────
document.querySelectorAll(".tab-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
    btn.classList.add("active");
    document.getElementById(btn.dataset.tab).classList.add("active");
  });
});

// ── Chart instances (for cleanup) ───────────────────────────────────────
let chartInstances = [];

function destroyCharts() {
  chartInstances.forEach((c) => c.destroy());
  chartInstances = [];
}

// ── Palette ─────────────────────────────────────────────────────────────
const COLORS = [
  "#1a6b4f", "#f59e0b", "#3b82f6", "#ef4444", "#8b5cf6",
  "#ec4899", "#14b8a6", "#f97316", "#6366f1", "#84cc16",
];

// ── Standard ARR durations (minutes) ────────────────────────────────────
const STANDARD_DURATIONS = [
  10, 15, 20, 25, 30, 45,
  60, 90, 120, 180,
  270, 360, 540, 720, 1080, 1440, 1800,
  2160, 2880, 4320, 5760, 7200, 8640, 10080,
];
const DURATION_LABELS = {
  1:"1 min",2:"2 min",3:"3 min",4:"4 min",5:"5 min",10:"10 min",15:"15 min",
  20:"20 min",25:"25 min",30:"30 min",45:"45 min",60:"1 hr",90:"1.5 hr",
  120:"2 hr",180:"3 hr",270:"4.5 hr",360:"6 hr",540:"9 hr",720:"12 hr",
  1080:"18 hr",1440:"24 hr",1800:"30 hr",2160:"36 hr",2880:"48 hr",
  4320:"72 hr",5760:"96 hr",7200:"120 hr",8640:"144 hr",10080:"168 hr",
};
const DEFAULT_CHECKED = new Set([30, 60]);

function getClimateSelection() {
  const scenarioEl = document.getElementById("inp-cc-scenario");
  const epochEl = document.getElementById("inp-cc-epoch");
  const scenario = scenarioEl ? scenarioEl.value : "Historical";
  const isHistorical = !scenario || scenario === "Historical";
  const epochVal = epochEl ? parseInt(epochEl.value, 10) : NaN;
  return {
    scenario: isHistorical ? null : scenario,
    epoch: isHistorical || Number.isNaN(epochVal) ? null : epochVal,
  };
}

function updateClimateControls() {
  const scenarioEl = document.getElementById("inp-cc-scenario");
  const epochField = document.getElementById("cc-epoch-field");
  const info = document.getElementById("cc-info");
  if (!scenarioEl || !epochField || !info) return;

  const scenario = scenarioEl.value;
  const isHistorical = !scenario || scenario === "Historical";
  epochField.style.display = isHistorical ? "none" : "";
  info.innerHTML = isHistorical
    ? "<em>(i) Historical - only to be used for historical assessments</em>"
    : "<em>(i) ARR climate change factors are applied for the selected SSP and planning horizon year.</em>";
}

function renderDurationGrid() {
  const grid = document.getElementById("duration-grid");
  grid.innerHTML = "";
  STANDARD_DURATIONS.forEach((d) => {
    const lbl = document.createElement("label");
    lbl.className = "dur-check";
    lbl.innerHTML = `<input type="checkbox" value="${d}" ${DEFAULT_CHECKED.has(d)?"checked":""}><span>${DURATION_LABELS[d]}</span>`;
    grid.appendChild(lbl);
  });
}
renderDurationGrid();
document.getElementById("duration-grid").addEventListener("change", () => {
  document.getElementById("first-flush-duration-notice").textContent = "";
});

function toggleAllDurations() {
  if (resultsLocked || (document.getElementById("inp-first-flush").checked && !usingExternalHydrographs())) return;
  const boxes = document.querySelectorAll("#duration-grid input[type=checkbox]");
  const allChecked = Array.from(boxes).every((b) => b.checked);
  boxes.forEach((b) => (b.checked = !allChecked));
  document.getElementById("first-flush-duration-notice").textContent = "";
}

function getSelectedDurations() {
  return Array.from(document.querySelectorAll("#duration-grid input[type=checkbox]:checked"))
    .map((b) => parseInt(b.value));
}

const wait = (milliseconds) => new Promise((resolve) => setTimeout(resolve, milliseconds));

async function acceptCurrentEula() {
  const agreed = window.confirm(
    "Before running an analysis, please confirm that you have read and agree to the current BaSIM End-User Licence Agreement."
  );
  if (!agreed) {
    throw new Error("Accept the current BaSIM End-User Licence Agreement before continuing");
  }

  const response = await fetch(apiUrl("/api/legal/eula/accept"), {
    method: "POST",
    headers: await authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ version: EULA_VERSION }),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(error.detail || "Unable to record EULA acceptance.");
  }
}

async function submitAnalysis(path, payload, onEvent) {
  let submissionResponse = await fetch(apiUrl(path), {
      method: "POST",
      headers: await authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify(payload),
    });
  if (submissionResponse.status === 428) {
    await acceptCurrentEula();
    submissionResponse = await fetch(apiUrl(path), {
      method: "POST",
      headers: await authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify(payload),
    });
  }
  if (!submissionResponse.ok) {
    const error = await submissionResponse.json().catch(() => ({ detail: submissionResponse.statusText }));
    const detail = Array.isArray(error.detail)
      ? error.detail.map(item => item?.msg || JSON.stringify(item)).join("; ")
      : error.detail;
    throw new Error(detail || JSON.stringify(error));
  }

  const submission = await submissionResponse.json();
  let eventCursor = 0;
  while (true) {
    const eventResponse = await fetch(
      apiUrl(`/api/jobs/${submission.job_id}/events?after=${eventCursor}`),
      { headers: await authHeaders() },
    );
    if (eventResponse.ok) {
      const eventPage = await eventResponse.json();
      eventCursor = eventPage.next;
      for (const event of eventPage.events) onEvent?.(event);
    }

    const statusResponse = await fetch(apiUrl(`/api/jobs/${submission.job_id}`), {
      headers: await authHeaders(),
    });
    if (!statusResponse.ok) throw new Error("Unable to retrieve analysis status.");
    const job = await statusResponse.json();
    if (job.status === "completed") {
      const resultResponse = await fetch(apiUrl(`/api/jobs/${submission.job_id}/result`), {
        headers: await authHeaders(),
      });
      if (!resultResponse.ok) throw new Error("Analysis completed but its result is unavailable.");
      return resultResponse.json();
    }
    if (job.status === "failed" || job.status === "cancelled") {
      throw new Error(job.error || `Analysis ${job.status}.`);
    }
    await wait(1000);
  }
}

function usingExternalHydrographs() {
  return document.querySelector('input[name="inflow-source"]:checked')?.value === "external";
}

let savedStormSelection = null;
function updateFirstFlushMode() {
  const active = document.getElementById("inp-first-flush").checked && !usingExternalHydrographs();
  const aep = document.getElementById("inp-aeps");
  const boxes = Array.from(document.querySelectorAll("#duration-grid input[type=checkbox]"));
  if (active && savedStormSelection === null) {
    savedStormSelection = { aep: aep.value, durations: getSelectedDurations() };
  }
  if (active) {
    aep.value = "63.2";
    boxes.forEach(box => { box.checked = box.value === "60"; });
  } else if (savedStormSelection !== null) {
    aep.value = savedStormSelection.aep;
    boxes.forEach(box => { box.checked = savedStormSelection.durations.includes(Number(box.value)); });
    savedStormSelection = null;
  }
  aep.disabled = active || resultsLocked;
  boxes.forEach(box => { box.disabled = active || resultsLocked; });
  document.getElementById("duration-toggle-all").disabled = active || resultsLocked;
  document.getElementById("duration-grid").classList.toggle("storm-selection-locked", active || resultsLocked);
  document.getElementById("first-flush-duration-notice").textContent = active
    ? "First flush uses 1 EY and 1 hour; previous storm selections return when it is turned off." : "";
}

function wireExternalHydrographInput() {
  const panel = document.getElementById("external-hydrograph-input");
  function updateSource() {
    const external = usingExternalHydrographs();
    panel.hidden = !external;
    document.getElementById("inp-first-flush").disabled = external || resultsLocked;
    updateFirstFlushMode();
  }
  document.querySelectorAll('input[name="inflow-source"]').forEach((input) => {
    input.addEventListener("change", updateSource);
  });
  document.getElementById("inp-first-flush").addEventListener("change", updateFirstFlushMode);
  updateSource();
}

async function previewExternalHydrographs() {
  const files = Array.from(document.getElementById("inp-external-hydrographs").files || []);
  if (!files.length) throw new Error("Select one or more CSV or TS1 hydrograph files.");
  const status = document.getElementById("external-hydrograph-status");
  status.textContent = "Validating hydrograph files...";
  const form = new FormData();
  files.forEach((file) => form.append("files", file));
  form.append("time_column", document.getElementById("inp-hydro-time-column").value.trim());
  form.append("flow_column", document.getElementById("inp-hydro-flow-column").value.trim());
  form.append("time_unit", document.getElementById("inp-hydro-time-unit").value);
  form.append("flow_unit", document.getElementById("inp-hydro-flow-unit").value);
  const response = await fetch(apiUrl("/api/analyses/external-hydrographs/preview"), {
    method: "POST",
    headers: await authHeaders(),
    body: form,
  });
  const body = await response.json().catch(() => ({ detail: response.statusText }));
  if (!response.ok) throw new Error(body.detail || "Unable to validate hydrograph files.");
  status.textContent = body.hydrographs.map((hydrograph) =>
    `${hydrograph.filename}: ${hydrograph.duration_minutes} min, ${hydrograph.point_count} points`).join(" | ");
  return body.hydrographs;
}

document.addEventListener("DOMContentLoaded", wireExternalHydrographInput);

// ── Run simulation ──────────────────────────────────────────────────────
async function loadTutorialExample() {
    try {
      const responses = await Promise.all([
        fetch("/static/tutorial-design-request.json"),
        fetch("/static/tutorial-design-result.json"),
      ]);
      if (responses.some(response => !response.ok)) throw new Error("Example files could not be loaded.");
      const [request, result] = await Promise.all(responses.map(response => response.json()));
      const values = {
        "inp-project-name": "GAH-3D Basin Engine", "inp-scenario-name": "Tutorial example",
        "inp-project-code": "", "inp-lat": request.latitude, "inp-lng": request.longitude,
        "inp-kv": request.vertical_k_mm_per_hr * 24 / 1000,
        "inp-kh": request.horizontal_k_mm_per_hr * 24 / 1000,
        "inp-safety": request.soil_moderation_factor,
        "inp-basin-length": request.basin_base_length_m, "inp-basin-width": request.basin_base_width_m,
        "inp-basin-side-slope": request.basin_side_slope_ratio, "inp-basin-depth": request.basin_max_depth_m,
        "inp-initial-depth": 0, "inp-basin-deficit": request.initial_moisture_deficit,
        "inp-basin-suction": request.capillary_suction_head_m, "inp-basin-specific-yield": request.specific_yield,
        "inp-mound-rise-alpha": 0, "inp-surface-lvl": request.surface_level_m_ahd,
        "inp-design-gwl": request.design_gwl_m_ahd, "inp-base-aquifer-lvl": request.base_aquifer_level_m_ahd,
        "inp-aeps": String(request.design_aep_percent), "inp-cc-scenario": "Historical",
      };
      if (simulationData) clearResults(true);
      document.getElementById("inp-first-flush").checked = false;
      const generatedInput = document.querySelector('input[name="inflow-source"][value="generated"]');
      generatedInput.checked = true;
      generatedInput.dispatchEvent(new Event("change", { bubbles: true }));
      document.querySelector('input[name="geometry-mode"][value="trapezoidal"]').checked = true;
      setGeometryMode("trapezoidal");
      document.getElementById("inp-basin-param-mode").value = "custom";
      document.getElementById("inp-basin-side-infil").checked = true;
      document.getElementById("inp-basin-use-clogged").checked = false;
      document.getElementById("inp-structures-enabled").checked = false;
      basimStructures = [];
      toggleStructuresUI();
      renderStructuresList();
      for (const [id, value] of Object.entries(values)) document.getElementById(id).value = String(value);
      document.getElementById("inp-lat").dispatchEvent(new Event("change", { bubbles: true }));
      document.querySelectorAll("#duration-grid input").forEach(input => {
        input.checked = request.durations_minutes.includes(Number(input.value));
      });
      catchments = [{
        name: "Roof", area_ha: 0.05, slope: 0.01,
        paved_fraction: 0.9, supplementary_fraction: 0, grassed_fraction: 0.1,
        soil_type: 2, amc: 2,
        paved_additional_time_minutes: 0, supplementary_additional_time_minutes: 0, grassed_additional_time_minutes: 0,
        paved_flow_path_length_m: 15, supplementary_flow_path_length_m: 10, grassed_flow_path_length_m: 20,
        paved_flow_path_slope_pct: 1, supplementary_flow_path_slope_pct: 2, grassed_flow_path_slope_pct: 2,
        paved_n_star: 0.011, supplementary_n_star: 0.013, grassed_n_star: 0.25,
        paved_depression_storage_mm: 1, supplementary_depression_storage_mm: 1, grassed_depression_storage_mm: 5,
      }];
      renderCatchments();
      updateBasinAdvancedMode();
      updateBasinCloggedInputs();
      updateClimateControls();
      lastSimRequest = {
        ...request, catchments, mound_rise_alpha: 0, initial_depth_m: 0,
        basin_side_infil_enabled: true, basin_use_clogged_layer: false,
        hydraulic_structures: [], upstream_structure: null, first_flush_calculation: false,
        project_name: "GAH-3D Basin Engine", scenario_name: "Tutorial example",
      };
      renderResults(result);
      document.querySelector('.tab-btn[data-tab="tab-design"]').click();
      return true;
    } catch (error) {
      console.error("Tutorial example failed:", error);
      if (simulationData) clearResults(true);
      alert("Could not load the tutorial example. Please reload and try again.");
      return false;
    }
}

async function runSimulation() {
  if (TUTORIAL_MODE) {
    await loadTutorialExample();
    return;
  }
  const khRaw = document.getElementById("inp-kh").value;
  if (!khRaw || isNaN(parseFloat(khRaw))) {
    alert("Aquifer Hydraulic Conductivity (Kh) is required — there is no default. See the Technical Reference Manual for typical Perth aquifer values.");
    document.getElementById("inp-kh").focus();
    return;
  }

  let stageGeometry = null;
  const geometryMode = document.getElementById("inp-geometry-mode").value;
  if (geometryMode !== "trapezoidal") {
    try {
      stageGeometry = activeStageGeometry();
    } catch (e) {
      alert(e.message);
      return;
    }
  }
  const crest = stageGeometry
    ? stageGeometry.crest
    : parseFloat(document.getElementById("inp-surface-lvl").value) +
      parseFloat(document.getElementById("inp-basin-depth").value);
  if (parseFloat(document.getElementById("inp-design-gwl").value) >= crest) {
    alert("Design groundwater level must be below the basin crest.");
    return;
  }
  const aepSelect = document.getElementById("inp-aeps");
  const selectedAEPs = Array.from(aepSelect.selectedOptions).map((o) => parseFloat(o.value));
  const durations = getSelectedDurations();
  if (!usingExternalHydrographs() && !durations.length) {
    alert("Select at least one storm duration for the main design analysis.");
    return;
  }
  const btn = document.getElementById("btn-run");
  btn.disabled = true;

  // Design AEP = smallest selected AEP (most rare); pattern rank = median (4)
  const designAep = Math.min(...selectedAEPs);

  const selectedStructureType = getStructureType();
  const basinBaseLength = parseFloat(document.getElementById("inp-basin-length").value);
  const basinBaseWidth = parseFloat(document.getElementById("inp-basin-width").value);
  const basinSideSlope = parseFloat(document.getElementById("inp-basin-side-slope").value);
  const basinMaxDepth = parseFloat(document.getElementById("inp-basin-depth").value);
  const initialMoistureDeficit = parseFloat(document.getElementById("inp-basin-deficit").value);
  const capillarySuctionHead = parseFloat(document.getElementById("inp-basin-suction").value);
  const specificYield = parseFloat(document.getElementById("inp-basin-specific-yield").value);

  // Collect hydraulic structures (if enabled)
  const hydraulicStructures = getStructuresForRequest();
  let upstreamStructure = null;
  try {
    upstreamStructure = getUpstreamForRequest();
  } catch (error) {
    btn.disabled = false;
    return;
  }


  const isShallowGW = false;
  const climate = getClimateSelection();

  const body = {
    project_code: document.getElementById("inp-project-code").value.trim() || null,
    project_name: document.getElementById("inp-project-name").value.trim() || null,
    scenario_name: document.getElementById("inp-scenario-name").value.trim() || null,
    latitude: parseFloat(document.getElementById("inp-lat").value),
    longitude: parseFloat(document.getElementById("inp-lng").value),
    catchments: catchments,
    aep_percentages: selectedAEPs,
    durations_minutes: durations,
    vertical_k_mm_per_hr: parseFloat(document.getElementById("inp-kv").value) * 1000 / 24,
    horizontal_k_mm_per_hr: parseFloat(khRaw) * 1000 / 24,
    design_drain_time_hours: 24,
    soil_moderation_factor: parseFloat(document.getElementById("inp-safety").value),
    surface_level_m_ahd: parseFloat(document.getElementById("inp-surface-lvl").value),
    design_gwl_m_ahd: parseFloat(document.getElementById("inp-design-gwl").value),
    initial_depth_m: parseFloat(document.getElementById("inp-initial-depth").value),
    base_aquifer_level_m_ahd: parseFloat(document.getElementById("inp-base-aquifer-lvl").value),
    pattern_rank: 5,
    first_flush_calculation: !usingExternalHydrographs() && document.getElementById("inp-first-flush").checked,
    design_aep_percent: designAep,
    basin_base_length_m: parseFloat(document.getElementById("inp-basin-length").value),
    basin_base_width_m: parseFloat(document.getElementById("inp-basin-width").value),
    basin_side_slope_ratio: parseFloat(document.getElementById("inp-basin-side-slope").value),
    basin_max_depth_m: parseFloat(document.getElementById("inp-basin-depth").value),
    initial_moisture_deficit: parseFloat(document.getElementById("inp-basin-deficit").value),
    capillary_suction_head_m: parseFloat(document.getElementById("inp-basin-suction").value),
    specific_yield: parseFloat(document.getElementById("inp-basin-specific-yield").value),
    mound_rise_alpha: parseFloat(document.getElementById("inp-mound-rise-alpha").value),
    basin_side_infil_enabled: !!document.getElementById("inp-basin-side-infil")?.checked,
    basin_use_clogged_layer: !!document.getElementById("inp-basin-use-clogged")?.checked,
    basin_clogged_k_m_per_day: parseFloat(document.getElementById("inp-basin-clogged-k")?.value || 0.1),
    basin_clogged_thickness_m: parseFloat(document.getElementById("inp-basin-clogged-thickness")?.value || 0.1),
    clogging_mode: document.getElementById("inp-basin-use-clogged").checked && document.getElementById("inp-basin-side-infil").checked ? document.getElementById("inp-clogging-mode").value : "uniform",
    hydraulic_structures: hydraulicStructures,
    upstream_structure: upstreamStructure,
    use_live_data: true,
    climate_scenario: climate.scenario,
    climate_epoch: climate.epoch,
  };
  if (body.clogging_mode === "separate") {
    body.batter_clogged_k_m_per_day = parseFloat(document.getElementById("inp-batter-clogged-k").value);
    body.batter_clogged_thickness_m = parseFloat(document.getElementById("inp-batter-clogged-thickness").value);
  }
  if (stageGeometry) {
    body.geometry_mode = "stage_storage";
    body.stage_storage = stageGeometry.rows;
    body.aspect_ratio = stageGeometry.ratio;
    body.surface_level_m_ahd = stageGeometry.invert;
    body.basin_base_length_m = null;
    body.basin_base_width_m = null;
    body.basin_side_slope_ratio = null;
    body.basin_max_depth_m = null;
    if (geometryMode === "dem") {
      body.effective_floor_m_ahd = stageGeometry.effectiveFloor;
      body.hantush_area_m2 = stageGeometry.hantushArea;
    }
  }

  // Keep the exact design request so the clogging assessment can reuse it
  // (year 0 must reproduce this design run exactly).
  lastSimRequest = body;

  // Show progress panel with a progress bar based on number of runs complete
  const isRoldinRun = true;
  const progressPanel = document.getElementById("simulation-progress");
  const progressBar = document.getElementById("progress-bar");
  const progressCurrent = document.getElementById("progress-current-storm");
  const progressList = document.getElementById("progress-storm-list");
  const progressElapsed = document.getElementById("progress-elapsed");
  let progressTimer = null;
  if (isRoldinRun) {
    progressPanel.style.display = "";
    document.getElementById("placeholder").style.display = "none";
    progressBar.style.width = "3%";
    progressCurrent.textContent = "Submitting request — fetching ARR rainfall data and computing runoff (this can take up to a minute)…";
    progressList.innerHTML = "";
    const startTime = Date.now();
    if (progressElapsed) {
      progressElapsed.textContent = "(0s)";
      progressTimer = setInterval(() => {
        progressElapsed.textContent = `(${Math.round((Date.now() - startTime) / 1000)}s)`;
      }, 1000);
    }
  }

  try {
    if (usingExternalHydrographs()) {
      body.external_hydrographs = await previewExternalHydrographs();
      lastSimRequest = body;
    }
    const resultData = await submitAnalysis("/api/analyses/design", body, (event) => {
      if (event.type !== "progress" || !isRoldinRun) return;
      if (event.phase === "setup") {
        progressBar.style.width = "5%";
        progressCurrent.textContent = event.message || "Fetching rainfall data and computing runoff…";
        return;
      }
      const pct = event.total > 0 ? Math.round((event.step / event.total) * 100) : event.progress;
      progressBar.style.width = pct + "%";
      if (event.done) {
        progressCurrent.textContent = `\u2713 ${event.storm}`;
        const row = document.createElement("div");
        row.textContent = `\u2713  ${event.storm}`;
        row.style.color = "#16a34a";
        progressList.appendChild(row);
        progressList.scrollTop = progressList.scrollHeight;
      } else if (event.storm) {
        progressCurrent.textContent = `\u25b6 ${event.storm}`;
      }
    });
    progressPanel.style.display = "none";
    renderResults(resultData);
  } catch (e) {
    progressPanel.style.display = "none";
    alert("Simulation failed:\n" + e.message);
  } finally {
    btn.disabled = false;
    if (progressTimer) clearInterval(progressTimer);
  }
}

// ── Render warnings (pooling / overtopping) ────────────────────────────
function renderWarnings(warnings) {
  let banner = document.getElementById("warnings-banner");
  if (!banner) {
    banner = document.createElement("div");
    banner.id = "warnings-banner";
    banner.style.cssText = "margin:.5rem 0 1rem;padding:.75rem 1rem;border-radius:6px;font-size:.82rem;display:none";
    const rc = document.getElementById("results-container");
    if (rc) rc.insertBefore(banner, rc.firstChild);
  }
  banner.innerHTML = "";
  if (!warnings || !warnings.length) {
    banner.style.display = "none";
    return;
  }
  banner.style.background = "#fef3c7";
  banner.style.border = "1px solid #f59e0b";
  banner.style.color = "#92400e";
  const title = document.createElement("div");
  title.style.fontWeight = "700";
  title.style.marginBottom = ".35rem";
  title.textContent = "⚠ Basin Overtopping / Pooling";
  banner.appendChild(title);
  // First entry is the summary; the rest are per-storm detail lines.
  const summary = document.createElement("div");
  summary.style.marginBottom = ".35rem";
  summary.textContent = warnings[0];
  banner.appendChild(summary);
  if (warnings.length > 1) {
    const details = document.createElement("details");
    const s = document.createElement("summary");
    s.textContent = `${warnings.length - 1} overtopping event(s) — show details`;
    s.style.cursor = "pointer";
    details.appendChild(s);
    const list = document.createElement("ul");
    list.style.margin = ".35rem 0 0 1.2rem";
    list.style.padding = "0";
    for (let i = 1; i < warnings.length; i++) {
      const li = document.createElement("li");
      li.style.marginBottom = ".15rem";
      li.textContent = warnings[i];
      list.appendChild(li);
    }
    details.appendChild(list);
    banner.appendChild(details);
  }
  banner.style.display = "block";
}

function primaryRunCondition(request) {
  if (!request || !request.basin_use_clogged_layer) return "Clean Soil";
  const labels = {uniform: "Uniform", base_only: "Base Only", separate: "Separate Base & Batters"};
  const mode = request.basin_side_infil_enabled ? labels[request.clogging_mode] : "Base only (batters disabled)";
  let condition = `Clogged Design / Existing Condition - ${mode}: Base Kc = ${request.basin_clogged_k_m_per_day} m/day, Lc = ${request.basin_clogged_thickness_m} m`;
  if (request.basin_side_infil_enabled && request.clogging_mode === "separate") {
    condition += `; Batter Kc = ${request.batter_clogged_k_m_per_day} m/day, Lc = ${request.batter_clogged_thickness_m} m`;
  }
  return condition;
}

// ── Render results ───────────────────────────────────────────────────────
function renderResults(data) {
  simulationData = data;
  const resultStructureType = data.structure_type || getStructureType();
  updateResultTabLabels(resultStructureType);
  document.getElementById("placeholder").style.display = "none";
  document.getElementById("results-container").style.display = "block";
  document.getElementById("run-condition-badge").textContent = `Main simulation: ${primaryRunCondition(lastSimRequest)}; mound rise factor = ${lastSimRequest.mound_rise_alpha}`;
  document.getElementById("clogging-start-condition").textContent = `Year 0 starting condition: ${primaryRunCondition(lastSimRequest)}`;
  destroyCharts();

  // ── Warnings banner (pooling / overtopping) ───
  renderWarnings(data.warnings);

  // Climate scenario badge
  const ccLabel = data.climate_scenario_label || "Historical";
  const isHistorical = ccLabel === "Historical";
  const ccBadgeColor = isHistorical ? "#6b7280" : "#2563eb";
  document.getElementById("climate-scenario-badge").innerHTML = `<div style="margin-bottom:.5rem;font-size:.8rem;font-weight:600;color:${ccBadgeColor}">
    Climate Scenario: ${ccLabel}${isHistorical ? ' <span style=\"font-weight:400;color:#9ca3af\">(unadjusted)</span>' : ''}
  </div>`;

  const firstFlush = document.getElementById("first-flush-summary");
  firstFlush.replaceChildren();
  firstFlush.hidden = !lastSimRequest?.first_flush_calculation;
  if (!firstFlush.hidden) {
    if (data.first_flush) {
      const event = data.first_flush;
      const heading = document.createElement("h4");
      heading.textContent = "First Flush Calculation — 1 EY, 1 hour";
      const details = document.createElement("p");
      details.textContent = `Fifth-highest peak-depth pattern (pattern ${event.pattern_rank}): Peak water level ${Number(event.peak_water_level_m_ahd).toFixed(3)} m AHD (depth ${Number(event.peak_depth_m).toFixed(3)} m); infiltrated volume ${Number(event.total_infiltration_m3).toFixed(2)} m³ over the routing period.`;
      firstFlush.append(heading, details);
      for (const warning of event.warnings || []) {
        const notice = document.createElement("p");
        notice.textContent = warning;
        firstFlush.appendChild(notice);
      }
    } else {
      firstFlush.textContent = "First-flush results are unavailable for this analysis.";
    }
  }



  // ── Runoff table ───
  const tbody = document.querySelector("#runoff-table tbody");
  tbody.innerHTML = "";
  for (const row of data.runoff_table) {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td>${row.aep}</td>
      <td>${row.duration_minutes}</td>
      <td>${row.pattern_rank}</td>
      <td>${row.peak_discharge_cms.toFixed(4)}</td>
      <td>${row.runoff_volume_m3.toFixed(2)}</td>
      <td>${row.time_to_peak_minutes.toFixed(1)}</td>
    `;
    tbody.appendChild(tr);
  }

  // ── Results Summary Table ───
  const resultsTbody = document.querySelector("#table-results-summary tbody");
  if (resultsTbody) {
    resultsTbody.innerHTML = "";
    const upstreamEnabled = !!lastSimRequest?.upstream_structure?.enabled;
    document.querySelectorAll(".upstream-results").forEach(el => {
      el.style.display = upstreamEnabled ? "" : "none";
    });
    if (data.model_runs && data.model_runs.length > 0) {
      const run = data.model_runs[0];

      const renderRow = (eventLabel, summary) => {
        const tr = document.createElement("tr");
        const dur = summary.critical_duration_minutes || 0;
        const rank = summary.critical_pattern_rank || 0;
        const vol = summary.max_storage_m3 || 0;
        const dep = summary.peak_depth_m || 0;
        const mound = summary.peak_mound_height_m || 0;
        const drainTime = Number.isFinite(summary.drain_time_hours)
          ? summary.drain_time_hours.toFixed(2) : "—";
        const spillVol = summary.total_overflow_m3 || 0;
        tr.innerHTML = `
          <td><strong>${eventLabel}</strong></td>
          <td>${dur} min (Rank ${rank})</td>
          <td>${vol.toFixed(2)}</td>
          <td>${dep.toFixed(3)}</td>
          <td>${mound.toFixed(3)}</td>
          <td>${drainTime}</td>
          <td style="color:${summary.spilled ? '#dc2626;font-weight:600' : '#166534'}">${summary.spilled ? 'Yes' : 'No'}</td>
          <td>${spillVol.toFixed(2)}</td>
        `;
        const upstream = summary.upstream;
        if (upstream) {
          tr.innerHTML += `
            <td>${upstream.peak_pit_level_m_ahd.toFixed(3)}</td>
            <td>${upstream.max_surcharge_depth_m.toFixed(3)}</td>
            <td>${upstream.peak_pipe_flow_m3s.toFixed(3)} / ${upstream.peak_pipe_velocity_m_s.toFixed(2)} m/s</td>
            <td>${upstream.peak_weir_flow_m3s.toFixed(3)}</td>
            <td>${(100 * upstream.pipe_volume_fraction).toFixed(1)}% / ${(100 * upstream.weir_volume_fraction).toFixed(1)}%</td>
            <td>${upstream.tailwater_submergence_duration_minutes.toFixed(1)}</td>
          `;
        }
        resultsTbody.appendChild(tr);
      };

      if (run.depth_summary) renderRow("Critical Peak Depth", run.depth_summary);
      if (run.drawdown_summary) renderRow("Critical Drawdown Time", run.drawdown_summary);
    } else {
      resultsTbody.innerHTML = `<tr><td colspan="8" style="text-align:center;color:var(--muted)">No results data.</td></tr>`;
    }
  }

  // Hook into canvas graphic renderer
  if (typeof renderBasinGraphic === "function") {
    renderBasinGraphic();
  }

  // Update the 2D section/plan with results (peak water level + peak mound)
  if (typeof renderResults3D === "function") {
    renderResults3D(data);
  }

  // ── Median ponded depth per duration (Results Summary graph) ───
  renderMedianDepthChart(data);

  // ── Cumulative volume charts ───
  renderCumulativeVolumeCharts(data.hydrographs);

  // ── Results Dashboard ───
  if (resultStructureType === "basin") {
    document.getElementById("btn-tab-clogging").style.display = "";
    document.getElementById("btn-run-clogging").style.display = "";
    initResultsDashboard(data);
  } else {
    document.getElementById("btn-tab-clogging").style.display = "none";
    document.getElementById("btn-run-clogging").style.display = "none";
    document.getElementById("dashboard-duration-select").style.display = "none";
    renderSoakwellPerformanceChart(data.soakwell_timeseries, data.soakwell_design, resultStructureType);
  }

  // Lock the design inputs — the user must save and/or clear the results
  // before changing parameters and re-running.
  setInputsLocked(true);
}

// ── Results lock / clear ─────────────────────────────────────────────────
// After a run the design inputs are frozen so the on-screen results always
// match the inputs shown. The user clears (or saves) results to edit + re-run.
function setInputsLocked(locked) {
  resultsLocked = locked;
  const sidebar = document.getElementById("sidebar");
  if (sidebar) {
    sidebar.querySelectorAll("input, select, textarea, button").forEach((el) => {
      el.disabled = locked;
    });
    sidebar.classList.toggle("inputs-locked", locked);
  }
  document.getElementById("dem-crest-slider").disabled = locked || !demPreview;
  document.getElementById("dem-base-slider").disabled = locked || !demPreview;
  if (!locked) {
    updateBasinAdvancedMode();
    updateBasinCloggedInputs();
    document.getElementById("inp-first-flush").disabled = usingExternalHydrographs();
  }
  updateFirstFlushMode();
  const lockBar = document.getElementById("results-lock-bar");
  if (lockBar) lockBar.style.display = locked ? "flex" : "none";
}

function clearResults(tutorialReset = false) {
  if (simulationData && !(TUTORIAL_MODE && tutorialReset === true) && !confirm(
    "Clear the current results and unlock the design inputs?\n\n" +
    "Make sure you have saved a report first if you need a record — this cannot be undone."
  )) {
    return;
  }
  simulationData = null;
  lastSimRequest = null;
  cloggingTimelineData = null;
  for (const chart of [dashboardChartInstance, dashboardSecondaryChartInstance, dashboardBalanceChartInstance]) {
    if (chart) chart.destroy();
  }
  dashboardChartInstance = dashboardSecondaryChartInstance = dashboardBalanceChartInstance = null;
  // Hide results, restore the pre-run placeholder.
  document.getElementById("results-container").style.display = "none";
  const ph = document.getElementById("placeholder");
  if (ph) ph.style.display = "";
  // Reset the 2D preview back to live design mode.
  if (typeof setDesign2D === "function") setDesign2D();
  // Unlock the inputs.
  setInputsLocked(false);
}

let dashboardChartInstance = null;
let dashboardSecondaryChartInstance = null;
let dashboardBalanceChartInstance = null;
let dashboardUpstreamChartInstance = null;
let dashboardCloggingChartInstance = null;
let clogYearDepthChartInstance = null;
let clogYearDrawdownChartInstance = null;
let medianDepthChartInstance = null;
let cloggingTimelineData = null;   // full CloggingAnalysisResponse, kept for row-click lookups
let cloggingSelectedYearRow = null;

/**
 * Compute the median peak ponded depth (across temporal patterns) for each
 * storm duration. Returns { durations:[min], medians:[m], allowable:m }.
 */
function computeMedianDepthByDuration(data) {
    const out = { durations: [], medians: [], allowable: 0 };
    if (!data || !data.basin_routing_depths) return out;
    out.allowable = simulationData?.basin_geometry?.max_depth_m || parseFloat(document.getElementById("inp-basin-depth").value) || 1.2;
    const durations = Object.keys(data.basin_routing_depths).map(Number).sort((a, b) => a - b);
    durations.forEach((dur) => {
        const byPattern = data.basin_routing_depths[dur];
        if (!byPattern) return;
        const peaks = [];
        for (const depths of Object.values(byPattern)) {
            if (depths && depths.length) peaks.push(Math.max(...depths));
        }
        if (!peaks.length) return;
        peaks.sort((a, b) => a - b);
        const mid = Math.floor(peaks.length / 2);
        const median = peaks.length % 2 ? peaks[mid] : (peaks[mid - 1] + peaks[mid]) / 2;
        out.durations.push(dur);
        out.medians.push(median);
    });
    return out;
}

/**
 * Render the "median ponded depth per duration" bar chart in the Results
 * Summary block (Design tab). Bars exceeding the allowable depth turn red.
 */
function renderMedianDepthChart(data) {
    const canvas = document.getElementById("median-depth-chart");
    if (!canvas) return;
    const config = medianDepthChartConfig(data);
    if (medianDepthChartInstance) { medianDepthChartInstance.destroy(); medianDepthChartInstance = null; }
    if (config) medianDepthChartInstance = new Chart(canvas.getContext("2d"), config);
}

function medianDepthChartConfig(data) {
    const stats = computeMedianDepthByDuration(data);
    if (!stats.durations.length) return null;
    const labels = stats.durations.map((d) => d + " min");
    const colors = stats.medians.map((m) =>
        m > stats.allowable ? "rgba(220,38,38,0.75)" : "rgba(26,107,79,0.75)");
    return {
        type: "bar",
        data: {
            labels: labels,
            datasets: [{
                label: "Median peak ponded depth (m)",
                data: stats.medians,
                backgroundColor: colors,
                borderColor: colors.map((c) => c.replace("0.75", "1")),
                borderWidth: 1,
            }],
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                title: { display: true, text: "Median Ponded Depth per Duration", font: { size: 14 } },
                legend: { display: false },
                tooltip: {
                    callbacks: {
                        label: (c) => `Median peak: ${c.parsed.y.toFixed(3)} m`,
                    },
                },
                annotation: {
                    annotations: {
                        allowable: {
                            type: "line",
                            yMin: stats.allowable,
                            yMax: stats.allowable,
                            borderColor: "red",
                            borderWidth: 2,
                            borderDash: [5, 5],
                            label: {
                                display: true,
                                content: "Allowable Depth (" + stats.allowable.toFixed(2) + " m)",
                                position: "end",
                            },
                        },
                    },
                },
            },
            scales: {
                x: { title: { display: true, text: "Storm Duration" } },
                y: { title: { display: true, text: "Median Peak Depth (m)" }, min: 0 },
            },
        },
    };
}


function elevationScale(data) {
    const invert = data?.basin_geometry?.invert_m_ahd ?? lastSimRequest?.surface_level_m_ahd;
    if (!Number.isFinite(invert)) return {};
    return { elevation: {
        type: "linear", position: "right",
        title: { display: true, text: "Elevation (m AHD)" },
        grid: { drawOnChartArea: false },
        afterDataLimits: scale => {
            scale.min = scale.chart.scales.y.min;
            scale.max = scale.chart.scales.y.max;
        },
        afterBuildTicks: scale => {
            scale.ticks = scale.chart.scales.y.ticks.map(tick => ({ ...tick }));
        },
        ticks: { callback: value => (Number(value) + invert).toFixed(2) },
    }};
}

const MINUTES_PER_DAY = 1440;

function isDayBoundary(value) {
    const minutes = Number(value);
    return Number.isFinite(minutes) &&
        Math.abs(minutes / MINUTES_PER_DAY - Math.round(minutes / MINUTES_PER_DAY)) < 1e-8;
}

function addDayTicks(scale) {
    if (!Number.isFinite(scale.min) || !Number.isFinite(scale.max)) return;
    const firstDay = Math.max(1, Math.ceil(scale.min / MINUTES_PER_DAY));
    const lastDay = Math.floor(scale.max / MINUTES_PER_DAY);
    const ticks = scale.ticks || [];
    const values = new Set(ticks.map(tick => tick.value));
    for (let day = firstDay; day <= lastDay; day++) {
        const value = day * MINUTES_PER_DAY;
        if (!values.has(value)) ticks.push({ value });
    }
    scale.ticks = ticks.sort((a, b) => a.value - b.value);
}

function dayTickOptions() {
    return {
        afterBuildTicks: addDayTicks,
        ticks: {
            callback: value => isDayBoundary(value)
                ? `Day ${Math.round(Number(value) / MINUTES_PER_DAY)}`
                : value,
        },
    };
}

function waterBalanceChartConfig(series, title) {
    const times = series?.time_minutes;
    const storage = series?.storage_m3;
    const flows = [series?.inflow_cms, series?.infiltration_cms, series?.structure_outflow_cms];
    if (!Array.isArray(times) || times.length < 2 || !Array.isArray(storage) ||
        storage.length !== times.length ||
        !flows.every(flow => Array.isArray(flow) && flow.length === times.length - 1) ||
        ![times, storage, ...flows].every(values => values.every(Number.isFinite)) ||
        !times.every((time, index) => index === 0 || time > times[index - 1])) return null;
    const labels = ["Inflow", "Infiltration", "Hydraulic structures"];
    const colors = ["#2563eb", "#16a34a", "#dc2626"];
    const datasets = flows.map((flow, index) => ({
        label: labels[index] + " (m³/s)",
        data: [...flow.map((value, i) => ({ x: times[i], y: value })),
            { x: times[times.length - 1], y: flow[flow.length - 1] }],
        borderColor: colors[index], borderWidth: 2, pointRadius: 0,
        stepped: "before", yAxisID: "y",
    }));
    datasets.push({
        label: "Stored volume (m³)",
        data: times.map((time, i) => ({ x: time, y: storage[i] })),
        borderColor: "#9333ea", borderWidth: 2, pointRadius: 0, yAxisID: "volume",
    });
    return {
        type: "line", data: { datasets },
        options: {
            responsive: true, maintainAspectRatio: false,
            plugins: { title: { display: true, text: title }, legend: { position: "bottom" } },
            scales: {
                x: { type: "linear", ...dayTickOptions(), title: { display: true, text: "Time (minutes)" } },
                y: { min: 0, title: { display: true, text: "Flow rate (m³/s)" } },
                volume: { min: 0, position: "right", title: { display: true, text: "Stored volume (m³)" },
                    grid: { drawOnChartArea: false } },
            },
        },
    };
}

function renderWaterBalance(series, title) {
    if (dashboardBalanceChartInstance) dashboardBalanceChartInstance.destroy();
    dashboardBalanceChartInstance = null;
    const config = waterBalanceChartConfig(series, title);
    document.getElementById("dashboard-balance-chart-container").style.display = config ? "" : "none";
    document.getElementById("dashboard-balance-note").textContent = config
        ? "Flow rates are timestep averages. Water above the crest remains in storage; it is not an automatic outflow."
        : "Water-balance data is unavailable for this event.";
    if (config) dashboardBalanceChartInstance = new Chart(
        document.getElementById("dashboard-balance-chart").getContext("2d"), config);
}

function initResultsDashboard(data) {
  const durSelect = document.getElementById("dashboard-duration-select");
  durSelect.style.display = "";
  durSelect.innerHTML = "";

  const external = data.external_water_balance?.length > 0;
  document.getElementById("dashboard-select-label").textContent = external ? "Select Hydrograph:" : "Select Duration:";
  for (const id of ["dashboard-critical-depth", "dashboard-critical-drawdown",
      "dashboard-chart-container", "dashboard-secondary-chart-container", "dashboard-infiltration-note"]) {
      document.getElementById(id).style.display = external ? "none" : "";
  }
  document.getElementById("dashboard-elevation-note").style.display = "none";
  if (external) {
      document.getElementById("dashboard-upstream-chart-container").style.display = "none";
      data.external_water_balance.forEach((event, index) => {
          const option = document.createElement("option");
          option.value = String(index);
          option.textContent = event.filename;
          durSelect.appendChild(option);
      });
      const index = data.model_runs?.[0]?.depth_summary?.critical_pattern_rank - 1;
      if (Number.isInteger(index) && data.external_water_balance[index]) durSelect.value = String(index);
      document.getElementById("spill-warning").style.display = "none";
      renderResultsDashboard();
      return;
  }
  if (!data.basin_routing_times || Object.keys(data.basin_routing_times).length === 0) {
      console.warn("No routing data for dashboard");
      renderWaterBalance(null, "");
      return;
  }

  // Populate durations dropdown
  const durations = Object.keys(data.basin_routing_times).map(Number).sort((a,b)=>a-b);
  durations.forEach(d => {
      const opt = document.createElement("option");
      opt.value = d;
      opt.textContent = d + " min";
        durSelect.appendChild(opt);
      });

  const criticalDuration = data.model_runs?.[0]?.depth_summary?.critical_duration_minutes;
  if (durations.includes(criticalDuration)) durSelect.value = String(criticalDuration);

  renderResultsDashboard();
}

function renderUpstreamCharts(duration, medianPattern) {
    const container = document.getElementById("dashboard-upstream-chart-container");
    const canvas = document.getElementById("dashboard-upstream-chart");
    const series = simulationData?.basin_routing_upstream?.[duration]?.[medianPattern];
    if (!series || !canvas) {
        if (container) container.style.display = "none";
        return;
    }
    if (container) container.style.display = "";
    if (dashboardUpstreamChartInstance) dashboardUpstreamChartInstance.destroy();
    const dt = series.timestep_minutes || 1;
    const pipe = series.upstream_pipe_flow_m3s || [];
    const weir = series.upstream_weir_flow_m3s || [];
    const hgl = series.upstream_pit_level_m_ahd || [];
    dashboardUpstreamChartInstance = new Chart(canvas.getContext("2d"), {
        type: "line",
        data: {
            datasets: [
                {
                    label: "Pipe discharge (m³/s)",
                    data: pipe.map((q, i) => ({ x: i * dt, y: q })),
                    borderColor: "#2563eb", borderWidth: 2, pointRadius: 0, yAxisID: "flow",
                },
                {
                    label: "Verge overflow (m³/s)",
                    data: weir.map((q, i) => ({ x: i * dt, y: q })),
                    borderColor: "#dc2626", borderWidth: 2, pointRadius: 0, yAxisID: "flow",
                },
                {
                    label: "Peak HGL (m AHD)",
                    data: hgl.map((z, i) => ({ x: i * dt, y: z })),
                    borderColor: "#7c3aed", borderWidth: 2, pointRadius: 0, yAxisID: "hgl",
                },
            ],
        },
        options: {
            responsive: true, maintainAspectRatio: false,
            interaction: { mode: "index", intersect: false },
            plugins: {
                title: { display: true, text: `Upstream split hydrographs — ${duration} min, pattern ${medianPattern}` },
                legend: { display: true, position: "bottom" },
            },
            scales: {
                x: { type: "linear", ...dayTickOptions(), title: { display: true, text: "Time (minutes)" } },
                flow: { min: 0, title: { display: true, text: "Pipe / weir flow (m³/s)" } },
                hgl: { position: "right", title: { display: true, text: "Pit HGL (m AHD)" }, grid: { drawOnChartArea: false } },
            },
        },
    });
}

function renderResultsDashboard() {
    const durSelect = document.getElementById("dashboard-duration-select");
    if (simulationData?.external_water_balance?.length) {
        const event = simulationData.external_water_balance[Number(durSelect.value)];
        renderWaterBalance(event, event ? `Water balance — ${event.filename}` : "Water balance");
        return;
    }
    const dur = parseInt(durSelect.value);

    if (!simulationData || !simulationData.basin_routing_times || !simulationData.basin_routing_times[dur]) return;

    const times = simulationData.basin_routing_times[dur];
    const depthsByPattern = simulationData.basin_routing_depths[dur];
    const moundByPattern = simulationData.basin_routing_mound ? simulationData.basin_routing_mound[dur] : null;
    const infilByPattern = simulationData.basin_routing_infil ? simulationData.basin_routing_infil[dur] : null;
    const cumInfilByPattern = simulationData.basin_routing_cum_infil ? simulationData.basin_routing_cum_infil[dur] : null;

    // Allowable Depth
    const allowableDepth = simulationData?.basin_geometry?.max_depth_m || parseFloat(document.getElementById("inp-basin-depth").value) || 1.2;

    // Find median peak depth
    let peakDepths = [];
    let patternPeakMap = {};
    for (const [patternRank, depths] of Object.entries(depthsByPattern)) {
        const peak = Math.max(...depths);
        peakDepths.push(peak);
        patternPeakMap[patternRank] = peak;
    }
    peakDepths.sort((a,b) => a-b);
    let medianPeak = 0;
    if (peakDepths.length > 0) {
        medianPeak = peakDepths[Math.floor(peakDepths.length / 2)];
    }

    // Find pattern closest to median
    let medianPattern = null;
    let minDiff = Infinity;
    for (const [patternRank, peak] of Object.entries(patternPeakMap)) {
        const diff = Math.abs(peak - medianPeak);
        if (diff < minDiff) {
            minDiff = diff;
            medianPattern = patternRank;
        }
    }

    // Check if spilled
    const spilled = medianPeak > allowableDepth;
    const spillWarning = document.getElementById("spill-warning");
    if (spillWarning) {
        if (spilled) {
            spillWarning.style.display = "block";
            spillWarning.textContent = "The highlighted event exceeds the crest. Water above the crest remains pooled in storage; no automatic overflow is routed.";
        } else {
            spillWarning.style.display = "none";
        }
    }

    const datasets = [];
    for (const [patternRank, depths] of Object.entries(depthsByPattern)) {
        const isMedian = patternRank === medianPattern;
        const eventTimes = simulationData.basin_routing_balance?.[dur]?.[patternRank]?.time_minutes;
        const plotTimes = eventTimes?.length === depths.length + 1 ? eventTimes.slice(1)
            : eventTimes?.length === depths.length ? eventTimes : times;
        datasets.push({
            label: `Pattern ${patternRank}`,
            data: depths.map((depth, i) => ({ x: plotTimes[i], y: depth })),
            borderColor: isMedian ? "#1a6b4f" : "rgba(100,116,139,0.3)",
            borderWidth: isMedian ? 3 : 1,
            pointRadius: 0,
            fill: false,
            tension: 0.1,
            order: isMedian ? 1 : 2
        });
    }

    const ctx = document.getElementById("dashboard-chart").getContext("2d");
    const elevation = elevationScale(simulationData);
    document.getElementById("dashboard-elevation-note").style.display = elevation.elevation ? "none" : "";
    if (dashboardChartInstance) dashboardChartInstance.destroy();
    dashboardChartInstance = new Chart(ctx, {
        type: 'line',
        data: { datasets: datasets },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            interaction: { mode: 'index', intersect: false },
            plugins: {
                title: { display: true, text: `Ponded Depth for ${dur} min Storm`, font: { size: 14 } },
                legend: { display: false },
                tooltip: {
                    callbacks: {
                        label: function(context) {
                            return `Pattern ${context.dataset.label.replace('Pattern ', '')}: ${context.parsed.y.toFixed(3)} m`;
                        }
                    }
                },
                annotation: {
                    annotations: {
                        line1: {
                            type: 'line',
                            yMin: allowableDepth,
                            yMax: allowableDepth,
                            borderColor: 'red',
                            borderWidth: 2,
                            borderDash: [5, 5],
                            label: {
                                display: true,
                                content: 'Allowable Depth (' + allowableDepth.toFixed(2) + 'm)',
                                position: 'start'
                            }
                        },
                        ...ambientGroundwaterAnnotation()
                    }
                }
            },
            scales: {
                x: { type: 'linear', ...dayTickOptions(), title: { display: true, text: "Time (minutes)" } },
                y: { title: { display: true, text: "Water Depth (m)" }, min: 0 },
                ...elevation
            }
        }
    });

    // Render secondary chart for Median Pattern
    const secCtx = document.getElementById("dashboard-secondary-chart").getContext("2d");
    if (dashboardSecondaryChartInstance) dashboardSecondaryChartInstance.destroy();

    if (moundByPattern && infilByPattern && cumInfilByPattern && medianPattern) {
        const mound = moundByPattern[medianPattern];
        const infil = infilByPattern[medianPattern];
        const cumInfil = cumInfilByPattern[medianPattern];
        const eventTimes = simulationData.basin_routing_balance?.[dur]?.[medianPattern]?.time_minutes;
        const plotTimes = eventTimes?.length === mound.length + 1 ? eventTimes.slice(1)
            : eventTimes?.length === mound.length ? eventTimes : times;

        dashboardSecondaryChartInstance = new Chart(secCtx, {
            type: 'line',
            data: {
                datasets: [
                    {
                        label: 'Mound Height (m)',
                        data: mound.map((value, i) => ({ x: plotTimes[i], y: value })),
                        borderColor: '#2563eb',
                        borderWidth: 2,
                        pointRadius: 0,
                        fill: false,
                        tension: 0.1,
                        yAxisID: 'y'
                    },
                    {
                        label: 'Base-area-equivalent infiltration (m/day)',
                        data: infil.map((value, i) => ({ x: plotTimes[i], y: value })),
                        borderColor: '#16a34a',
                        borderWidth: 2,
                        pointRadius: 0,
                        fill: false,
                        tension: 0.1,
                        yAxisID: 'rate'
                    },
                    {
                        label: 'Cum. Infiltration (m³)',
                        data: cumInfil.map((value, i) => ({ x: plotTimes[i], y: value })),
                        borderColor: '#9333ea',
                        borderWidth: 2,
                        pointRadius: 0,
                        fill: false,
                        tension: 0.1,
                        yAxisID: 'y1'
                    }
                ]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                interaction: { mode: 'index', intersect: false },
                plugins: {
                    title: { display: true, text: `Groundwater Response (Median Pattern ${medianPattern})`, font: { size: 14 } },
                    legend: { display: true, position: 'bottom' }
                },
                scales: {
                    x: { type: 'linear', ...dayTickOptions(), title: { display: true, text: "Time (minutes)" } },
                    y: {
                        type: 'linear',
                        display: true,
                        position: 'left',
                        title: { display: true, text: "Mound height (m)" },
                        min: 0
                    },
                    rate: {
                        type: 'linear', position: 'right', min: 0,
                        title: { display: true, text: "Infiltration rate (m/day)" },
                        grid: { drawOnChartArea: false }
                    },
                    y1: {
                        type: 'linear',
                        display: true,
                        position: 'right',
                        title: { display: true, text: "Cum. Vol (m³)" },
                        min: 0,
                        grid: { drawOnChartArea: false }
                    }
                }
            }
        });
    }
    renderUpstreamCharts(dur, medianPattern);
    renderWaterBalance(simulationData.basin_routing_balance?.[dur]?.[medianPattern],
        `Water balance — ${dur} min, highlighted pattern ${medianPattern}`);
}

function ambientGroundwaterAnnotation() {
    if (!lastSimRequest) return {};
    const depth = Math.max(0, lastSimRequest.design_gwl_m_ahd - lastSimRequest.surface_level_m_ahd);
    if (!depth) return {};
    return {ambientGwl: {
        type: "line", yMin: depth, yMax: depth, borderColor: "#0284c7",
        borderWidth: 2, borderDash: [6, 4],
        label: {display: true, content: `Ambient GWL (${depth.toFixed(2)} m)`, position: "end"}
    }};
}

function showCriticalDuration() {
    if (!simulationData || !simulationData.model_runs || !simulationData.model_runs.length) return;
    const cd = simulationData.model_runs[0].depth_summary.critical_duration_minutes;
    const durSelect = document.getElementById("dashboard-duration-select");
    durSelect.value = cd;
    renderResultsDashboard();
}

function showCriticalDrawdown() {
    if (!simulationData || !simulationData.model_runs || !simulationData.model_runs.length) return;
    const cd = simulationData.model_runs[0].drawdown_summary.critical_duration_minutes;
    const durSelect = document.getElementById("dashboard-duration-select");
    durSelect.value = cd;
    renderResultsDashboard();
}

// Open the Maintenance Planning tab WITHOUT running. The user reviews/edits the
// clogging inputs (analysis years, final clogged K, final thickness) and then
// presses "Run Analysis" inside the tab to start. (Previously the dashboard
// button auto-ran the analysis with the default values, which was a bug.)
function openMaintenancePlanning() {
    const tabBtn = document.querySelector('.tab-btn[data-tab="tab-clogging"]');
    if (tabBtn) tabBtn.click();
}

async function runCloggingAnalysis() {
    if (TUTORIAL_MODE) {
        alert("The tutorial does not submit maintenance analyses. Run this in your own design session.");
        return;
    }
    if (!simulationData || !lastSimRequest) {
        alert("Please run a base simulation first.");
        return;
    }

    const cloggingYrs = parseInt(document.getElementById("inp-clog-years").value);
    const finalK = parseFloat(document.getElementById("inp-clog-k").value);
    const finalLRaw = document.getElementById("inp-clog-l").value;
    const finalL = finalLRaw ? parseFloat(finalLRaw) : null;

    if (isNaN(cloggingYrs) || isNaN(finalK) || (finalL !== null && isNaN(finalL))) {
        alert("Please enter valid clogging parameters.");
        return;
    }

    let cd = 60;
    const selectedModel = simulationData.selected_model || "green_ampt_hantush";
    if (simulationData.model_runs) {
        const run = simulationData.model_runs.find(r => r.model_key === selectedModel) || simulationData.model_runs[0];
        if (run) {
            const sum = run.depth_summary || run.summary;
            if (sum) {
                cd = sum.critical_duration_minutes || sum.duration_minutes || 60;
            }
        }
    }

    const payload = {
        // Reuse the EXACT design-run parameters so year 0 reproduces the
        // design assessment (same U, groundwater levels, design AEP, K, etc.).
      project_code: lastSimRequest.project_code,
      project_name: lastSimRequest.project_name,
      scenario_name: lastSimRequest.scenario_name,
        latitude: lastSimRequest.latitude,
        longitude: lastSimRequest.longitude,
        catchments: lastSimRequest.catchments,
        design_aep_percent: lastSimRequest.design_aep_percent,
        critical_duration_minutes: cd,
        critical_pattern_rank: lastSimRequest.pattern_rank,
        first_flush_calculation: !!lastSimRequest.first_flush_calculation,
        basin_base_length_m: lastSimRequest.basin_base_length_m,
        basin_base_width_m: lastSimRequest.basin_base_width_m,
        basin_side_slope_ratio: lastSimRequest.basin_side_slope_ratio,
        basin_max_depth_m: lastSimRequest.basin_max_depth_m,
        geometry_mode: lastSimRequest.geometry_mode || "trapezoidal",
        stage_storage: lastSimRequest.stage_storage || [],
        aspect_ratio: lastSimRequest.aspect_ratio || 1.5,
        effective_floor_m_ahd: lastSimRequest.effective_floor_m_ahd ?? null,
        hantush_area_m2: lastSimRequest.hantush_area_m2 ?? null,
        initial_moisture_deficit: lastSimRequest.initial_moisture_deficit,
        capillary_suction_head_m: lastSimRequest.capillary_suction_head_m,
        specific_yield: lastSimRequest.specific_yield,
        mound_rise_alpha: lastSimRequest.mound_rise_alpha,
        vertical_k_mm_per_hr: lastSimRequest.vertical_k_mm_per_hr,
        horizontal_k_mm_per_hr: lastSimRequest.horizontal_k_mm_per_hr,
        soil_moderation_factor: lastSimRequest.soil_moderation_factor,
        surface_level_m_ahd: lastSimRequest.surface_level_m_ahd,
        design_gwl_m_ahd: lastSimRequest.design_gwl_m_ahd,
        initial_depth_m: lastSimRequest.initial_depth_m,
        base_aquifer_level_m_ahd: lastSimRequest.base_aquifer_level_m_ahd,
        basin_side_infil_enabled: lastSimRequest.basin_side_infil_enabled,
        basin_use_clogged_layer: lastSimRequest.basin_use_clogged_layer,
        basin_clogged_k_m_per_day: lastSimRequest.basin_clogged_k_m_per_day,
        basin_clogged_thickness_m: lastSimRequest.basin_clogged_thickness_m,
        clogging_mode: lastSimRequest.clogging_mode,
        batter_clogged_k_m_per_day: lastSimRequest.batter_clogged_k_m_per_day,
        batter_clogged_thickness_m: lastSimRequest.batter_clogged_thickness_m,
        clogging_years: cloggingYrs,
        final_k_cl_m_per_day: finalK,
        final_l_cl_m: finalL,
        use_live_data: lastSimRequest.use_live_data,
        climate_scenario: lastSimRequest.climate_scenario,
        climate_epoch: lastSimRequest.climate_epoch,
        external_hydrographs: lastSimRequest.external_hydrographs || []
    };

    // ── UI: show progress panel, reset state ──────────────────────────
    const loading = document.getElementById("clogging-loading");
    const loadingText = document.getElementById("clogging-loading-text");
    const progressBar = document.getElementById("clogging-progress-bar");
    const chartContainer = document.getElementById("clogging-chart-container");
    const tableContainer = document.getElementById("clogging-table-container");
    const dashboard = document.getElementById("clogging-dashboard");
    const tableBody = document.getElementById("clogging-table-body");

    loading.style.display = "";
    chartContainer.style.display = "none";
    tableContainer.style.display = "none";
    dashboard.style.display = "none";
    if (progressBar) progressBar.style.width = "0%";
    if (loadingText) loadingText.textContent = "Submitting request — fetching ARR rainfall data…";
    tableBody.innerHTML = "";
    cloggingTimelineData = null;
    cloggingSelectedYearRow = null;

    const elapsedEl = document.getElementById("clogging-loading-elapsed");
    const cloggingStartTime = Date.now();
    let cloggingTimer = null;
    if (elapsedEl) {
        elapsedEl.textContent = "(0s)";
        cloggingTimer = setInterval(() => {
            elapsedEl.textContent = `(${Math.round((Date.now() - cloggingStartTime) / 1000)}s)`;
        }, 1000);
    }

    try {
        payload.project_code = document.getElementById("inp-project-code").value.trim() || null;
        const result = await submitAnalysis("/api/analyses/clogging", payload, (event) => {
          if (event.type !== "progress") return;
          if (event.phase === "setup") {
            if (loadingText) loadingText.textContent = event.message || "Preparing hydrology...";
            if (progressBar) progressBar.style.width = "5%";
          } else if (event.phase === "routing") {
            const pct = event.total > 0 ? (event.step / event.total) * 90 + 5 : 50;
            if (progressBar) progressBar.style.width = pct.toFixed(1) + "%";
            if (loadingText) loadingText.textContent = `Routing year ${event.year} of ${event.total - 1}...`;
          }
        });

        if (progressBar) progressBar.style.width = "100%";
        if (loadingText) loadingText.textContent = "Done.";
        cloggingTimelineData = result;
        tableBody.innerHTML = "";
        result.timeline.forEach(appendCloggingYearRow);
        renderCloggingSummaryChart(result);
        tableContainer.style.display = "";

        // Auto-select the final year so the dashboard isn't empty.
        if (cloggingTimelineData && cloggingTimelineData.timeline.length > 0) {
            renderCloggingYearDashboard(cloggingTimelineData.timeline.length - 1);
        }
    } catch (e) {
        alert("Clogging analysis failed: " + e.message);
    } finally {
        loading.style.display = "none";
        chartContainer.style.display = "";
        if (cloggingTimer) clearInterval(cloggingTimer);
    }
}


/** Append one year's result as a clickable row in the clogging table.
 *  Header columns: Year | Clogged K (m/day) | Clogged Thickness (m) |
 *  Peak Depth (m) | Drain Time (hours). Spill status is shown via a
 *  highlight + title tooltip (kept off the visible columns to match the
 *  existing 5-column table header). */
function appendCloggingYearRow(yearResult) {
    const tableBody = document.getElementById("clogging-table-body");
    const row = document.createElement("tr");
    row.style.cursor = "pointer";
    row.dataset.year = yearResult.year;
    if (yearResult.spilled) {
        row.style.background = "#fee2e2";
        row.title = "Basin overtops in this year (peak depth exceeds max depth).";
    }
    row.innerHTML =
        "<td>" + yearResult.year + "</td>" +
        "<td>" + Number(yearResult.k_cl_m_per_day).toFixed(4) + "</td>" +
        "<td>" + Number(yearResult.l_cl_m).toFixed(4) + "</td>" +
        "<td>" + Number(yearResult.peak_depth_m).toFixed(3) + "</td>" +
        "<td>" + Number(yearResult.drain_time_hours).toFixed(2) + "</td>";
    row.addEventListener("click", function () {
        renderCloggingYearDashboard(Number(row.dataset.year));
    });
    tableBody.appendChild(row);
}


/** Render the summary timeline chart (drain time + peak depth vs year). */
function renderCloggingSummaryChart(data) {
    const years = data.timeline.map(d => d.year);
    const drainTimes = data.timeline.map(d => d.drain_time_hours);
    const depths = data.timeline.map(d => d.peak_depth_m);
    const kcl = data.timeline.map(d => d.k_cl_m_per_day);
    const lcl = data.timeline.map(d => d.l_cl_m);

    const ctx = document.getElementById("clogging-chart").getContext("2d");
    if (dashboardCloggingChartInstance) dashboardCloggingChartInstance.destroy();

    dashboardCloggingChartInstance = new Chart(ctx, {
        type: 'line',
        data: {
            labels: years,
            datasets: [
                {
                    label: 'Drawdown Time (hrs)',
                    data: drainTimes,
                    borderColor: '#d97706',
                    backgroundColor: 'rgba(217, 119, 6, 0.2)',
                    borderWidth: 3,
                    fill: true,
                    tension: 0.2,
                    yAxisID: 'y'
                },
                {
                    label: 'Peak Depth (m)',
                    data: depths,
                    borderColor: '#2563eb',
                    borderWidth: 2,
                    borderDash: [5, 5],
                    fill: false,
                    tension: 0.2,
                    yAxisID: 'y1'
                },
                {
                    label: 'Clogged K (m/day)',
                    data: kcl,
                    borderColor: '#16a34a',
                    borderWidth: 2,
                    pointStyle: 'rectRot',
                    fill: false,
                    tension: 0.2,
                    yAxisID: 'y2'
                }
            ]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                title: { display: true, text: `Projected Clogging Impact - Year 0: ${lastSimRequest.basin_use_clogged_layer ? "Clogged Design / Existing Condition" : "Clean Soil"}`, font: { size: 14 } },
                legend: { display: true, position: 'bottom' },
                tooltip: {
                    callbacks: {
                        afterBody: function (items) {
                            const i = items[0].dataIndex;
                            return [
                                "Clogged K: " + Number(kcl[i]).toFixed(3) + " m/day",
                                "Clogged thickness: " + Number(lcl[i]).toFixed(3) + " m",
                            ];
                        }
                    }
                }
            },
            scales: {
                x: { title: { display: true, text: "Years since commissioning" } },
                y: {
                    type: 'linear',
                    display: true,
                    position: 'left',
                    title: { display: true, text: "Drawdown Time (hours)" }, min: 0
                },
                y1: {
                    type: 'linear',
                    display: true,
                    position: 'right',
                    title: { display: true, text: "Peak Depth (m)" }, min: 0,
                    grid: { drawOnChartArea: false }
                },
                y2: {
                    type: 'linear',
                    display: false,   // hidden axis — Clogged K scaling only (shown via tooltip + legend)
                    position: 'right',
                    min: 0
                }
            }
        }
    });
}


/** Render the ponded-depth + drawdown timeseries for the selected clogging
 *  year into the dashboard canvases.
 *
 *  - clog-chart-stage   : ponded depth (m) vs time, depth-critical event
 *  - clog-chart-mound   : drawdown (recession) depth (m) vs time, drawdown-critical event
 *  - clog-chart-infil / clog-chart-cuminfil : hidden (not used for this view)
 */
function renderCloggingYearDashboard(yearIdx) {
    if (!cloggingTimelineData || !cloggingTimelineData.timeline) return;
    const yr = cloggingTimelineData.timeline[yearIdx];
    if (!yr) return;

    cloggingSelectedYearRow = yearIdx;

    // Highlight the selected row; clear the others.
    document.querySelectorAll("#clogging-table-body tr").forEach(function (tr) {
        tr.style.outline = (Number(tr.dataset.year) === yr.year) ? "2px solid #2563eb" : "";
        if (Number(tr.dataset.year) !== yr.year && tr.style.background === "rgb(37, 99, 235)") {
            tr.style.background = "";
        }
    });

    const dashboard = document.getElementById("clogging-dashboard");
    const title = document.getElementById("clogging-dash-title");
    if (title) {
        title.textContent = "Year " + yr.year + " — Clogged K = " +
            Number(yr.k_cl_m_per_day).toFixed(3) + " m/day, Thickness = " +
            Number(yr.l_cl_m).toFixed(3) + " m" + (yr.spilled ? "  (⚠ overtops)" : "");
    }
    dashboard.style.display = "";

    const tsDepth = yr.timeseries;            // depth-critical event timeseries
    const tsDrawdown = yr.timeseries_drawdown; // drawdown-critical event timeseries
    if (!tsDepth || !tsDrawdown) return;

    // ── Ponded depth chart (depth-critical event) ──────────────────────
    const stageCanvas = document.getElementById("clog-chart-stage");
    if (clogYearDepthChartInstance) clogYearDepthChartInstance.destroy();
    clogYearDepthChartInstance = new Chart(stageCanvas.getContext("2d"), {
        type: 'line',
        data: {
            datasets: [{
                label: 'Ponded depth (m)',
                data: tsDepth.time_minutes.map((time, index) => ({ x: time, y: tsDepth.depth_m[index] })),
                borderColor: '#2563eb',
                backgroundColor: 'rgba(37, 99, 235, 0.18)',
                borderWidth: 2,
                fill: true,
                tension: 0.2,
                pointRadius: 0
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                title: { display: true, text: "Ponded Depth — Year " + yr.year + " (depth-critical)", font: { size: 13 } },
                legend: { display: false }
            },
            scales: {
                x: { type: "linear", ...dayTickOptions(), title: { display: true, text: "Time (minutes)" } },
                y: { title: { display: true, text: "Depth (m)" }, min: 0 }
            }
        }
    });

    // ── Drawdown chart (drawdown-critical event recession) ─────────────
    const ddCanvas = document.getElementById("clog-chart-mound");
    if (clogYearDrawdownChartInstance) clogYearDrawdownChartInstance.destroy();
    clogYearDrawdownChartInstance = new Chart(ddCanvas.getContext("2d"), {
        type: 'line',
        data: {
            datasets: [{
                label: 'Ponded depth — drawdown (m)',
                data: tsDrawdown.time_minutes.map((time, index) => ({ x: time, y: tsDrawdown.depth_m[index] })),
                borderColor: '#d97706',
                backgroundColor: 'rgba(217, 119, 6, 0.18)',
                borderWidth: 2,
                fill: true,
                tension: 0.2,
                pointRadius: 0
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                title: { display: true, text: "Drawdown — Year " + yr.year + " (drawdown-critical)", font: { size: 13 } },
                legend: { display: false }
            },
            scales: {
                x: { type: "linear", ...dayTickOptions(), title: { display: true, text: "Time (minutes)" } },
                y: { title: { display: true, text: "Depth (m)" }, min: 0 }
            }
        }
    });

    // Hide the two unused canvases for this view.
    const infilCard = document.getElementById("clog-chart-infil");
    const cumInfilCard = document.getElementById("clog-chart-cuminfil");
    if (infilCard && infilCard.parentElement) infilCard.parentElement.style.display = "none";
    if (cumInfilCard && cumInfilCard.parentElement) cumInfilCard.parentElement.style.display = "none";
}


// ── PDF Report ──────────────────────────────────────────────────────────
// Renders a Chart.js config onto a detached canvas and returns a PNG data URL.
function _renderChartToImage(config, width = 920, height = 440) {
    const holder = document.createElement("div");
    holder.style.cssText =
        `position:absolute;left:-10000px;top:0;width:${width}px;height:${height}px;`;
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    holder.appendChild(canvas);
    document.body.appendChild(holder);
    config.options = config.options || {};
    config.options.responsive = false;
    config.options.maintainAspectRatio = false;
    config.options.animation = false;
    config.options.devicePixelRatio = 2;
    let url = null;
    try {
        const chart = new Chart(canvas.getContext("2d"), config);
        url = chart.toBase64Image("image/png", 1.0);
        chart.destroy();
    } catch (e) {
        console.warn("chart image failed:", e);
    }
    document.body.removeChild(holder);
    return url ? { url, w: width, h: height } : null;
}

// Ponded-depth-vs-time chart (all patterns, median highlighted) for one duration.
function _pondedDepthImage(data, dur, title, fallbackSeries) {
    const times = data.basin_routing_times?.[dur] || fallbackSeries?.time_minutes;
    const depthsByPattern = data.basin_routing_depths?.[dur] ||
        (fallbackSeries?.depth_m ? { 4: fallbackSeries.depth_m } : null);
    if (!times) return null;
    if (!depthsByPattern) return null;
    const allowable = data?.basin_geometry?.max_depth_m || parseFloat(document.getElementById("inp-basin-depth").value) || 1.2;

    let peaks = [], peakMap = {};
    for (const [rank, depths] of Object.entries(depthsByPattern)) {
        const p = Math.max(...depths); peaks.push(p); peakMap[rank] = p;
    }
    peaks.sort((a, b) => a - b);
    const medianPeak = peaks.length ? peaks[Math.floor(peaks.length / 2)] : 0;
    let medianPattern = null, minDiff = Infinity;
    for (const [rank, p] of Object.entries(peakMap)) {
        const d = Math.abs(p - medianPeak);
        if (d < minDiff) { minDiff = d; medianPattern = rank; }
    }
    const datasets = [];
    for (const [rank, depths] of Object.entries(depthsByPattern)) {
        const isMed = rank === medianPattern;
        const eventTimes = data.basin_routing_balance?.[dur]?.[rank]?.time_minutes;
        const plotTimes = eventTimes?.length === depths.length + 1 ? eventTimes.slice(1)
            : eventTimes?.length === depths.length ? eventTimes : times;
        datasets.push({
            label: `Pattern ${rank}`,
            data: depths.map((depth, i) => ({ x: plotTimes[i], y: depth })),
            borderColor: isMed ? "#1a6b4f" : "rgba(100,116,139,0.35)",
            borderWidth: isMed ? 3 : 1,
            pointRadius: 0, fill: false, tension: 0.1,
        });
    }
    return _renderChartToImage({
        type: "line",
        data: { datasets },
        options: {
            plugins: {
                title: { display: true, text: title, font: { size: 15 } },
                legend: { display: false },
                annotation: {
                    annotations: {
                        allow: {
                            type: "line", yMin: allowable, yMax: allowable,
                            borderColor: "red", borderWidth: 2, borderDash: [5, 5],
                            label: { display: true, content: `Allowable ${allowable.toFixed(2)} m`, position: "start" },
                        },
                        ...ambientGroundwaterAnnotation()
                    },
                },
            },
            scales: {
                x: { type: "linear", ...dayTickOptions(), title: { display: true, text: "Time (minutes)" } },
                y: { title: { display: true, text: "Water Depth (m)" }, min: 0 },
                ...elevationScale(data),
            },
        },
    });
}

// Clogging timeline chart (drawdown time + peak depth vs year).
function _cloggingTimelineImage(timeline) {
    const years = timeline.map(d => d.year);
    return _renderChartToImage({
        type: "line",
        data: {
            labels: years,
            datasets: [
                {
                    label: "Drawdown Time (hrs)", data: timeline.map(d => d.drain_time_hours),
                    borderColor: "#d97706", backgroundColor: "rgba(217,119,6,0.2)",
                    borderWidth: 3, fill: true, tension: 0.2, yAxisID: "y", pointRadius: 0,
                },
                {
                    label: "Peak Depth (m)", data: timeline.map(d => d.peak_depth_m),
                    borderColor: "#2563eb", borderWidth: 2, borderDash: [5, 5],
                    fill: false, tension: 0.2, yAxisID: "y1", pointRadius: 0,
                },
            ],
        },
        options: {
            plugins: {
                title: { display: true, text: "Projected Clogging Impact over Time", font: { size: 15 } },
                legend: { display: true, position: "bottom" },
            },
            scales: {
                x: { title: { display: true, text: "Years since commissioning" } },
                y: { position: "left", title: { display: true, text: "Drawdown Time (hours)" }, min: 0 },
                y1: { position: "right", title: { display: true, text: "Peak Depth (m)" }, min: 0, grid: { drawOnChartArea: false } },
            },
        },
    });
}

function _canvasImage(id) {
    const c = document.getElementById(id);
    if (!c || !c.width || !c.height) return null;
    try {
        return { url: c.toDataURL("image/png"), w: c.width, h: c.height };
    } catch (e) {
        return null;
    }
}

// Export the full design-storm runoff hydrographs as a CSV download.
// Long format: Hydrograph, Time_min, Discharge_cms (handles varying
// timesteps/lengths across storms cleanly).
function exportHydrographsCsv() {
    const hydros = (simulationData && simulationData.hydrographs) || [];
    if (!hydros.length) return;
    const rows = [["Hydrograph", "Time_min", "Discharge_cms"]];
    hydros.forEach((h) => {
        const dt = h.timestep_minutes || 1;
        (h.discharge_cms || []).forEach((q, i) => {
            rows.push([h.key, (i * dt).toFixed(2), Number(q).toFixed(6)]);
        });
    });
    const csv = rows
        .map((r) => r.map((c) => {
            const s = String(c);
            return /[",\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
        }).join(","))
        .join("\r\n");
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `GAH3D_Hydrographs_${(simulationData.project_name || "basin").replace(/[^a-z0-9]/gi, "_")}.csv`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
}

function generateReport() {
    if (TUTORIAL_MODE) {
        alert("Reports are disabled in the demonstration. Generate a report from your own completed analysis.");
        return;
    }
    try {
        _generateReport();
    } catch (error) {
        console.error("Report generation failed:", error);
        alert("Report generation failed. Please check the browser console for details and try again.");
    }
}

function _generateReport() {
    if (!simulationData) {
        alert("Please run a simulation first.");
        return;
    }
    if (typeof window.jspdf === "undefined" || !window.jspdf.jsPDF) {
        alert("PDF library failed to load. Check your internet connection and try again.");
        return;
    }

    const { jsPDF } = window.jspdf;
    const doc = new jsPDF({ unit: "pt", format: "a4" });
    const pageW = doc.internal.pageSize.getWidth();
    const pageH = doc.internal.pageSize.getHeight();
    const margin = 40;
    const contentW = pageW - 2 * margin;
    let y = margin;

    const GREEN = [26, 107, 79];
    const INK = [30, 41, 59];

    function ensure(space) {
        if (y + space > pageH - margin) { doc.addPage(); y = margin; }
    }
    function heading(text, size = 14, gap = 8) {
        ensure(size + 14);
        doc.setFont("helvetica", "bold"); doc.setFontSize(size);
        doc.setTextColor(...GREEN); doc.text(text, margin, y);
        y += size + gap; doc.setTextColor(...INK);
    }
    function kv(label, value) {
        doc.setFont("helvetica", "bold"); doc.setFontSize(9); doc.setTextColor(...INK);
        const lines = doc.splitTextToSize(String(value), contentW - 165);
        ensure(Math.max(14, lines.length * 12));
        doc.text(String(label), margin, y);
        doc.setFont("helvetica", "normal");
        doc.text(lines, margin + 165, y);
        y += Math.max(13, lines.length * 12);
    }
    function para(text) {
        doc.setFont("helvetica", "normal"); doc.setFontSize(9); doc.setTextColor(...INK);
        const lines = doc.splitTextToSize(String(text), contentW);
        lines.forEach(line => {
            ensure(14);
            doc.text(line, margin, y);
            y += 12;
        });
        y += 4;
    }
    function image(img, caption, maxW) {
        if (!img) return;
        const drawW = Math.min(maxW || contentW, contentW,
            (pageH - 2 * margin - 24) * img.w / img.h);
        const drawH = drawW * img.h / img.w;
        ensure(drawH + (caption ? 16 : 6));
        doc.addImage(img.url, "PNG", margin, y, drawW, drawH);
        y += drawH + 4;
        if (caption) {
            doc.setFont("helvetica", "italic"); doc.setFontSize(8); doc.setTextColor(100, 116, 139);
            doc.text(caption, margin, y); y += 12; doc.setTextColor(...INK);
        }
    }
    function table(head, body) {
        ensure(40);
        doc.autoTable({
            head: [head], body: body, startY: y,
            margin: { top: margin, bottom: margin, left: margin, right: margin },
            styles: { fontSize: 8, cellPadding: 3 },
            headStyles: { fillColor: GREEN, textColor: 255 },
            theme: "grid",
        });
        y = doc.lastAutoTable.finalY + 12;
    }

    // ── Gather inputs ──
    const lat = document.getElementById("inp-lat").value;
    const lng = document.getElementById("inp-lng").value;
    const aeps = Array.from(document.getElementById("inp-aeps").selectedOptions).map(o => o.text).join(", ");
    const durations = getSelectedDurations().join(", ");
    const kv_v = document.getElementById("inp-kv").value;
    const kh_v = document.getElementById("inp-kh").value;
    const u_v = document.getElementById("inp-safety").value;
    const bl = document.getElementById("inp-basin-length").value;
    const bw = document.getElementById("inp-basin-width").value;
    const bs = document.getElementById("inp-basin-side-slope").value;
    const bd = document.getElementById("inp-basin-depth").value;
    const deficit = document.getElementById("inp-basin-deficit").value;
    const suction = document.getElementById("inp-basin-suction").value;
    const sy = document.getElementById("inp-basin-specific-yield").value;
    const soilProfile = document.getElementById("inp-basin-soil-profile").value;
    const paramMode = document.getElementById("inp-basin-param-mode").value;
    const invertLvl = document.getElementById("inp-surface-lvl").value;
    const gwl = document.getElementById("inp-design-gwl").value;
    const baseAq = document.getElementById("inp-base-aquifer-lvl").value;
    const depthToGw = (parseFloat(invertLvl) - parseFloat(gwl));
    const stageGeometry = simulationData.basin_geometry?.geometry_mode === "stage_storage"
        ? simulationData.basin_geometry : null;
    const ccLabel = simulationData.climate_scenario_label || "Historical";
    const scenarioName = simulationData.scenario_name || "Scenario 1";
    const projectCode = document.getElementById("inp-project-code").value.trim() || "Not specified";

    // ── Title ──
    doc.setFont("helvetica", "bold"); doc.setFontSize(20); doc.setTextColor(...GREEN);
    doc.text("GAH-3D Basin Design Report", margin, y); y += 24;
    doc.setFontSize(12); doc.setTextColor(...INK);
    doc.text(simulationData.project_name || "Infiltration Basin", margin, y); y += 16;
    doc.setFont("helvetica", "normal"); doc.setFontSize(9); doc.setTextColor(100, 116, 139);
    doc.text(`Scenario: ${scenarioName}  |  Project code: ${projectCode}`, margin, y); y += 12;
    doc.text(`Generated ${new Date().toLocaleString()}  |  Climate scenario: ${ccLabel}`, margin, y);
    y += 18; doc.setTextColor(...INK);

    // ── 1. Location ──
    heading("1. Site Location");
    kv("Latitude", lat);
    kv("Longitude", lng);

    // ── 2. Hydrology ──
    heading("2. Hydrology");
    kv("AEP(s) analysed", aeps);
    kv("Storm durations (min)", durations || "Default set");
    kv("Climate scenario", ccLabel);
    if (catchments && catchments.length) {
        table(
            ["Catchment", "Area (ha)", "Paved %", "Supp. %", "Grassed %"],
            catchments.map((c, i) => [
                c.name || `Catchment ${i + 1}`,
                Number(c.area_ha).toFixed(3),
                (c.paved_fraction * 100).toFixed(0),
                (c.supplementary_fraction * 100).toFixed(0),
                (c.grassed_fraction * 100).toFixed(0),
            ])
        );
    }
    para("Full design-storm runoff hydrographs are exported separately as a CSV file " +
        "(downloaded alongside this report).");

    // ── 3. Soil parameters ──
    heading("3. Soil Parameters");
    kv("Vertical conductivity (Kv)", `${kv_v} m/day`);
    kv("Horizontal conductivity (Kh)", kh_v ? `${kh_v} m/day` : `Default anisotropic (Kh = 5xKv = ${(kv_v * 5).toFixed(1)} m/day)`);
    kv("Soil moderation factor (U)", u_v);
    kv("Soil-type default", soilProfile);
    kv("Parameter mode", paramMode === "custom" ? "Custom values" : "Soil-type defaults");
    kv("Initial moisture deficit (delta-theta)", deficit);
    kv("Capillary suction head (psi)", `${suction} m`);
    kv("Routing model", simulationData.selected_model || "Green-Ampt/Hantush");
    kv("Side / batter infiltration", lastSimRequest.basin_side_infil_enabled ? "Enabled" : "Disabled");
    kv("Primary run condition", lastSimRequest.basin_use_clogged_layer ? "Clogged Design / Existing Condition" : "Clean Soil");
    if (lastSimRequest.basin_use_clogged_layer) {
        const modeLabels = {uniform: "Uniform (Base & Batters)", base_only: "Base Only (Clean Batters)", separate: "Separate Base & Batters"};
        kv("Clogging mode", lastSimRequest.basin_side_infil_enabled ? modeLabels[lastSimRequest.clogging_mode] : "Base only (batters disabled)");
        kv("Base clogged K / thickness", `${lastSimRequest.basin_clogged_k_m_per_day} m/day / ${lastSimRequest.basin_clogged_thickness_m} m`);
        if (lastSimRequest.basin_side_infil_enabled) {
            if (lastSimRequest.clogging_mode === "base_only") {
                kv("Batter clogging", "Clean soil (no clogged layer)");
            } else {
                const batterK = lastSimRequest.clogging_mode === "uniform"
                    ? lastSimRequest.basin_clogged_k_m_per_day : lastSimRequest.batter_clogged_k_m_per_day;
                const batterThickness = lastSimRequest.clogging_mode === "uniform"
                    ? lastSimRequest.basin_clogged_thickness_m : lastSimRequest.batter_clogged_thickness_m;
                kv("Batter clogged K / thickness", `${batterK} m/day / ${batterThickness} m`);
            }
        }
    }

    // ── 4. Groundwater ──
    heading("4. Groundwater");
    kv("Specific yield (Sy)", sy);
    kv("Mound rise factor (alpha)", lastSimRequest.mound_rise_alpha);
    kv("Basin invert level", `${stageGeometry ? stageGeometry.invert_m_ahd : invertLvl} m AHD`);
    kv("Design groundwater level", `${gwl} m AHD`);
    const ambientDepth = Math.max(0, lastSimRequest.design_gwl_m_ahd - lastSimRequest.surface_level_m_ahd);
    kv("Specified initial water depth", `${lastSimRequest.initial_depth_m} m`);
    if (ambientDepth > 0) {
        kv("Ambient standing-water depth", `${ambientDepth.toFixed(2)} m`);
        kv("Starting water depth", `${Math.max(ambientDepth, lastSimRequest.initial_depth_m).toFixed(2)} m`);
    }
    kv("Base aquifer level", `${baseAq} m AHD`);
    const effectiveFloor = stageGeometry ? stageGeometry.effective_floor_m_ahd : Number(invertLvl);
    kv("Groundwater-connected", Number(gwl) >= effectiveFloor ? "Yes" : "No");
    if (stageGeometry) {
        kv("Effective floor (Zeff)", `${stageGeometry.effective_floor_m_ahd.toFixed(2)} m AHD`);
        const clearance = effectiveFloor - Number(gwl);
        kv("Groundwater relative to Zeff", `${Math.abs(clearance).toFixed(2)} m ${clearance < 0 ? "above" : "below"} Zeff`);
    } else {
        kv("Groundwater relative to invert", `${isNaN(depthToGw) ? "-" : Math.abs(depthToGw).toFixed(2)} m ${depthToGw < 0 ? "above" : "below"} invert`);
    }

    // ── 5. Geometry: cross-section + plan ──
    heading("5. Basin Geometry - Section & Plan");
    if (stageGeometry) {
        kv("Geometry mode", document.getElementById("inp-geometry-mode").value === "dem"
            ? "DEM-derived stage-storage" : "Stage-storage table");
        kv("Equivalent Hantush L x W", `${stageGeometry.base_length_m.toFixed(2)} m x ${stageGeometry.base_width_m.toFixed(2)} m`);
        kv("Aspect ratio", stageGeometry.aspect_ratio);
        if (document.getElementById("inp-geometry-mode").value === "dem") {
            kv("Pseudo-base depth", `${document.getElementById("dem-base-slider").value}%`);
        }
        kv("Crest elevation", `${stageGeometry.crest_m_ahd.toFixed(2)} m AHD`);
        kv("Maximum depth", `${stageGeometry.max_depth_m.toFixed(2)} m`);
        kv("Maximum storage", `${stageGeometry.max_storage_m3.toFixed(2)} m³`);
    } else {
        kv("Base length x width", `${bl} m x ${bw} m`);
        kv("Side slope", `1 : ${bs}`);
        kv("Maximum depth", `${bd} m`);
        const depth = Number(bd), slope = Number(bs);
        const capacity = Number(bl) * Number(bw) * depth + slope * (Number(bl) + Number(bw)) * depth ** 2
            + (4 / 3) * slope ** 2 * depth ** 3;
        kv("Crest elevation", `${(Number(invertLvl) + depth).toFixed(2)} m AHD`);
        kv("Maximum storage", `${capacity.toFixed(2)} m³`);
    }
    if (stageGeometry && document.getElementById("inp-geometry-mode").value === "dem" && demExtraction) {
        para("DEM elevations retain the vertical datum supplied in the file; confirm that it is mAHD before interpreting reported elevations.");
        const gridMetadata = demExtraction.grid_metadata || demGridMetadata;
        if (gridMetadata) {
            kv("DEM grid", gridMetadata.name);
            kv("DEM horizontal datum", gridMetadata.datum);
            kv("Grid central scale factor", gridMetadata.scale_factor ?? "Not specified");
        } else {
            kv("DEM grid", document.getElementById("dem-crs-detected").textContent);
        }
        const warnings = [...(demExtraction.warnings || [])];
        warnings.push(...(gridMetadata?.warnings || []));
        if (demExtraction.z_crest > demExtraction.spill_elevation_m_ahd) {
            warnings.push(`Crest exceeds the connected spill elevation (${demExtraction.spill_elevation_m_ahd.toFixed(2)} m AHD); external terrain may be included.`);
        }
        if (warnings.length) {
            heading("DEM guardrail warnings", 11, 5);
            warnings.forEach(warning => para(warning));
        }
    }
    y += 4;
    image(_canvasImage("section-canvas"), stageGeometry
        ? "Equivalent section (schematic); peak ponded and mound levels shown."
        : "Cross-section (long axis). Water level & mound shown at critical event.", contentW);
    image(_canvasImage("plan-canvas"), stageGeometry
        ? "Stage-area and stage-storage curves; each horizontal axis spans its own maximum."
        : "Plan (top-down): base footprint, top-of-batter outline & structures.", contentW * 0.7);
    if (stageGeometry && document.getElementById("inp-geometry-mode").value === "dem") {
        image(_canvasImage("dem-canvas"), "DEM elevation preview (downsampled).", contentW * 0.7);
    }
    if (stageGeometry) {
        const hasWettedArea = stageGeometry.stage_storage.every(row => row.wetted_area_m2 != null);
        table(["Elevation (m AHD)", "Area (m²)", "Volume (m³)", ...(hasWettedArea ? ["Wetted area (m²)"] : [])],
            stageGeometry.stage_storage.map(row => [
                row.elevation_m_ahd.toFixed(3), row.area_m2.toFixed(3), row.volume_m3.toFixed(3),
                ...(hasWettedArea ? [row.wetted_area_m2.toFixed(3)] : []),
            ]));
    }

    // ── 6. Results ──
    doc.addPage(); y = margin;
    heading("6. Results Summary");
    if (simulationData.model_runs && simulationData.model_runs.length) {
        const run = simulationData.model_runs[0];
        const rows = [];
        const mkRow = (label, s) => [
            label, `${s.critical_duration_minutes} (Rank ${s.critical_pattern_rank})`,
            (s.max_storage_m3 || 0).toFixed(2), (s.peak_depth_m || 0).toFixed(3),
            (s.peak_mound_height_m || 0).toFixed(3),
            Number.isFinite(s.drain_time_hours) ? s.drain_time_hours.toFixed(2) : "-",
            s.spilled ? "Yes" : "No",
            (s.total_overflow_m3 || 0).toFixed(2),
        ];
        if (run.depth_summary) rows.push(mkRow("Critical Peak Depth", run.depth_summary));
        if (run.drawdown_summary) rows.push(mkRow("Critical Drawdown", run.drawdown_summary));
        table(
            ["Critical Event", "Dur (min)", "Peak Vol (m³)", "Peak Depth (m)", "Peak Mound (m)", "Drain (hrs)", "Exceeds?", "Spill (m³)"],
            rows
        );
        const last = values => values?.length ? values[values.length - 1] : null;
        const balanceRow = (label, series) => {
            if (!series) return null;
            const initial = series.initial_storage_m3 ?? 0;
            const inflow = last(series.cumulative_inflow_m3);
            const stored = last(series.storage_volume_m3);
            const infiltration = last(series.cumulative_infiltration_m3);
            const outlet = last(series.cumulative_structure_outflow_m3);
            if (![initial, inflow, stored, infiltration, outlet].every(Number.isFinite)) return null;
            const residual = initial + inflow - stored - infiltration - outlet;
            return [label, ...[initial, inflow, stored, infiltration, outlet, residual].map(value => value.toFixed(4))];
        };
        const balances = [
            balanceRow("Peak depth", run.timeseries),
            balanceRow("Drawdown", run.timeseries_drawdown),
        ].filter(Boolean);
        if (balances.length) {
            heading("Event mass balance (m³)", 11, 5);
            table(["Event", "Initial", "Inflow", "Final", "Infiltration", "Outlet", "Residual"], balances);
        }
    }
    if (simulationData.warnings?.length) {
        heading("Routing warnings", 11, 5);
        simulationData.warnings.forEach(warning => para(warning));
    }
    if (simulationData.first_flush) {
        const event = simulationData.first_flush;
        heading("First Flush Calculation - 1 EY, 1 hour", 11, 5);
        kv("Selected temporal pattern", `${event.pattern_rank} (fifth-highest peak depth)`);
        kv("Peak water level", `${Number(event.peak_water_level_m_ahd).toFixed(3)} m AHD`);
        kv("Peak depth", `${Number(event.peak_depth_m).toFixed(3)} m`);
        kv("Infiltrated volume", `${Number(event.total_infiltration_m3).toFixed(2)} m3 (routing period)`);
        para("Hydraulic screening only; annual pollutant removal is not calculated.");
        (event.warnings || []).forEach(warning => para(warning));
    }
    if (lastSimRequest.hydraulic_structures?.length) {
        heading("Hydraulic structures", 11, 5);
        const rows = lastSimRequest.hydraulic_structures.flatMap(structure =>
            Object.entries(structure)
                .filter(([key, value]) => key !== "type" && key !== "name" && value != null)
                .map(([key, value]) => [structure.name || structure.type, key.replaceAll("_", " "), String(value)]));
        if (rows.length) table(["Structure", "Parameter", "Value"], rows);
    }
    if (lastSimRequest.upstream_structure?.enabled) {
        heading("Upstream hydraulic structure", 11, 5);
        const u = lastSimRequest.upstream_structure;
        kv("Pit invert / grate", `${u.pit.invert_level_m_ahd.toFixed(2)} / ${u.pit.grate_level_m_ahd.toFixed(2)} m AHD`);
        kv("Pit sag storage", `${u.pit.sag_area_m2.toFixed(1)} m² (${u.pit.storage_mode})`);
        kv("Connecting pipe", `${u.pipe.diameter_mm} mm × ${u.pipe.length_m.toFixed(1)} m`);
        kv("Pipe inverts", `${u.pipe.upstream_invert_m_ahd.toFixed(2)} to ${u.pipe.downstream_invert_m_ahd.toFixed(2)} m AHD`);
        kv("Headwall", u.headwall.configuration.replaceAll("_", " "));
        kv("Parabolic verge", `Crest ${u.overflow_weir.crest_level_m_ahd.toFixed(2)} m AHD, Cd ${u.overflow_weir.discharge_coefficient.toFixed(2)}, W ${u.overflow_weir.reference_top_width_m.toFixed(1)} m at Href ${u.overflow_weir.reference_depth_m.toFixed(2)} m`);
        if (run0?.depth_summary?.upstream) {
            const us = run0.depth_summary.upstream;
            kv("Peak pit HGL", `${us.peak_pit_level_m_ahd.toFixed(3)} m AHD`);
            kv("Max surcharge", `${us.max_surcharge_depth_m.toFixed(3)} m`);
            kv("Peak pipe flow / velocity", `${us.peak_pipe_flow_m3s.toFixed(3)} m³/s / ${us.peak_pipe_velocity_m_s.toFixed(2)} m/s`);
            kv("Peak verge overflow", `${us.peak_weir_flow_m3s.toFixed(3)} m³/s`);
            kv("Volume split", `${(100 * us.pipe_volume_fraction).toFixed(1)}% pipe / ${(100 * us.weir_volume_fraction).toFixed(1)}% verge`);
            kv("Tailwater submergence", `${us.tailwater_submergence_duration_minutes.toFixed(1)} min`);
        }
    }
    // Median depth per duration
    const medianConfig = medianDepthChartConfig(simulationData);
    if (medianConfig) {
        const medImg = _renderChartToImage(medianConfig, 920, 300);
        if (!medImg) throw new Error("Could not render the median peak ponded depth chart.");
        image(medImg, "Median peak ponded depth for each storm duration (allowable depth dashed).", contentW);
    }

    // Critical ponded depth + drawdown graphs
    const run0 = simulationData.model_runs && simulationData.model_runs[0];
    if (run0) {
        const depthDur = run0.depth_summary.critical_duration_minutes;
        const ddDur = run0.drawdown_summary.critical_duration_minutes;
        heading("Critical Ponded Depth", 12, 6);
        image(_pondedDepthImage(simulationData, depthDur, `Ponded Depth \u2014 Critical Depth Event (${depthDur} min)`, run0.timeseries),
            null, contentW);
        heading("Critical Drawdown", 12, 6);
        image(_pondedDepthImage(simulationData, ddDur, `Ponded Depth \u2014 Critical Drawdown Event (${ddDur} min)`, run0.timeseries_drawdown),
            null, contentW);
        for (const [label, summary] of [["Critical depth", run0.depth_summary], ["Critical drawdown", run0.drawdown_summary]]) {
            const balance = simulationData.basin_routing_balance?.[summary.critical_duration_minutes]?.[summary.critical_pattern_rank]
                ?? simulationData.external_water_balance?.[summary.critical_pattern_rank - 1];
            const config = waterBalanceChartConfig(balance, `${label} event water balance`);
            if (balance && !config) throw new Error(`Invalid ${label.toLowerCase()} water-balance data.`);
            if (config) {
                heading(`${label} water balance`, 12, 6);
                const balanceImage = _renderChartToImage(config, 920, 350);
                if (!balanceImage) throw new Error(`Could not render the ${label.toLowerCase()} water-balance chart.`);
                image(balanceImage,
                    "Flows are timestep averages; water above the crest remains in storage.", contentW);
            }
        }
    }

    // ── 7. Clogging assessment ──
    doc.addPage(); y = margin;
    heading("7. Clogging Assessment (Maintenance Planning)");
    if (cloggingTimelineData && cloggingTimelineData.timeline && cloggingTimelineData.timeline.length > 0) {
        para("End-of-life performance with the agreed clogged layer applied over the analysis timeline. " +
            "Clogging parameters (K, thickness) and horizon should be agreed with the asset owner.");
        if (lastSimRequest.clogging_mode === "separate") {
            para("The base skin evolves over the timeline; the separate batter skin remains fixed at the design values.");
        }
        image(_cloggingTimelineImage(cloggingTimelineData.timeline),
            "Projected peak depth and drawdown time as the basin clogs.", contentW);
        table(
            ["Year", "Clogged K (m/day)", "Clogged Thick. (m)", "Peak Depth (m)", "Drawdown (hrs)", "Overtops?"],
            cloggingTimelineData.timeline.map(d => [
                d.year, Number(d.k_cl_m_per_day).toFixed(4), Number(d.l_cl_m).toFixed(4),
                Number(d.peak_depth_m).toFixed(3), Number(d.drain_time_hours).toFixed(2),
                d.spilled ? "Yes" : "No",
            ])
        );
    } else {
        para("Maintenance Planning was not run. End-of-life clogging performance has not been assessed in this report.");
    }

    // ── Appendix: Design Rainfall (IFD) & Temporal Patterns Used ──
    const ifdRows = simulationData.design_rainfalls_used || [];
    const patternRows = simulationData.temporal_patterns_used || [];
    if (ifdRows.length || patternRows.length) {
        doc.addPage(); y = margin;
        heading("Appendix: Design Rainfall & Temporal Patterns Used");
        para("Design rainfall depths and ARR temporal pattern events retrieved from the ARR Data Hub " +
            "(Default IFD, Current 2030 baseline) for the AEPs and durations analysed above.");
        if (ifdRows.length) {
            heading("Design Rainfall (IFD) Depths", 12, 6);
            table(
                ["AEP", "Duration (min)", "Depth (mm)", "Intensity (mm/hr)"],
                ifdRows.map(r => [r.aep, r.duration_minutes, r.depth_mm.toFixed(2), r.intensity_mm_per_hr.toFixed(2)])
            );
        }
        if (patternRows.length) {
            heading("ARR Temporal Patterns", 12, 6);
            table(
                ["AEP", "Duration (min)", "Rank", "Event ID", "Region", "Source AEP (%)"],
                patternRows.map(r => [
                    r.aep, r.duration_minutes, r.pattern_rank,
                    r.event_id || "-", r.region || "-",
                    r.source_aep_percent != null ? Number(r.source_aep_percent).toFixed(1) : "-",
                ])
            );
        }
    }

    heading("Data Sources & Attributions", 11, 5);
    para("Topography: DPIRD 2 Metre Contours © State of Western Australia (Department of Primary Industries and Regional Development), CC BY 4.0.");
    para("Groundwater contours: Gnangara–Jandakot Water Table Elevation (Contours, 2019 Max, DWER-100) © State of Western Australia (DWER); use is subject to the DWER Active Acceptance Licence.");
    para("Groundwater raster: Gnangara–Jandakot Water Table Elevation (Raster, 2019 Max, DWER-102) © State of Western Australia (Department of Water and Environmental Regulation), CC BY 4.0.");
    para("Soil landscape: DPIRD Best Available (DPIRD-027) © State of Western Australia (Department of Primary Industries and Regional Development), CC BY 4.0.");
    para("Aerial Imagery: Tiles © Esri — Source: Esri, Maxar, Earthstar Geographics, and the GIS User Community.");

    // Footer page numbers
    const pageCount = doc.internal.getNumberOfPages();
    for (let i = 1; i <= pageCount; i++) {
        doc.setPage(i);
        doc.setFont("helvetica", "normal"); doc.setFontSize(8); doc.setTextColor(150, 160, 175);
        doc.text(`BaSIM GAH-3D  -  Page ${i} of ${pageCount}`, margin, pageH - 20);
    }

    const fname = `GAH3D_Report_${(simulationData.project_name || "basin").replace(/[^a-z0-9]/gi, "_")}.pdf`;
    exportHydrographsCsv();
    doc.save(fname);
}


function renderTimeSeriesCharts(containerId, items, yLabel, valuesFn, dtFn, chartType) {
  const container = document.getElementById(containerId);
  container.innerHTML = "";
  if (!items.length) {
    container.innerHTML = `<p style="color:var(--muted);padding:1rem">No data.</p>`;
    return;
  }

  // Group by duration extracted from key
  const groups = {};
  items.forEach((item) => {
    // key looks like "5% 60min Rank 1"
    const durMatch = item.key.match(/(\d+)min/);
    const groupKey = durMatch ? `${durMatch[1]} min duration` : "All";
    if (!groups[groupKey]) groups[groupKey] = [];
    groups[groupKey].push(item);
  });

  for (const [groupLabel, series] of Object.entries(groups)) {
    const wrap = document.createElement("div");
    wrap.className = "chart-wrap";
    wrap.innerHTML = `<h4 style="font-size:.82rem;color:var(--muted);margin-bottom:.4rem">${groupLabel}</h4><canvas></canvas>`;
    container.appendChild(wrap);
    const canvas = wrap.querySelector("canvas");

    const datasets = series.map((s, i) => {
      const values = valuesFn(s);
      const dt = dtFn(s);
      return {
        label: s.key,
        data: values.map((v, j) => ({ x: j * dt, y: v })),
        borderColor: COLORS[i % COLORS.length],
        backgroundColor: COLORS[i % COLORS.length] + "44",
        borderWidth: chartType === "line" ? 2 : 1,
        pointRadius: 0,
        fill: chartType === "bar",
        tension: 0.3,
      };
    });

    const chart = new Chart(canvas, {
      type: chartType === "bar" ? "bar" : "line",
      data: { datasets },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: { mode: "index", intersect: false },
        plugins: {
          legend: { position: "bottom", labels: { font: { size: 11 } } },
        },
        scales: {
          x: {
            type: "linear",
            ...dayTickOptions(),
            title: { display: true, text: "Time (min)" },
          },
          y: {
            title: { display: true, text: yLabel },
            beginAtZero: true,
          },
        },
      },
    });
    chartInstances.push(chart);
  }
}

// ── Cumulative volume charts ────────────────────────────────────────────
function renderCumulativeVolumeCharts(hydrographs) {
  const container = document.getElementById("hydro-charts");
  container.innerHTML = "";
  if (!hydrographs || !hydrographs.length) {
    container.innerHTML = `<p style="color:var(--muted);padding:1rem">No data.</p>`;
    return;
  }

  // Parse key → { aep, dur, rank }
  function parseKey(k) {
    const m = k.match(/^(.+?)\s+(\d+)min\s+Rank\s+(\d+)$/);
    return m ? { aep: m[1], dur: parseInt(m[2]), rank: parseInt(m[3]) } : null;
  }

  // Build cumulative volume series for each hydrograph
  function cumVol(h) {
    const dt_s = h.timestep_minutes * 60;
    let acc = 0;
    return h.discharge_cms.map((q) => { acc += q * dt_s; return acc; });
  }

  // Group by AEP+Duration
  const groups = {};
  hydrographs.forEach((h) => {
    const p = parseKey(h.key);
    if (!p) return;
    const gk = `${p.aep} ${p.dur}min`;
    if (!groups[gk]) groups[gk] = { aep: p.aep, dur: p.dur, items: [] };
    groups[gk].items.push({ ...h, rank: p.rank });
  });

  // Sort items by rank and find the median (4th-highest volume = rank sorted by volume, index 3)
  const medianSeries = []; // for summary chart

  for (const [gk, grp] of Object.entries(groups)) {
    // Sort by total volume descending → 4th item is median
    grp.items.sort((a, b) => {
      const va = a.discharge_cms.reduce((s, v) => s + v, 0);
      const vb = b.discharge_cms.reduce((s, v) => s + v, 0);
      return vb - va;
    });
    const medianIdx = Math.min(3, grp.items.length - 1); // 0-based: 4th highest

    const wrap = document.createElement("div");
    wrap.className = "chart-wrap";
    wrap.innerHTML = `<h4 style="font-size:.82rem;color:var(--muted);margin-bottom:.4rem">${gk}</h4><canvas></canvas>`;
    container.appendChild(wrap);
    const canvas = wrap.querySelector("canvas");

    const datasets = grp.items.map((h, i) => {
      const cv = cumVol(h);
      const isMedian = i === medianIdx;
      return {
        label: h.key + (isMedian ? " (median)" : ""),
        data: cv.map((v, j) => ({ x: j * h.timestep_minutes, y: v })),
        borderColor: isMedian ? COLORS[0] : "#ccc",
        backgroundColor: isMedian ? COLORS[0] + "22" : "transparent",
        borderWidth: isMedian ? 3 : 1,
        pointRadius: 0,
        fill: false,
        tension: 0.3,
        order: isMedian ? 0 : 1,
      };
    });

    const chart = new Chart(canvas, {
      type: "line",
      data: { datasets },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: { mode: "index", intersect: false },
        plugins: {
          legend: { position: "bottom", labels: { font: { size: 11 },
            filter: (item) => item.text.includes("(median)") } },
        },
        scales: {
          x: { type: "linear", ...dayTickOptions(), title: { display: true, text: "Time (min)" } },
          y: { title: { display: true, text: "Cumulative Volume (m³)" }, beginAtZero: true },
        },
      },
    });
    chartInstances.push(chart);

    // Collect median for summary
    const medH = grp.items[medianIdx];
    medianSeries.push({ key: gk + " (median)", dur: grp.dur, data: cumVol(medH), dt: medH.timestep_minutes });
  }

  // ── Summary chart: all median runs on one graph ──
  if (medianSeries.length > 1) {
    const wrap = document.createElement("div");
    wrap.className = "chart-wrap";
    wrap.innerHTML = `<h4 style="font-size:.85rem;color:var(--primary);margin-bottom:.4rem;font-weight:700">Summary — Median Cumulative Volumes</h4><canvas></canvas>`;
    container.insertBefore(wrap, container.firstChild);
    const canvas = wrap.querySelector("canvas");

    const datasets = medianSeries.map((s, i) => ({
      label: s.key,
      data: s.data.map((v, j) => ({ x: j * s.dt, y: v })),
      borderColor: COLORS[i % COLORS.length],
      borderWidth: 2.5,
      pointRadius: 0,
      fill: false,
      tension: 0.3,
    }));

    const chart = new Chart(canvas, {
      type: "line",
      data: { datasets },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: { mode: "index", intersect: false },
        plugins: { legend: { position: "bottom", labels: { font: { size: 11 } } } },
        scales: {
          x: { type: "linear", ...dayTickOptions(), title: { display: true, text: "Time (min)" } },
          y: { title: { display: true, text: "Cumulative Volume (m³)" }, beginAtZero: true },
        },
      },
    });
    chartInstances.push(chart);
  }
}



// ── Soakwell Performance chart ──────────────────────────────────────────
function renderSoakwellPerformanceChart(ts, design, structureType = "soakwell", modelLabel = "", modelSummary = null) {
  const container = document.getElementById("soakperf-charts");
  const structureLabel = getStructureLabel(structureType);
  container.innerHTML = "";
  if (!ts || !ts.time_minutes || !ts.time_minutes.length) {
    container.innerHTML = `<p style="color:var(--muted);padding:1rem">No ${structureLabel.toLowerCase()} time-series data available. Run a simulation first.</p>`;
    return;
  }

  // Build chart title with critical storm details
  let chartTitle = `${structureLabel} Performance`;
  if (modelSummary && Number.isFinite(Number(modelSummary.critical_duration_minutes))) {
    chartTitle += ` \u2014 Critical Storm: ${Number(modelSummary.critical_duration_minutes)} min duration, Temporal Pattern #${Number(modelSummary.critical_pattern_rank || 0)}`;
  } else if (design) {
    chartTitle += ` \u2014 Critical Storm: ${design.critical_duration_minutes} min duration, Temporal Pattern #${design.selected_pattern_rank}`;
  }
  if (modelLabel) {
    chartTitle += ` \u2014 ${modelLabel}`;
  }

  // Detect if spill occurred
  const hasSpill = ts.spill_flag && ts.spill_flag.some(f => f);
  const firstSpillIdx = hasSpill ? ts.spill_flag.indexOf(true) : -1;
  const lastSpillIdx = hasSpill ? ts.spill_flag.lastIndexOf(true) : -1;

  // Show spill warning banner
  if (hasSpill) {
    const banner = document.createElement("div");
    banner.style.cssText = "background:#fef2f2;border:1px solid #fca5a5;border-radius:6px;padding:.5rem .8rem;margin-bottom:.5rem;font-size:.82rem;color:#991b1b;font-weight:600";
    const spillStart = ts.time_minutes[firstSpillIdx];
    const spillEnd = ts.time_minutes[lastSpillIdx];
    const maxOverflow = ts.cumulative_overflow_m3 ? Math.max(...ts.cumulative_overflow_m3) : 0;
    banner.innerHTML = `⚠ ${structureLabel.toUpperCase()} SPILL detected from t = ${spillStart} min to t = ${spillEnd} min — max surface ponding volume: ${maxOverflow.toFixed(3)} m³`;
    container.appendChild(banner);
  }

  const wrap = document.createElement("div");
  wrap.className = "chart-wrap";
  wrap.style.height = "450px";
  wrap.innerHTML = `<h4 style="font-size:.85rem;color:var(--primary);margin-bottom:.4rem;font-weight:700">${chartTitle}</h4><canvas></canvas>`;
  container.appendChild(wrap);
  const canvas = wrap.querySelector("canvas");

  // For log scale, replace t=0 with a small positive value
  const timeData = ts.time_minutes.map(t => t === 0 ? 0.1 : t);

  // Build datasets
  const datasets = [
    {
      label: "Cumulative Inflow (m³)",
      data: timeData.map((t, i) => ({ x: t, y: ts.cumulative_inflow_m3[i] })),
      borderColor: "#3b82f6",
      backgroundColor: "#3b82f622",
      borderWidth: 2.5,
      pointRadius: 0,
      fill: false,
      tension: 0.3,
      yAxisID: "y",
    },
    {
      label: "Storage Volume (m³)",
      data: timeData.map((t, i) => ({ x: t, y: ts.storage_volume_m3[i] })),
      borderColor: "#f59e0b",
      backgroundColor: "#f59e0b22",
      borderWidth: 2.5,
      pointRadius: 0,
      fill: true,
      tension: 0.3,
      yAxisID: "y",
    },
    {
      label: "Cumulative Infiltration (m³)",
      data: timeData.map((t, i) => ({ x: t, y: ts.cumulative_infiltration_m3[i] })),
      borderColor: "#1a6b4f",
      backgroundColor: "#1a6b4f22",
      borderWidth: 2.5,
      pointRadius: 0,
      fill: false,
      tension: 0.3,
      yAxisID: "y",
    },
    {
      label: "Depth (m)",
      data: timeData.map((t, i) => ({ x: t, y: ts.depth_m[i] })),
      borderColor: "#ef4444",
      borderWidth: 2,
      borderDash: [6, 3],
      pointRadius: 0,
      fill: false,
      tension: 0.3,
      yAxisID: "y2",
    },
  ];

  // Add overflow / ponding series if there was a spill
  if (hasSpill && ts.cumulative_overflow_m3) {
    datasets.push({
      label: "Surface Ponding (m³)",
      data: timeData.map((t, i) => ({ x: t, y: ts.cumulative_overflow_m3[i] })),
      borderColor: "#dc2626",
      backgroundColor: "#dc262622",
      borderWidth: 2,
      pointRadius: 0,
      fill: true,
      tension: 0.3,
      yAxisID: "y",
    });
  }

  // Annotation plugin config for spill region + soakwell capacity line
  const annotations = {};
  // Soakwell capacity annotation (if we can compute it from max storage)
  // We infer capacity as the max storage volume while not spilling, or use the storage at first spill
  let soakwellCapacity = Math.max(...ts.storage_volume_m3);
  if (hasSpill && firstSpillIdx > 0) {
    // capacity is storage just before spill began
    soakwellCapacity = ts.storage_volume_m3[firstSpillIdx > 0 ? firstSpillIdx - 1 : 0];
  }

  const chart = new Chart(canvas, {
    type: "line",
    data: { datasets },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: "index", intersect: false },
      plugins: {
        legend: { position: "bottom", labels: { font: { size: 11 } } },
        tooltip: {
          callbacks: {
            title: (items) => {
              if (!items.length) return "";
              const m = items[0].parsed.x;
              if (m < 1) return "0 min";
              if (m < 60) return Math.round(m) + " min";
              if (m < 1440) { const h = m / 60; return (h % 1 === 0 ? h : h.toFixed(1)) + " hr"; }
              const d = m / 1440; return (d % 1 === 0 ? d : d.toFixed(1)) + " days";
            },
            label: (ctx) => {
              const ds = ctx.dataset;
              const val = ctx.parsed.y.toFixed(3);
              // Add spill indicator in tooltip
              if (ts.spill_flag && ts.spill_flag[ctx.dataIndex]) {
                return `${ds.label}: ${val}  ⚠ SPILL`;
              }
              return `${ds.label}: ${val}`;
            },
          },
        },
        annotation: {
          annotations: hasSpill ? {
            spillBox: {
              type: "box",
              xMin: ts.time_minutes[firstSpillIdx],
              xMax: ts.time_minutes[lastSpillIdx],
              backgroundColor: "rgba(220, 38, 38, 0.08)",
              borderColor: "rgba(220, 38, 38, 0.3)",
              borderWidth: 1,
              label: {
                display: true,
                content: "SPILL",
                position: "start",
                color: "#dc2626",
                font: { size: 11, weight: "bold" },
              },
            },
          } : {},
        },
      },
      scales: {
        x: {
          type: "logarithmic",
          title: { display: true, text: "Time" },
          min: 0.1,
          ticks: {
            callback: function(val) {
              if (isDayBoundary(val) && val >= MINUTES_PER_DAY) return "Day " + Math.round(val / MINUTES_PER_DAY);
              if (val < 1) return "0";
              if (val < 60) return Math.round(val) + " min";
              if (val < 1440) {
                const h = val / 60;
                return (h % 1 === 0 ? h : h.toFixed(1)) + " hr";
              }
              const d = val / 1440;
              return (d % 1 === 0 ? d : d.toFixed(1)) + " d";
            },
            autoSkip: false,
            maxRotation: 45,
            minRotation: 0,
          },
          afterBuildTicks: function(axis) {
            const maxMin = axis.max;
            let ticks = [{ value: 0.1 }];
            // Minutes
            for (const t of [1, 2, 5, 10, 15, 30]) {
              if (t <= maxMin) ticks.push({ value: t });
            }
            // Hours
            for (const h of [1, 2, 3, 6, 12]) {
              const m = h * 60;
              if (m <= maxMin) ticks.push({ value: m });
            }
            // Add a tick at every elapsed day boundary.
            for (let day = 1; day * MINUTES_PER_DAY <= maxMin; day++) {
              ticks.push({ value: day * MINUTES_PER_DAY });
            }
            axis.ticks = ticks;
          },
        },
        y: {
          type: "linear",
          position: "left",
          title: { display: true, text: "Volume (m³)" },
          beginAtZero: true,
        },
        y2: {
          type: "linear",
          position: "right",
          title: { display: true, text: "Depth (m)" },
          beginAtZero: true,
          grid: { drawOnChartArea: false },
        },
      },
    },
  });
  chartInstances.push(chart);
}

// --- LGA Boundaries ---
const lgaPopupData = {
  "CITY OF ALBANY": ["https://www.albany.wa.gov.au/services/building-planning/subdivision-land-development/stormwater-drainage.aspx", "Stormwater and drainage requirements"],
  "CITY OF ARMADALE": ["https://my.armadale.wa.gov.au/service/planning-and-building/planning/land-development-and-subdivision/subdivisional-specific-stormwater-drainage-requirements/", "Estate-specific drainage requirements"],
  "TOWN OF BASSENDEAN": ["https://www.bassendean.wa.gov.au/Profiles/bassendean/Assets/ClientData/Stormwater-_LPP14_.pdf", "Stormwater planning policy (PDF)"],
  "SHIRE OF BODDINGTON": ["https://www.boddington.wa.gov.au/documents/22572/council-policy-stormwater-management-and-connection", "Stormwater management and connection policy"],
  "SHIRE OF BRIDGETOWN-GREENBUSHES": ["https://www.bridgetown.wa.gov.au/documents/192/stormwater-management-guidelines", "Stormwater management guidelines"],
  "CITY OF BUNBURY": ["https://www.bunbury.wa.gov.au/building-and-planning-services/planning-services/local-planning-policies-and-design-guidelines", "Planning policies: stormwater disposal"],
  "CITY OF BUSSELTON": ["https://www.busselton.wa.gov.au/documents/252/section-2-designs-and-plans", "Subdivision designs and plans, including basins"],
  "TOWN OF CAMBRIDGE": ["https://www.cambridge.wa.gov.au/About/Corporate-Documents/Council-Policies/Stormwater-Drainage-for-Private-Property-Policy", "Private property drainage policy"],
  "CITY OF CANNING": ["https://www.canning.wa.gov.au/media/d2gnyokv/stormwater-drainage-information-sheet.pdf", "Property drainage information sheet (PDF)"],
  "SHIRE OF CAPEL": ["https://www.capel.wa.gov.au/Profiles/capel/Assets/ClientData/Document-Centre/Engineering_and_Tech_Services/Subdivisions/Stormwater_Drainage_-_Information_Sheet.pdf", "Property drainage information sheet (PDF)"],
  "SHIRE OF CHITTERING": ["https://www.chittering.wa.gov.au/documents/715/73-storm-water-management", "Stormwater management policy, including basins"],
  "TOWN OF CLAREMONT": ["https://www.claremont.wa.gov.au/media/dmrdontl/specification-for-stormwater-requirement-for-on-site-drainage-2.pdf", "On-site drainage specification, including sumps (PDF)"],
  "CITY OF COCKBURN": ["https://www.cockburn.wa.gov.au/getattachment/483bfbf8-2ea6-4be8-920f-f95c3a622b29/ECM_6491198_v3_Subdivision-Guidelines-pdf.aspx", "Subdivision drainage guidelines, including detention basins"],
  "SHIRE OF COLLIE": ["https://www.collie.wa.gov.au/wp-content/uploads/2022/06/LPP-1.1-Stormwater-Policy-with-appendices.pdf", "Stormwater policy and appendices (PDF)"],
  "TOWN OF COTTESLOE": ["https://www.cottesloe.wa.gov.au/Profiles/cottesloe/Assets/ClientData/Stormwater_Design_Calculator.xlsx", "Stormwater design calculator (spreadsheet)"],
  "SHIRE OF DARDANUP": ["https://www.dardanup.wa.gov.au/Profiles/dardanup/Assets/ClientData/Documents/Assets/CP060___Storm_Water_Discharge_from_Buildings.pdf", "Stormwater discharge from buildings policy (PDF)"],
  "SHIRE OF DENMARK": ["https://www.denmark.wa.gov.au/documents/documents/infrastructure-and-assets", "Subdivision guidelines and residential stormwater detention"],
  "SHIRE OF DONNYBROOK-BALINGUP": ["https://www.donnybrook-balingup.wa.gov.au/documents/11018/information-sheet-stormwater-management", "Stormwater management information sheet"],
  "TOWN OF EAST FREMANTLE": ["https://www.eastfremantle.wa.gov.au/Profiles/eastfremantle/Assets/ClientData/Document-Centre/planning-approval/ToEF_-_Specification-for-stormwater-requirement-for-on-site-drainage_v3_0.pdf", "On-site drainage specification (PDF)"],
  "SHIRE OF EAST PILBARA": ["https://www.eastpilbara.wa.gov.au/documents/1334/subdivisional-development-policy", "Subdivision development policy and drainage standards"],
  "SHIRE OF ESPERANCE": ["https://www.esperance.wa.gov.au/documents/1451/guidelines-for-subdivisional-development", "Subdivision development guidelines"],
  "SHIRE OF EXMOUTH": ["https://www.exmouth.wa.gov.au/shire-services/roads/shire-works-general-information.aspx", "Subdivision guidance and district water management"],
  "CITY OF FREMANTLE": ["https://www.fremantle.wa.gov.au/services-and-support/roads-and-footpaths/drainage-and-street-lighting/", "Property stormwater management"],
  "SHIRE OF GINGIN": ["https://www.gingin.wa.gov.au/Profiles/gingin/Assets/ClientData/Documents/05_YOUR_SHIRE_Menu_Items/Your_Council/Policies/Current_Policy_7_8_Guidelines_for_Roadworks__Drainage___Subdivision_Development.pdf", "Roadworks and subdivision drainage guidelines (PDF)"],
  "CITY OF GOSNELLS": ["https://www.gosnells.wa.gov.au/Building-Development-and-Business/Engineering/Stormwater-and-drainage", "Property stormwater requirements and design calculator"],
  "CITY OF GREATER GERALDTON": ["https://www.cgg.wa.gov.au/documents/1554/stormwater-management", "Stormwater management planning policy"],
  "SHIRE OF HARVEY": ["https://www.harvey.wa.gov.au/wp-content/uploads/2025/08/Stormwater-Information-Sheet.pdf", "Property stormwater information sheet (PDF)"],
  "CITY OF JOONDALUP": ["https://www.joondalup.wa.gov.au/plan-and-build/residential-building-and-renovation-guides/residential-soakwells-(stormwater-runoff)", "Residential soakwell guidance"],
  "CITY OF KALAMUNDA": ["https://www.kalamunda.wa.gov.au/building-development/city-assets/engineering-services", "Engineering documents: stormwater design guidelines"],
  "CITY OF KARRATHA": ["https://www.karratha.wa.gov.au/system/files/cks-500_-_stormwater_design_guidelines_-_rev_0_final.pdf", "Stormwater design guidelines, including detention basins (PDF)"],
  "CITY OF KWINANA": ["https://www.kwinana.wa.gov.au/property-and-pets/building-and-renovating/storm-water-and-water-tanks", "Property stormwater guidance"],
  "CITY OF MANDURAH": ["https://www.mandurah.wa.gov.au/getContentAsset/a38bd774-4a43-4969-9724-425d5e303ace/8c05e2a8-714e-41ec-a13c-ec89cb576508/Water%20Sensitive%20Urban%20Design%20Policy%20-%20POL-RDS%2007.pdf?language=en", "Water sensitive urban design policy (PDF)"],
  "CITY OF MELVILLE": ["https://www.melvillecity.com.au/getContentAsset/64d360f7-116c-4f50-a80b-c1b1e5b44d4c/3ca954ad-3848-47c6-8f97-68cebe0b47a2/Stormwater-Drainage-Information-Sheet.pdf?language=en", "Stormwater drainage information sheet (PDF)"],
  "TOWN OF MOSMAN PARK": ["https://www.mosmanpark.wa.gov.au/build/building-services/stormwater-disposal/", "Property stormwater disposal"],
  "SHIRE OF MURRAY": ["https://www.murray.wa.gov.au/documents/40/water-sensitive-urban-design-local-planning-policy", "Water sensitive urban design policy"],
  "CITY OF NEDLANDS": ["https://www.nedlands.wa.gov.au/documents/237/stormwater", "Stormwater council policy"],
  "SHIRE OF NORTHAM": ["https://www.northam.wa.gov.au/profiles/northam/assets/clientdata/documents/content/building/stormwater_management_-_residential_and_commercial_properties.pdf", "Residential and commercial stormwater management (PDF)"],
  "CITY OF PERTH": ["https://perth.wa.gov.au/utworks", "Drainage design and on-site detention"],
  "TOWN OF PORT HEDLAND": ["https://www.porthedland.wa.gov.au/documents/2855/stormwater-drainage-design-guidelines-for-residential-developments", "Residential stormwater drainage design guidelines"],
  "CITY OF ROCKINGHAM": ["https://rockingham.wa.gov.au/getContentAsset/7ebd5e6a-ce64-4774-850e-ac0b66a55fda/3ca954ad-3848-47c6-8f97-68cebe0b47a2/Planning-Procedure-1-8-Urban-Water-Management.pdf?language=en", "Urban water management procedure, including basins (PDF)"],
  "SHIRE OF SERPENTINE-JARRAHDALE": ["https://www.sjshire.wa.gov.au/Profiles/sj/Assets/ClientData/Information-Note-Stormwater-Requirements-0326.pdf", "Stormwater requirements (PDF)"],
  "CITY OF SOUTH PERTH": ["https://southperth.wa.gov.au/docs/default-source/4-develop/building/stormwater-drainage-approval/design-guidelines---stormwater-drainage-for-proposed-buildings.pdf?sfvrsn=64e2d6bd_7", "Stormwater drainage for proposed buildings (PDF)"],
  "CITY OF STIRLING": ["https://www.stirling.wa.gov.au/awcontent/Web/Documents/Developing%20Property/Building%20documents/City-of-Stirling-On-Site-Drainage-Criteria-June-2024-1.pdf", "On-site drainage criteria (PDF)"],
  "CITY OF SWAN": ["https://www.swan.wa.gov.au/plan-and-build/planning/subdivision/design-specifications/design-specification-d5-stormwater-drainage-design", "Subdivision stormwater drainage design specification D5"],
  "CITY OF VINCENT": ["https://www.vincent.wa.gov.au/documents/709/stormwater-drainage-connections", "Stormwater drainage connections policy"],
  "CITY OF WANNEROO": ["https://www.wanneroo.wa.gov.au/plan-and-build/residential-development-and-renovations/soakwells-and-stormwater-runoff", "Residential soakwell and stormwater guidance"]
};

let lgaGeoJsonLayer = null;

function toTitleCase(str) {
  if (!str) return "";
  return str.toLowerCase().split(' ').map(word => {
    if (word.startsWith('(') && word.endsWith(')')) {
      return word;
    }
    return word.charAt(0).toUpperCase() + word.slice(1);
  }).join(' ');
}

function updateLgaWarning() {
  if (!lgaGeoJsonLayer) return;

  const warningBox = document.getElementById("lga-warning-box");
  const intersectingLayers = leafletPip.pointInLayer(marker.getLatLng(), lgaGeoJsonLayer, false);

  if (intersectingLayers.length > 0) {
    const feature = intersectingLayers[0].feature;
    const geojsonLgaName = feature.properties.name || "";
    const nameParts = geojsonLgaName.split(', ');
    const simplifiedName = (nameParts.length === 2 ? `${nameParts[1]} ${nameParts[0]}` : geojsonLgaName).toUpperCase();

    if (simplifiedName) {
      const guidance = lgaPopupData[simplifiedName];
      const displayName = toTitleCase(simplifiedName.replace(/,.*$/, ''));
      const guidanceContent = guidance
        ? `<a href="${guidance[0]}" target="_blank" rel="noopener noreferrer" style="font-size:.8rem">${guidance[1]}</a>`
        : `<p style="font-size:.8rem">Council-specific guidance has not yet been verified in BaSIM. Contact the council for applicable requirements.</p>`;
      const warningContent = `
        <div class="card" style="background-color: #fffbe6; border-color: #facc15;">
          <h4 style="font-size:1.1rem;margin-bottom:.5rem;color:#ca8a04">⚠️ Local Government Area: ${displayName}</h4>
          ${guidanceContent}
          <p style="font-size:0.7rem; color: #666; margin-top: 0.5rem; border-top: 1px solid #eee; padding-top: 0.5rem;">
            <strong>Disclaimer:</strong> Confirm the current requirements and their applicability to the proposed basin with the relevant council. Property or residential guidance may not apply to basin or subdivision design.
          </p>
        </div>
      `;
      warningBox.innerHTML = warningContent;
      warningBox.style.display = "block";
      return;
    }
  }
  warningBox.style.display = "none";
  warningBox.innerHTML = "";
}

fetch('/static/LGA/LGATE_233_WA_GDA2020.geojson')
  .then(response => {
    if (!response.ok) {
      throw new Error(`HTTP error! status: ${response.status}`);
    }
    return response.json();
  })
  .then(data => {
    lgaGeoJsonLayer = L.geoJSON(data, {
      style: {
        color: "#4a5568",
        weight: 1,
        opacity: 0.5,
        fillOpacity: 0.1,
        interactive: false,
      },
    }).addTo(map);
    updateLgaWarning(); // Initial check
  })
  .catch(error => {
    console.error("Error loading LGA boundaries:", error);
  });




// ── Basin Graphic Renderer ───────────────────────────────────────────────
function renderBasinGraphic() {
    // Renders the interactive 2D section + plan (basim-section.js). Kept for
    // backward-compat with call sites that call renderBasinGraphic().
    if (typeof initSection2D === "function") {
      initSection2D();
      if (typeof attach2DInputListeners === "function") attach2DInputListeners();
      if (typeof updateSceneFromInputs === "function") updateSceneFromInputs();
    }
}

// Wire results into the 2D section: called after renderResults completes.
function renderResults3D(data) {
    if (typeof renderResults2D === "function") {
      renderResults2D(data);
    }
}
