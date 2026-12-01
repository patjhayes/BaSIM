# WA LGA comparative methodology study

**Research exploration only — not for design, operational or calibration reliance.**
These calculations are not a critique or a reproduction of the published strategic plans.
No predictions about actual basin performance can be made from these hypothetical inputs.

## Executive summary

All scenarios use synthetic temporal patterns and Treeby rainfall depths transferred across sites.
Rockingham's PB1 groundwater, geometry and contributing catchment are **hypothetical**.
Peak stored volume in a fixed basin is not the basin capacity required by an iterative design.
Differences below are not claims of LGA over- or under-sizing.

| Case | Flat peak storage (m³) | BaSIM clean peak storage (m³) | Difference vs clean |
|---|---:|---:|---:|
| case1 | 6367.44 | 4368.10 | 45.8% |
| case2 | 4180.00 | 6527.05 | -36.0% |
| case3 | 1350.02 | 1122.08 | 20.3% |

## Method and limitations

The flat baseline infiltrates at a constant rate over the fixed base only;
BaSIM includes its own batter/area scaling. Thus the comparison also includes
a footprint difference; it does not isolate mounding alone.
BaSIM routing uses the opt-in strict available-water cap to avoid a legacy
variable-footprint timestep overdraw; the default application behavior is unchanged.
No surface runoff routing delay is modelled. Carabooda and Rockingham use instantaneous runoff
from effective impervious areas. Treeby uses the published c2 land-use losses
with an explicitly simplified timestep loss calculation, not PCSump's runoff model.
Synthetic temporal patterns are not official ARR patterns. Results are maxima over
three patterns per duration. Discharge beyond the crest remains pooled, not lost.
Emptying times are measured from storm start and are censored if not empty by the
routing horizon. The rain, footing, clogging and parameter assumptions are not
site-specific measurements. The existing software also uses differing ponded-area
approximations for trapezoidal and stage-storage geometries.

The Nedlands figure is a specified infiltration coefficient, not proof of a universal
cap on measured conductivity. The Carabooda 8 m/day is a preliminary model input.
The Rockingham addendum supplied is dated 2025, despite the requested filename.
Its Table 7-6 does not link PB1 to an invert, groundwater level or hydrograph.
Consequently a real PB1 mounding, overtopping or undersizing conclusion is unsupported.

The Treeby PCSump output uses published rainfall and loss parameters but its exact
temporal patterns, PCSump runoff transform and applicable drainage assumptions are
not recreated. Its 698 m³ published c2 peak is therefore **not** a like-for-like
validation target, and no peer-model performance delta is claimed. Clogging and suction
fields in the supplied c2 output are blank; our clogging inputs are assumptions.

Osborne Park reports 263 m³ from 12d and 277 m³ from a Melville calculator sensitivity
(PDF p.4, Table 4-5). The actual calculator and its complete inputs are not supplied,
so this is a source cross-reference, not an independently reproduced calculator run.

## Common input provenance

- **specific_yield**: 0.2 [ASSUMED: representative drainable porosity; Treeby aquifer storage coefficient is 0.2 (PDF p.114), not necessarily identical]
- **moisture_deficit**: 0.2 [ASSUMED: illustrative effective Green-Ampt deficit; not supplied consistently]
- **suction_m**: 0.15 [ASSUMED: illustrative Green-Ampt suction; Treeby PCSump field is blank]
- **horizontal_to_vertical_k**: 3.0 [ASSUMED: illustrative anisotropy; sensitivity varies 1, 3, 5]
- **soil_moderation**: 1.0 [ASSUMED: avoid applying an unreported moderation factor to already selected comparison rates]
- **clogged_k_m_day**: 0.1 [ASSUMED: illustrative clogged skin, not measured at any cited site]
- **clogged_thickness_m**: 0.1 [ASSUMED: illustrative clogged skin, not measured at any cited site]
- **drawdown_hours**: 4.0 [ASSUMED: routing horizon extends to ten times this period; censored when not drained]
- **pattern**: three synthetic uniform, front-loaded, and back-loaded patterns [ASSUMED: not official ARR temporal patterns; production hyetograph generator used]
- **pattern_weights**: {'uniform': [1, 1, 1, 1, 1, 1, 1, 1, 1, 1], 'front': [4, 3, 2, 1, 1, 1, 1, 1, 1, 1], 'back': [1, 1, 1, 1, 1, 1, 1, 2, 3, 4]} [ASSUMED: ten equal-time bins, normalized]
- **rainfall_transfer**: Treeby 1% AEP depths applied to all cases [ASSUMED: illustrative cross-site transfer, not local design rainfall]
- **runoff_c1_c2**: 1.0 [ASSUMED: instantaneous runoff from effective impervious area; PB1 catchment itself is hypothetical]

### Rainfall depths (1% AEP)

