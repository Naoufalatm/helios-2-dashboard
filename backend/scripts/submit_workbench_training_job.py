from __future__ import annotations

import argparse
from pathlib import Path

from huggingface_hub import HfApi, get_token


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Submit a cloud GPU Hugging Face Job for workbench model training.")
    parser.add_argument("--manifest", required=True, help="Manifest path or Hub-accessible path passed through to the job script.")
    parser.add_argument("--scope", choices=("germany", "globe"), required=True)
    parser.add_argument("--output-dir", required=True, help="Artifact output directory inside the remote job.")
    parser.add_argument("--flavor", default="l4x1", help="Hugging Face Jobs hardware flavor.")
    parser.add_argument("--timeout-hours", type=int, default=6)
    parser.add_argument("--epochs", type=int, default=8)
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--learning-rate", type=float, default=3e-4)
    parser.add_argument("--export-onnx", action="store_true")
    parser.add_argument("--quantize-int8", action="store_true")
    parser.add_argument("--hub-model-id", default=None)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    token = get_token()
    if not token:
        raise SystemExit("Run `hf auth login` first so Hugging Face Jobs can receive a valid HF_TOKEN.")

    script_path = Path(__file__).with_name("train_workbench_multitask.py").resolve()
    if not script_path.exists():
        raise SystemExit(f"Training script not found: {script_path}")

    script_args = [
        "--manifest",
        args.manifest,
        "--scope",
        args.scope,
        "--output-dir",
        args.output_dir,
        "--epochs",
        str(args.epochs),
        "--batch-size",
        str(args.batch_size),
        "--learning-rate",
        str(args.learning_rate),
    ]
    if args.export_onnx:
        script_args.append("--export-onnx")
    if args.quantize_int8:
        script_args.append("--quantize-int8")
    if args.hub_model_id:
        script_args.extend(["--hub-model-id", args.hub_model_id])

    api = HfApi(token=token)
    job = api.run_uv_job(
        script=str(script_path),
        script_args=script_args,
        flavor=args.flavor,
        timeout=args.timeout_hours * 3600,
        env={"PYTHONUNBUFFERED": "1"},
        secrets={"HF_TOKEN": token},
    )

    print(f"Submitted workbench training job: {job.id}")
    print(f"Monitor: https://huggingface.co/jobs/{job.id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
