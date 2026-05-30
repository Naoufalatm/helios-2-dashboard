from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path


def _parse_timestamp(value: str) -> datetime:
    text = value.strip().replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _load_records(path: Path) -> list[dict]:
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return []
    if path.suffix.lower() == ".jsonl":
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    payload = json.loads(text)
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict) and isinstance(payload.get("records"), list):
        return payload["records"]
    raise ValueError("Expected a JSON array, a JSON object with a 'records' array, or JSONL input.")


def _split_labels(total: int, train_ratio: float, val_ratio: float) -> list[str]:
    train_end = max(1, int(total * train_ratio))
    val_end = max(train_end + 1, int(total * (train_ratio + val_ratio)))
    labels: list[str] = []
    for index in range(total):
        if index < train_end:
            labels.append("train")
        elif index < val_end:
            labels.append("val")
        else:
            labels.append("test")
    if total >= 3:
        labels[-1] = "test"
        labels[-2] = "val"
    return labels


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Create a chronological train/val/test manifest for the SEVIRI workbench fallback model."
    )
    parser.add_argument("input", type=Path, help="Path to a JSON or JSONL sample manifest.")
    parser.add_argument("output", type=Path, help="Path to the output JSONL manifest.")
    parser.add_argument(
        "--timestamp-field",
        default="anchor_timestamp_utc",
        help="Timestamp field used for chronological ordering. Defaults to anchor_timestamp_utc.",
    )
    parser.add_argument("--train-ratio", type=float, default=0.7)
    parser.add_argument("--val-ratio", type=float, default=0.15)
    args = parser.parse_args()

    records = _load_records(args.input)
    if not records:
        raise SystemExit("No records were found in the provided manifest.")

    for record in records:
        if args.timestamp_field not in record:
            raise SystemExit(f"Missing timestamp field '{args.timestamp_field}' in record: {record}")
        record["_parsed_timestamp"] = _parse_timestamp(str(record[args.timestamp_field]))

    ordered = sorted(records, key=lambda item: item["_parsed_timestamp"])
    labels = _split_labels(len(ordered), args.train_ratio, args.val_ratio)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as handle:
        for record, split in zip(ordered, labels, strict=True):
            record = {key: value for key, value in record.items() if key != "_parsed_timestamp"}
            record["split"] = split
            handle.write(json.dumps(record, ensure_ascii=True) + "\n")

    counts = {label: labels.count(label) for label in ("train", "val", "test")}
    print(
        f"Wrote {len(ordered)} chronological samples to {args.output} "
        f"(train={counts['train']}, val={counts['val']}, test={counts['test']})."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
