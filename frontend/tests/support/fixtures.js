export const syntheticAscii = [
  "ncols 4", "nrows 4", "xllcorner 500000", "yllcorner 6500000",
  "cellsize 1", "NODATA_value -9999",
  "13 10.5 10.5 10.5", "10.5 10 10 10.5", "10.5 10 10 10.5", "10.5 10.5 10.5 10.5",
].join("\n");

export function demResponse({ crest = 12, base = 10 } = {}) {
  const wide = base >= 40;
  const maxVolume = 4 * (crest - 10) + 11 * (crest - 10.5);
  const area = wide ? 15 : 4;
  return {
    grid_metadata: { name: "GDA2020 / MGA zone 50", datum: "GDA2020",
      scale_factor: 0.9996, warnings: ["Verify grid extent."] },
    z_min: 10, z_crest: crest, z_eff: 10.25,
    max_volume_m3: maxVolume, aspect_ratio: 4,
    base_area_m2: area,
    length_eq_m: Math.sqrt(area * 4), width_eq_m: Math.sqrt(area / 4),
    centroid_x: 2, centroid_y: 2, orientation_deg: 0,
    spill_elevation_m_ahd: 13,
    stage_storage: [
      { elevation_m_ahd: 10, area_m2: 4, volume_m3: 0, wetted_area_m2: 4 },
      { elevation_m_ahd: crest, area_m2: 15, volume_m3: maxVolume, wetted_area_m2: 16 },
    ],
    warnings: wide ? [] : [
      "Coarse vertical resolution detected.",
      "The pseudo-base is less than 10% of the crest area.",
    ],
    preview: {
      elevations: [[13, 10.5, 10.5, 10.5], [10.5, 10, 10, 10.5], [10.5, 10, 10, 10.5], [10.5, 10.5, 10.5, 10.5]],
      min_elevation: 10, max_elevation: 13, step: 1, rows: 4, cols: 4,
      seed_row: 1, seed_col: 1, transform: [1, 0, 0, 0, -1, 4],
      crest_mask: ["0111", "1111", "1111", "1111"],
      base_mask: wide ? ["0111", "1111", "1111", "1111"] : ["0000", "0110", "0110", "0000"],
    },
  };
}

const summary = {
  critical_duration_minutes: 60, critical_pattern_rank: 4,
  peak_depth_m: 0.8, max_storage_m3: 42, total_infiltration_m3: 42,
  total_overflow_m3: 0, drain_time_hours: 5.5, spilled: false,
  peak_mound_height_m: 0.2,
};

export const designResult = {
  project_name: "Test basin",
  runoff_table: [{
    aep: "10%", duration_minutes: 60, pattern_rank: 4,
    peak_discharge_cms: 0.02, runoff_volume_m3: 42, time_to_peak_minutes: 30,
  }],
  basin_geometry: {
    base_length_m: 8, base_width_m: 5, side_slope_ratio: 4,
    max_depth_m: 1.2, use_clogged_layer: false,
    clogged_k_m_per_day: 0.1, clogged_thickness_m: 0.1,
  },
  selected_model: "green_ampt_hantush",
  model_selection_reason: "GAH-3D",
  model_runs: [{ model_key: "green_ampt_hantush", label: "GAH-3D",
    depth_summary: summary, drawdown_summary: summary, timeseries: {}, timeseries_drawdown: {} }],
  basin_routing_times: { 60: [0, 30, 60] },
  basin_routing_depths: { 60: { 4: [0, 0.8, 0] } },
  basin_routing_mound: { 60: { 4: [0, 0.2, 0.1] } },
  basin_routing_infil: { 60: { 4: [0, 0.1, 0.05] } },
  basin_routing_cum_infil: { 60: { 4: [0, 20, 42] } },
  basin_routing_balance: { 60: { 4: {
    time_minutes: [0, 30, 60, 90], storage_m3: [0, 0, 42, 0],
    inflow_cms: [0, 0.035, 0], infiltration_cms: [0, 0.01167, 0.02333],
    structure_outflow_cms: [0, 0, 0],
  } } },
  hyetographs: [], hydrographs: [], design_rainfalls_used: [],
  temporal_patterns_used: [], warnings: [], climate_scenario_label: "Historical",
  climate_epoch: null,
};
