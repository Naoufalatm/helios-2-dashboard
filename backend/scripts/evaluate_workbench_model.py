from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class MetricGate:
    key: str
    comparator: str
    threshold: float
    label: str

    def evaluate(self, metrics: dict[str, float]) -> tuple[bool, str]:
        if self.key not in metrics:
            return False, f"{self.label}: missing metric '{self.key}'"
        value = float(metrics[self.key])
        if self.comparator == ">=":
            passed = value >= self.threshold
            message = f"{self.label}: {value:.4f} >= {self.threshold:.4f}"
        else:
            passed = value <= self.threshold
            message = f"{self.label}: {value:.4f} <= {self.threshold:.4f}"
        return passed, message


DEFAULT_GATES: dict[str, list[MetricGate]] = {
    "cloud_mask": [
        MetricGate("f1", ">=", 0.78, "Cloud Mask F1"),
        MetricGate("iou", ">=", 0.64, "Cloud Mask IoU"),
    ],
    "cloud_top": [
        MetricGate("mae_m", "<=", 1800.0, "Cloud Top MAE"),
        MetricGate("rmse_m", "<=", 2600.0, "Cloud Top RMSE"),
    ],
    "sarah_sis": [
        MetricGate("site_mae_wm2", "<=", 70.0, "SARAH site MAE"),
        MetricGate("site_rmse_wm2", "<=", 95.0, "SARAH site RMSE"),
    ],
    "confidence": [
        MetricGate("ece", "<=", 0.12, "Confidence ECE"),
        MetricGate("coverage_at_0_5", ">=", 0.75, "Confidence coverage@0.5"),
    ],
}


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Evaluate gating metrics for the SEVIRI multi-task fallback model."
    )
    parser.add_argument("metrics", type=Path, help="Path to a JSON metrics report.")
    parser.add_argument(
        "--report",
        type=Path,
        default=None,
        help="Optional JSON output path for the pass/fail report.",
    )
    args = parser.parse_args()

    payload = json.loads(args.metrics.read_text(encoding="utf-8"))
    failures: list[str] = []
    report: dict[str, list[dict[str, str | bool]]] = {}

    for section, gates in DEFAULT_GATES.items():
        section_metrics = payload.get(section, {})
        if not isinstance(section_metrics, dict):
            failures.append(f"{section}: missing metric section")
            report[section] = [{"label": section, "passed": False, "message": "missing metric section"}]
            continue

        section_report: list[dict[str, str | bool]] = []
        for gate in gates:
            passed, message = gate.evaluate(section_metrics)
            section_report.append({"label": gate.label, "passed": passed, "message": message})
            print(("PASS" if passed else "FAIL") + f" {message}")
            if not passed:
                failures.append(message)
        report[section] = section_report

    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")

    if failures:
        print(f"\nModel gates failed ({len(failures)} check(s)).")
        return 1

    print("\nAll workbench model gates passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
