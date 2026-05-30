# Standalone SEVIRI Tools

These tools are intentionally separate from the dashboard UI and FastAPI routes. They reuse the dashboard backend modules when available, but they run as normal command-line scripts.

## Setup

Run with the same Python environment used by the dashboard backend:

```powershell
conda activate eumetsat-grib
```

The scripts can be launched from the repository root, from `standalone_scripts\seviri_tools`, or from another working directory by passing the script path. They automatically load `backend\.env` before importing dashboard backend modules, and shell environment variables still take precedence.

For live downloading/rendering, `backend\.env` or your shell environment must include:

- `HELIOS_EUMETSAT_CONSUMER_KEY`
- `HELIOS_EUMETSAT_CONSUMER_SECRET`
- `HELIOS_EUMETSAT_TOKEN_URL`
- `HELIOS_DATA_STORE_BASE_URL`

The standalone tools default `ARTIFACT_ROOT` to `backend\.artifacts` when it is not already set, so native payload and render caches stay with the backend cache area.

## Download Natural Colour Frames

`download_seviri_natural_colour_day.py` searches the live EUMETSAT catalog, renders natural-colour PNG frames, and writes a zip with `manifest.json`.

Examples:

```powershell
python standalone_scripts\seviri_tools\download_seviri_natural_colour_day.py --date 2026-05-28 --output exports\seviri-20260528.zip
python standalone_scripts\seviri_tools\download_seviri_natural_colour_day.py --start 2026-05-28T08:00:00Z --end 2026-05-28T10:00:00Z --count 24 --allow-full-disc-fallback
python standalone_scripts\seviri_tools\download_seviri_natural_colour_day.py --date 2026-05-28 --latitude 52.52 --longitude 13.405
```

Useful options:

- `--source rss|full-disc`: defaults to Germany RSS.
- `--allow-full-disc-fallback`: uses full-disc SEVIRI if RSS has no frames.
- `--scope germany|globe`: defaults to Germany rendering.
- `--count`: maximum catalog records to request.
- `--latitude` and `--longitude`: optional manifest provenance coordinate. Both must be inside longitude `5.5..15.5` and latitude `47.0..55.1`.

## Build Cloud Mask And Cloud Top Outputs

`build_seviri_masks.py` accepts a zip, directory, or single file and creates:

- `cloud_mask/*_cloud_mask.png`
- `cloud_top/*_cloud_top.png`
- `manifest.json`

Native `.nat` input is preferred because Satpy can read SEVIRI channels. Image-only input is allowed, but the manifest marks it as `lower_confidence_image_fallback`.

The mask builder does not need EUMETSAT credentials when processing local `.nat` or image files. Zip inputs are extracted with path-traversal checks and must contain at least one supported native `.nat` or image file.

Examples:

```powershell
python standalone_scripts\seviri_tools\build_seviri_masks.py exports\seviri-20260528.zip --output exports\seviri-masks
python standalone_scripts\seviri_tools\build_seviri_masks.py input\frame.nat --output exports\frame-masks.zip
python standalone_scripts\seviri_tools\build_seviri_masks.py input\preview.png --output exports\preview-masks --latitude 52.52 --longitude 13.405
```

Useful options:

- `--output`: directory or `.zip` path.
- `--archive-output`: force zip output even without a `.zip` suffix.
- `--scope germany|globe`: defaults to Germany.
- `--latitude` and `--longitude`: optional manifest provenance coordinate using the Germany range above.

## Notes

The mask builder is designed for operational packaging and quick inspection. The `.nat` path is the higher-confidence route. The image fallback exists for already-rendered natural-colour inputs where native radiance channels are unavailable, and should be treated as a visual proxy rather than a scientific cloud-mask product.
