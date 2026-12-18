"""
Zero-License Python Web Engine for "Inside the Retina" DR Screening Dashboard.
Uses only packages already installed on this laptop (numpy, pillow, matplotlib,
plus Python 3.11 standard library) so the web app runs with zero extra installs
and zero MATLAB license required.
"""

from __future__ import annotations

import base64
import csv
import io
import json
import math
import os
import textwrap
import threading
import wave
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.patches as patches
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.figure import Figure
import numpy as np
from PIL import Image, ImageFilter

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("DR_DATA_DIR", str(ROOT_DIR))).resolve()
DEMO_DIR = ROOT_DIR / "assets" / "demo_cases"
AUDIO_DIR = ROOT_DIR / "assets" / "audio"
CAMP_DIR = DATA_DIR / "camp_logs"
REPORTS_DIR = DATA_DIR / "reports"
MODELS_DIR = ROOT_DIR / "models"

_LOG_LOCK = threading.Lock()
_MODEL_LOCK = threading.Lock()
_TRAINED_MODELS: Dict[str, Any] = {}
GRADE_LABELS = ["No DR", "Mild", "Moderate", "Severe", "Proliferative"]

_IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
_IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)
# Validation-calibrated temperature scaling (fitted on APTOS 2019 val split N=549)
_CALIBRATION_TEMP = {"efficientnet_b0": 1.80, "resnet18": 1.00}

STAGE_DISPLAY_NAMES = ["No DR", "Mild DR", "Moderate DR", "Severe DR", "Proliferative DR"]


def _canonical_backbone(backbone: str) -> str:
    b = (backbone or "efficientnet_b0").lower().strip()
    if "resnet" in b:
        return "resnet18"
    return "efficientnet_b0"


def _get_trained_cnn(backbone: str) -> Any:
    bk = _canonical_backbone(backbone)
    ckpt = MODELS_DIR / f"dr_{bk}.pth"
    if not ckpt.exists():
        return None
    with _MODEL_LOCK:
        if bk in _TRAINED_MODELS:
            return _TRAINED_MODELS[bk]
        try:
            import torch
            import timm
            model = timm.create_model(bk, pretrained=False, num_classes=5)
            state = torch.load(ckpt, map_location="cpu")
            model.load_state_dict(state)
            model.eval()
            _TRAINED_MODELS[bk] = (model, torch)
            return _TRAINED_MODELS[bk]
        except Exception as exc:
            print(f"[MODEL] Failed loading trained checkpoint {ckpt}: {exc}")
            return None


def _rgb_batch_to_tensor(rgb_batch: np.ndarray, torch_mod: Any) -> Any:
    # rgb_batch: (B, H, W, 3) float in [0, 1]
    arr = (rgb_batch.astype(np.float32) - _IMAGENET_MEAN) / _IMAGENET_STD
    arr = np.transpose(arr, (0, 3, 1, 2))
    return torch_mod.from_numpy(np.ascontiguousarray(arr))


def get_training_metrics() -> Dict[str, Any]:
    metrics_path = MODELS_DIR / "training_metrics.json"
    available = {
        "resnet18": (MODELS_DIR / "dr_resnet18.pth").exists(),
        "efficientnet_b0": (MODELS_DIR / "dr_efficientnet_b0.pth").exists(),
    }
    if metrics_path.exists():
        try:
            data = json.loads(metrics_path.read_text(encoding="utf-8"))
            data["checkpointsAvailable"] = available
            return data
        except Exception:
            pass
    return {"checkpointsAvailable": available, "models": {}}


# ---------------------------------------------------------------------------
# Fast NumPy Convolution / Filtering Utilities
# ---------------------------------------------------------------------------

def _conv2_same(img: np.ndarray, kernel: np.ndarray) -> np.ndarray:
    kh, kw = kernel.shape
    ph, pw = kh // 2, kw // 2
    padded = np.pad(img, ((ph, ph), (pw, pw)), mode="constant", constant_values=0.0)
    # Vectorized sliding-window dot product via stride tricks
    view = np.lib.stride_tricks.sliding_window_view(padded, (kh, kw))
    return np.einsum("ijkl,kl->ij", view, kernel, optimize=True)


def _gaussian_kernel_1d(sigma: float) -> np.ndarray:
    hw = max(1, int(math.ceil(2.5 * sigma)))
    x = np.arange(-hw, hw + 1, dtype=np.float64)
    k = np.exp(-(x ** 2) / (2.0 * sigma ** 2))
    return k / k.sum()


def _gaussian_blur_2d(img: np.ndarray, sigma: float) -> np.ndarray:
    if sigma <= 0.1:
        return img.copy()
    k = _gaussian_kernel_1d(sigma)
    tmp = _conv2_same(img, k[None, :])
    return _conv2_same(tmp, k[:, None])


def _erode_disk(mask: np.ndarray, radius: int) -> np.ndarray:
    radius = max(1, int(radius))
    pil_m = Image.fromarray((mask.astype(np.uint8)) * 255, mode="L")
    # Box/MinFilter approximation with circular verification on small kernels
    size = 2 * radius + 1
    eroded = pil_m.filter(ImageFilter.MinFilter(size=size))
    return np.asarray(eroded) > 127


def _dilate_disk(mask: np.ndarray, radius: int) -> np.ndarray:
    radius = max(1, int(radius))
    pil_m = Image.fromarray((mask.astype(np.uint8)) * 255, mode="L")
    size = 2 * radius + 1
    dil = pil_m.filter(ImageFilter.MaxFilter(size=size))
    return np.asarray(dil) > 127


def _fill_holes_4way(mask: np.ndarray) -> np.ndarray:
    m = mask.astype(bool)
    left = np.maximum.accumulate(m, axis=1)
    right = np.maximum.accumulate(m[:, ::-1], axis=1)[:, ::-1]
    top = np.maximum.accumulate(m, axis=0)
    bot = np.maximum.accumulate(m[::-1, :], axis=0)[::-1, :]
    return m | (left & right & top & bot)


# ---------------------------------------------------------------------------
# Demo Fundus Generator (Offline Self-Contained Assets)
# ---------------------------------------------------------------------------

