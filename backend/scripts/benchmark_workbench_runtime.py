from __future__ import annotations

import json
from time import perf_counter

from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _timed_get(client: TestClient, path: str, *, params: dict[str, str], repeats: int = 2) -> list[tuple[float, dict]]:
    runs: list[tuple[float, dict]] = []
    for _ in range(repeats):
        started = perf_counter()
        response = client.get(path, params=params)
        duration_ms = (perf_counter() - started) * 1000
        require(response.status_code == 200, f"{path} failed: {response.status_code}")
        runs.append((duration_ms, response.json()))
    return runs


def main() -> int:
    require(settings.catalog_mode == "live", "Set CATALOG_MODE=live before running this benchmark script.")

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

    results: dict[str, object] = {}
    for compare_mode in ("cloud_mask", "cloud_top", "sarah3"):
        params = {**base_params, "compare_mode": compare_mode}
        if compare_mode == "sarah3":
            params["site_id"] = "buttenwiesen"

        runs = _timed_get(client, "/api/v1/products/workbench/compare", params=params)
        payload = runs[-1][1]
        require(
            payload.get("compared_frame_url") or payload.get("predicted_frame_url"),
            f"{compare_mode} compare did not return a visible frame URL.",
        )
        results[f"{compare_mode}_compare"] = {
            "cold_ms": round(runs[0][0], 1),
            "warm_ms": round(runs[-1][0], 1),
            "generation_backend": payload.get("generation_backend"),
            "official_status": payload.get("official_status"),
        }

    benchmark_runs = _timed_get(
        client,
        "/api/v1/products/workbench/compare/benchmark",
        params={**base_params, "compare_mode": "sarah3", "site_id": "buttenwiesen"},
    )
    benchmark_payload = benchmark_runs[-1][1]
    results["sarah3_benchmark"] = {
        "cold_ms": round(benchmark_runs[0][0], 1),
        "warm_ms": round(benchmark_runs[-1][0], 1),
        "official_status": benchmark_payload.get("official_status"),
        "official_timestamp_utc": benchmark_payload.get("official_timestamp_utc"),
        "benchmark_lag_minutes": benchmark_payload.get("benchmark_lag_minutes"),
    }

    print(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
