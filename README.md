# Helios 2 Dashboard

Helios 2 is a Germany-focused satellite data dashboard for solar forecasting, cloud analysis, and product comparison. It brings SEVIRI imagery, cloud products, SARAH-3 surface solar irradiance data, workbench comparisons, catalog discovery, and download packaging into one local web application.

© 2026 Helios 2. All rights reserved. Developed by Naoufal El Atmioui.

## What This Repository Contains

```text
Dashboard/
├─ frontend/                 Next.js dashboard interface
├─ backend/                  FastAPI service, renderers, science services, tests
├─ shared-schemas/           JSON contracts for products and download jobs
├─ standalone_scripts/       Command-line tools separate from the dashboard
├─ scripts/                  Small maintenance helpers
├─ ARCHITECTURE.md           Technical architecture notes
└─ README.md                 Project overview and setup guide
```

Generated artifacts, credentials, rendered documents, cached satellite payloads, local previews, and large science files are intentionally ignored by Git.

## Main Idea

The dashboard separates the user interface from the science and data processing code:

1. A user selects a data type, time range, product, or coordinate in the web interface.
2. The Next.js frontend calls a typed API helper in `frontend/lib/api.ts`.
3. The FastAPI backend receives the request under `/api/v1/...`.
4. Backend services search metadata, load cached files, download live EUMETSAT/CMSAF data when enabled, render images, decode GRIB or NetCDF fields, and return browser-ready responses.
5. The frontend displays the result as timelines, maps, image viewers, legends, statistics, and downloadable job outputs.

The dashboard supports both demo-style local metadata and live mode. Live mode keeps all EUMETSAT credentials server-side in `backend/.env`.

## Dashboard Data Families

### SEVIRI

SEVIRI is the main satellite image source. The dashboard renders natural colour, infrared, water vapour, and HRV-style views from MSG SEVIRI records. The user can browse frame sequences over Germany and optionally enter a latitude/longitude point inside the Germany coordinate range.

Important endpoint:

```text
GET /api/v1/seviri/sequence
```

### Cloud Mask

Cloud Mask separates cloudy and clear pixels. The backend decodes GRIB products when native data is available, renders browser-ready PNG layers, and returns legend and statistics metadata for the viewer.

Important endpoint:

```text
GET /api/v1/cloud-mask-type/sequence
```

### Cloud Type

Cloud Type gives a quicklook-style class product for cloud structure. In live mode it follows the available operational quicklook path and clearly reports limitations when exact class-raster data is not available.

Important endpoint:

```text
GET /api/v1/cloud-mask-type/sequence
```

### CTH / Cloud Top Height

Cloud Top Height estimates how high the top of the cloud layer is. The backend decodes GRIB fields, applies a colour scale, calculates basic statistics, and serves time-sequence frames to the frontend.

Important endpoint:

```text
GET /api/v1/cth/sequence
```

### SARAH-3 SIS

SARAH-3 SIS provides surface solar irradiance context. The dashboard can show Germany maps, site-based views, time series, and custom latitude/longitude points. When a user enters coordinates, the backend uses the nearest available SARAH grid cell.

Important endpoints:

```text
GET /api/v1/sarah/map
GET /api/v1/sarah/timeseries
```

### Workbench

The Workbench compares a selected SEVIRI anchor frame with official or generated comparison layers. It can compare against Cloud Mask, CTH, SARAH, and generated fallback/proxy layers. Benchmark mode separates official SARAH context from generated outputs so users can compare model behavior with real reference data.

Important endpoints:

```text
GET /api/v1/products/workbench/compare
GET /api/v1/products/workbench/compare/benchmark
```

### Downloads

The downloads flow turns user selections into backend jobs. A job can package selected data families, date ranges, scope, subtype, coordinate metadata, and provenance into a reproducible output.

Important endpoint:

```text
POST /api/v1/downloads/request
```

### Catalog, Discover, Product Detail, Timeline, Strategy, About Data

These pages help users understand what exists, what is available, why the products matter, and how each data source should be interpreted. They are useful for navigating the system before selecting a specific data family.

## Coordinate Support

Most dashboard data families accept optional user coordinates inside the Germany working range:

```text
longitude: 5.5 to 15.5
latitude:  47.0 to 55.1
```

Latitude and longitude must be supplied together. Invalid values return a clear `422` API error. SEVIRI, Cloud Mask, and CTH use the point to center the viewer; SARAH uses it to select the nearest grid cell; Workbench and Downloads carry the coordinate through metadata and provenance.

## Frontend

The frontend is a Next.js application in `frontend/`.

Key folders:

```text
frontend/app/          Route pages
frontend/components/   Dashboard screens and shared UI
frontend/lib/          API helpers, coordinate helpers, time helpers, viewer helpers
frontend/public/       Static assets
```

Run locally:

```powershell
cd frontend
npm install
npm run dev
```

The default local URL is:

```text
http://127.0.0.1:3000
```

Useful frontend commands:

```powershell
npm run lint
npm run build
npm run test:unit
```

## Backend

The backend is a FastAPI application in `backend/`.

Key folders:

```text
backend/app/main.py              FastAPI app and router registration
backend/app/api/                  API route modules
backend/app/core/                 Settings, runtime checks, coordinate helpers
backend/app/data/                 Product registries and site presets
backend/app/schemas/              Response and request contracts
backend/app/services/             EUMETSAT, render, GRIB, SARAH, Workbench, download logic
backend/tests/                    Backend unit tests
```

