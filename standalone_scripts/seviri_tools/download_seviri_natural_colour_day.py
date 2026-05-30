#!/usr/bin/env python
"""Download and render SEVIRI natural-colour frames into a standalone zip.

The script intentionally lives outside the dashboard API/UI. It reuses the
dashboard's EUMETSAT catalog client and Satpy-backed SEVIRI renderer when the
backend environment is available.
"""

from __future__ import annotations

import argparse
import json
import zipfile
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Iterable

import httpx

from _bootstrap import BACKEND_ENV_PATH, bootstrap_backend  # noqa: E402

bootstrap_backend()

from app.core.config import settings  # noqa: E402
from app.core.spatial import validate_germany_coordinate  # noqa: E402
from app.schemas.catalog import DataFamily  # noqa: E402
from app.data.live_family_registry import LIVE_FAMILY_REGISTRY, LiveCollectionSource  # noqa: E402
from app.services.live_catalog_service import LiveProductRecord, live_catalog_service  # noqa: E402


FramePayload = dict[str, Any]
REQUIRED_LIVE_SETTINGS = {
    "HELIOS_EUMETSAT_CONSUMER_KEY": "helios_eumetsat_consumer_key",
    "HELIOS_EUMETSAT_CONSUMER_SECRET": "helios_eumetsat_consumer_secret",
    "HELIOS_EUMETSAT_TOKEN_URL": "helios_eumetsat_token_url",
    "HELIOS_DATA_STORE_BASE_URL": "helios_data_store_base_url",
}


def parse_utc_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def resolve_window(args: argparse.Namespace) -> tuple[datetime, datetime]:
    if args.start or args.end:
        if not args.start or not args.end:
            raise SystemExit("--start and --end must be provided together.")
        start = parse_utc_datetime(args.start)
        end = parse_utc_datetime(args.end)
    else:
        day = date.fromisoformat(args.date)
        start = datetime.combine(day, time.min, tzinfo=UTC)
        end = start + timedelta(days=1) - timedelta(seconds=1)
    if start >= end:
        raise SystemExit("The requested start time must be before the end time.")
    return start, end


def seviri_source(source: str) -> LiveCollectionSource:
    sources = LIVE_FAMILY_REGISTRY[DataFamily.SEVIRI].search_sources
    if source == "full-disc":
        return sources[0]
    return sources[1]


def require_live_downloader_config() -> None:
    missing = [
        env_name
        for env_name, setting_name in REQUIRED_LIVE_SETTINGS.items()
        if not str(getattr(settings, setting_name, "") or "").strip()
    ]
    if missing:
        raise SystemExit(
            "Missing EUMETSAT downloader configuration: "
            + ", ".join(missing)
            + ". The standalone SEVIRI tools load "
            + str(BACKEND_ENV_PATH)
            + " automatically; set the missing values there or in your shell environment."
        )


def selected_coordinate_payload(latitude: float | None, longitude: float | None) -> dict[str, Any] | None:
    coordinate = validate_germany_coordinate(latitude, longitude)
    if coordinate is None:
        return None
    return {
        "latitude": coordinate.latitude,
        "longitude": coordinate.longitude,
        "label": coordinate.label,
    }


def search_records(source: LiveCollectionSource, start: datetime, end: datetime, count: int) -> list[LiveProductRecord]:
    records = live_catalog_service._search_records(source, dtstart=start, dtend=end, count=count)
    records = sorted(records, key=lambda record: record.sensing_time)
    unique: dict[str, LiveProductRecord] = {}
    for record in records:
        unique[record.product_id] = record
    return list(unique.values())


def safe_name(value: str) -> str:
    return (
        value.replace(":", "_")
        .replace("/", "_")
        .replace("\\", "_")
        .replace(" ", "_")
        .replace(".", "_")
    )


def frame_filename(record: LiveProductRecord) -> str:
    timestamp = record.sensing_time.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"natural_colour/{timestamp}_{safe_name(record.product_id)}.png"