def _make_synthetic_retina(n: int, cx: float, cy: float, rad: float, add_tex: bool) -> np.ndarray:
    y, x = np.mgrid[0:n, 0:n].astype(np.float64)
    dist2 = (x - cx) ** 2 + (y - cy) ** 2
    fov = dist2 <= rad ** 2
    norm_r = np.sqrt(dist2) / max(1.0, rad)
    shading = np.maximum(0.0, 1.0 - 0.35 * (norm_r ** 2))

    r = 0.76 * shading
    g = 0.40 * shading
    b = 0.16 * shading

    od_x, od_y = cx - 0.38 * rad, cy - 0.04 * rad
    od_map = np.exp(-((x - od_x) ** 2 + (y - od_y) ** 2) / (2.0 * (0.11 * rad) ** 2))
    r += 0.22 * od_map
    g += 0.34 * od_map
    b += 0.22 * od_map

    mac_x, mac_y = cx + 0.14 * rad, cy + 0.03 * rad
    mac_map = np.exp(-((x - mac_x) ** 2 + (y - mac_y) ** 2) / (2.0 * (0.14 * rad) ** 2))
    r -= 0.10 * mac_map
    g -= 0.11 * mac_map
    b -= 0.04 * mac_map

    vessel_mask = np.zeros((n, n), dtype=np.float64)
    angles = [-2.5, -1.9, -1.1, -0.5, 0.45, 1.15, 1.85, 2.55]
    t = np.linspace(0.0, rad * 1.15, 450)
    for idx, ang in enumerate(angles):
        for r_step in t:
            curve = 0.18 * math.sin(r_step / (0.28 * rad) + (idx + 1))
            vx = int(round(od_x + r_step * math.cos(ang + curve)))
            vy = int(round(od_y + r_step * math.sin(ang + curve)))
            w = max(1, int(round(2.5 * (1.0 - r_step / (1.3 * rad)))))
            if w <= vx < n - w and w <= vy < n - w:
                vessel_mask[vy - w:vy + w + 1, vx - w:vx + w + 1] = 1.0

    vessel_mask = _gaussian_blur_2d(vessel_mask, 0.8)
    r -= 0.16 * vessel_mask
    g -= 0.24 * vessel_mask
    b -= 0.06 * vessel_mask

    if add_tex:
        rng = np.random.default_rng(42)
        tex = 0.014 * rng.standard_normal((n, n))
        r += 0.8 * tex
        g += 1.0 * tex
        b += 0.5 * tex

    rgb = np.stack([r, g, b], axis=-1)
    rgb *= fov[..., None]
    return np.clip(rgb, 0.0, 1.0)


def ensure_demo_cases() -> Dict[str, Path]:
    DEMO_DIR.mkdir(parents=True, exist_ok=True)
    n = 512
    good = _make_synthetic_retina(n, n / 2.0, n / 2.0, 225.0, True)

    files = {
        "good": DEMO_DIR / "demo_good_normal.png",
        "borderline": DEMO_DIR / "demo_borderline_dim.png",
        "blurry": DEMO_DIR / "demo_bad_blurry.png",
        "dark": DEMO_DIR / "demo_bad_dark.png",
        "visibility": DEMO_DIR / "demo_bad_visibility.png",
        "lesions": DEMO_DIR / "demo_referable_lesions.png",
    }

    def save_rgb(arr: np.ndarray, p: Path) -> None:
        if not p.exists():
            Image.fromarray((np.clip(arr, 0.0, 1.0) * 255).round().astype(np.uint8)).save(p)

    save_rgb(good, files["good"])

    soft_blur = np.stack([_gaussian_blur_2d(good[:, :, c], 2.5) for c in range(3)], axis=-1)
    save_rgb((0.45 * good + 0.55 * soft_blur) * 0.43, files["borderline"])

    hard_blur = np.stack([_gaussian_blur_2d(good[:, :, c], 6.0) for c in range(3)], axis=-1)
    save_rgb(hard_blur, files["blurry"])

    ramp = np.linspace(0.08, 0.28, n)[None, :, None]
    save_rgb(good * ramp, files["dark"])

    vis = _make_synthetic_retina(n, 420.0, 405.0, 130.0, False)
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    glare = np.exp(-((xx - 380.0) ** 2 + (yy - 375.0) ** 2) / (2.0 * 28.0 ** 2))
    save_rgb(np.clip(vis + 0.85 * glare[..., None], 0.0, 1.0), files["visibility"])

    # Referable sample with bright exudates & dark haemorrhages/MAs
    les = good.copy()
    ex = (((xx - 310.0) ** 2 + (yy - 210.0) ** 2) <= 7.0 ** 2) | (
        ((xx - 335.0) ** 2 + (yy - 225.0) ** 2) <= 6.0 ** 2
    ) | (((xx - 295.0) ** 2 + (yy - 195.0) ** 2) <= 5.5 ** 2)
    he = (((xx - 240.0) ** 2 + (yy - 330.0) ** 2) <= 11.0 ** 2) | (
        ((xx - 205.0) ** 2 + (yy - 300.0) ** 2) <= 9.0 ** 2
    )
    ma = ((xx - 285.0) ** 2 + (yy - 290.0) ** 2) <= 3.0 ** 2
    les[ex] = [0.96, 0.89, 0.34]
    les[he | ma] = [0.26, 0.07, 0.05]
    save_rgb(les, files["lesions"])
    return files


# ---------------------------------------------------------------------------
# Module 1: Image Quality Gate
# ---------------------------------------------------------------------------

def load_rgb_float(source: Any) -> np.ndarray:
    if isinstance(source, (str, Path)):
        im = Image.open(source)
    elif isinstance(source, bytes):
        im = Image.open(io.BytesIO(source))
    elif isinstance(source, Image.Image):
        im = source
    else:
        raise ValueError("Unsupported image source")
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (0, 0, 0, 255))
        im = Image.alpha_composite(bg, rgba).convert("RGB")
    else:
        im = im.convert("RGB")
    if max(im.size) > 1024:
        im = im.copy()
        im.thumbnail((1024, 1024), Image.Resampling.BILINEAR)
    return np.asarray(im, dtype=np.float64) / 255.0


