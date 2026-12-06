"""C4 Extraction Service (FR-03, FR-04, FR-05, FR-07).

An extractor receives ONLY the access derivative path (NFR-06: never the master,
never donor data) and returns candidate fields, each with a region and a
confidence:

    {"fields": [{"name", "value", "region": {"page","x","y","w","h"} | None, "confidence"}],
     "xrefs":  [{"raw", "region", "confidence"}],
     "model_id": str, "prompt_version": str}

Two implementations ship:

  TesseractExtractor  - offline baseline: OCR + title-block label parsing + keyword
                        classification. Real, runnable anywhere tesseract is
                        installed. It is NOT a vision model; it is the baseline the
                        GenAI extractor must beat.
  VisionLLMExtractor  - calls a vision-capable LLM over HTTPS (Anthropic Messages
                        API format). Refuses to run unless the operator confirms the
                        provider's no-training / no-retention terms (NFR-06).
                        Not exercised by the automated tests (needs network + key).
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Protocol

from PIL import Image

from .config import Config
from .errors import BadRequest, ExtractionError

PROMPT_VERSION_LLM = "tb-v1"
PROMPT_VERSION_OCR = "tb-ocr-v1"

ASSEMBLIES = ("general_arrangement", "boiler", "firebox", "frames", "cylinders", "valve_gear",
              "running_gear", "tender", "appliances", "piping")
DRAWING_TYPES = ("general_arrangement", "assembly_drawing", "detail_drawing", "parts_list",
                 "erection_diagram", "piping_diagram", "other")

LLM_PROMPT = """You are transcribing the title block and notes of a steam locomotive engineering drawing.
Rules:
- Transcribe ONLY text that is visible. If a value is unreadable, return the string "illegible". Never guess.
- Every value must carry a region: its bounding box as fractions of the image (page, x, y, w, h, each 0-1).
- confidence is your own 0-1 estimate of how sure you are of the transcription.
- Fields: drawing_no, title, railroad_works, locomotive_class, date, revision, scale, drawn_by, checked_by.
- Classification: drawing_type one of {types}; assembly one of {assemblies}. Use the title and content only.
- part_row: one entry per parts-list row, value "item|description|qty". dimension: one per labelled dimension.
- xrefs: every other drawing number referenced on the sheet ("see drawing ...").
Return ONLY JSON: {{"fields":[{{"name":..,"value":..,"region":{{"page":1,"x":..,"y":..,"w":..,"h":..}},"confidence":..}}],
"xrefs":[{{"raw":..,"region":{{..}},"confidence":..}}]}}""".format(
    types=", ".join(DRAWING_TYPES), assemblies=", ".join(ASSEMBLIES))


class Extractor(Protocol):
    model_id: str
    prompt_version: str

    def extract(self, derivative_path: Path) -> dict: ...


# ---------------------------------------------------------------- OCR baseline
LABELS = {
    "drawing_no": r"^(?:DWG|DRAWING)\.?\s*NO\.?\s*[:;.]?\s*(.+)$",
    "title": r"^TITLE\s*[:;]?\s*(.+)$",
    "railroad_works": r"^WORKS\s*[:;]?\s*(.+)$",
    "locomotive_class": r"^CLASS\s*[:;]?\s*(.+)$",
    "date": r"^DATE\s*[:;]?\s*(.+)$",
    "revision": r"^REV\.?\s*[:;]?\s*(.+)$",
    "scale": r"^SCALE\s*[:;]?\s*(.+)$",
    "drawn_by": r"^DRAWN\s*[:;]?\s*(.+)$",
    "checked_by": r"^CHECKED\s*[:;]?\s*(.+)$",
}
PART_RE = re.compile(r"^(\d{1,3})\s+(.+?)\s+QTY\s*[:.]?\s*(\d+)$", re.I)
DIM_RE = re.compile(r"^DIM\s+([A-Z0-9]+)\s+(.+)$", re.I)
XREF_RE = re.compile(r"SEE\s+(?:DWG|DRAWING)\.?\s*(?:NO\.?)?\s*([A-Z]{1,3}\s*-\s*\d{3,6}(?:\s*-\s*[A-Z])?)", re.I)

# keyword -> assembly; first matching rule wins, several different matches lower confidence
ASSEMBLY_KEYWORDS = [
    ("valve_gear", ("VALVE GEAR", "WALSCHAERTS", "RADIAL GEAR", "EXPANSION LINK", "COMBINATION LEVER", "REVERSING")),
    ("firebox", ("FIREBOX", "FIRE BOX", "GRATE", "BRICK ARCH", "FIREDOOR")),
    ("boiler", ("BOILER", "SMOKEBOX", "SUPERHEATER", "DOME")),
    ("cylinders", ("CYLINDER", "PISTON", "CROSSHEAD")),
    ("frames", ("FRAME", "STRETCHER", "HORNBLOCK", "PEDESTAL")),
    ("running_gear", ("DRIVING WHEEL", "AXLE", "COUPLING ROD", "TRUCK", "BEARING")),
    ("tender", ("TENDER", "WATER TANK", "COAL BUNKER")),
    ("appliances", ("INJECTOR", "LUBRICATOR", "WHISTLE", "SAFETY VALVE", "BRAKE", "GAUGE")),
    ("piping", ("PIPING", "STEAM PIPE", "EXHAUST PIPE", "PIPE")),
    ("general_arrangement", ("GENERAL ARRANGEMENT", "OUTLINE")),
]
TYPE_KEYWORDS = [
    ("parts_list", ("PARTS LIST", "BILL OF MATERIAL")),
    ("general_arrangement", ("GENERAL ARRANGEMENT", "GEN. ARR", "OUTLINE")),
    ("erection_diagram", ("ERECTION",)),
    ("piping_diagram", ("PIPING DIAGRAM", "PIPING ARRANGEMENT")),
    ("assembly_drawing", ("ASSEMBLY",)),
    ("detail_drawing", ("DETAIL",)),
]

_tess_version: str | None = None


def tesseract_version() -> str:
    global _tess_version
    if _tess_version is None:
        exe = shutil.which("tesseract")
        if not exe:
            raise ExtractionError("tesseract is not installed (see README prerequisites)")
        out = subprocess.run([exe, "--version"], capture_output=True, text=True)
        first = (out.stdout or out.stderr).splitlines()[0] if (out.stdout or out.stderr) else "tesseract"
        _tess_version = first.strip().replace(" ", "-")
    return _tess_version


def _region(words: list[dict], W: int, H: int) -> dict:
    x0 = min(w["left"] for w in words)
    y0 = min(w["top"] for w in words)
    x1 = max(w["left"] + w["width"] for w in words)
    y1 = max(w["top"] + w["height"] for w in words)
    return {"page": 1, "x": round(x0 / W, 4), "y": round(y0 / H, 4),
            "w": round((x1 - x0) / W, 4), "h": round((y1 - y0) / H, 4)}


def _conf(words: list[dict]) -> float:
    cs = [w["conf"] for w in words if w["conf"] >= 0]
    return round(sum(cs) / len(cs) / 100.0, 3) if cs else 0.0


def ocr_words(path: Path) -> list[dict]:
    exe = shutil.which("tesseract")
    if not exe:
        raise ExtractionError("tesseract is not installed (see README prerequisites)")
    try:
        proc = subprocess.run([exe, str(path), "stdout", "--psm", "11", "tsv"],
                              capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired as e:
        raise ExtractionError("OCR timed out") from e
    if proc.returncode != 0:
        raise ExtractionError(f"tesseract failed: {proc.stderr[:200]}")
    words = []
    for line in proc.stdout.splitlines()[1:]:
        p = line.split("\t")
        if len(p) < 12 or not p[11].strip():
            continue
        words.append({"left": int(p[6]), "top": int(p[7]), "width": int(p[8]), "height": int(p[9]),
                      "conf": float(p[10]), "text": p[11].strip()})
    return words


def group_lines(words: list[dict]) -> list[list[dict]]:
    """Cluster words into visual lines by vertical centre."""
    if not words:
        return []
    med_h = sorted(w["height"] for w in words)[len(words) // 2]
    tol = max(6, 0.6 * med_h)
    lines: list[list[dict]] = []
    for w in sorted(words, key=lambda w: w["top"] + w["height"] / 2):
        cy = w["top"] + w["height"] / 2
        for ln in lines:
            lcy = sum(x["top"] + x["height"] / 2 for x in ln) / len(ln)
            if abs(cy - lcy) <= tol:
                ln.append(w)
                break
        else:
            lines.append([w])
    # A sheet has columns (parts list, notes, title block). Split a visual line wherever there is a
    # wide horizontal gap so text from different columns is never glued into one "line".
    gap = 2.5 * med_h
    segments: list[list[dict]] = []
    for ln in lines:
        ln.sort(key=lambda w: w["left"])
        seg = [ln[0]]
        for prev, w in zip(ln, ln[1:]):
            if w["left"] - (prev["left"] + prev["width"]) > gap:
                segments.append(seg)
                seg = []
            seg.append(w)
        segments.append(seg)
    return sorted(segments, key=lambda ln: sum(w["top"] for w in ln) / len(ln))


def _classify(text: str, table) -> tuple[str | None, float]:
    up = text.upper()
    hits = [name for name, kws in table if any(k in up for k in kws)]
    if not hits:
        return None, 0.0
    return hits[0], (0.7 if len(hits) == 1 else 0.5)


class TesseractExtractor:
    def __init__(self):
        self.model_id = tesseract_version()
        self.prompt_version = PROMPT_VERSION_OCR

    def extract(self, derivative_path: Path) -> dict:
        with Image.open(derivative_path) as im:
            W, H = im.size
        lines = group_lines(ocr_words(derivative_path))
        fields: list[dict] = []
        xrefs: list[dict] = []
        found: dict[str, dict] = {}
        for ln in lines:
            text = " ".join(w["text"] for w in ln)
            for name, pat in LABELS.items():
                m = re.match(pat, text, re.I)
                if m:
                    n = len(m.group(1).split())
                    vw = ln[-n:] if n <= len(ln) else ln
                    # keep the lowest occurrence on the sheet (title block sits at the bottom)
                    found[name] = {"name": name, "value": m.group(1).strip(),
                                   "region": _region(vw, W, H), "confidence": _conf(vw)}
            m = PART_RE.match(text)
            if m:
                fields.append({"name": "part_row", "value": f"{m.group(1)}|{m.group(2)}|{m.group(3)}",
                               "region": _region(ln, W, H), "confidence": _conf(ln)})
            m = DIM_RE.match(text)
            if m:
                fields.append({"name": "dimension", "value": f"{m.group(1)}: {m.group(2)}",
                               "region": _region(ln, W, H), "confidence": _conf(ln)})
            for m in XREF_RE.finditer(text):
                n = len(m.group(1).split())
                vw = ln[-n:] if n <= len(ln) else ln
                xrefs.append({"raw": m.group(1), "region": _region(vw, W, H), "confidence": _conf(vw)})
        fields = list(found.values()) + fields
        if "title" in found:
            t = found["title"]
            for name, table in (("assembly", ASSEMBLY_KEYWORDS), ("drawing_type", TYPE_KEYWORDS)):
                val, conf = _classify(t["value"], table)
                if val:
                    fields.append({"name": name, "value": val, "region": t["region"],
                                   "confidence": min(conf, t["confidence"])})
        return {"fields": fields, "xrefs": xrefs,
                "model_id": self.model_id, "prompt_version": self.prompt_version}


# ------------------------------------------------------------------ Vision LLM
class VisionLLMExtractor:
    """Anthropic Messages API format. Configure with environment variables:

    ANTHROPIC_API_KEY                 secret; never commit
    ROUNDHOUSE_MODEL                  exact model id to pin (stored with every extraction)
    ROUNDHOUSE_PROVIDER_TERMS_OK=1    operator confirms no-training / no-retention terms (NFR-06)
    ROUNDHOUSE_API_URL                optional override (default https://api.anthropic.com/v1/messages)
    """

    def __init__(self, session=None):
        if os.environ.get("ROUNDHOUSE_PROVIDER_TERMS_OK") != "1":
            raise BadRequest("external extractor disabled: set ROUNDHOUSE_PROVIDER_TERMS_OK=1 only after "
                             "confirming the provider's terms exclude training on submitted data (NFR-06)")
        self.key = os.environ.get("ANTHROPIC_API_KEY")
        self.model_id = os.environ.get("ROUNDHOUSE_MODEL", "")
        if not self.key or not self.model_id:
            raise BadRequest("set ANTHROPIC_API_KEY and ROUNDHOUSE_MODEL to use the vision extractor")
        self.url = os.environ.get("ROUNDHOUSE_API_URL", "https://api.anthropic.com/v1/messages")
        self.prompt_version = PROMPT_VERSION_LLM
        if session is None:
            import requests
            session = requests
        self.http = session

    def extract(self, derivative_path: Path) -> dict:
        b64 = base64.b64encode(Path(derivative_path).read_bytes()).decode()
        body = {"model": self.model_id, "max_tokens": 4000,
                "messages": [{"role": "user", "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b64}},
                    {"type": "text", "text": LLM_PROMPT}]}]}
        try:
            r = self.http.post(self.url, json=body, timeout=90, headers={
                "x-api-key": self.key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
        except Exception as e:  # network error / timeout
            raise ExtractionError(f"provider request failed: {e}") from e
        if r.status_code != 200:
            raise ExtractionError(f"provider returned HTTP {r.status_code}")
        try:
            text = "".join(b.get("text", "") for b in r.json().get("content", []))
            text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
            data = json.loads(text)
        except (ValueError, AttributeError) as e:
            raise ExtractionError("provider returned invalid JSON") from e
        data["model_id"], data["prompt_version"] = self.model_id, self.prompt_version
        return data


def get_extractor(cfg: Config) -> Extractor:
    if cfg.extractor == "tesseract":
        return TesseractExtractor()
    if cfg.extractor in ("llm", "vision"):
        return VisionLLMExtractor()
    raise BadRequest(f"unknown extractor {cfg.extractor!r} (use 'tesseract' or 'llm')")