def render_frames(records: Iterable[LiveProductRecord], scope: str) -> list[FramePayload]:
    from app.services.seviri_renderers import SEVIRI_RENDERERS

    renderer = SEVIRI_RENDERERS["natural"]
    frames: list[FramePayload] = []
    for record in records:
        content = renderer.render(record, scope=scope)
        frames.append(
            {
                "product_id": record.product_id,
                "timestamp": record.sensing_time.astimezone(UTC).isoformat(),
                "source_collection": record.source.collection_id,
                "filename": frame_filename(record),
                "content": content,
                "size_bytes": len(content),
            }
        )
    return frames


def write_rendered_archive(output_path: Path, rendered_frames: list[FramePayload], manifest: dict[str, Any]) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_frames = []
    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for frame in rendered_frames:
            filename = str(frame["filename"])
            archive.writestr(filename, frame["content"])
            manifest_frames.append(
                {
                    key: value
                    for key, value in frame.items()
                    if key not in {"content"}
                }
            )
        archive.writestr(
            "manifest.json",
            json.dumps({**manifest, "frames": manifest_frames}, indent=2),
        )
    return output_path


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Download Germany SEVIRI natural-colour frames for a day or time range.")
    parser.add_argument("--date", default=datetime.now(UTC).date().isoformat(), help="UTC date as YYYY-MM-DD.")
    parser.add_argument("--start", help="UTC ISO datetime. Requires --end.")
    parser.add_argument("--end", help="UTC ISO datetime. Requires --start.")
    parser.add_argument("--count", type=int, default=288, help="Maximum frames to request from the catalog.")
    parser.add_argument("--source", choices=["rss", "full-disc"], default="rss", help="SEVIRI catalog source.")
    parser.add_argument("--allow-full-disc-fallback", action="store_true", help="Fallback to full-disc SEVIRI if RSS has no frames.")
    parser.add_argument("--scope", choices=["germany", "globe"], default="germany", help="Render scope.")
    parser.add_argument("--output", type=Path, help="Output zip path.")
    parser.add_argument("--latitude", type=float, help="Optional Germany coordinate latitude for manifest provenance.")
    parser.add_argument("--longitude", type=float, help="Optional Germany coordinate longitude for manifest provenance.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    start, end = resolve_window(args)
    require_live_downloader_config()
    try:
        coordinate_payload = selected_coordinate_payload(args.latitude, args.longitude)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    output_path = args.output or Path(f"seviri-natural-colour-{start:%Y%m%d}.zip")

    source = seviri_source(args.source)
    try:
        records = search_records(source, start, end, args.count)
    except httpx.HTTPError as exc:
        raise SystemExit(f"EUMETSAT catalog search failed: {exc.__class__.__name__}. {exc}") from exc
    except Exception as exc:
        raise SystemExit(f"EUMETSAT catalog search failed: {exc}") from exc
    source_used = args.source
    fallback_note = None
    if not records and args.source == "rss" and args.allow_full_disc_fallback:
        source = seviri_source("full-disc")
        try:
            records = search_records(source, start, end, args.count)
        except httpx.HTTPError as exc:
            raise SystemExit(f"EUMETSAT full-disc fallback search failed: {exc.__class__.__name__}. {exc}") from exc
        except Exception as exc:
            raise SystemExit(f"EUMETSAT full-disc fallback search failed: {exc}") from exc
        source_used = "full-disc"
        fallback_note = "RSS returned no frames; full-disc fallback was used."

    if not records:
        raise SystemExit("No SEVIRI frames were returned for the requested window.")

    try:
        rendered_frames = render_frames(records, args.scope)
    except httpx.HTTPError as exc:
        raise SystemExit(f"SEVIRI download/render failed: {exc.__class__.__name__}. {exc}") from exc
    except Exception as exc:
        raise SystemExit(f"SEVIRI download/render failed: {exc}") from exc
    manifest = {
        "script": "download_seviri_natural_colour_day.py",
        "generated_at": datetime.now(UTC).isoformat(),
        "source": source_used,
        "source_collection": source.collection_id,
        "scope": args.scope,
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "selected_coordinate": coordinate_payload,
        "frame_count": len(rendered_frames),
        "fallback_note": fallback_note,
    }
    write_rendered_archive(output_path, rendered_frames, manifest)
    print(f"Wrote {len(rendered_frames)} frame(s) to {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
