/* The tutorial runs in a separate tab and never submits an analysis. */
if (TUTORIAL_MODE) {
  const field = (selector, title, text, setup) => ({ selector, title, text, setup });
  const catchment = name => `#catchments-list [onchange*=".${name}="]`;
  const openCatchment = () => { document.querySelector("#catchments-list details").open = true; };
  const external = () => {
    const input = document.querySelector('input[name="inflow-source"][value="external"]');
    if (!input.checked) input.click();
  };
  const generated = () => {
    const input = document.querySelector('input[name="inflow-source"][value="generated"]');
    if (!input.checked) input.click();
  };
  const geometry = mode => {
    document.querySelector(`input[name="geometry-mode"][value="${mode}"]`).checked = true;
    setGeometryMode(mode);
  };
  const grid = mode => {
    geometry("dem");
    document.getElementById("dem-crs-drawer").open = true;
    document.getElementById("dem-crs-mode").value = mode;
    demGridChanged();
  };
  const structure = type => {
    geometry("trapezoidal");
    document.getElementById("inp-structures-enabled").checked = true;
    toggleStructuresUI();
    if (basimStructures.length !== 1 || basimStructures[0].type !== type) {
      basimStructures = [];
      document.getElementById("inp-structure-type").value = type;
      addStructure();
    }
  };
  const structureField = name => `#structures-list [onchange*="'${name}'"]`;
  const steps = [
    field("#tutorial-banner", "Welcome to BaSIM", "This separate demonstration tab will not change your original design, submit a job or use credits. Next and Back navigate; Skip hides the guide. Close this tab to return to your work."),
    field("#inp-project-name", "Project name", "Give the project a recognisable name for its results and report."),
    field("#inp-scenario-name", "Scenario name", "Distinguish this option from other designs for the same project."),
    field("#inp-project-code", "Project code", "Commercial analyses may require a project code and a credit. The tutorial does not submit an analysis."),
    field("#inp-lat", "Latitude", "Enter the site latitude in decimal degrees, or select the site on the map."),
    field("#inp-lng", "Longitude", "Enter longitude in decimal degrees. Location determines rainfall and regional mapping context."),
    field("#site-soil-landscape", "Soil landscape", "Regional mapping is desktop context only; confirm soil conditions through site investigation."),
    field(catchment("name"), "Catchment name", "Name each contributing catchment. Add more catchments when their characteristics differ."),
    field(catchment("area_ha"), "Catchment area", "Enter the contributing area in hectares."),
    field(catchment("slope"), "Catchment slope", "Enter the representative catchment slope as a fraction."),
    ...[
      ["paved_fraction", "Paved fraction", "The directly connected paved fraction of the catchment."],
      ["supplementary_fraction", "Supplementary fraction", "The supplementary surface fraction."],
      ["grassed_fraction", "Grassed fraction", "The grassed surface fraction. Together the surface fractions must describe the catchment."],
      ["soil_type", "Catchment soil type", "Select the ILSAX soil classification for runoff losses."],
      ["amc", "Antecedent moisture condition", "Select the catchment wetness before the storm."],
    ].map(([name, title, text]) => field(catchment(name), title, text, openCatchment)),
    ...["paved", "supplementary", "grassed"].flatMap(surface => [
      ["additional_time_minutes", "Additional travel time", "Additional time in minutes."],
      ["flow_path_length_m", "Flow path length", "Representative flow path length in metres."],
      ["flow_path_slope_pct", "Flow path slope", "Representative flow path slope as a percentage."],
      ["n_star", "Retardance n*", "The kinematic-wave surface retardance coefficient."],
      ["depression_storage_mm", "Depression storage", "Surface storage depth in millimetres before runoff."],
    ].map(([name, title, text]) => field(catchment(`${surface}_${name}`), `${surface}: ${title}`, text, openCatchment))),
    field('input[name="inflow-source"]', "Inflow source", "Choose generated ARR rainfall or uploaded inflow hydrographs."),
    field("#inp-external-hydrographs", "Hydrograph files", "Optional: upload CSV or TS1 files with a duration in each filename.", external),
    ...[
      ["inp-hydro-time-column", "Time column", "The CSV column containing time."],
      ["inp-hydro-flow-column", "Flow column", "The CSV or TS1 column containing flow."],
      ["inp-hydro-time-unit", "Time unit", "Choose minutes or hours for CSV time."],
      ["inp-hydro-flow-unit", "Flow unit", "Choose cubic metres per second or litres per second."],
    ].map(([id, title, text]) => field(`#${id}`, title, text, external)),
    field("#inp-first-flush", "First flush", "The generated-rainfall first-flush option uses the 1 EY, one-hour ensemble.", generated),
    field("#inp-aeps", "Annual exceedance probability", "Select the design storm probability. Smaller AEPs represent rarer events."),
    field("#duration-grid", "Storm durations", "Select the storm durations to assess; the critical duration is determined from the results."),
    field("#inp-kv", "Vertical conductivity Kv", "Enter field-tested vertical saturated conductivity in metres per day."),
    field("#inp-kh", "Aquifer conductivity Kh", "Enter site-specific saturated horizontal conductivity in metres per day; no default is assumed."),
    field("#inp-safety", "Soil moderation factor U", "Adjust field-tested conductivity for spatial variability using a defensible factor."),
    field(".geometry-modes", "Geometry mode", "Choose a trapezoidal basin, a stage-storage table, or a DEM."),
    ...[
      ["inp-basin-length", "Base length", "Length of the basin base in metres."],
      ["inp-basin-width", "Base width", "Width of the basin base in metres."],
      ["inp-basin-side-slope", "Side slope", "The horizontal component X of a 1:X side slope."],
      ["inp-basin-depth", "Maximum depth", "Depth from basin invert to crest in metres."],
    ].map(([id, title, text]) => field(`#${id}`, title, text, () => geometry("trapezoidal"))),
    field("#inp-aspect-ratio", "Equivalent aspect ratio", "For a stage-storage table, set the length-to-width ratio of the equivalent rectangle.", () => geometry("stage_storage")),
    field("#stage-storage-rows", "Stage-storage rows", "Enter increasing elevation, nondecreasing area and optionally volume. Blank volumes are integrated from areas.", () => geometry("stage_storage")),
    field('#stage-storage-rows input[aria-label="Elevation (m AHD)"]', "Table elevation", "Enter each stage elevation in metres AHD, in increasing order.", () => geometry("stage_storage")),
    field('#stage-storage-rows input[aria-label="Area (m²)"]', "Table area", "Enter the plan area in square metres for each elevation.", () => geometry("stage_storage")),
    field('#stage-storage-rows input[aria-label="Volume (m³)"]', "Table volume", "Optionally enter storage volume in cubic metres; leave blank to integrate areas.", () => geometry("stage_storage")),
    field("#stage-csv", "Stage-storage CSV", "Paste or upload elevation, area and optional volume rows.", () => geometry("stage_storage")),
    field("#stage-csv-file", "Stage-storage CSV upload", "Alternatively select a CSV file containing the table.", () => geometry("stage_storage")),
    field("#dem-file", "DEM upload", "A DEM can provide geometry; verify its datum, extent and extracted crest.", () => geometry("dem")),
    field("#dem-crs-drawer", "DEM coordinate system", "Use an embedded CRS or specify a standard, project or custom grid. A local anchor and rotation are available for surveyed grids.", () => {
      geometry("dem"); document.getElementById("dem-crs-drawer").open = true;
    }),
    field("#dem-crs-mode", "DEM grid mode", "Choose embedded, standard, project or custom grid parameters.", () => grid("embedded")),
    field("#dem-epsg", "Standard grid", "Choose the coordinate reference system for a standard grid.", () => grid("standard")),
    field("#dem-preset", "Project grid", "Select the appropriate Landgate project grid and datum.", () => grid("preset")),
    ...[
      ["dem-datum", "Custom grid datum", "Select the datum used by the local grid."],
      ["dem-meridian", "Central meridian", "Enter the central meridian in decimal degrees or degrees, minutes and seconds."],
      ["dem-scale", "Central scale factor", "Enter the grid scale factor at the central meridian."],
      ["dem-false-easting", "False easting", "Enter the grid false easting in metres."],
      ["dem-false-northing", "False northing", "Enter the grid false northing in metres."],
      ["dem-anchor-enabled", "Local site anchor", "Enable an anchor only where a surveyed local-to-grid transformation is required."],
    ].map(([id, title, text]) => field(`#${id}`, title, text, () => grid("custom"))),
    ...[
      ["dem-anchor-e", "Anchor local easting", "The surveyed anchor's local easting in metres."],
      ["dem-anchor-n", "Anchor local northing", "The surveyed anchor's local northing in metres."],
      ["dem-anchor-lat", "Anchor latitude", "The anchor latitude in WGS84 decimal degrees."],
      ["dem-anchor-lon", "Anchor longitude", "The anchor longitude in WGS84 decimal degrees."],
      ["dem-anchor-rotation", "Anchor rotation", "The local-to-grid rotation in degrees counter-clockwise. Verify with independent control."],
    ].map(([id, title, text]) => field(`#${id}`, title, text, () => {
      grid("custom");
      document.getElementById("dem-anchor-enabled").checked = true;
      demGridChanged();
    })),
    field("#dem-crest", "DEM crest", "Optionally enter the crest elevation in metres AHD; otherwise it is detected from the raster.", () => geometry("dem")),
    field("#dem-map-opacity", "DEM overlay opacity", "Adjust the map overlay without changing the model geometry.", () => geometry("dem")),
    field("#dem-preview-pane", "DEM preview", "After extraction, choose a seed, crest and pseudo-base depth in the preview.", () => geometry("dem")),
    field("#dem-crest-slider", "Preview crest", "After extraction, adjust the crest elevation; the DEM is re-extracted.", () => geometry("dem")),
    field("#dem-base-slider", "Pseudo-base depth", "After extraction, adjust the pseudo-base depth as a percentage of basin depth.", () => geometry("dem")),
    field("#inp-initial-depth", "Initial water depth", "Enter the water already present above the invert, in metres.", () => geometry("trapezoidal")),
    field("#inp-basin-soil-profile", "Basin soil type", "Select a soil profile to populate starting infiltration parameters."),
    field("#inp-basin-param-mode", "Parameter mode", "Use soil defaults or specify site-specific values."),
    field("#inp-basin-side-infil", "Side infiltration", "Enable infiltration through the basin batters when appropriate."),
    field("#inp-basin-use-clogged", "Design clogging layer", "Optionally apply a clogged layer to the main simulation; this is separate from maintenance planning."),
    ...[
      ["inp-basin-clogged-k", "Base clogged conductivity", "Conductivity of the base layer in metres per day."],
      ["inp-basin-clogged-thickness", "Base clogged thickness", "Thickness of the base layer in metres."],
      ["inp-clogging-mode", "Clogging mode", "Choose uniform, base-only or separate base and batter layers."],
      ["inp-batter-clogged-k", "Batter clogged conductivity", "Conductivity of a separate batter layer in metres per day."],
      ["inp-batter-clogged-thickness", "Batter clogged thickness", "Thickness of a separate batter layer in metres."],
    ].map(([id, title, text]) => field(`#${id}`, title, text, () => {
      document.getElementById("inp-basin-side-infil").checked = true;
      document.getElementById("inp-basin-use-clogged").checked = true;
      document.getElementById("inp-clogging-mode").value = "separate";
      updateBasinCloggedInputs();
    })),
    field("#inp-basin-deficit", "Initial moisture deficit", "The difference between saturated and initial volumetric moisture content.", () => {
      document.getElementById("inp-basin-param-mode").value = "custom"; updateBasinAdvancedMode();
    }),
    field("#inp-basin-suction", "Capillary suction", "Green-Ampt suction head in metres."),
    field("#inp-mound-rise-alpha", "Mound rise factor", "A calibration assumption, not a measured soil property. Review its limitations in the technical reference."),
    field("#inp-basin-specific-yield", "Specific yield", "The effective drainable fraction of the saturated aquifer."),
    field("#inp-surface-lvl", "Basin invert", "The basin floor elevation in metres AHD."),
    field("#inp-design-gwl", "Design groundwater level", "The groundwater design elevation in metres AHD; it must remain below the crest."),
    field("#inp-base-aquifer-lvl", "Base aquifer level", "The aquifer base elevation in metres AHD."),
    field("#inp-structures-enabled", "Hydraulic structures", "Optional structures remove surface water. Multiple structures can be configured."),
    ...[
      ["weir", "weir_crest_level_m_ahd", "Weir crest level", "Crest elevation in metres AHD."],
      ["weir", "weir_length_m", "Weir length", "Effective crest length in metres."],
      ["weir", "weir_lining", "Weir lining", "Select the crest lining."],
      ["culvert", "culvert_material", "Culvert material", "Select pipe material or a rectangular box culvert."],
      ["culvert", "culvert_diameter_mm", "Culvert diameter", "Pipe diameter in millimetres."],
      ["culvert", "culvert_width_mm", "Box width", "For a rectangular culvert, width in millimetres."],
      ["culvert", "culvert_height_mm", "Box height", "For a rectangular culvert, height in millimetres."],
      ["culvert", "culvert_invert_level_m_ahd", "Culvert invert", "Inlet invert elevation in metres AHD."],
      ["culvert", "culvert_length_m", "Culvert length", "Barrel length in metres."],
      ["culvert", "culvert_slope", "Culvert slope", "Barrel slope in metres per metre."],
      ["culvert", "culvert_count", "Culvert barrels", "Number of parallel barrels."],
      ["grated_pit", "pit_inlet_level_m_ahd", "Pit inlet level", "Inlet elevation in metres AHD."],
      ["grated_pit", "pit_length_m", "Pit length", "Grate length in metres."],
      ["grated_pit", "pit_width_m", "Pit width", "Grate width in metres."],
      ["grated_pit", "pit_opening_ratio", "Pit opening ratio", "Fraction of the grate area that is open."],
    ].map(([type, name, title, text]) => field(structureField(name), title, text, () => {
      structure(type);
      if (name === "culvert_width_mm" || name === "culvert_height_mm") {
        basimStructures[0].culvert_material = "RCBC"; renderStructuresList();
      } else if (name === "culvert_diameter_mm" && basimStructures[0].culvert_material === "RCBC") {
        basimStructures[0].culvert_material = "RCP"; renderStructuresList();
      }
    })),
    field("#inp-cc-scenario", "Climate scenario", "Choose historical rainfall or an SSP climate scenario."),
    field("#inp-cc-epoch", "Planning horizon", "For an SSP scenario, choose the planning horizon year.", () => {
      document.getElementById("inp-cc-scenario").value = "SSP2-4.5"; updateClimateControls();
    }),
    field("#design-preview-card", "Design preview", "The section and plan update with your geometry and show peak levels after analysis."),
    field("#btn-run", "Run Analysis", "A real run validates inputs and submits a job, potentially using a credit. Here, Run or Next loads a saved example and restores its matching inputs."),
    field("#table-results-summary", "Example design summary", "This is a historical offline fixture, not a current site design. It used the fourth-highest selection rank; current standard runs use rank five. Review critical depth, drawdown, storage and warnings.", null, true),
    field('.tab-btn[data-tab="tab-soakperf"]', "Results dashboard", "Review depth, groundwater mound and infiltration curves; compare critical depth and critical drawdown durations.", () => document.querySelector('.tab-btn[data-tab="tab-soakperf"]').click(), true),
    field('.tab-btn[data-tab="tab-runoff"]', "Runoff table", "Review the flow, volume and time to peak for each storm pattern.", () => document.querySelector('.tab-btn[data-tab="tab-runoff"]').click(), true),
    field('.tab-btn[data-tab="tab-hydro"]', "Cumulative volume", "Review the inflow volume over time.", () => document.querySelector('.tab-btn[data-tab="tab-hydro"]').click(), true),
    field("#inp-clog-years", "Maintenance years", "Set the assessment duration in years. End-of-life performance must be assessed for a real design.", () => document.querySelector('.tab-btn[data-tab="tab-clogging"]').click(), true),
    field("#inp-clog-k", "Final clogged conductivity", "Set the agreed final conductivity in metres per day.", null, true),
    field("#inp-clog-l", "Final clogged thickness", "Set the agreed final layer thickness in metres. This demonstration does not run maintenance analyses.", null, true),
    field("#btn-report", "Report and clear results", "In a real analysis, generate a report and then clear results to unlock the inputs. Report export is disabled for this example.", null, true),
    field("#tutorial-banner", "Tutorial complete", "Close this tab to return to your original work. Consult the technical reference and independently verify all engineering assumptions."),
  ];

  // Result steps are identified separately to keep the input examples editable.
  const resultStart = steps.findIndex(step => step.title === "Example design summary");
  const resultEnd = steps.findIndex(step => step.title === "Tutorial complete");
  let index = 0;
  let busy = false;
  let highlighted = null;
  const banner = document.createElement("div");
  banner.id = "tutorial-banner";
  banner.innerHTML = '<strong>DEMONSTRATION ONLY</strong> &mdash; no analysis or credit charge. <button type="button" id="tutorial-restart">Restart guide</button> <span>Close this tab to return to your design.</span>';
  document.body.prepend(banner);
  const panel = document.createElement("section");
  panel.id = "tutorial-panel";
  panel.setAttribute("aria-label", "BaSIM tutorial");
  panel.innerHTML = '<div id="tutorial-progress"></div><h2 id="tutorial-title"></h2><p id="tutorial-text" aria-live="polite"></p><p id="tutorial-error" role="alert"></p><div class="tutorial-actions"><button type="button" id="tutorial-back">Back</button><button type="button" id="tutorial-next">Next</button><button type="button" id="tutorial-skip">Skip guide</button></div><a href="/help.html" target="_blank" rel="noopener">Technical reference</a>';
  document.body.appendChild(panel);

  async function show(nextIndex) {
    if (busy) return;
    busy = true;
    try {
      const next = Math.max(0, Math.min(nextIndex, steps.length - 1));
      if (next >= resultStart && next < resultEnd && !simulationData) {
        if (!await loadTutorialExample()) return;
      } else if (next < resultStart && simulationData) {
        clearResults(true);
      }
      index = next;
      const step = steps[index];
      if (highlighted) highlighted.classList.remove("tutorial-highlight");
      if (step.setup) step.setup();
      const target = document.querySelector(step.selector);
      const error = document.getElementById("tutorial-error");
      error.textContent = "";
      if (!target || !target.getClientRects().length) {
        error.textContent = "This control is not currently visible. Continue to the next step or consult the technical reference.";
        highlighted = null;
      } else {
        highlighted = target;
        target.classList.add("tutorial-highlight");
        target.scrollIntoView({ block: "center", behavior: "smooth" });
      }
      document.getElementById("tutorial-progress").textContent = `Step ${index + 1} of ${steps.length}`;
      document.getElementById("tutorial-title").textContent = step.title;
      document.getElementById("tutorial-text").textContent = step.text;
      document.getElementById("tutorial-back").disabled = index === 0;
      document.getElementById("tutorial-next").textContent = index === steps.length - 1 ? "Finish" : "Next";
    } catch (error) {
      console.error("Tutorial step failed:", error);
      document.getElementById("tutorial-error").textContent =
        "This tutorial step could not be displayed. Continue or consult the technical reference.";
    } finally {
      busy = false;
    }
  }
  function hide() {
    panel.hidden = true;
    if (highlighted) highlighted.classList.remove("tutorial-highlight");
    document.getElementById("tutorial-restart").focus();
  }
  document.getElementById("tutorial-back").addEventListener("click", () => show(index - 1));
  document.getElementById("tutorial-next").addEventListener("click", () => {
    if (index === steps.length - 1) hide(); else show(index + 1);
  });
  document.getElementById("tutorial-skip").addEventListener("click", hide);
  document.getElementById("tutorial-restart").addEventListener("click", () => { panel.hidden = false; show(0); });
  document.addEventListener("keydown", event => { if (event.key === "Escape" && !panel.hidden) hide(); });
  show(0);
}
