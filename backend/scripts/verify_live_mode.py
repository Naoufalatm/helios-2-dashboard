from __future__ import annotations

import sys
import time

from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def main() -> int:
    require(settings.catalog_mode == "live", "Set CATALOG_MODE=live before running this verification script.")

    client = TestClient(app)

    health = client.get("/api/v1/health")
    require(health.status_code == 200, f"Health route failed: {health.status_code}")
    health_payload = health.json()
    require(health_payload["mode"] == "live", "Health route did not report live mode.")
    require(health_payload["live_mode_configured"], "Live mode is not configured.")
    require(health_payload["token_status"] == "ok", f"Token status was {health_payload['token_status']}.")
    require(health_payload["upstream_reachable"], "Upstream EUMETSAT search was not reachable.")

    seviri_sequence = client.get(
        "/api/v1/seviri/sequence",
        params={"view_type": "natural", "scope": "germany", "count": 4, "latest": "true"},
    )
    require(seviri_sequence.status_code == 200, f"SEVIRI sequence failed: {seviri_sequence.status_code}")
    seviri_payload = seviri_sequence.json()
    require(seviri_payload["frames"], "SEVIRI source page returned no frames.")
    require(seviri_payload["frames"][-1]["render_pipeline_id"], "SEVIRI frames are missing render pipeline metadata.")
    require(seviri_payload["frames"][-1]["frame_timestamp_utc"], "SEVIRI frames are missing canonical timestamps.")

    cloud_type = client.get(
        "/api/v1/cloud-mask-type/sequence",
        params={"mode": "cloud_type", "scope": "germany", "latest": "true"},
    )
    require(cloud_type.status_code == 200, f"Cloud Type sequence failed: {cloud_type.status_code}")
    cloud_type_payload = cloud_type.json()
    require(cloud_type_payload["availability_state"] in {"ready", "limited"}, "Cloud Type should expose a live equivalent sequence.")
    require(cloud_type_payload["frames"], "Cloud Type should return at least one frame from the live equivalent path.")

    cth_sequence = client.get("/api/v1/cth/sequence", params={"scope": "germany", "count": 4, "latest": "true"})
    require(cth_sequence.status_code == 200, f"CTH sequence failed: {cth_sequence.status_code}")
    cth_payload = cth_sequence.json()
    require(cth_payload["frames"], "CTH source page returned no frames.")
    require(
        cth_payload["frames"][-1]["field_name"] == "cloud_top_height",
        "CTH frames should expose physical field metadata.",
    )

    sarah_map = client.get("/api/v1/sarah/map", params={"site_id": "buttenwiesen", "region_mode": "site", "latest": "true"})
    require(sarah_map.status_code == 200, f"SARAH map failed: {sarah_map.status_code}")
    sarah_map_payload = sarah_map.json()
    require(sarah_map_payload["map_frame_url"], "SARAH map did not return a browser-ready preview URL.")
    require(sarah_map_payload["label_timestamp_utc"], "SARAH map did not return a canonical label timestamp.")

    sarah_timeseries = client.get("/api/v1/sarah/timeseries", params={"site_id": "buttenwiesen"})
    require(sarah_timeseries.status_code == 200, f"SARAH timeseries failed: {sarah_timeseries.status_code}")
    sarah_series_payload = sarah_timeseries.json()
    require(sarah_series_payload["points"], "SARAH timeseries returned no samples.")

    metadata_job = client.post(
        "/api/v1/downloads/request",
        json={
            "family": "sarah3",
            "subtypes": ["sis"],
            "scope": "germany",
            "latest_only": True,
            "include_metadata": True,
            "include_payload_if_permitted": False,
            "package_strategy": "single",
            "destination": "local",
        },
    )
    require(metadata_job.status_code == 200, f"Metadata request failed: {metadata_job.status_code}")
    metadata_job_payload = metadata_job.json()

    final_metadata_job = metadata_job_payload
    for _ in range(20):
        time.sleep(0.5)
        final_metadata_job = client.get(f"/api/v1/downloads/jobs/{metadata_job_payload['id']}").json()
        if final_metadata_job["state"] in {"stored", "failed", "blocked"}:
            break

    require(final_metadata_job["state"] == "stored", f"Metadata request did not finish cleanly: {final_metadata_job['state']}")
    require(final_metadata_job["download_url"], "Stored metadata request did not expose a browser-ready download URL.")

    download = client.get(final_metadata_job["download_url"])
    require(download.status_code == 200, f"Metadata download failed: {download.status_code}")

    blocked_candidate = None
    blocked_search = client.get("/api/v1/catalog/search", params={"roi": "germany"})
    require(blocked_search.status_code == 200, f"Catalog search failed: {blocked_search.status_code}")
    for item in blocked_search.json()["results"]:
        if item["payload_access_status"] != "downloadable":
            blocked_candidate = item
            break

    if blocked_candidate:
        blocked_job = client.post(
            "/api/v1/downloads/jobs",
            json={"product_id": blocked_candidate["id"], "mode": "payload", "destination": "local"},
        )
        require(blocked_job.status_code == 200, f"Blocked job creation failed: {blocked_job.status_code}")
        blocked_payload = blocked_job.json()
        require(blocked_payload["state"] == "blocked", "Legacy payload job should stay blocked for licence-gated products.")
        blocked_note = "blocked-path verified"
    else:
        blocked_note = "no non-downloadable product surfaced for the current credentials"

    print("health:", health_payload["search_status"])
    print("seviri frames:", len(seviri_payload["frames"]))
    print("sarah map:", sarah_map_payload["label_timestamp_utc"])
    print("download request:", final_metadata_job["state"])
    print("licence-check:", blocked_note)
    print("live verification passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except AssertionError as exc:
        print(f"verification failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
