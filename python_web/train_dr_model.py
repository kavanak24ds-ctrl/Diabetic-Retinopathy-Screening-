"""
Train and Evaluate ResNet-18 & EfficientNet-B0 on APTOS 2019 and IDRiD.

Matches the repository's training protocol:
- Downloads APTOS 2019 (3,662 images) and IDRiD (516 images) from public HuggingFace
  parquet mirrors if local data/ is not already populated.
- Preprocesses every image with dr_engine.preprocess_fundus (FOV crop, square resize
  to 224x224, local contrast enhancement) for 100% train/inference parity.
- Stratified 70/15/15 split on APTOS 2019 (seed=42) with square-root dampened
  inverse-frequency class weights (1 / sqrt(N_c)).
- Trains ResNet-18 and EfficientNet-B0 with AdamW + augmentation, selecting best
  checkpoints by validation Quadratic Weighted Kappa (QWK).
- Evaluates separately on APTOS 2019 Test and IDRiD External (never mixed).
- Saves checkpoints to models/dr_<backbone>.pth and metrics to models/training_metrics.json.
"""

from __future__ import annotations

import argparse
import io
import json
import math
import random
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np
import pandas as pd
from PIL import Image
from sklearn.metrics import (
    accuracy_score,
    cohen_kappa_score,
    confusion_matrix,
    roc_auc_score,
)
from sklearn.model_selection import StratifiedShuffleSplit
import timm
import torch
import torch.nn as nn
from torch.utils.data import DataLoader, Dataset
from torchvision import transforms

import dr_engine as eng

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
CACHE_DIR = DATA_DIR / "hf_cache"
MODELS_DIR = ROOT_DIR / "models"

APTOS_PARQUET_URL = (
    "https://huggingface.co/datasets/bumbledeep/aptos/resolve/main/data/train-00000-of-00001.parquet"
)
IDRID_TRAIN_PARQUET_URL = (
    "https://huggingface.co/datasets/amin-nejad/idrid-disease-grading/resolve/main/"
    "data/train-00000-of-00001-d81b05cdbfbe95cd.parquet"
)
IDRID_TEST_PARQUET_URL = (
    "https://huggingface.co/datasets/amin-nejad/idrid-disease-grading/resolve/main/"
    "data/test-00000-of-00001-3eaaa0286c6f240e.parquet"
)

SEED = 42


