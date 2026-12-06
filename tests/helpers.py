"""Shared test helpers: scripted extractors and synthetic-sheet access."""
from __future__ import annotations

import importlib.util
import io
import sys
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("make_synthetic_data", ROOT / "scripts" / "make_synthetic_data.py")
synth = importlib.util.module_from_spec(_spec)
sys.modules["make_synthetic_data"] = synth
_spec.loader.exec_module(synth)

TB_NAMES = ("drawing_no", "title", "railroad_works", "locomotive_class", "date", "revision",
            "scale", "drawn_by", "checked_by", "assembly", "drawing_type")


def region(row: int) -> dict:
    return {"page": 1, "x": 0.55, "y": round(0.70 + 0.02 * row, 4), "w": 0.2, "h": 0.018}


def raw_from_record(rec: dict, confidence: float = 0.95, drop=(), override=None, extra_fields=(), xrefs=True) -> dict:
    """What a perfect extractor would return for a synthetic record (regions are placeholders)."""
    override = override or {}
    fields = []
    for n, name in enumerate(TB_NAMES):
        if name in drop:
            continue
        fields.append({"name": name, "value": override.get(name, rec[name]), "region": region(n), "confidence": confidence})
    fields.extend(extra_fields)
    return {"fields": fields,
            "xrefs": [{"raw": r, "region": {"page": 1, "x": 0.05, "y": 0.85 + 0.01 * k, "w": 0.15, "h": 0.01},
                       "confidence": confidence} for k, r in enumerate(rec["xrefs"])] if xrefs else [],
            "model_id": "scripted-1", "prompt_version": "test-v1"}


class ScriptedExtractor:
    """Returns queued outputs (dict) or raises queued exceptions; records every call."""
    model_id = "scripted-1"
    prompt_version = "test-v1"

    def __init__(self, *outputs):
        self.outputs = list(outputs)
        self.calls: list[Path] = []

    def extract(self, derivative_path: Path) -> dict:
        self.calls.append(Path(derivative_path))
        out = self.outputs.pop(0) if len(self.outputs) > 1 else self.outputs[0]
        if isinstance(out, Exception):
            raise out
        return out


class MappedExtractor:
    """Looks up the output by the derivative's parent folder (the archive id)."""
    model_id = "scripted-1"
    prompt_version = "test-v1"

    def __init__(self):
        self.by_id: dict[str, dict] = {}
        self.calls: list[Path] = []

    def extract(self, derivative_path: Path) -> dict:
        self.calls.append(Path(derivative_path))
        return self.by_id[Path(derivative_path).parent.name]


@lru_cache(maxsize=None)
def sheet_png(kind: str, i: int = 0, **kw) -> bytes:
    """PNG bytes for a synthetic sheet. kind: base | dup | rev | poor | classconf | numconf."""
    base = synth.base_record(i, __import__("random").Random(synth.SEED + i))
    if kind == "base":
        img, dpi = synth.render(base), 300
    elif kind == "dup":
        img, dpi = synth.render(base, noise=7.0, angle=0.6, brightness=6), 300
    elif kind == "rev":
        r = dict(base, revision="B", body_seed=5000 + i, xrefs=[])
        img, dpi = synth.render(r), 300
    elif kind == "classconf":
        r = dict(base, locomotive_class="M2" if base["locomotive_class"] == "N4" else "N4")
        img, dpi = synth.render(r, noise=6.0, angle=0.5), 300
    elif kind == "numconf":
        r = dict(base, body_seed=9000 + i, xrefs=[], parts=[], dims=[])
        img, dpi = synth.render(r), 300
    elif kind == "poor":
        r = dict(base, body_seed=7000 + i, xrefs=[])
        img, dpi = synth.render(r, noise=16.0, poor=True), 100
    else:
        raise ValueError(kind)
    buf = io.BytesIO()
    img.save(buf, "PNG", dpi=(dpi, dpi))
    return buf.getvalue()


def record(i: int, **over) -> dict:
    rec = synth.base_record(i, __import__("random").Random(synth.SEED + i))
    rec.update(over)
    return rec
