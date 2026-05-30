# Helios Data Hub API

FastAPI backend for the Helios Data Hub dashboard.

## Run locally

```powershell
conda run -n eumetsat-grib python -m pip install -e .
conda run -n eumetsat-grib python scripts/check_runtime.py
.\run_backend.ps1
```

## Notes

- The supported Windows runtime is the `eumetsat-grib` Conda environment. Use `conda run -n eumetsat-grib ...` instead of calling the env's `python.exe` directly so the compiled geospatial stack keeps its activation context.
- Native GRIB decoding depends on `libgdal-grib` matching the installed `libgdal-core` build. For the current live stack, restore it with:

```powershell
conda install -n eumetsat-grib -c conda-forge libgdal-core=3.12.* libgdal-grib=3.12.* -y
```

- Cloud Mask and CTH now fall back to `cfgrib` if the GDAL GRIB plugin disappears, so live playback can stay available with reduced stats instead of failing hard.
- `CATALOG_MODE=demo` serves the curated four-family dashboard experience immediately.
- `CATALOG_MODE=proxy` can normalize an existing secured search or health service without exposing secrets in the frontend.
- `CATALOG_MODE=live` acquires an OAuth token directly from EUMETSAT, queries the Data Store from port `8000`, normalizes real product metadata, renders native SEVIRI views server-side, decodes Cloud Mask and CTH science payloads into readable map products, builds SARAH-3 SIS maps plus query-driven multi-file site series server-side, and exposes workbench compare responses with explicit provenance across real, nearest, generated, and unavailable states.
- Download jobs are persisted to `backend/data/job_state.json` for lightweight local development, while completed jobs expose browser-ready download routes instead of surfacing internal artifact paths.
- Generated workbench previews are cached when the compare response is assembled so preview fetches can reuse the already prepared asset instead of regenerating it.

## Live mode verification

Run the backend with `CATALOG_MODE=live`, then use either:

```powershell
conda run -n eumetsat-grib python scripts/check_runtime.py
conda run -n eumetsat-grib python scripts/verify_live_mode.py
```

or a focused `fastapi.testclient` smoke pass that checks health readiness, source-page sequence contracts, canonical timestamp fields, SARAH synchronization, browser-ready download URLs, and blocked legacy payload handling.
