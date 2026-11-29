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
The limits are 5 MB and 500 by 500 cells. The default crest is the first
contact with the raster or nodata boundary; verify the boundary
when specifying a higher crest. Click the heatmap to change the seed, which
descends to a local low point. The pseudo-base defaults to 10% depth and is
adjustable from 1% to 50%. The heatmap is downsampled for display only.