- 15 min: 24.0 mm [ASSUMED: illustrative extrapolation; Treeby table begins at 30 minutes]
- 30 min: 34.3 mm [SOURCE: Treeby PDF p.113, 1% AEP rainfall table]
- 60 min: 44.5 mm [SOURCE: Treeby PDF p.113, 1% AEP rainfall table]
- 120 min: 58.3 mm [SOURCE: Treeby PDF p.113, 1% AEP rainfall table]
- 180 min: 68.8 mm [SOURCE: Treeby PDF p.113, 1% AEP rainfall table]
- 360 min: 91.6 mm [SOURCE: Treeby PDF p.113, 1% AEP rainfall table]
- 720 min: 118 mm [SOURCE: Treeby PDF p.113, 1% AEP rainfall table]
- 1440 min: 144 mm [SOURCE: Treeby PDF p.113, 1% AEP rainfall table]
- 2880 min: 163 mm [SOURCE: Treeby PDF p.113, 1% AEP rainfall table]
- 4320 min: 173 mm [SOURCE: Treeby PDF p.113, 1% AEP rainfall table]

## Case details

### Carabooda Basin A — indicative deep sand

![case1 comparison](results/case1_comparison.png)

| Input | Value | Provenance |
|---|---:|---|
| base_area_m2 | 5910 | [SOURCE: Carabooda PDF p.39, Table 6 (0.591 ha)] |
| catchment_ha | 17.68 | [SOURCE: Carabooda PDF p.39, Table 6, effective impervious area] |
| depth_m | 1.0 | [SOURCE: Carabooda PDF p.39, text following Table 6] |
| slope | 6.0 | [SOURCE: Carabooda PDF p.39, basin-design assumptions] |
| flat_k_m_day | 8.0 | [SOURCE: Carabooda PDF p.39; Nedlands PDF p.38] |
| soil_k_m_day | 15.0 | [ASSUMED: upper end of regional Spearwood range (Carabooda PDF p.23), not a Basin A measurement] |
| invert_m_ahd | 10.0 | [ASSUMED: arbitrary common vertical datum; actual Basin A invert not tabulated] |
| gwl_m_ahd | 3.0 | [ASSUMED: illustrative 7 m clearance below invert, not a paired Basin A groundwater observation] |
| aquifer_base_m_ahd | -20.0 | [ASSUMED: illustrative aquifer base, not specified for Basin A] |
| aspect_ratio | 1.5 | [ASSUMED: area-preserving rectangular footprint; Basin A dimensions not provided] |

Each row uses that method's own peak-storage critical event, which may differ between methods.

| Method | Critical event (min / pattern) | Peak depth (m) | Peak volume (m³) | Peak mound (m) | Drain time from start (h) |
|---|---|---:|---:|---:|---:|
| flat | 120 / uniform | 0.932 | 6367.44 | 0.000 | 5.3 |
| clean | 720 / back | 0.666 | 4368.10 | 5.115 | 15.5 |
| uniform | 1440 / back | 2.211 | 18190.64 | 1.540 | not reached |
| base_only | 720 / back | 1.348 | 9794.21 | 2.979 | 34.5 |

Clean critical-event sensitivity peak depth: 0.542–0.884 m (Kh/Kv = 1, 3, 5; Sy = 0.15, 0.25).
These assumed ranges do not establish robustness for a real site.

Clean peak above crest: 0.000 m (pooled, not a modelled spill discharge).
Mound did not reach the invert in the selected clean critical event.

### Rockingham PB1 — hypothetical shallow groundwater

![case2 comparison](results/case2_comparison.png)

| Input | Value | Provenance |
|---|---:|---|
| base_area_m2 | 790 | [SOURCE: Rockingham PDF p.30, Table 7-6, assumed infiltration area] |
| catchment_ha | 4.0 | [ASSUMED: illustrative effective impervious area; PB1-specific catchment not identified] |
| depth_m | 1.0 | [ASSUMED: illustrative basin depth; PB1-specific geometry not provided] |
| slope | 4.0 | [ASSUMED: illustrative batter slope; PB1-specific geometry not provided] |
| flat_k_m_day | 2.0 | [SOURCE: Rockingham PDF p.30, basin assumptions] |
| soil_k_m_day | 2.0 | [ASSUMED: equal to the published model rate; not a measured PB1 soil conductivity] |
| invert_m_ahd | 10.0 | [ASSUMED: arbitrary vertical datum; PB1 invert not supplied] |
| gwl_m_ahd | 9.7 | [ASSUMED: hypothetical 0.3 m clearance; not a verified PB1 groundwater level] |
| aquifer_base_m_ahd | 0.0 | [ASSUMED: illustrative aquifer base; not specified for PB1] |
| aspect_ratio | 1.5 | [ASSUMED: area-preserving rectangular footprint; PB1 dimensions not provided] |

Each row uses that method's own peak-storage critical event, which may differ between methods.

| Method | Critical event (min / pattern) | Peak depth (m) | Peak volume (m³) | Peak mound (m) | Drain time from start (h) |
|---|---|---:|---:|---:|---:|
| flat | 1440 / front | 2.682 | 4180.00 | 0.000 | not reached |
| clean | 4320 / back | 3.511 | 6527.05 | 0.300 | not reached |
| uniform | 4320 / back | 3.513 | 6532.13 | 0.300 | not reached |
| base_only | 4320 / back | 3.512 | 6529.85 | 0.300 | not reached |

