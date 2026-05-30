from __future__ import annotations

from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def main() -> int:
    require(settings.catalog_mode == "live", "Set CATALOG_MODE=live before running this verification script.")

    client = TestClient(app)
    raw_sequence = client.get(
        "/api/v1/seviri/sequence",
        params={"view_type": "ir", "scope": "germany", "count": 4, "latest": "true"},
    )
    require(raw_sequence.status_code == 200, f"SEVIRI sequence failed: {raw_sequence.status_code}")
    raw_payload = raw_sequence.json()
    require(raw_payload["frames"], "SEVIRI sequence did not return an anchor frame.")

    anchor = raw_payload["frames"][-1]
    base_params = {
        "scope": "germany",
        "raw_view_type": "ir",
        "anchor_timestamp": anchor["label_timestamp_utc"] or anchor["timestamp"],
        "anchor_product_id": anchor["product_id"],
    }

    for compare_mode in ("cloud_mask", "cloud_top"):
        response = client.get("/api/v1/products/workbench/compare", params={**base_params, "compare_mode": compare_mode})
        require(response.status_code == 200, f"{compare_mode} compare failed: {response.status_code}")
        payload = response.json()
        require(
            payload["provenance_mode"] in {"real_source", "nearest_real_source"},
            f"{compare_mode} should resolve to an official frame, got {payload['provenance_mode']}.",
        )
        require(payload["official_frame_url"], f"{compare_mode} did not return an official comparison frame.")
        require(payload["predicted_frame_url"], f"{compare_mode} did not return a generated comparison frame.")
        require(
            payload.get("generation_backend") in {"onnx_model", "fast_proxy"},
            f"{compare_mode} should expose a generated backend, got {payload.get('generation_backend')}.",
        )

    sarah = client.get(
        "/api/v1/products/workbench/compare",
        params={**base_params, "compare_mode": "sarah3", "site_id": "buttenwiesen"},
    )
    require(sarah.status_code == 200, f"SARAH compare failed: {sarah.status_code}")
    sarah_payload = sarah.json()
    require(
        sarah_payload.get("predicted_frame_url") or sarah_payload.get("compared_frame_url"),
        "SARAH should expose a predicted nowcast panel in the compare response.",
    )
    require(
        sarah_payload.get("official_status") == "pending",
        f"SARAH compare should leave the official benchmark pending, got {sarah_payload.get('official_status')}.",
    )
    require(
        sarah_payload.get("predicted_site_series") is not None,
        "SARAH compare should return the predicted site series contract.",
    )
    sarah_benchmark = client.get(
        "/api/v1/products/workbench/compare/benchmark",
        params={**base_params, "compare_mode": "sarah3", "site_id": "buttenwiesen"},
    )
    require(sarah_benchmark.status_code == 200, f"SARAH benchmark failed: {sarah_benchmark.status_code}")
    benchmark_payload = sarah_benchmark.json()
    require(
        benchmark_payload.get("official_timestamp_utc") or benchmark_payload.get("official_frame_url"),
        "SARAH benchmark should expose the official timestamp or official benchmark frame.",
    )
    require(
        benchmark_payload.get("official_status") in {"ready", "unavailable"},
        f"SARAH benchmark should return an official status, got {benchmark_payload.get('official_status')}.",
    )
    print("Workbench compare verification passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
