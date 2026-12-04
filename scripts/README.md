Build and Package

- Build the app (downloads MODFLOW 6 and bundles binaries):
  powershell -ExecutionPolicy Bypass -File .\build.ps1 -Clean -DownloadMf6

- Optional: quick smoke test after build:
  powershell -ExecutionPolicy Bypass -File .\build.ps1 -Test

- Create installer (requires Inno Setup installed and iscc on PATH):
  iscc .\scripts\installer\BasinSIM.iss

Artifacts:
- dist\BasinSIM.exe (portable app)
- installer_output\BasinSIM_Setup_1.0.0.exe (installer)

## Observed-event calibration

This standalone research tool uses the real GAH-3D router; it does not change the
web application. Install `python -m pip install -r requirements-calibration.txt`
(or `requirements-dev.txt` for tests). Copy `example_calibration_config.json`,
provide the CSVs, and run:

```
python scripts\calibrate_event.py --config site.json --mode single --output-dir results
python scripts\calibrate_event.py --config site.json --mode optimize --output-dir calibration
python scripts\calibrate_event.py --config site.json --mode validate --params calibration\best_params.json --output-dir validation
```

Paths in the config are relative to the config file. `single` and `optimize`
use only `calibration` events; `validate` uses only `validation` events and
requires the complete saved parameter set, without fitting. Optimization
minimizes the equally weighted mean event RMSE, or mean RMSE plus
`peak_weight * abs(peak_stage_error_m)` with `objective: "rmse_plus_peak"`.
Use `--global-search` for seeded differential evolution instead of Powell.
Each parameter has a numeric `value`, optional `free` flag, and `[min,max]`
`bounds` for free parameters. Available parameters are
`vertical_k_mm_per_hr`, `horizontal_k_mm_per_hr`, `specific_yield`,
`clogged_k_m_per_day`, `batter_clogged_k_m_per_day`, `mound_rise_alpha`, and
`runoff_coefficient`; the last overrides per-event rainfall coefficients.
Conductivities must be positive, specific yield in `(0,1]`, and runoff
coefficient in `[0,1]`. Enable clogging and supply thicknesses in `routing`.

`mound_rise_alpha` is an optional, nonnegative calibration parameter, not a
directly measured soil property. Its mound cap is
`H_cap = D_gw + alpha * h`, where `h` is ponding head; the existing
groundwater-connected case uses the engine's separate cap. Omit alpha to retain
the default of zero, or set `{"value": 0, "free": true, "bounds": [0, 1]}`
to calibrate it. Bounds default to `[0, 1]` and can be changed to any
nonnegative increasing interval containing the selected value. Summary and
parameter JSON exports include the selected value, free flag and bounds; old
parameter files remain usable when alpha is omitted in the configuration.
For a free alpha, the tool compares simulated stages at observation times at the
two bounds, holding other fitted parameters fixed. It warns if no difference is
detectable at the router's 0.0001 m stage precision: the cap may be inactive and
alpha may not be identifiable. This is a limited sensitivity check, not proof
that the cap never activates or that a detectable parameter is identifiable.

Geometry can instead specify `mode: "stage_storage"` or `"dem"` and
`stage_storage_csv`: the CSV contains `elevation_m_ahd,area_m2` and optional
`volume_m3,wetted_area_m2`; omitted volumes are integrated from areas. Specify
`aspect_ratio`, `effective_floor_m_ahd`, and `hantush_area_m2` as appropriate
for an extracted DEM. DEM mode here consumes an already extracted table, not a
raw raster. The invert is the minimum table elevation.

CSV files require a `timestamp` column (override with `timestamp_column` and
optionally `timestamp_format`); use consistent time zones or consistently
naive timestamps. Stage uses `level_m_ahd` or `depth_m` (`value_column`), with
`datum_offset_m` added to the resulting elevation. Empty stage values are
dropped and counted; optional `spike_filter_threshold_m` replaces isolated
spikes by linear interpolation when both neighbours agree within the threshold.
`baseline.anchor` may be `none`, `initial_depth`, `design_gwl`, or `both`; the
median of readings within `window_minutes` before or at start is used.
The initial depth is clipped at zero when the baseline lies below the invert.

Hydrograph `discharge_cms` is treated as an instantaneous piecewise-linear
rate, integrated over each routing interval. Rainfall `rainfall_mm` is the
depth accumulated during the interval **ending** at each timestamp; set
`sample_interval_minutes`, `catchment_area_ha` and `runoff_coefficient`.
The event starts with zero accumulated initial loss and zero reservoir storage.
`initial_loss_mm` is consumed before runoff; `time_of_concentration_min` is the
linear reservoir time constant. Any reservoir water remaining at event end is
not included in event inflow. Supply an adequately long event window to capture
the tail. Inputs must cover the entire window; neither forcing nor simulated
stage is extrapolated.

Comparison residuals are simulated minus observed, at observed timestamps.
Peak error uses the simulated maximum over the event minus the observed maximum;
its percentage denominator is the absolute observed peak elevation. The
recession RMSE uses observations strictly after the observed peak. NSE is null
for constant observations; recession RMSE and peak percentage are null when
undefined. Plot mounding is elevation above ambient GWL; the comparison CSV
stores mound height above GWL and interval-average inflow. Output includes
event plots and CSVs, `best_params.json`, and `calibration_summary.json`.
Calibration is for software research and validation only, not design,
operational, or calibration reliance.