Run locally:

```powershell
cd backend
conda run -n eumetsat-grib python -m pip install -e .
conda run -n eumetsat-grib python scripts/check_runtime.py
.\run_backend.ps1
```

The backend usually runs on:

```text
http://127.0.0.1:8000
```

Run backend tests:

```powershell
conda run -n eumetsat-grib python -m unittest discover -s backend\tests -v
```

## Environment Configuration

Create local environment files from the examples:

```powershell
Copy-Item backend\.env.example backend\.env
Copy-Item frontend\.env.example frontend\.env.local
```

Backend live mode uses variables such as:

```text
CATALOG_MODE=live
HELIOS_EUMETSAT_CONSUMER_KEY=...
HELIOS_EUMETSAT_CONSUMER_SECRET=...
HELIOS_EUMETSAT_TOKEN_URL=...
HELIOS_DATA_STORE_BASE_URL=...
HELIOS_EUMETVIEW_WMS_URL=...
```

Do not commit `.env`, `.env.local`, passwords, tokens, downloaded satellite payloads, or rendered products. They are ignored by `.gitignore`.

## Standalone SEVIRI Scripts

The standalone scripts live in:

```text
standalone_scripts/seviri_tools/
```

They are separate from the dashboard UI and API. They reuse backend helpers where useful, but they are designed to run from the command line.

### Natural-Colour Downloader

Script:

```text
standalone_scripts/seviri_tools/download_seviri_natural_colour_day.py
```

Purpose:

- Search EUMETSAT for SEVIRI records.
- Download and render natural-colour Germany frames.
- Package PNG frames into a ZIP file.
- Write a `manifest.json` with source, time range, coordinate, frame count, and provenance.

Example:

```powershell
python standalone_scripts\seviri_tools\download_seviri_natural_colour_day.py `
  --date 2026-05-28 `
  --output exports\seviri-20260528.zip
```

Range example:

```powershell
python standalone_scripts\seviri_tools\download_seviri_natural_colour_day.py `
  --start 2026-05-28T08:00:00Z `
  --end 2026-05-28T10:00:00Z `
  --count 24 `
  --allow-full-disc-fallback
```

Coordinate metadata example:

```powershell
python standalone_scripts\seviri_tools\download_seviri_natural_colour_day.py `
  --date 2026-05-28 `
  --latitude 52.52 `
  --longitude 13.405 `
  --output exports\berlin-seviri.zip
```

### Mask And Cloud-Top Builder

Script:

```text
standalone_scripts/seviri_tools/build_seviri_masks.py
```

Purpose:

- Accept a ZIP, directory, native `.nat` file, or image file.
- Prefer native SEVIRI `.nat` input when available.
- Safely extract ZIP files and reject path traversal entries.
- Generate cloud-mask and cloud-top preview PNG outputs.
- Write a `manifest.json` with input type, confidence label, coordinate, and output paths.

Example from downloader ZIP:

```powershell
python standalone_scripts\seviri_tools\build_seviri_masks.py `
  exports\seviri-20260528.zip `
  --output exports\seviri-masks
```

Example from native file:

```powershell
python standalone_scripts\seviri_tools\build_seviri_masks.py `
  input\frame.nat `
  --output exports\frame-masks.zip
```

Image fallback example:

```powershell
python standalone_scripts\seviri_tools\build_seviri_masks.py `
  input\preview.png `
  --output exports\preview-masks `
  --latitude 52.52 `
  --longitude 13.405
```

More details are in:

```text
standalone_scripts/seviri_tools/README.md
```

## Verification Checklist

Use this before pushing or sharing a build:

```powershell
conda run -n eumetsat-grib python -m unittest discover -s backend\tests -v
cd frontend
npm run test:unit
npm run lint
npm run build
```

Optional live smoke test for the standalone downloader:

```powershell
cd standalone_scripts\seviri_tools
python .\download_seviri_natural_colour_day.py `
  --date 2026-05-28 `
  --count 2 `
  --output exports\seviri-smoke.zip
```

## Troubleshooting

| Problem | Likely Cause | Fix |
| --- | --- | --- |
| Backend cannot contact EUMETSAT | Missing or invalid `backend/.env` values | Check backend environment variables and live credentials |
| Cloud Mask or CTH cannot decode GRIB | Missing native GRIB/GDAL support | Run inside the `eumetsat-grib` conda environment |
| Frontend cannot reach backend | Backend URL is not configured or backend is stopped | Start FastAPI and check `frontend/.env.local` |
| Standalone downloader says live settings are missing | Script cannot find required EUMETSAT variables | Put values in `backend/.env` or export them in the shell |
| Mask builder finds no supported inputs | ZIP or folder contains no `.nat` or image files | Use native SEVIRI files or PNG/JPG/TIFF/WebP images |
| Git shows many generated files | Local artifacts were created before `.gitignore` was updated | Do not add ignored caches, outputs, `.env`, or satellite payloads |

## Ownership

Helios 2 is maintained as a project dashboard for EUMETSAT/CMSAF-based solar forecasting workflows.

© 2026 Helios 2. All rights reserved. Developed by Naoufal El Atmioui.
