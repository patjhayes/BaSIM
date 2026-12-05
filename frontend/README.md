# BaSIM Frontend

This is the vanilla multipage Vite port of the GAH-3D interface. It submits
design and clogging analyses to FastAPI, replays Redis-backed progress events,
polls durable job status, and retrieves completed results.

## Pages

- `index.html`: basin design and clogging analysis
- `billing.html`: project balances and Stripe checkout
- `help.html`: technical reference
- `login.html`: Supabase sign-in and account creation
- `product.html`: public product and project-pricing information
- `eula.html`: placeholder web-service EULA

## Setup

```powershell
npm ci
npm run dev
```

The dev server runs at `http://127.0.0.1:5174` and proxies `/api` to
`http://127.0.0.1:8000`. Set `VITE_API_URL`, `VITE_SUPABASE_URL`, and
`VITE_SUPABASE_ANON_KEY` for production builds.

Build all pages with `npm run build`.

## Tests

Run the headless DOM integration tests with `npm test`. They use the actual
page and application scripts, with deterministic API, authentication, map,
canvas and chart doubles; no backend or Supabase session is required.

Run the browser smoke tests with `npm run test:e2e`. Install Playwright's
Chromium once using `npx playwright install chromium`, or set
`PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH` to an existing Chromium-compatible
browser. The E2E tests use a local Vite server, real browser canvas drawing,
mocked APIs and test doubles for external authentication, map and chart
libraries. No external service is contacted.

## Guided tutorial

The **Start tutorial** link opens a separate demonstration tab, leaving the
original design and any uploaded files in the original tab. Next, Back, Skip
guide, Escape and Restart guide control the walkthrough. The tutorial does not
submit design or maintenance jobs, consume credits, or export reports.

Run Analysis in the tutorial restores a matching, precomputed offline design
example before showing its results. It is a historical parity fixture using
rank 4, not a current engineering design; normal design analyses use rank 5.
The demonstration does not include maintenance results because the available
maintenance fixture describes a different scenario. Run and review maintenance
planning in a real project. Do not use the example for engineering decisions.

The example request and response under `public/static/tutorial-design-*.json`
are copies of `tests/fixtures/gah_baseline/design_request.json` and
`design_result.json`. If replacing them, regenerate and verify the request,
response, displayed inputs, selection rank and explanatory text together.

Custom inflows are previewed through the authenticated multipart endpoint before
analysis submission. The backend accepts CSV and TS1 files only; configured
limits are 20 files, 5 MB per file, and 100,000 rows per file.

The basin geometry selector also accepts a stage-storage table. Enter or import
CSV rows in ascending elevation order with nondecreasing plan areas. Volumes
may be omitted and are then calculated from adjacent areas by the trapezoidal
rule. Storage above the crest uses a vertical-wall extension at the crest area.
The effective floor is estimated at half depth from elevation, storage and
plan area; the equivalent rectangle uses the specified aspect ratio. The
section is schematic, not a reconstruction of the basin's shape.

DEM upload extracts a connected stage-storage table and a pseudo-base PCA equivalent
rectangle using the backend's `rasterio==1.4.3` dependency. GeoTIFFs need an
embedded projected metre CRS; ASCII grids require a projected metre EPSG code.
Initial water depth and the groundwater-connected notice are available in all
geometry modes. Groundwater must remain below the selected crest.
The limits are 5 MB and 500 by 500 cells. The default crest is the first
contact with the raster or nodata boundary; verify the boundary
when specifying a higher crest. Click the heatmap to change the seed, which
descends to a local low point. The pseudo-base defaults to 10% depth and is
adjustable from 1% to 50%. The heatmap is downsampled for display only.