Clean critical-event sensitivity peak depth: 3.459–3.567 m (Kh/Kv = 1, 3, 5; Sy = 0.15, 0.25).
These assumed ranges do not establish robustness for a real site.

Clean peak above crest: 2.511 m (pooled, not a modelled spill discharge).
Mound first reached the invert at approximately 2.00 h in the selected clean critical event (rounded solver output).

### Treeby FMA c2 — source-informed model

![case3 comparison](results/case3_comparison.png)

| Input | Value | Provenance |
|---|---:|---|
| base_area_m2 | 144 | [SOURCE: Treeby PDF p.114, c2 PCSump stage table] |
| catchment_ha | 2.539 | [SOURCE: Treeby PDF pp.113–114: 1.488 lots + 0.1 drainage + 0.24 POS + 0.711 road] |
| depth_m | 1.0 | [SOURCE: Treeby PDF p.114: maximum level 29.53 minus invert 28.53 m AHD] |
| slope | 6.0 | [SOURCE: Treeby PDF p.114, c2 PCSump geometry] |
| flat_k_m_day | 5.0 | [SOURCE: Treeby PDF p.114, assumed saturated conductivity] |
| soil_k_m_day | 5.0 | [SOURCE: Treeby PDF p.114, assumed saturated conductivity] |
| invert_m_ahd | 28.53 | [SOURCE: Treeby PDF p.114, c2 stage table] |
| gwl_m_ahd | 27.0 | [SOURCE: Treeby PDF p.114, c2 design groundwater level] |
| aquifer_base_m_ahd | -20.0 | [SOURCE: Treeby PDF p.114, c2 PCSump input] |
| aspect_ratio | 2.9285714285714284 | [SOURCE: Treeby PDF p.114, c2 base length 20.5 m and width 7 m] |
| lot_area_ha | 1.488 | [SOURCE: Treeby PDF p.113, c2 catchment table] |
| drainage_area_ha | 0.1 | [SOURCE: Treeby PDF p.113, c2 catchment table] |
| pos_area_ha | 0.24 | [SOURCE: Treeby PDF p.114, c2 catchment table] |
| road_area_ha | 0.711 | [SOURCE: Treeby PDF p.114, c2 catchment table] |
| lot_initial_loss_mm | 15 | [SOURCE: Treeby PDF p.113, c2 catchment table] |
| lot_continuing_loss_mm_h | 5 | [SOURCE: Treeby PDF p.113, c2 catchment table] |
| drainage_runoff_fraction | 0.9 | [SOURCE: Treeby PDF p.113, 10% proportional loss] |
| pos_runoff_fraction | 0.1 | [SOURCE: Treeby PDF p.114, 90% proportional loss] |
| road_runoff_fraction | 0.9 | [SOURCE: Treeby PDF p.114, 10% proportional loss] |
| hantush_area_m2 | 144 | [ASSUMED: use the published floor area as the fixed representative footprint] |

Each row uses that method's own peak-storage critical event, which may differ between methods.

| Method | Critical event (min / pattern) | Peak depth (m) | Peak volume (m³) | Peak mound (m) | Drain time from start (h) |
|---|---|---:|---:|---:|---:|
| flat | 720 / back | 1.497 | 1350.02 | 0.000 | not reached |
| clean | 720 / back | 1.322 | 1122.08 | 1.530 | 35.5 |
| uniform | 720 / back | 1.507 | 1363.62 | 1.530 | not reached |
| base_only | 720 / back | 1.338 | 1142.98 | 1.530 | 44.5 |

Clean critical-event sensitivity peak depth: 1.262–1.474 m (Kh/Kv = 1, 3, 5; Sy = 0.15, 0.25).
These assumed ranges do not establish robustness for a real site.

Clean peak above crest: 0.322 m (pooled, not a modelled spill discharge).
Mound first reached the invert at approximately 6.00 h in the selected clean critical event (rounded solver output).

## Evidence and reproducibility

See [source evidence](extracted_evidence.md), [manifest](sources_manifest.json),
[machine-readable results](results/summary_metrics.json), and
[runner](run_comparative_study.py). Source PDFs are downloaded locally and excluded from git.
Install the project's development requirements, then run `python studies/wa_lga_comparative/download_sources.py`,
`python studies/wa_lga_comparative/extract_source_facts.py`, and
`python studies/wa_lga_comparative/run_comparative_study.py` from the repository root.
The runner and its smoke tests do not require network access or local source PDFs.
The Treeby c2 stage-area-volume table is reproduced numerically in the results
with provenance from PDF page 114. Closely spaced stage points retain the source
table's abrupt area change; no inferred interpolation of missing shape is claimed.

## Practitioner takeaways

Use measured site-specific geometry, groundwater levels and conductivity when
comparing methods, and assess both seasonal mounding and maintenance scenarios.
The synthetic cases demonstrate sensitivity to those choices; they do not
establish a universal safety factor or support changes to an LGA design policy.

The 8 m/day equivalent-clogging calibration and definitive sizing percentages
are not reported: they require a documented basin resizing procedure, matching
forcing and a demonstrated parameter bracket. Do not treat peak-storage differences
as a design-volume recommendation.