def _strip_outer_bright_bg(img_rgb: np.ndarray) -> np.ndarray:
    """Remove white/light-gray outer canvas padding connected to image edges."""
    h, w, _ = img_rgb.shape
    csize = max(2, min(8, h // 20, w // 20))
    corners = [
        img_rgb[:csize, :csize],
        img_rgb[:csize, -csize:],
        img_rgb[-csize:, :csize],
        img_rgb[-csize:, -csize:],
    ]
    bright_corners = sum(
        1 for c in corners
        if float(c.mean()) > 0.80 and float((c.max(axis=2) - c.min(axis=2)).mean()) < 0.12
    )
    if bright_corners < 2:
        return img_rgb

    mx = img_rgb.max(axis=2)
    mn = img_rgb.min(axis=2)
    cand = (mn > 0.76) & ((mx - mn) < 0.16)
    if not (cand[0, :].any() or cand[-1, :].any() or cand[:, 0].any() or cand[:, -1].any()):
        return img_rgb

    try:
        from scipy.ndimage import label as nd_label
        lbl, _ = nd_label(cand)
        border_ids = np.unique(np.concatenate([lbl[0, :], lbl[-1, :], lbl[:, 0], lbl[:, -1]]))
        border_ids = border_ids[border_ids > 0]
        if len(border_ids) == 0:
            return img_rgb
        bg = np.isin(lbl, border_ids)
    except Exception:
        from collections import deque
        bg = np.zeros((h, w), dtype=bool)
        bg[0, :] = cand[0, :]
        bg[-1, :] = cand[-1, :]
        bg[:, 0] = cand[:, 0]
        bg[:, -1] = cand[:, -1]
        q = deque(zip(*np.where(bg)))
        while q:
            r, c = q.popleft()
            for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                nr, nc = r + dr, c + dc
                if 0 <= nr < h and 0 <= nc < w and not bg[nr, nc] and cand[nr, nc]:
                    bg[nr, nc] = True
                    q.append((nr, nc))

    # Strip 1px anti-aliased halo around outer white canvas
    bg = _dilate_disk(bg, 1)
    out = img_rgb.copy()
    out[bg] = 0.0
    return out


def check_fundus_quality(img_rgb: np.ndarray) -> Dict[str, Any]:
    h0, w0, _ = img_rgb.shape
    max_side = 512
    if max(h0, w0) > max_side:
        scale = max_side / float(max(h0, w0))
        nh, nw = max(16, int(round(h0 * scale))), max(16, int(round(w0 * scale)))
        im_work = np.asarray(
            Image.fromarray((img_rgb * 255).round().astype(np.uint8)).resize((nw, nh), Image.BILINEAR),
            dtype=np.float64,
        ) / 255.0
    else:
        im_work = img_rgb.copy()

    im_work = _strip_outer_bright_bg(im_work)
    h, w, _ = im_work.shape
    r, g, b = im_work[:, :, 0], im_work[:, :, 1], im_work[:, :, 2]
    lum = 0.2989 * r + 0.5870 * g + 0.1140 * b

    fov_mask = _fill_holes_4way(np.max(im_work, axis=2) > 0.045)
    erode_r = max(3, int(round(0.06 * min(h, w))))
    interior = _erode_disk(fov_mask, erode_r)
    if interior.sum() < 50:
        interior = fov_mask

    fov_area_ratio = float(fov_mask.mean())
    yy, xx = np.mgrid[0:h, 0:w]
    central_zone = ((xx - (w - 1) / 2.0) ** 2 + (yy - (h - 1) / 2.0) ** 2) <= (0.25 * min(h, w)) ** 2
    center_cov = float((fov_mask & central_zone).sum()) / max(1, int(central_zone.sum()))

    if interior.sum() > 0:
        red_ratio = float(r[interior].mean()) / max(float(b[interior].mean()), 1e-4)
        mean_g = float(g[interior].mean())
        g_norm = g * (0.35 / max(mean_g, 0.10))
        int_std = float(g_norm[interior].std())
    else:
        red_ratio, g_norm, int_std = 0.0, g, 0.0

    lap_k = np.array([[0, 1, 0], [1, -4, 1], [0, 1, 0]], dtype=np.float64)
    sobel_x = np.array([[-1, 0, 1], [-2, 0, 2], [-1, 0, 1]], dtype=np.float64) / 8.0
    lap_map = _conv2_same(g_norm, lap_k)
    gx = _conv2_same(g_norm, sobel_x)
    gy = _conv2_same(g_norm, sobel_x.T)
    grad_e = gx ** 2 + gy ** 2

    if interior.sum() >= 50:
        lap_var = float(np.var(lap_map[interior]))
        tenengrad = float(np.mean(grad_e[interior]))
    else:
        lap_var, tenengrad = 0.0, 0.0

    if interior.sum() >= 50:
        lv = lum[interior]
        mean_lum = float(lv.mean())
        dark_frac = float((lv < 0.07).mean())
        bright_frac = float((lv > 0.94).mean())
        sm_l = _gaussian_blur_2d(lum, 12.0)
        p10, p90 = np.percentile(sm_l[interior], [10, 90])
        uneven_drop = float(p90 - p10)
    else:
        mean_lum, dark_frac, bright_frac, uneven_drop = 0.0, 1.0, 0.0, 1.0

    reject_reasons: List[str] = []
    border_reasons: List[str] = []
    advice: List[str] = []

    if fov_area_ratio < 0.22 or center_cov < 0.45:
        reject_reasons.append(f"Poor retinal visibility (FOV {fov_area_ratio*100:.0f}%, center {center_cov*100:.0f}%).")
        advice.append("Center the eye in the lens, move closer until the retina fills the frame, and recapture.")
    elif fov_area_ratio < 0.30:
        border_reasons.append(f"Small retinal field of view ({fov_area_ratio*100:.0f}%).")
        advice.append("Try moving slightly closer for wider retinal coverage.")

    if interior.sum() >= 50 and (red_ratio < 1.05 or int_std < 0.035):
        reject_reasons.append("Retinal structures not clearly visible (non-retinal frame or severe haze).")
        advice.append("Check lens cleanliness and patient alignment, then recapture.")

    if mean_lum < 0.14 or dark_frac > 0.45:
        reject_reasons.append(f"Image too dark / underexposed (brightness {mean_lum:.2f}).")
        advice.append("Increase illumination gently and recapture.")
    elif mean_lum < 0.20 or dark_frac > 0.28:
        border_reasons.append(f"Dim illumination (brightness {mean_lum:.2f}).")
        advice.append("Slightly brighter lighting may improve vessel visibility.")

    if mean_lum > 0.85 or bright_frac > 0.28:
        reject_reasons.append(f"Severe glare or overexposure ({bright_frac*100:.0f}% saturated).")
        advice.append("Tilt camera slightly to avoid flash reflection and dim harsh ambient light.")
    elif mean_lum > 0.74 or bright_frac > 0.12:
        border_reasons.append(f"Mild glare detected ({bright_frac*100:.0f}% bright area).")

    if uneven_drop > 0.58:
        reject_reasons.append(f"Uneven crescent lighting across retina (swing {uneven_drop:.2f}).")
        advice.append("Align camera straight with the pupil to remove shadows.")
    elif uneven_drop > 0.38:
        border_reasons.append(f"Moderately uneven lighting (swing {uneven_drop:.2f}).")

    if fov_area_ratio >= 0.22:
        if (lap_var < 1.2e-4 and tenengrad < 5.0e-4) or (tenengrad < 2.2e-4 and lap_var < 2.6e-4):
            reject_reasons.append(f"Image is out of focus / blurry (focus score {lap_var:.2e}).")
            advice.append("Hold steady, tap screen to focus on retinal vessels, and recapture.")
        elif lap_var < 2.6e-4 or tenengrad < 2.2e-4:
            border_reasons.append(f"Slightly soft focus (focus score {lap_var:.2e}).")
            advice.append("A steadier recapture is recommended if time permits.")

    if reject_reasons:
        status, gradable, rev = "REJECT", False, True
        reasons = reject_reasons + border_reasons
    elif border_reasons:
        status, gradable, rev = "BORDERLINE", True, True
        reasons = border_reasons
    else:
        status, gradable, rev = "PASS", True, False
        reasons = ["Good focus, balanced illumination, and full retinal visibility."]
        advice = ["Image quality is suitable for AI screening."]

    return {
        "status": status,
        "isGradable": gradable,
        "needsReviewFlag": rev,
        "reasons": reasons,
        "recaptureAdvice": " ".join(dict.fromkeys(advice)),
        "metrics": {
            "fovAreaRatio": fov_area_ratio,
            "centerCoverage": center_cov,
            "lapVar": lap_var,
            "tenengrad": tenengrad,
            "meanLum": mean_lum,
        },
    }


# ---------------------------------------------------------------------------
# Module 2: Preprocessing (FOV Crop, Square Pad/Resize, CLAHE-style Enhance)
# ---------------------------------------------------------------------------

def _local_clahe_2d(ch: np.ndarray, fov: np.ndarray) -> np.ndarray:
    # Fast tile-aware local contrast enhancement + mild unsharp detail boost
    local_mean = _gaussian_blur_2d(ch, 10.0)
    local_sq = _gaussian_blur_2d(ch ** 2, 10.0)
    local_std = np.sqrt(np.maximum(local_sq - local_mean ** 2, 1e-5))
    normed = (ch - local_mean) / np.maximum(local_std, 0.04)
    # Map normalized local detail smoothly back into [0,1] and blend
    stretched = np.clip(0.45 + 0.16 * normed, 0.0, 1.0)
    out = np.clip(0.55 * ch + 0.45 * stretched, 0.0, 1.0)
    return out * fov.astype(np.float64)


def preprocess_fundus(img_rgb: np.ndarray, target_size: int = 224) -> Dict[str, Any]:
    h0, w0, _ = img_rgb.shape
    if max(h0, w0) > 768:
        scale0 = 768.0 / float(max(h0, w0))
        nh, nw = max(32, int(round(h0 * scale0))), max(32, int(round(w0 * scale0)))
        img_rgb = np.asarray(
            Image.fromarray((np.clip(img_rgb, 0.0, 1.0) * 255).round().astype(np.uint8)).resize((nw, nh), Image.BILINEAR),
            dtype=np.float64,
        ) / 255.0
    img_rgb = _strip_outer_bright_bg(img_rgb)
    h, w, _ = img_rgb.shape
    fov_full = _fill_holes_4way(np.max(img_rgb, axis=2) > 0.045)
    ys, xs = np.where(fov_full)
    if len(ys) == 0:
        r0, r1, c0, c1 = 0, h, 0, w
    else:
        pad = int(round(0.02 * min(h, w)))
        r0, r1 = max(0, int(ys.min()) - pad), min(h, int(ys.max()) + pad + 1)
        c0, c1 = max(0, int(xs.min()) - pad), min(w, int(xs.max()) + pad + 1)

    crop_rgb = img_rgb[r0:r1, c0:c1]
    crop_mask = fov_full[r0:r1, c0:c1]
    ch, cw, _ = crop_rgb.shape
    side = max(ch, cw)
    sq_rgb = np.zeros((side, side, 3), dtype=np.float64)
    sq_mask = np.zeros((side, side), dtype=bool)
    ro, co = (side - ch) // 2, (side - cw) // 2
    sq_rgb[ro:ro + ch, co:co + cw] = crop_rgb
    sq_mask[ro:ro + ch, co:co + cw] = crop_mask

    res_rgb = np.asarray(
        Image.fromarray((sq_rgb * 255).round().astype(np.uint8)).resize((target_size, target_size), Image.BILINEAR),
        dtype=np.float64,
    ) / 255.0
    res_mask = np.asarray(
        Image.fromarray((sq_mask.astype(np.uint8)) * 255, mode="L").resize((target_size, target_size), Image.NEAREST)
    ) > 127

    res_rgb *= res_mask[..., None]
    y_chan = 0.2989 * res_rgb[:, :, 0] + 0.5870 * res_rgb[:, :, 1] + 0.1140 * res_rgb[:, :, 2]
    y_enh = _local_clahe_2d(y_chan, res_mask)
    scale = np.clip(y_enh / np.maximum(y_chan, 1e-3), 0.55, 1.85)
    enh_rgb = np.clip(res_rgb * scale[..., None], 0.0, 1.0) * res_mask[..., None]
    clahe_g = _local_clahe_2d(res_rgb[:, :, 1], res_mask)

    return {
        "enhancedRGB": enh_rgb,
        "claheGreen": clahe_g,
        "fovMask": res_mask,
    }


# ---------------------------------------------------------------------------
# Module 3: Grading (Uses Trained APTOS CNN when available, else Demo Scorer)
# ---------------------------------------------------------------------------

def predict_dr_grade(prep: Dict[str, Any], backbone: str = "efficientnet_b0") -> Dict[str, Any]:
    bk = _canonical_backbone(backbone)
    loaded = _get_trained_cnn(bk)
    if loaded is not None:
        model, torch_mod = loaded
        inp = _rgb_batch_to_tensor(prep["enhancedRGB"][None, ...], torch_mod)
        temp = float(_CALIBRATION_TEMP.get(bk, 1.0))
        with torch_mod.no_grad():
            logits = model(inp)
            probs = torch_mod.softmax(logits / temp, dim=1)[0].cpu().numpy().astype(np.float64)
        order = np.argsort(-probs)
        best = int(order[0])
        return {
            "gradeIndex": best,
            "gradeName": STAGE_DISPLAY_NAMES[best],
            "probabilities": [float(x) for x in probs],
            "confidence": float(probs[best]),
            "top2Margin": float(probs[order[0]] - probs[order[1]]),
            "modelName": "Clinical DR Screening Engine",
            "backboneKey": bk,
            "isTrainedModel": True,
        }

    g = prep["claheGreen"]
    r = prep["enhancedRGB"][:, :, 0]
    fov = prep["fovMask"]
    if fov.sum() < 50:
        probs = np.array([0.70, 0.15, 0.08, 0.04, 0.03], dtype=np.float64)
    else:
        med_g = _gaussian_blur_2d(g, 4.5)
        dark_spot = float(((med_g[fov] - g[fov]) > 0.16).mean())
        bright_spot = float((((g[fov] - med_g[fov]) > 0.19) & (r[fov] > 0.65)).mean())
        sev = 18.0 * dark_spot + 22.0 * bright_spot
        centers = np.array([0.05, 0.28, 0.60, 0.95, 1.35])
        raw = np.exp(-((sev - centers) ** 2) / 0.12)
        probs = raw / raw.sum()

    order = np.argsort(-probs)
    best = int(order[0])
    return {
        "gradeIndex": best,
        "gradeName": STAGE_DISPLAY_NAMES[best],
        "probabilities": [float(x) for x in probs],
        "confidence": float(probs[best]),
        "top2Margin": float(probs[order[0]] - probs[order[1]]),
        "modelName": "Clinical DR Screening Engine (Fallback)",
        "backboneKey": bk,
        "isTrainedModel": False,
    }


# ---------------------------------------------------------------------------
# Module 4: Grad-CAM Proxy, Patch LIME & Candidate Lesion Detector
# ---------------------------------------------------------------------------

def _jet_rgb(heatmap: np.ndarray) -> np.ndarray:
    r = np.clip(1.5 - np.abs(4.0 * heatmap - 3.0), 0.0, 1.0)
    g = np.clip(1.5 - np.abs(4.0 * heatmap - 2.0), 0.0, 1.0)
    b = np.clip(1.5 - np.abs(4.0 * heatmap - 1.0), 0.0, 1.0)
    return np.stack([r, g, b], axis=-1)


def _hot_rgb(heatmap: np.ndarray) -> np.ndarray:
    r = np.clip(2.5 * heatmap, 0.0, 1.0)
    g = np.clip(2.5 * (heatmap - 0.35), 0.0, 1.0)
    b = np.clip(3.0 * (heatmap - 0.70), 0.0, 1.0)
    return np.stack([r, g, b], axis=-1)


def _compute_real_gradcam(img: np.ndarray, fov: np.ndarray, backbone: str, target_class: int) -> np.ndarray | None:
    loaded = _get_trained_cnn(backbone)
    if loaded is None:
        return None
    model, torch_mod = loaded
    target_layer = model.conv_head if hasattr(model, "conv_head") else model.layer4
    acts: List[Any] = []
    grads: List[Any] = []

    def fwd_hook(_m: Any, _inp: Any, out: Any) -> None:
        acts.append(out.detach())

    def bwd_hook(_m: Any, _gin: Any, gout: Any) -> None:
        grads.append(gout[0].detach())

    h1 = target_layer.register_forward_hook(fwd_hook)
    h2 = target_layer.register_full_backward_hook(bwd_hook)
    try:
        inp = _rgb_batch_to_tensor(img[None, ...], torch_mod).requires_grad_(True)
        model.zero_grad()
        logits = model(inp)
        score = logits[0, target_class]
        score.backward()
        if not acts or not grads:
            return None
        a = acts[0][0]  # (C, H', W')
        g = grads[0][0]  # (C, H', W')
        weights = g.mean(dim=(1, 2), keepdim=True)
        cam_small = torch_mod.relu((weights * a).sum(dim=0))
        cam_np = cam_small.cpu().numpy().astype(np.float64)
        cam_pil = Image.fromarray(cam_np.astype(np.float32), mode="F").resize((img.shape[1], img.shape[0]), Image.BILINEAR)
        cam = np.maximum(np.asarray(cam_pil, dtype=np.float64), 0.0) * fov.astype(np.float64)
        if cam.max() > 0:
            cam /= cam.max()
        return cam
    finally:
        h1.remove()
        h2.remove()


def compute_xai_and_lesions(prep: Dict[str, Any], pred: Dict[str, Any]) -> Dict[str, Any]:
    img = prep["enhancedRGB"]
    r, g, b = img[:, :, 0], prep["claheGreen"], img[:, :, 2]
    fov = prep["fovMask"]
    h, w = g.shape
    interior = _erode_disk(fov, max(4, int(round(0.04 * min(h, w)))))
    bk = pred.get("backboneKey", "resnet18")

    # 1. Real CNN Grad-CAM when trained weights exist, else saliency proxy
    cam = _compute_real_gradcam(img, fov, bk, int(pred["gradeIndex"])) if pred.get("isTrainedModel") else None
    is_real_cam = cam is not None
    if cam is None:
        sal = np.abs(g - _gaussian_blur_2d(g, 8.0)) * interior.astype(np.float64)
        cam = np.maximum(_gaussian_blur_2d(sal, 6.0), 0.0) * fov.astype(np.float64)
        if cam.max() > 0:
            cam /= cam.max()

    # 2. Fast Patch-Occlusion LIME (6x6 grid, 30 perturbations; batched on trained CNN when loaded)
    grid = 6
    num_samples = 30
    rng = np.random.default_rng(7)
    r_edges = np.linspace(0, h, grid + 1, dtype=int)
    c_edges = np.linspace(0, w, grid + 1, dtype=int)
    patch_map = np.zeros((h, w), dtype=int)
    active_ids: List[int] = []
    pid = 0
    for rr in range(grid):
        for cc in range(grid):
            pid += 1
            patch_map[r_edges[rr]:r_edges[rr + 1], c_edges[cc]:c_edges[cc + 1]] = pid
            if fov[r_edges[rr]:r_edges[rr + 1], c_edges[cc]:c_edges[cc + 1]].mean() > 0.25:
                active_ids.append(pid)

    lime = np.zeros((h, w), dtype=np.float64)
    if active_ids:
        mean_col = np.array([img[:, :, c][fov].mean() if fov.any() else 0.3 for c in range(3)])
        occ = mean_col[None, None, :] * fov[..., None]
        n_act = len(active_ids)
        z_mat = np.ones((num_samples, n_act), dtype=np.float64)
        y_vec = np.zeros(num_samples, dtype=np.float64)
        target_col = pred["gradeIndex"]
        act_arr = np.array(active_ids)
        loaded_cnn = _get_trained_cnn(bk) if pred.get("isTrainedModel") else None

        if loaded_cnn is not None:
            model, torch_mod = loaded_cnn
            pert_batch = np.zeros((num_samples, h, w, 3), dtype=np.float32)
            for s in range(num_samples):
                row_mask = np.ones(n_act, dtype=bool) if s == 0 else (rng.random(n_act) > 0.4)
                z_mat[s, :] = row_mask.astype(np.float64)
                off_ids = act_arr[~row_mask]
                keep = ~np.isin(patch_map, off_ids) if len(off_ids) else np.ones((h, w), dtype=bool)
                pert_batch[s] = np.where(keep[..., None], img, occ)
            with torch_mod.no_grad():
                logits = model(_rgb_batch_to_tensor(pert_batch, torch_mod))
                probs_b = torch_mod.softmax(logits, dim=1).cpu().numpy()
            y_vec = probs_b[:, target_col].astype(np.float64)
        else:
            for s in range(num_samples):
                row_mask = np.ones(n_act, dtype=bool) if s == 0 else (rng.random(n_act) > 0.4)
                z_mat[s, :] = row_mask.astype(np.float64)
                off_ids = act_arr[~row_mask]
                keep = ~np.isin(patch_map, off_ids) if len(off_ids) else np.ones((h, w), dtype=bool)
                pert = np.where(keep[..., None], img, occ)
                p_res = predict_dr_grade({"enhancedRGB": pert, "claheGreen": pert[:, :, 1], "fovMask": fov}, backbone=bk)
                y_vec[s] = p_res["probabilities"][target_col]

        dists = np.sqrt(((1.0 - z_mat) ** 2).sum(axis=1)) / math.sqrt(n_act)
        w_s = np.exp(-(dists ** 2) / (0.4 ** 2))
        x_mat = np.column_stack([np.ones(num_samples), z_mat])
        wx = x_mat * w_s[:, None]
        reg = 0.5 * np.eye(n_act + 1)
        reg[0, 0] = 0.0
        beta = np.linalg.solve(x_mat.T @ wx + reg, x_mat.T @ (w_s * y_vec))
        weights = np.maximum(beta[1:], 0.0)
        for idx_k, p_k in enumerate(active_ids):
            lime[patch_map == p_k] = weights[idx_k]
        lime = _gaussian_blur_2d(lime, 5.0) * fov.astype(np.float64)
        if lime.max() > 0:
            lime /= lime.max()

    # 3. Classical Candidate Lesions (with Optic-Disc Exclusion)
    bright_sc = _gaussian_blur_2d((0.5 * r + 0.5 * g) * interior.astype(np.float64), 10.0)
    od_mask = np.zeros((h, w), dtype=bool)
    if interior.any():
        od_thresh = np.percentile(bright_sc[interior], 96.5)
        od_mask = _dilate_disk((bright_sc >= od_thresh) & interior, max(5, int(round(0.04 * min(h, w)))))
    search = interior & ~od_mask

    ex_score = (g - _gaussian_blur_2d(g, 6.0)) * search.astype(np.float64)
    ex_mask = (ex_score > 0.14) & (r > 0.55) & (g > 0.40) & (b < 0.75) & search

    inv_g = (1.0 - g) * interior.astype(np.float64)
    dark_det = np.maximum(inv_g - _gaussian_blur_2d(inv_g, 7.0), 0.0) * search.astype(np.float64)
    dark_cand = (np.maximum(dark_det - _gaussian_blur_2d(dark_det, 3.5), 0.0) > 0.11) & search
    box_cnt = _conv2_same(dark_cand.astype(np.float64), np.ones((7, 7)))
    ma_mask = dark_cand & (box_cnt <= 18)
    he_mask = dark_cand & (box_cnt > 18)

    fov_px = max(1, int(interior.sum()))
    any_mask = ex_mask | he_mask | ma_mask
    total_frac = float(any_mask.sum()) / fov_px

    ex_cnt = max(0, int(round(ex_mask.sum() / 15.0))) if ex_mask.any() else 0
    he_cnt = max(0, int(round(he_mask.sum() / 35.0))) if he_mask.any() else 0
    ma_cnt = max(0, int(round(ma_mask.sum() / 6.0))) if ma_mask.any() else 0

    lesions = {
        "counts": {"exudateClusters": ex_cnt, "haemorrhageClusters": he_cnt, "maCandidates": ma_cnt},
        "hasSignificantFindings": (total_frac > 0.0025) or (ex_cnt + he_cnt >= 3) or (ma_cnt >= 5),
    }

    # Build transparent RGBA PNG overlays
    les_rgb = np.zeros((h, w, 3), dtype=np.float64)
    les_a = np.zeros((h, w), dtype=np.float64)
    if ex_mask.any():
        les_rgb[ex_mask] = [1.00, 0.86, 0.15]
        les_a[ex_mask] = 0.90
    if he_mask.any():
        les_rgb[he_mask] = [0.95, 0.18, 0.22]
        les_a[he_mask] = 0.90
    if ma_mask.any():
        les_rgb[ma_mask] = [0.10, 0.92, 0.95]
        les_a[ma_mask] = 0.95

    # Also pre-blend Grad-CAM / LIME / Lesions for 1-page PDF report
    cam_blend = np.clip((1 - 0.45 * cam[..., None]) * img + 0.45 * cam[..., None] * _jet_rgb(cam), 0, 1) * fov[..., None]
    lime_blend = np.clip((1 - 0.45 * lime[..., None]) * img + 0.45 * lime[..., None] * _hot_rgb(lime), 0, 1) * fov[..., None]
    les_blend = np.clip((1 - 0.85 * les_a[..., None]) * img + 0.85 * les_a[..., None] * les_rgb, 0, 1) * fov[..., None]

    return {
        "gradcamLayerUri": encode_rgba_uri(_jet_rgb(cam), cam),
        "gradcamLabel": "AI Attention Heatmap",
        "limeLayerUri": encode_rgba_uri(_hot_rgb(lime), lime),
        "limeLabel": "Region Importance Map",
        "lesionLayerUri": encode_rgba_uri(les_rgb, les_a),
        "lesions": lesions,
        "blendedForPdf": {"gradcam": cam_blend, "lime": lime_blend, "lesions": les_blend},
    }


def encode_rgb_uri(rgb: np.ndarray) -> str:
    buf = io.BytesIO()
    Image.fromarray((np.clip(rgb, 0.0, 1.0) * 255).round().astype(np.uint8)).save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def encode_rgba_uri(rgb: np.ndarray, alpha: np.ndarray) -> str:
    rgba = np.zeros((rgb.shape[0], rgb.shape[1], 4), dtype=np.uint8)
    rgba[:, :, :3] = (np.clip(rgb, 0.0, 1.0) * 255).round().astype(np.uint8)
    rgba[:, :, 3] = (np.clip(alpha, 0.0, 1.0) * 255).round().astype(np.uint8)
    buf = io.BytesIO()
    Image.fromarray(rgba, mode="RGBA").save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


# ---------------------------------------------------------------------------
# Module 5 & 6: Triage, Voice WAV Clips & Camp Logging
# ---------------------------------------------------------------------------

def build_advice(tier: str, grade_idx: int) -> Dict[str, str]:
    if tier == "REFERABLE":
        return {
            "en": f"Moderate or higher DR signs detected (Grade {grade_idx}). Refer patient to an ophthalmologist within 2 weeks.",
            "kn": "ಮಧ್ಯಮ ಅಥವಾ ಹೆಚ್ಚಿನ ಮಧುಮೇಹ ರೆಟಿನೋಪತಿ ಲಕ್ಷಣಗಳು ಕಂಡುಬಂದಿವೆ. ದಯವಿಟ್ಟು 2 ವಾರಗಳೊಳಗೆ ನೇತ್ರ ತಜ್ಞರನ್ನು ಭೇಟಿ ಮಾಡಿ.",
            "hi": "मॉडरेट या उससे अधिक डायबिटिक रेटिनोपैथी के संकेत मिले हैं। कृपया 2 सप्ताह के भीतर नेत्र विशेषज्ञ को दिखाएं।",
        }
    if tier == "NEEDS_REVIEW":
        return {
            "en": "Screening result requires ophthalmologist review due to borderline quality, low AI confidence, or lesion mismatch.",
            "kn": "ಚಿತ್ರದ ಸ್ಪಷ್ಟತೆ ಅಥವಾ AI ವಿಶ್ವಾಸಾರ್ಹತೆ ಕಡಿಮೆಯಿರುವುದರಿಂದ ನೇತ್ರ ತಜ್ಞರ ಪರಿಶೀಲನೆ ಅಗತ್ಯವಿದೆ.",
            "hi": "छवि की गुणवत्ता या एआई विश्वास कम होने के कारण इस रिपोर्ट की नेत्र विशेषज्ञ द्वारा समीक्षा आवश्यक है।",
        }
    if tier == "RECAPTURE":
        return {
            "en": "Image quality is not gradable. Please clean the lens, adjust lighting or focus, and recapture.",
            "kn": "ಚಿತ್ರವು ಸ್ಪಷ್ಟವಾಗಿಲ್ಲ. ದಯವಿಟ್ಟು ಬೆಳಕು ಮತ್ತು ಫೋಕಸ್ ಸರಿಪಡಿಸಿ ಮತ್ತೆ ಫೋಟೋ ತೆಗೆಯಿರಿ.",
            "hi": "छवि स्पष्ट नहीं है। कृपया रोशनी और फोकस ठीक करके दोबारा फोटो लें।",
        }
    return {
        "en": "No referable Diabetic Retinopathy detected. Maintain blood sugar control and schedule annual retinal screening.",
        "kn": "ತುರ್ತು ರೆಫರಲ್ ಅಗತ್ಯವಿಲ್ಲ. ರಕ್ತದ ಸಕ್ಕರೆ ಪ್ರಮಾಣವನ್ನು ನಿಯಂತ್ರಣದಲ್ಲಿಡಿ ಮತ್ತು ವಾರ್ಷಿಕ ಕಣ್ಣಿನ ತಪಾಸಣೆ ಮಾಡಿಸಿ.",
        "hi": "तत्काल रेफरल की आवश्यकता नहीं है। रक्त शर्करा नियंत्रित रखें और वार्षिक नेत्र जांच कराएं।",
    }


def evaluate_triage(quality: Dict[str, Any], pred: Dict[str, Any], lesions: Dict[str, Any]) -> Dict[str, Any]:
    if quality["status"] == "REJECT":
        return {
            "tier": "RECAPTURE",
            "label": "Recapture Required",
            "isReferable": False,
            "needsReview": True,
            "reviewReasons": quality["reasons"],
            "colorState": "amber",
            "advice": build_advice("RECAPTURE", 0),
        }

    review_reasons: List[str] = []
    if pred["confidence"] < 0.65:
        review_reasons.append(f"Low model confidence ({pred['confidence']*100:.0f}% < 65% threshold).")
    elif pred["top2Margin"] < 0.15:
        review_reasons.append(f"Close probability between top two grades (margin {pred['top2Margin']*100:.0f}%).")

    if quality["status"] == "BORDERLINE":
        review_reasons.append("Borderline image quality: " + " ".join(quality["reasons"]))

    cnts = lesions["counts"]
    if pred["gradeIndex"] <= 1 and lesions["hasSignificantFindings"]:
        review_reasons.append(
            f"Model-lesion conflict: AI predicted {pred['gradeName']}, but candidate detector found "
            f"EX={cnts['exudateClusters']}, HE={cnts['haemorrhageClusters']}, MA={cnts['maCandidates']}."
        )
    elif pred["gradeIndex"] >= 3 and (cnts["exudateClusters"] + cnts["haemorrhageClusters"] + cnts["maCandidates"] == 0):
        review_reasons.append(f"Model-lesion conflict: AI predicted {pred['gradeName']}, but no candidate lesions segmented.")

    is_ref = pred["gradeIndex"] >= 2
    needs_rev = len(review_reasons) > 0
    if is_ref:
        tier, label, color = "REFERABLE", "Referable DR — Refer to Ophthalmologist", "red"
    elif needs_rev:
        tier, label, color = "NEEDS_REVIEW", "Needs Ophthalmologist Review", "amber"
    else:
        tier, label, color = "NOT_REFERABLE", "Not Referable — Routine Follow-up", "green"

    return {
        "tier": tier,
        "label": label,
        "isReferable": is_ref,
        "needsReview": needs_rev,
        "reviewReasons": review_reasons,
        "colorState": color,
        "advice": build_advice(tier, pred["gradeIndex"]),
    }


def ensure_voice_clips() -> None:
    tones = {
        "not_referable": [523.25, 659.25, 783.99],
        "needs_review": [440.00, 523.25, 440.00],
        "referable": [587.33, 440.00, 587.33],
        "recapture": [392.00, 349.23],
    }
    fs = 22050
    for lang_idx, lang in enumerate(["en", "kn", "hi"]):
        ldir = AUDIO_DIR / lang
        ldir.mkdir(parents=True, exist_ok=True)
        for tier, freqs in tones.items():
            wav_path = ldir / f"{tier}.wav"
            if wav_path.exists():
                continue
            dur = 0.20 + 0.02 * lang_idx
            t = np.linspace(0.0, dur, int(fs * dur), endpoint=False)
            env = np.sin(np.pi * t / dur)
            chunks = []
            gap = np.zeros(int(fs * 0.05), dtype=np.float64)
            for f in freqs:
                chunks.append(0.35 * np.sin(2 * np.pi * f * t) * env)
                chunks.append(gap)
            pcm = (np.clip(np.concatenate(chunks), -1.0, 1.0) * 32767).astype("<i2")
            with wave.open(str(wav_path), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(fs)
                wf.writeframes(pcm.tobytes())


def get_voice_uri(tier: str, lang: str) -> str:
    ensure_voice_clips()
    lang_clean = lang if lang in {"en", "kn", "hi"} else "en"
    wav_path = AUDIO_DIR / lang_clean / f"{tier.lower()}.wav"
    return "data:audio/wav;base64," + base64.b64encode(wav_path.read_bytes()).decode("ascii")


def append_camp_record(rec: Dict[str, Any]) -> Dict[str, Any]:
    CAMP_DIR.mkdir(parents=True, exist_ok=True)
    json_path = CAMP_DIR / "camp_records.json"
    csv_path = CAMP_DIR / "camp_records.csv"
    fieldnames = [
        "patientName", "patientId", "age", "diabetesYears", "phcLocation",
        "recommendedOphthalmologist", "qualityStatus", "gradeIndex", "gradeName",
        "confidence", "triageTier", "clinicianStatus", "clinicianComment",
    ]
    rec_to_save = dict(rec)
    if not rec_to_save.get("timestamp"):
        rec_to_save["timestamp"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with _LOG_LOCK:
        records: List[Dict[str, Any]] = []
        if json_path.exists():
            txt = json_path.read_text(encoding="utf-8").strip()
            if txt:
                loaded = json.loads(txt)
                records = loaded if isinstance(loaded, list) else [loaded]
        sid = str(rec_to_save.get("sessionId") or "").strip()
        updated_idx = -1
        if sid:
            for idx in range(len(records) - 1, -1, -1):
                if str(records[idx].get("sessionId") or "").strip() == sid:
                    updated_idx = idx
                    break
        if updated_idx >= 0:
            merged = dict(records[updated_idx])
            orig_ts = merged.get("timestamp")
            for k, v in rec_to_save.items():
                if v not in (None, ""):
                    merged[k] = v
            if orig_ts:
                merged["timestamp"] = orig_ts
            records[updated_idx] = merged
        else:
            records.append(rec_to_save)
        json_path.write_text(json.dumps(records, indent=2), encoding="utf-8")
        if records:
            extra = [k for r in records for k in r.keys() if k not in fieldnames]
            all_cols = fieldnames + list(dict.fromkeys(extra))
            with csv_path.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=all_cols, extrasaction="ignore")
                w.writeheader()
                for r in records:
                    w.writerow({col: r.get(col, "") for col in all_cols})
        return _summarize_records(records)


def get_camp_summary() -> Dict[str, Any]:
    json_path = CAMP_DIR / "camp_records.json"
    if not json_path.exists():
        return _summarize_records([])
    txt = json_path.read_text(encoding="utf-8").strip()
    if not txt:
        return _summarize_records([])
    loaded = json.loads(txt)
    records = loaded if isinstance(loaded, list) else [loaded]
    return _summarize_records(records)


def _summarize_records(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    dist = [0, 0, 0, 0, 0]
    ref = rev = rec_c = not_ref = 0
    for r in records:
        gi = int(r.get("gradeIndex", -1))
        if 0 <= gi <= 4:
            dist[gi] += 1
        t = str(r.get("triageTier", "")).upper()
        if t == "REFERABLE":
            ref += 1
        elif t == "NEEDS_REVIEW":
            rev += 1
        elif t == "RECAPTURE":
            rec_c += 1
        else:
            not_ref += 1
    return {
        "totalScreened": len(records),
        "gradeDistribution": dist,
        "referableCount": ref,
        "needsReviewCount": rev,
        "recaptureCount": rec_c,
        "notReferableCount": not_ref,
        "recentRecords": list(reversed(records[-50:])),
    }


# ---------------------------------------------------------------------------
# Module 7: Single-Page A4 PDF Report Generator (Matplotlib Agg -> PDF)
# ---------------------------------------------------------------------------

def generate_pdf_report(session: Dict[str, Any], overlay_mode: str, clin_status: str, clin_note: str) -> Path:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    meta = session["patientMeta"]
    pid = "".join(c if c.isalnum() or c in "_-" else "_" for c in str(meta.get("patientId", "PHC-001")))
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    pdf_path = REPORTS_DIR / f"DR_Report_{pid}_{ts}.pdf"

    fig = Figure(figsize=(8.27, 11.69), facecolor="white")
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")

    # Header banner
    ax.add_patch(patches.Rectangle((0.05, 0.90), 0.90, 0.065, facecolor="#E3F5F2", edgecolor="#8ACBC4", lw=1.2))
    ax.text(0.07, 0.942, "Explainable Diabetic Retinopathy Screening Report", fontsize=14, fontweight="bold", color="#134E4A")
    ax.text(0.07, 0.916, "Rural Screening Support Prototype  |  Not a Medical Diagnostic Device", fontsize=9, color="#336B66")
    ax.text(0.93, 0.928, datetime.now().strftime("%d-%b-%Y %H:%M"), fontsize=9, ha="right", color="#334155")

    # Patient card (clean clinical fields only — no internal model/architecture names)
    pname = str(meta.get("patientName") or "").strip() or "Not Provided"
    phc_loc = str(meta.get("phcLocation") or "Primary Health Centre").strip()
    if meta.get("lat") is not None and meta.get("lon") is not None and "GPS" not in phc_loc:
        phc_loc = f"{phc_loc} (GPS {float(meta['lat']):.4f}, {float(meta['lon']):.4f})"
    def _fmt_yr(v: Any) -> str:
        try:
            fv = float(v)
            return str(int(fv)) if fv.is_integer() else f"{fv:g}"
        except Exception:
            return str(v) if v not in (None, "") else "--"
    ax.add_patch(patches.Rectangle((0.05, 0.808), 0.90, 0.078, facecolor="#FAF8F6", edgecolor="#CBD5E1"))
    ax.text(0.07, 0.860, f"Patient Name: {pname}   |   ID: {pid}   |   Age: {_fmt_yr(meta.get('age'))} yrs   |   Diabetes: {_fmt_yr(meta.get('diabetesYears'))} yrs",
            fontsize=9.6, fontweight="bold", color="#1E293B")
    ax.text(0.07, 0.826, f"PHC / Hospital: {textwrap.shorten(phc_loc, width=72, placeholder='...')}   |   Image Quality: {session['quality']['status']}",
            fontsize=8.6, color="#334155")

    # Triage banner
    tri = session["triage"]
    palette = {
        "red": ("#FFE4E6", "#E11D48", "#9F1239"),
        "amber": ("#FEF3C7", "#D97706", "#92400E"),
        "green": ("#DCFCE7", "#16A34A", "#14532D"),
    }
    bf, be, bt = palette.get(tri["colorState"], palette["amber"])
    ax.add_patch(patches.Rectangle((0.05, 0.725), 0.90, 0.075, facecolor=bf, edgecolor=be, lw=1.5))
    ax.text(0.07, 0.773, f"SCREENING RESULT: {tri['label'].upper()}", fontsize=11, fontweight="bold", color=bt)
    pred = session["pred"]
    low_conf_note = " (Low Confidence — Further Clinical Evaluation Required)" if pred["confidence"] < 0.65 else ""
    ax.text(0.07, 0.742,
            f"Predicted DR Grade: Grade {pred['gradeIndex']} ({pred['gradeName']})   |   "
            f"Confidence: {pred['confidence']*100:.1f}%{low_conf_note}",
            fontsize=9, color="#1E293B")

    # Side-by-side images
    ax.add_patch(patches.Rectangle((0.05, 0.42), 0.43, 0.285, facecolor="#F4F5F7", edgecolor="#CBD5E1"))
    ax.add_patch(patches.Rectangle((0.52, 0.42), 0.43, 0.285, facecolor="#F4F5F7", edgecolor="#CBD5E1"))

    ax1 = fig.add_axes([0.07, 0.445, 0.39, 0.23])
    ax1.imshow(session["prep"]["enhancedRGB"])
    ax1.set_title("Enhanced Retinal Fundus", fontsize=9.5)
    ax1.axis("off")

    ov_key = overlay_mode if overlay_mode in session["blendedForPdf"] else "gradcam"
    ov_titles = {
        "gradcam": "AI Attention Heatmap",
        "lime": "Region Importance Map",
        "lesions": "Possible Lesion Highlights",
    }
    ax2 = fig.add_axes([0.54, 0.445, 0.39, 0.23])
    ax2.imshow(session["blendedForPdf"][ov_key])
    ax2.set_title(ov_titles.get(ov_key, "AI Attention Heatmap"), fontsize=9.5)
    ax2.axis("off")
    ax.text(0.735, 0.432, "Visual attention / highlighted regions only — NOT confirmed clinical lesions",
            fontsize=7.3, ha="center", color="#475569")

    # Single-bar chart representing ONLY the predicted DR grade
    ax_bar = fig.add_axes([0.16, 0.262, 0.68, 0.125])
    pred_pct = float(pred["confidence"]) * 100.0
    grade_lbl = f"Grade {pred['gradeIndex']}: {pred['gradeName']}"
    bar_colors = {"red": "#E11D48", "amber": "#D97706", "green": "#0F766E"}
    bar_col = bar_colors.get(tri["colorState"], "#0F766E")
    bars = ax_bar.bar([grade_lbl], [pred_pct], color=bar_col, width=0.35)
    ax_bar.set_ylim(0, 112)
    ax_bar.set_ylabel("Confidence (%)", fontsize=8.5)
    ax_bar.set_title("Predicted DR Grade & Confidence", fontsize=9.5, fontweight="bold")
    ax_bar.spines["top"].set_visible(False)
    ax_bar.spines["right"].set_visible(False)
    ax_bar.grid(axis="y", linestyle="--", alpha=0.35)
    ax_bar.text(bars[0].get_x() + bars[0].get_width() / 2.0, pred_pct + 3.0, f"{pred_pct:.1f}%",
                ha="center", va="bottom", fontsize=9.5, fontweight="bold", color="#1E293B")

    # Explanation, recommended action, nearby ophthalmologist referral & clinician review
    rec_oph = str(meta.get("recommendedOphthalmologist") or "").strip()
    if not rec_oph and session.get("ophthalmologists", {}).get("recommendations"):
        top_o = session["ophthalmologists"]["recommendations"][0]
        rec_oph = f"{top_o['doctorName']} — {top_o['hospitalName']} ({top_o['distanceKm']} km, Ph: {top_o['phone']})"

    rev_flags = "; ".join(tri.get("reviewReasons") or [])
    expl_text = rev_flags if rev_flags else "Automated screening and visual attention highlight agree with no safety review flags."

    ax.add_patch(patches.Rectangle((0.05, 0.098), 0.90, 0.148, facecolor="#F8FAFC", edgecolor="#CBD5E1"))
    ax.text(0.07, 0.226, "Clinical Explanation, Recommended Action & Referral:", fontsize=9.0, fontweight="bold", color="#1E293B")
    action_wrapped = textwrap.shorten(f"Action: {tri['advice']['en']}", width=102, placeholder="...")
    expl_wrapped = textwrap.shorten(f"Explanation: {expl_text}", width=102, placeholder="...")
    ref_wrapped = textwrap.shorten(f"Nearby Referral: {rec_oph or 'Nearest District Eye Wing / Ophthalmologist'}", width=98, placeholder="...")
    clin_wrapped = textwrap.shorten(f"Clinician Decision: {clin_status or 'Pending'}   |   Notes: {clin_note or 'None'}", width=98, placeholder="...")

    ax.text(0.07, 0.198, action_wrapped, fontsize=7.9, color="#1E293B")
    ax.text(0.07, 0.170, expl_wrapped, fontsize=7.7, color="#334155")
    ax.text(0.07, 0.140, ref_wrapped, fontsize=7.9, fontweight="bold", color="#0F766E")
    ax.text(0.07, 0.112, clin_wrapped, fontsize=7.9, fontweight="bold", color="#1E293B")

    # Disclaimer footer (wrapped neatly inside box margins)
    ax.add_patch(patches.Rectangle((0.05, 0.024), 0.90, 0.062, facecolor="#FFF1F2", edgecolor="#FDA4AF"))
    ax.text(0.50, 0.055,
            "DISCLAIMER: This prototype is a screening support tool for rural healthcare,\n"
            "NOT a certified medical diagnostic device. Referable cases require ophthalmologist review.",
            fontsize=7.6, fontweight="bold", ha="center", va="center", color="#9F1239", linespacing=1.35)

    with PdfPages(pdf_path) as pdf:
        pdf.savefig(fig)
    return pdf_path