def _download_if_missing(url: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size > 1_000_000:
        print(f"[DATA] Using cached {dest.name} ({dest.stat().st_size / 1e6:.1f} MB)")
        return dest
    print(f"[DATA] Downloading {url} -> {dest} ...")
    req = urllib.request.Request(url, headers={"User-Agent": "DRScreeningTrainer/1.0"})
    with urllib.request.urlopen(req, timeout=180) as resp, dest.open("wb") as f:
        while True:
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            f.write(chunk)
    print(f"[DATA] Downloaded {dest.name} ({dest.stat().st_size / 1e6:.1f} MB)")
    return dest


def _extract_image_bytes(val: Any) -> bytes:
    if isinstance(val, dict) and "bytes" in val and val["bytes"] is not None:
        return val["bytes"]
    if isinstance(val, (bytes, bytearray)):
        return bytes(val)
    raise ValueError(f"Unexpected parquet image column format: {type(val)}")


def _preprocess_parquet_to_npz(
    parquet_paths: List[Path],
    label_col: str,
    npz_path: Path,
    tag: str,
) -> Tuple[np.ndarray, np.ndarray]:
    if npz_path.exists():
        print(f"[PREP] Loading cached preprocessed tensor archive {npz_path.name} ...")
        loaded = np.load(npz_path)
        return loaded["images"], loaded["labels"]

    frames = [pd.read_parquet(p) for p in parquet_paths]
    df = pd.concat(frames, ignore_index=True)
    n = len(df)
    images = np.zeros((n, 224, 224, 3), dtype=np.uint8)
    labels = np.zeros(n, dtype=np.int64)

    t0 = time.time()
    for idx, row in df.iterrows():
        raw_bytes = _extract_image_bytes(row["image"])
        rgb = eng.load_rgb_float(raw_bytes)
        prep = eng.preprocess_fundus(rgb, target_size=224)
        images[idx] = (np.clip(prep["enhancedRGB"], 0.0, 1.0) * 255.0).round().astype(np.uint8)
        labels[idx] = int(row[label_col])
        if (idx + 1) % 400 == 0 or (idx + 1) == n:
            elapsed = time.time() - t0
            print(f"[PREP] {tag}: {idx + 1}/{n} preprocessed ({elapsed:.1f}s)")

    npz_path.parent.mkdir(parents=True, exist_ok=True)
    np.savez(npz_path, images=images, labels=labels)
    print(f"[PREP] Saved {npz_path} ({images.nbytes / 1e6:.1f} MB)")
    return images, labels


class InMemoryFundusDataset(Dataset):
    def __init__(self, images: np.ndarray, labels: np.ndarray, tfm: transforms.Compose):
        self.images = images
        self.labels = labels
        self.tfm = tfm

    def __len__(self) -> int:
        return len(self.labels)

    def __getitem__(self, idx: int) -> Tuple[torch.Tensor, int]:
        pil_img = Image.fromarray(self.images[idx], mode="RGB")
        return self.tfm(pil_img), int(self.labels[idx])


def _evaluate(model: nn.Module, loader: DataLoader, device: torch.device, tag: str) -> Dict[str, Any]:
    model.eval()
    y_true: List[int] = []
    y_pred: List[int] = []
    y_prob_list: List[np.ndarray] = []

    with torch.no_grad():
        for x, y in loader:
            logits = model(x.to(device))
            probs = torch.softmax(logits, dim=1).cpu().numpy()
            y_prob_list.append(probs)
            y_pred.extend(probs.argmax(axis=1).tolist())
            y_true.extend(y.numpy().tolist())

    yt = np.asarray(y_true, dtype=np.int64)
    yp = np.asarray(y_pred, dtype=np.int64)
    yprob = np.vstack(y_prob_list)

    acc = float(accuracy_score(yt, yp))
    qwk = float(cohen_kappa_score(yt, yp, weights="quadratic"))
    ref_t = (yt >= 2).astype(int)
    ref_p = (yp >= 2).astype(int)
    tp = int(((ref_t == 1) & (ref_p == 1)).sum())
    fn = int(((ref_t == 1) & (ref_p == 0)).sum())
    tn = int(((ref_t == 0) & (ref_p == 0)).sum())
    fp = int(((ref_t == 0) & (ref_p == 1)).sum())
    sens = float(tp / max(1, tp + fn))
    spec = float(tn / max(1, tn + fp))
    auc = float(roc_auc_score(ref_t, yprob[:, 2:].sum(axis=1))) if len(np.unique(ref_t)) == 2 else float("nan")
    cm = confusion_matrix(yt, yp, labels=[0, 1, 2, 3, 4]).tolist()

    print(
        f"[{tag}] N={len(yt)} | Acc={acc*100:.2f}% | QWK={qwk:.4f} | "
        f"RefSens={sens*100:.2f}% | RefSpec={spec*100:.2f}% | RefAUC={auc:.4f}"
    )
    return {
        "n": int(len(yt)),
        "accuracy": round(acc, 4),
        "qwk": round(qwk, 4),
        "referableSensitivity": round(sens, 4),
        "referableSpecificity": round(spec, 4),
        "referableAuc": round(auc, 4) if not math.isnan(auc) else None,
        "confusionMatrix": cm,
    }


def _train_single_backbone(
    backbone: str,
    train_imgs: np.ndarray,
    train_lbls: np.ndarray,
    val_imgs: np.ndarray,
    val_lbls: np.ndarray,
    test_imgs: np.ndarray,
    test_lbls: np.ndarray,
    idrid_imgs: np.ndarray,
    idrid_lbls: np.ndarray,
    class_weights: np.ndarray,
    epochs: int,
    batch_size: int,
    lr: float,
    device: torch.device,
) -> Dict[str, Any]:
    train_tfm = transforms.Compose([
        transforms.RandomHorizontalFlip(),
        transforms.RandomVerticalFlip(),
        transforms.RandomRotation(180),
        transforms.ColorJitter(brightness=0.08, contrast=0.08),
        transforms.ToTensor(),
        transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225]),
    ])
    eval_tfm = transforms.Compose([
        transforms.ToTensor(),
        transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225]),
    ])

    tr_loader = DataLoader(InMemoryFundusDataset(train_imgs, train_lbls, train_tfm), batch_size=batch_size, shuffle=True, num_workers=0)
    va_loader = DataLoader(InMemoryFundusDataset(val_imgs, val_lbls, eval_tfm), batch_size=batch_size, shuffle=False, num_workers=0)
    te_loader = DataLoader(InMemoryFundusDataset(test_imgs, test_lbls, eval_tfm), batch_size=batch_size, shuffle=False, num_workers=0)
    id_loader = DataLoader(InMemoryFundusDataset(idrid_imgs, idrid_lbls, eval_tfm), batch_size=batch_size, shuffle=False, num_workers=0)

    print(f"\n=== Training {backbone} (epochs={epochs}, batch_size={batch_size}, device={device}) ===")
    model = timm.create_model(backbone, pretrained=True, num_classes=5).to(device)
    criterion = nn.CrossEntropyLoss(weight=torch.tensor(class_weights, dtype=torch.float32, device=device))

    # Epoch 1: train classifier head warmly; remaining epochs: fine-tune full network
    best_qwk = -1.0
    best_path = MODELS_DIR / f"dr_{backbone}.pth"
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    history: List[Dict[str, Any]] = []

    for ep in range(1, epochs + 1):
        t_ep = time.time()
        if ep == 1 and epochs >= 2:
            for name, p in model.named_parameters():
                p.requires_grad = ("fc" in name or "classifier" in name or "head" in name or "layer4" in name or "blocks.6" in name or "conv_head" in name)
            opt = torch.optim.AdamW(filter(lambda p: p.requires_grad, model.parameters()), lr=lr * 2.5, weight_decay=1e-4)
        else:
            for p in model.parameters():
                p.requires_grad = True
            opt = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=1e-4)

        model.train()
        running_loss = 0.0
        steps = 0
        for x, y in tr_loader:
            opt.zero_grad()
            out = model(x.to(device))
            loss = criterion(out, y.to(device))
            loss.backward()
            opt.step()
            running_loss += float(loss.item())
            steps += 1

        val_res = _evaluate(model, va_loader, device, f"{backbone} Val Ep {ep}")
        ep_sec = time.time() - t_ep
        avg_loss = running_loss / max(1, steps)
        print(f"  Epoch {ep}/{epochs} finished in {ep_sec:.1f}s | loss={avg_loss:.4f} | val_QWK={val_res['qwk']:.4f}")
        history.append({"epoch": ep, "trainLoss": round(avg_loss, 4), "valQwk": val_res["qwk"], "valAcc": val_res["accuracy"]})

        if val_res["qwk"] > best_qwk:
            best_qwk = val_res["qwk"]
            torch.save(model.state_dict(), best_path)
            print(f"  -> Saved new best checkpoint: {best_path.name} (QWK={best_qwk:.4f})")

    # Load best checkpoint and evaluate separately on APTOS Test and IDRiD External
    model.load_state_dict(torch.load(best_path, map_location=device))
    aptos_test_res = _evaluate(model, te_loader, device, f"{backbone} APTOS-2019 Test")
    idrid_res = _evaluate(model, id_loader, device, f"{backbone} IDRiD External")

    return {
        "backbone": backbone,
        "checkpointPath": str(best_path.relative_to(ROOT_DIR)),
        "epochs": epochs,
        "bestValQwk": round(best_qwk, 4),
        "history": history,
        "aptosTest": aptos_test_res,
        "idridExternal": idrid_res,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Train DR models on APTOS 2019 and evaluate on APTOS + IDRiD.")
    parser.add_argument("--epochs", type=int, default=4, help="Training epochs per backbone")
    parser.add_argument("--batch-size", type=int, default=32, help="Mini-batch size")
    parser.add_argument("--lr", type=float, default=2e-4, help="Base learning rate")
    parser.add_argument("--backbones", nargs="+", default=["resnet18", "efficientnet_b0"], help="Backbones to train")
    args = parser.parse_args()

    random.seed(SEED)
    np.random.seed(SEED)
    torch.manual_seed(SEED)
    torch.set_num_threads(max(2, min(8, (torch.get_num_threads() or 4))))
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    aptos_pq = _download_if_missing(APTOS_PARQUET_URL, CACHE_DIR / "aptos_train.parquet")
    idrid_tr_pq = _download_if_missing(IDRID_TRAIN_PARQUET_URL, CACHE_DIR / "idrid_train.parquet")
    idrid_te_pq = _download_if_missing(IDRID_TEST_PARQUET_URL, CACHE_DIR / "idrid_test.parquet")

    aptos_imgs, aptos_lbls = _preprocess_parquet_to_npz(
        [aptos_pq], "label_code", CACHE_DIR / "aptos_224.npz", "APTOS-2019"
    )
    idrid_imgs, idrid_lbls = _preprocess_parquet_to_npz(
        [idrid_tr_pq, idrid_te_pq], "label", CACHE_DIR / "idrid_224.npz", "IDRiD"
    )

    # Stratified 70/15/15 split on APTOS 2019
    s1 = StratifiedShuffleSplit(n_splits=1, test_size=0.30, random_state=SEED)
    tr_idx, tmp_idx = next(s1.split(np.zeros(len(aptos_lbls)), aptos_lbls))
    s2 = StratifiedShuffleSplit(n_splits=1, test_size=0.50, random_state=SEED)
    va_rel, te_rel = next(s2.split(np.zeros(len(tmp_idx)), aptos_lbls[tmp_idx]))
    va_idx, te_idx = tmp_idx[va_rel], tmp_idx[te_rel]

    tr_lbls = aptos_lbls[tr_idx]
    counts = np.bincount(tr_lbls, minlength=5).astype(np.float32)
    weights = 1.0 / np.sqrt(np.maximum(counts, 1.0))
    weights = weights / weights.mean()

    print(
        f"[SPLIT] APTOS Train={len(tr_idx)}, Val={len(va_idx)}, Test={len(te_idx)} | "
        f"IDRiD External={len(idrid_lbls)}"
    )
    print(f"[WEIGHTS] Class counts={counts.astype(int).tolist()} | Dampened={np.round(weights, 3).tolist()}")

    results: Dict[str, Any] = {
        "trainedAt": datetime.now().isoformat(timespec="seconds"),
        "device": str(device),
        "datasets": {
            "aptos2019": {
                "total": int(len(aptos_lbls)),
                "train": int(len(tr_idx)),
                "val": int(len(va_idx)),
                "test": int(len(te_idx)),
                "trainClassCounts": counts.astype(int).tolist(),
                "dampenedWeights": [round(float(w), 4) for w in weights],
            },
            "idrid": {
                "total": int(len(idrid_lbls)),
                "classCounts": np.bincount(idrid_lbls, minlength=5).astype(int).tolist(),
                "note": "Held out completely for external cross-domain evaluation (never mixed into training).",
            },
        },
        "models": {},
    }

    for bk in args.backbones:
        res = _train_single_backbone(
            bk,
            aptos_imgs[tr_idx], tr_lbls,
            aptos_imgs[va_idx], aptos_lbls[va_idx],
            aptos_imgs[te_idx], aptos_lbls[te_idx],
            idrid_imgs, idrid_lbls,
            weights,
            epochs=args.epochs,
            batch_size=args.batch_size,
            lr=args.lr,
            device=device,
        )
        results["models"][bk] = res

    metrics_path = MODELS_DIR / "training_metrics.json"
    metrics_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"\n[DONE] Saved training & evaluation report -> {metrics_path}")


if __name__ == "__main__":
    main()
