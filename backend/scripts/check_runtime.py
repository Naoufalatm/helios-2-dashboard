from __future__ import annotations

import sys

from app.core.runtime_preflight import build_runtime_preflight_report, format_runtime_preflight


def main() -> int:
    report = build_runtime_preflight_report()
    for line in format_runtime_preflight(report):
        print(line)
    return 0 if report.ready else 1


if __name__ == "__main__":
    raise SystemExit(main())
