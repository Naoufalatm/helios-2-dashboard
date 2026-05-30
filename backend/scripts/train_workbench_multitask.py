# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "huggingface-hub>=1.0.0",
#   "numpy>=2.3.4",
#   "onnx>=1.19.1",
#   "onnxruntime>=1.23.1",
#   "torch>=2.8.0",
#   "torchvision>=0.23.0",
# ]
# ///

from __future__ import annotations

import argparse
import json
import math
import os
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from huggingface_hub import HfApi
from torch.utils.data import DataLoader, Dataset
from torchvision.models import mobilenet_v3_small


TARGET_SIZE = (256, 256)
TENSOR_VERSION = "seviri-256-v1"
TASK_CONFIDENCE_INDEX = {"cloud_mask": 0, "cloud_top": 1, "sarah_sis": 2}


@dataclass(frozen=True)
class ManifestSample:
    tensor_path: Path
    cloud_mask_path: Path
    cloud_top_path: Path
    sarah_sis_path: Path
    scope: str
    split: str
    tensor_key: str | None = None
    cloud_mask_key: str | None = None
    cloud_top_key: str | None = None
    sarah_sis_key: str | None = None
    site_row: int | None = None
    site_col: int | None = None


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Train and export the SEVIRI multi-task workbench model.")
    parser.add_argument("--manifest", type=Path, required=True, help="JSONL manifest created from aligned training samples.")
    parser.add_argument("--scope", choices=("germany", "globe"), required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--epochs", type=int, default=8)
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--learning-rate", type=float, default=3e-4)
    parser.add_argument("--weight-decay", type=float, default=1e-4)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--cloud-top-max-m", type=float, default=16000.0)
    parser.add_argument("--sarah-max-wm2", type=float, default=1200.0)
    parser.add_argument("--num-workers", type=int, default=0)
    parser.add_argument("--device", default="auto", help="cuda, cpu, or auto")
    parser.add_argument("--export-onnx", action="store_true")
    parser.add_argument("--quantize-int8", action="store_true")
    parser.add_argument("--hub-model-id", default=None, help="Optional Hugging Face repo to upload artifacts into.")
    return parser.parse_args()


def load_manifest(path: Path, scope: str) -> list[ManifestSample]:
    records: list[ManifestSample] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        raw = json.loads(line)
        if raw.get("scope") != scope:
            continue
        records.append(
            ManifestSample(
                tensor_path=Path(raw["tensor_path"]),
                cloud_mask_path=Path(raw["cloud_mask_path"]),
                cloud_top_path=Path(raw["cloud_top_path"]),
                sarah_sis_path=Path(raw["sarah_sis_path"]),
                scope=scope,
                split=str(raw["split"]),
                tensor_key=raw.get("tensor_key"),
                cloud_mask_key=raw.get("cloud_mask_key"),
                cloud_top_key=raw.get("cloud_top_key"),
                sarah_sis_key=raw.get("sarah_sis_key"),
                site_row=raw.get("site_row"),
                site_col=raw.get("site_col"),
            )
        )
    if not records:
        raise SystemExit(f"No manifest samples were found for scope '{scope}'.")
    return records


def load_array(path: Path, key: str | None) -> np.ndarray:
    if path.suffix.lower() == ".npy":
        return np.asarray(np.load(path, allow_pickle=False), dtype=np.float32)
    if path.suffix.lower() == ".npz":
        with np.load(path, allow_pickle=False) as payload:
            keys = payload.files
            selected_key = key or (keys[0] if len(keys) == 1 else None)
            if selected_key is None or selected_key not in payload:
                raise KeyError(f"Could not resolve key '{key}' from {path}. Available keys: {keys}")
            return np.asarray(payload[selected_key], dtype=np.float32)
    raise ValueError(f"Unsupported array format: {path}")


def resize_tensor(array: np.ndarray, *, mode: str) -> torch.Tensor:
    tensor = torch.as_tensor(array, dtype=torch.float32)
    if tensor.ndim == 2:
        tensor = tensor.unsqueeze(0)
    if tensor.shape[-2:] == TARGET_SIZE:
        return tensor
    align_corners = False if mode == "bilinear" else None
    return F.interpolate(
        tensor.unsqueeze(0),
        size=TARGET_SIZE,
        mode=mode,
        align_corners=align_corners,
    ).squeeze(0)


class WorkbenchManifestDataset(Dataset[dict[str, torch.Tensor]]):
    def __init__(
        self,
        samples: list[ManifestSample],
        *,
        input_channels: int,
    ) -> None:
        self._samples = samples
        self._input_channels = input_channels

    def __len__(self) -> int:
        return len(self._samples)

    def __getitem__(self, index: int) -> dict[str, torch.Tensor]:
        sample = self._samples[index]
        tensor = resize_tensor(load_array(sample.tensor_path, sample.tensor_key), mode="bilinear")
        if tensor.shape[0] != self._input_channels:
            raise ValueError(
                f"Expected {self._input_channels} channels for {sample.scope}, got {tensor.shape[0]} from {sample.tensor_path}."
            )

        cloud_mask = resize_tensor(load_array(sample.cloud_mask_path, sample.cloud_mask_key), mode="nearest")
        cloud_top = resize_tensor(load_array(sample.cloud_top_path, sample.cloud_top_key), mode="bilinear")
        sarah = resize_tensor(load_array(sample.sarah_sis_path, sample.sarah_sis_key), mode="bilinear")

        return {
            "tensor": tensor,
            "cloud_mask": torch.clamp(cloud_mask, 0.0, 1.0),
            "cloud_top": torch.clamp(cloud_top, 0.0, 1.0),
            "sarah_sis": torch.clamp(sarah, 0.0, 1.0),
            "site_row": torch.tensor(sample.site_row if sample.site_row is not None else TARGET_SIZE[0] // 2, dtype=torch.long),
            "site_col": torch.tensor(sample.site_col if sample.site_col is not None else TARGET_SIZE[1] // 2, dtype=torch.long),
        }


class ConvBlock(nn.Sequential):
    def __init__(self, in_channels: int, out_channels: int, kernel_size: int) -> None:
        padding = kernel_size // 2
        super().__init__(
            nn.Conv2d(in_channels, out_channels, kernel_size=kernel_size, padding=padding, bias=False),
            nn.BatchNorm2d(out_channels),
            nn.Hardswish(),
        )


class WorkbenchMultiTaskModel(nn.Module):
    def __init__(self, input_channels: int) -> None:
        super().__init__()
        backbone = mobilenet_v3_small(weights=None)
        stem_conv = backbone.features[0][0]
        if stem_conv.in_channels != input_channels:
            backbone.features[0][0] = nn.Conv2d(
                input_channels,
                stem_conv.out_channels,
                kernel_size=stem_conv.kernel_size,
                stride=stem_conv.stride,
                padding=stem_conv.padding,
                bias=False,
            )
        self.encoder = backbone.features
        self.low_index = 2

        with torch.no_grad():
            probe = torch.zeros(1, input_channels, *TARGET_SIZE)
            low, high = self._encode(probe)

        self.low_proj = ConvBlock(low.shape[1], 32, 1)
        self.high_proj = ConvBlock(high.shape[1], 128, 1)
        self.fuse = nn.Sequential(
            ConvBlock(160, 128, 3),
            ConvBlock(128, 128, 3),
        )
        self.cloud_mask_head = nn.Conv2d(128, 1, kernel_size=1)
        self.cloud_top_head = nn.Conv2d(128, 1, kernel_size=1)
        self.sarah_head = nn.Conv2d(128, 1, kernel_size=1)
        self.confidence_head = nn.Sequential(
            nn.AdaptiveAvgPool2d(1),
            nn.Flatten(),
            nn.Linear(128, 96),
            nn.Hardswish(),
            nn.Linear(96, 3),
        )

    def _encode(self, tensor: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        low = tensor
        current = tensor
        for index, layer in enumerate(self.encoder):
            current = layer(current)
            if index == self.low_index:
                low = current
        return low, current

    def forward(self, tensor: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]:
        low, high = self._encode(tensor)
        high = self.high_proj(high)
        high = F.interpolate(high, size=low.shape[-2:], mode="bilinear", align_corners=False)
        fused = self.fuse(torch.cat([self.low_proj(low), high], dim=1))
        fused = F.interpolate(fused, size=tensor.shape[-2:], mode="bilinear", align_corners=False)
        cloud_mask = torch.sigmoid(self.cloud_mask_head(fused))
        cloud_top = torch.sigmoid(self.cloud_top_head(fused))
        sarah_sis = torch.sigmoid(self.sarah_head(fused))
        confidence = torch.sigmoid(self.confidence_head(fused))
        return cloud_mask, cloud_top, sarah_sis, confidence


def set_seed(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


def choose_device(requested: str) -> torch.device:
    if requested == "auto":
        return torch.device("cuda" if torch.cuda.is_available() else "cpu")
    return torch.device(requested)


def build_loaders(
    samples: list[ManifestSample],
    *,
    input_channels: int,
    batch_size: int,
    num_workers: int,
) -> tuple[DataLoader[Any], DataLoader[Any], DataLoader[Any]]:
    grouped = {"train": [], "val": [], "test": []}
    for sample in samples:
        grouped.setdefault(sample.split, []).append(sample)
    if not grouped["train"] or not grouped["val"] or not grouped["test"]:
        raise SystemExit("The manifest must include train, val, and test rows for the selected scope.")

    def _loader(items: list[ManifestSample], shuffle: bool) -> DataLoader[Any]:
        dataset = WorkbenchManifestDataset(items, input_channels=input_channels)
        return DataLoader(dataset, batch_size=batch_size, shuffle=shuffle, num_workers=num_workers)

    return _loader(grouped["train"], True), _loader(grouped["val"], False), _loader(grouped["test"], False)


def confidence_targets(
    cloud_mask_pred: torch.Tensor,
    cloud_top_pred: torch.Tensor,
    sarah_pred: torch.Tensor,
    batch: dict[str, torch.Tensor],
) -> torch.Tensor:
    mask_target = batch["cloud_mask"]
    mask_binary = (cloud_mask_pred >= 0.5).float()
    intersection = (mask_binary * mask_target).sum(dim=(1, 2, 3))
    union = mask_binary.sum(dim=(1, 2, 3)) + mask_target.sum(dim=(1, 2, 3)) - intersection
    mask_iou = (intersection + 1e-6) / (union + 1e-6)

    cth_mae = torch.abs(cloud_top_pred - batch["cloud_top"]).mean(dim=(1, 2, 3))
    sarah_mae = torch.abs(sarah_pred - batch["sarah_sis"]).mean(dim=(1, 2, 3))
    return torch.stack(
        [
            mask_iou,
            torch.exp(-4.0 * cth_mae),
            torch.exp(-4.0 * sarah_mae),
        ],
        dim=1,
    )


def compute_losses(
    outputs: tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor],
    batch: dict[str, torch.Tensor],
) -> tuple[torch.Tensor, dict[str, float]]:
    cloud_mask_pred, cloud_top_pred, sarah_pred, confidence_pred = outputs
    mask_loss = F.binary_cross_entropy(cloud_mask_pred, batch["cloud_mask"])
    cloud_top_loss = F.smooth_l1_loss(cloud_top_pred, batch["cloud_top"])
    sarah_loss = F.smooth_l1_loss(sarah_pred, batch["sarah_sis"])
    confidence_loss = F.mse_loss(confidence_pred, confidence_targets(cloud_mask_pred, cloud_top_pred, sarah_pred, batch))
    total = mask_loss + cloud_top_loss + sarah_loss + (0.2 * confidence_loss)
    return total, {
        "mask_loss": float(mask_loss.detach().cpu()),
        "cloud_top_loss": float(cloud_top_loss.detach().cpu()),
        "sarah_loss": float(sarah_loss.detach().cpu()),
        "confidence_loss": float(confidence_loss.detach().cpu()),
    }


def run_epoch(
    model: WorkbenchMultiTaskModel,
    loader: DataLoader[Any],
    *,
    optimizer: torch.optim.Optimizer | None,
    device: torch.device,
) -> dict[str, float]:
    training = optimizer is not None
    model.train(training)
    totals = {"loss": 0.0, "mask_loss": 0.0, "cloud_top_loss": 0.0, "sarah_loss": 0.0, "confidence_loss": 0.0}
    batches = 0

    for batch in loader:
        batch = {key: value.to(device) for key, value in batch.items()}
        if training:
            optimizer.zero_grad(set_to_none=True)
        outputs = model(batch["tensor"])
        loss, details = compute_losses(outputs, batch)
        if training:
            loss.backward()
            optimizer.step()
        totals["loss"] += float(loss.detach().cpu())
        for key, value in details.items():
            totals[key] += value
        batches += 1

    divisor = max(1, batches)
    return {key: value / divisor for key, value in totals.items()}


def evaluate_model(
    model: WorkbenchMultiTaskModel,
    loader: DataLoader[Any],
    *,
    device: torch.device,
    cloud_top_max_m: float,
    sarah_max_wm2: float,
) -> dict[str, dict[str, float]]:
    model.eval()
    mask_intersection = 0.0
    mask_union = 0.0
    mask_tp = 0.0
    mask_fp = 0.0
    mask_fn = 0.0
    cth_errors: list[np.ndarray] = []
    sarah_errors: list[np.ndarray] = []
    confidence_rows: list[np.ndarray] = []

    with torch.no_grad():
        for batch in loader:
            batch = {key: value.to(device) for key, value in batch.items()}
            cloud_mask_pred, cloud_top_pred, sarah_pred, confidence_pred = model(batch["tensor"])

            mask_binary = (cloud_mask_pred >= 0.5).float()
            mask_target = batch["cloud_mask"]
            mask_intersection += float((mask_binary * mask_target).sum().cpu())
            mask_union += float((mask_binary + mask_target - (mask_binary * mask_target)).sum().cpu())
            mask_tp += float((mask_binary * mask_target).sum().cpu())
            mask_fp += float((mask_binary * (1.0 - mask_target)).sum().cpu())
            mask_fn += float(((1.0 - mask_binary) * mask_target).sum().cpu())

            cth_error = torch.abs(cloud_top_pred - batch["cloud_top"]).cpu().numpy() * cloud_top_max_m
            cth_errors.append(cth_error)

            rows = batch["site_row"].clamp(0, TARGET_SIZE[0] - 1)
            cols = batch["site_col"].clamp(0, TARGET_SIZE[1] - 1)
            sample_site_errors = []
            for sample_index in range(batch["tensor"].shape[0]):
                row = int(rows[sample_index].cpu())
                col = int(cols[sample_index].cpu())
                predicted_value = float(sarah_pred[sample_index, 0, row, col].cpu()) * sarah_max_wm2
                target_value = float(batch["sarah_sis"][sample_index, 0, row, col].cpu()) * sarah_max_wm2
                sample_site_errors.append(abs(predicted_value - target_value))
            sarah_errors.append(np.asarray(sample_site_errors, dtype=np.float32))

            targets = confidence_targets(cloud_mask_pred, cloud_top_pred, sarah_pred, batch).cpu().numpy()
            confidence = confidence_pred.cpu().numpy()
            confidence_rows.append(np.concatenate([confidence, targets], axis=1))

    precision = mask_tp / max(mask_tp + mask_fp, 1e-6)
    recall = mask_tp / max(mask_tp + mask_fn, 1e-6)
    f1 = (2.0 * precision * recall) / max(precision + recall, 1e-6)
    iou = mask_intersection / max(mask_union, 1e-6)

    cth_all = np.concatenate(cth_errors) if cth_errors else np.zeros((1,), dtype=np.float32)
    sarah_all = np.concatenate(sarah_errors) if sarah_errors else np.zeros((1,), dtype=np.float32)
    confidence_all = np.concatenate(confidence_rows) if confidence_rows else np.zeros((1, 6), dtype=np.float32)
    confidence_predictions = confidence_all[:, 0]
    confidence_targets_flat = confidence_all[:, 3]
    ece = float(np.mean(np.abs(confidence_predictions - confidence_targets_flat)))
    coverage = float(np.mean(confidence_predictions >= 0.5))

    return {
        "cloud_mask": {
            "f1": float(f1),
            "iou": float(iou),
        },
        "cloud_top": {
            "mae_m": float(np.mean(np.abs(cth_all))),
            "rmse_m": float(math.sqrt(float(np.mean(np.square(cth_all))))),
        },
        "sarah_sis": {
            "site_mae_wm2": float(np.mean(np.abs(sarah_all))),
            "site_rmse_wm2": float(math.sqrt(float(np.mean(np.square(sarah_all))))),
        },
        "confidence": {
            "ece": ece,
            "coverage_at_0_5": coverage,
        },
    }


def export_onnx(
    model: WorkbenchMultiTaskModel,
    *,
    scope: str,
    output_path: Path,
    input_channels: int,
    device: torch.device,
) -> None:
    model.eval()
    sample = torch.zeros(1, input_channels, *TARGET_SIZE, device=device)
    torch.onnx.export(
        model,
        sample,
        output_path,
        input_names=["tensor"],
        output_names=["cloud_mask", "cloud_top", "sarah_sis", "confidence"],
        dynamic_axes=None,
        opset_version=17,
    )
    print(f"Exported ONNX model for {scope} to {output_path}.")


def quantize_onnx_model(source: Path, destination: Path) -> None:
    from onnxruntime.quantization import QuantType, quantize_dynamic

    quantize_dynamic(str(source), str(destination), weight_type=QuantType.QInt8)
    print(f"Exported INT8 ONNX model to {destination}.")


def maybe_push_to_hub(output_dir: Path, hub_model_id: str | None) -> None:
    if not hub_model_id:
        return
    api = HfApi(token=os.environ.get("HF_TOKEN"))
    api.create_repo(repo_id=hub_model_id, repo_type="model", exist_ok=True)
    api.upload_folder(
        repo_id=hub_model_id,
        repo_type="model",
        folder_path=str(output_dir),
        path_in_repo=".",
    )
    print(f"Uploaded artifacts to https://huggingface.co/{hub_model_id}")


def main() -> int:
    args = parse_args()
    set_seed(args.seed)
    device = choose_device(args.device)
    input_channels = 12 if args.scope == "germany" else 9
    samples = load_manifest(args.manifest, args.scope)
    train_loader, val_loader, test_loader = build_loaders(
        samples,
        input_channels=input_channels,
        batch_size=args.batch_size,
        num_workers=args.num_workers,
    )

    output_dir = args.output_dir / args.scope
    output_dir.mkdir(parents=True, exist_ok=True)

    model = WorkbenchMultiTaskModel(input_channels=input_channels).to(device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.learning_rate, weight_decay=args.weight_decay)
    best_path = output_dir / f"workbench-multitask-{args.scope}.pt"
    best_val = float("inf")
    history: list[dict[str, float]] = []

    for epoch in range(1, args.epochs + 1):
        train_metrics = run_epoch(model, train_loader, optimizer=optimizer, device=device)
        val_metrics = run_epoch(model, val_loader, optimizer=None, device=device)
        history.append(
            {
                "epoch": float(epoch),
                "train_loss": train_metrics["loss"],
                "val_loss": val_metrics["loss"],
            }
        )
        print(
            f"epoch={epoch} train_loss={train_metrics['loss']:.4f} "
            f"val_loss={val_metrics['loss']:.4f}"
        )
        if val_metrics["loss"] < best_val:
            best_val = val_metrics["loss"]
            torch.save({"model_state": model.state_dict(), "scope": args.scope, "tensor_version": TENSOR_VERSION}, best_path)

    checkpoint = torch.load(best_path, map_location=device)
    model.load_state_dict(checkpoint["model_state"])
    metrics = evaluate_model(
        model,
        test_loader,
        device=device,
        cloud_top_max_m=args.cloud_top_max_m,
        sarah_max_wm2=args.sarah_max_wm2,
    )
    metrics["training"] = {
        "scope": args.scope,
        "tensor_version": TENSOR_VERSION,
        "training_version": "workbench-multitask-v1",
        "epochs": args.epochs,
        "best_val_loss": best_val,
        "device": str(device),
    }
    metrics["history"] = history

    metrics_path = output_dir / "metrics.json"
    metrics_path.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    print(f"Wrote metrics to {metrics_path}.")

    if args.export_onnx:
        onnx_path = output_dir / f"seviri-multitask-{args.scope}.onnx"
        export_onnx(model, scope=args.scope, output_path=onnx_path, input_channels=input_channels, device=device)
        if args.quantize_int8:
            quantized_path = output_dir / f"seviri-multitask-{args.scope}-int8.onnx"
            quantize_onnx_model(onnx_path, quantized_path)

    maybe_push_to_hub(output_dir, args.hub_model_id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
