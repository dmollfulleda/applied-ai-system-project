"""C3 Image Prep & Quality Check (FR-02, NFR-12). Deterministic, no AI.

Reads a master (read-only), writes a deskewed JPEG access derivative, and
computes a legibility score from 0 to 1. Regions used everywhere else are
normalized coordinates on the *derivative*.

Legibility = product of three factors, so one bad factor drags the score down:
  sharpness  - variance of a Laplacian on a fixed-width copy
  contrast   - spread of grey levels
  resolution - ppi / min_ppi from image DPI metadata (unknown DPI -> 0.8)
The constants below were calibrated on the synthetic set (scripts/make_synthetic_data.py);
re-calibrate them on real scans before trusting the 0.6 threshold.
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

from .config import Config
from .errors import Unprocessable

IMAGE_EXT = {".png", ".tif", ".tiff", ".jpg", ".jpeg"}
LOSSY_EXT = {".jpg", ".jpeg"}
SHARP_REF = 150.0      # Laplacian variance judged "fully sharp"
CONTRAST_REF = 55.0    # grey-level std judged "fully contrasty"
METRIC_WIDTH = 1200


@dataclass
class Prepared:
    derivative: Path
    legibility: float
    ppi: float | None
    phash: str
    width: int
    height: int
    deskew_angle: float
    flags: list[str]


def load_master(path: Path, tmp_dir: Path | None = None) -> Image.Image:
    ext = path.suffix.lower()
    if ext in IMAGE_EXT:
        img = Image.open(path)
        img.load()
        return img
    if ext == ".pdf":
        if not shutil.which("pdftoppm"):
            raise Unprocessable("PDF intake needs poppler-utils (pdftoppm) on the PATH")
        with tempfile.TemporaryDirectory(dir=tmp_dir) as td:
            out = Path(td) / "page"
            subprocess.run(["pdftoppm", "-r", "300", "-png", "-f", "1", "-l", "1", str(path), str(out)],
                           check=True, capture_output=True, timeout=120)
            pngs = sorted(Path(td).glob("page*.png"))
            if not pngs:
                raise Unprocessable("could not rasterize PDF")
            img = Image.open(pngs[0])
            img.load()
            img.info["dpi"] = (300, 300)  # we rendered at 300
            return img
    raise Unprocessable(f"unsupported file type {ext!r}; use PNG, TIFF, JPEG or PDF")


def _laplacian_var(gray: np.ndarray) -> float:
    g = gray.astype(np.float32)
    lap = (-4 * g[1:-1, 1:-1] + g[:-2, 1:-1] + g[2:, 1:-1] + g[1:-1, :-2] + g[1:-1, 2:])
    return float(lap.var())


def estimate_skew(gray_img: Image.Image) -> float:
    """Projection-profile deskew search, -3..3 degrees. Returns degrees to rotate by."""
    small = gray_img.copy()
    small.thumbnail((700, 700))
    arr = np.asarray(small.point(lambda v: 255 if v < 140 else 0), dtype=np.float32)
    if arr.sum() < 50:
        return 0.0
    best, best_score = 0.0, -1.0
    for a in np.arange(-3.0, 3.01, 0.25):
        rot = Image.fromarray(arr.astype(np.uint8)).rotate(a, resample=Image.BILINEAR, fillcolor=0)
        score = float(np.asarray(rot, dtype=np.float32).sum(axis=1).var())
        if score > best_score:
            best, best_score = float(a), score
    return best


def dhash(img: Image.Image, size: int = 8) -> str:
    g = img.convert("L").filter(ImageFilter.GaussianBlur(3)).resize((size + 1, size), Image.LANCZOS)
    a = np.asarray(g, dtype=np.int16)
    bits = (a[:, 1:] > a[:, :-1]).flatten()
    return "%0*x" % (size * size // 4, int("".join("1" if b else "0" for b in bits), 2))


def hamming(h1: str, h2: str) -> int:
    return bin(int(h1, 16) ^ int(h2, 16)).count("1")


def prepare(cfg: Config, master: Path, archive_id: str) -> Prepared:
    img = load_master(master)
    dpi = img.info.get("dpi")
    ppi = float(min(dpi)) if dpi and min(dpi) > 0 else None
    gray = img.convert("L")

    angle = estimate_skew(gray)
    if abs(angle) >= 0.25:
        gray = gray.rotate(angle, resample=Image.BICUBIC, expand=False, fillcolor=255)

    # metrics on a fixed-width copy so they do not depend on pixel size
    metric = gray.copy()
    scale = METRIC_WIDTH / metric.width
    metric = metric.resize((METRIC_WIDTH, max(1, int(metric.height * scale))), Image.LANCZOS)
    arr = np.asarray(metric)
    sharp = min(1.0, _laplacian_var(arr) / SHARP_REF)
    contrast = min(1.0, float(arr.std()) / CONTRAST_REF)
    res = min(1.0, ppi / cfg.min_ppi) if ppi else 0.8
    legibility = round(float(sharp * contrast * res) ** (1 / 1.5), 3)  # soften the product

    flags: list[str] = []
    if ppi is not None and ppi < cfg.min_ppi:
        flags.append("low_ppi")
    if ppi is None:
        flags.append("ppi_unknown")
    if master.suffix.lower() in LOSSY_EXT:
        flags.append("lossy_master")  # NFR-12: masters should be lossless

    out_dir = cfg.derivatives_dir / archive_id
    out_dir.mkdir(parents=True, exist_ok=True)
    deriv = out_dir / "derivative.jpg"
    out = gray.copy()
    out.thumbnail((2400, 2400))
    out.convert("RGB").save(deriv, "JPEG", quality=90)

    return Prepared(derivative=deriv, legibility=legibility, ppi=ppi, phash=dhash(gray),
                    width=out.width, height=out.height, deskew_angle=angle, flags=flags)
