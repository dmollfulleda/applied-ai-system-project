#!/usr/bin/env python3
"""Generate the SYNTHETIC test collection and its answer key (gold.json).

These sheets are drawn by this script. They are NOT real locomotive drawings and
carry no rights issues, so they are safe to publish. They exist to test the
pipeline logic with known answers. Real accuracy claims need real, public-domain
sheets (e.g. Library of Congress HAER) or a partner's collection; see docs/VALIDATION.md.

Collection layout (78 files, fixed seed so results are reproducible):
  50 base sheets (one fictional railway, classes N4 and M2, 10 assemblies x 5)
   8 duplicate re-scans of base sheets (noise + slight skew)
   6 later revisions (rev B) of base sheets
  10 deliberately poor scans (blur, low contrast, 100 ppi)
   2 conflict-A sheets: near-identical to a base sheet but the CLASS text differs
   2 conflict-B sheets: same drawing number and revision as a base sheet, different drawing
   6 base sheets reference drawings D-9001..D-9006 that are not held (the wanted list)

Usage: python scripts/make_synthetic_data.py [output_dir]
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H = 2200, 1600
PAPER = (244, 240, 228)
FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSansMono-Bold.ttf",
    "/Library/Fonts/Courier New Bold.ttf",
    "C:/Windows/Fonts/courbd.ttf",
]
SEED = 4010

COMPONENTS = {
    "general_arrangement": ["GENERAL ARRANGEMENT SIDE ELEVATION", "GENERAL ARRANGEMENT PLAN VIEW",
                            "GENERAL ARRANGEMENT FRONT END", "OUTLINE CLEARANCE DIAGRAM", "GENERAL ARRANGEMENT CAB"],
    "boiler": ["BOILER SHELL COURSES", "BOILER SUPERHEATER ELEMENTS", "SMOKEBOX DOOR", "BOILER DOME COVER", "BOILER BARREL BANDS"],
    "firebox": ["FIREBOX GRATE BARS", "FIREBOX BRICK ARCH", "FIREBOX FIREDOOR", "FIREBOX THROATPLATE", "FIREBOX CROWN STAYS"],
    "cylinders": ["CYLINDER COVER", "CYLINDER PISTON ROD", "CYLINDER CROSSHEAD SLIPPER", "CYLINDER VALVE CHEST", "CYLINDER SADDLE CASTING"],
    "frames": ["FRAME PLATE", "FRAME STRETCHER", "FRAME HORNBLOCK", "FRAME PEDESTAL CAP", "FRAME BOILER SADDLE"],
    "valve_gear": ["VALVE GEAR COMBINATION LEVER", "VALVE GEAR EXPANSION LINK", "VALVE GEAR REVERSING SHAFT",
                   "VALVE GEAR RADIUS ROD", "VALVE GEAR LIFTING LINK"],
    "running_gear": ["DRIVING WHEEL CENTRE", "AXLE JOURNAL", "COUPLING ROD BUSH", "TRUCK SPRING HANGER", "DRIVING AXLE BEARING"],
    "tender": ["TENDER WATER TANK", "TENDER COAL BUNKER", "TENDER FRAME", "TENDER DRAWBAR", "TENDER BRAKE RIGGING"],
    "appliances": ["INJECTOR BODY", "LUBRICATOR FEED", "WHISTLE VALVE", "SAFETY VALVE SPRING", "BRAKE GAUGE"],
    "piping": ["STEAM PIPE JOINT", "EXHAUST PIPE NOZZLE", "PIPING SUPERHEATER HEADER", "STEAM PIPE LAGGING", "BLOWER PIPE ROUTING"],
}
ASSEMBLY_ORDER = list(COMPONENTS)
TYPEWORDS = [("DETAIL", "detail_drawing"), ("ASSEMBLY", "assembly_drawing"), ("DETAIL", "detail_drawing"),
             ("PARTS LIST", "parts_list"), ("DETAIL", "detail_drawing")]
WORKS = ["EASTHAM SHOPS", "KINGSLEY WORKS", "DOWNPORT SHOPS"]
PEOPLE = ["J SMITH", "R CLARKE", "T OWENS", "M HARDING", "P LOWE", "A BRIGGS"]
SCALES = ["1:8", "1:4", "FULL SIZE", "1:16"]
PARTS = ["BUSH BRONZE", "PIN STEEL", "WASHER", "COTTER", "SPRING", "BOLT HEX", "PLATE", "COLLAR"]
MISSING_REFS = {3: "D-9001", 11: "D-9002", 17: "D-9003", 25: "D-9004", 33: "D-9005", 41: "D-9006"}


def font(size: int):
    for p in FONT_CANDIDATES:
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default(size=size)


def base_record(i: int, rnd: random.Random) -> dict:
    asm = ASSEMBLY_ORDER[i % 10]
    comp = COMPONENTS[asm][i // 10 % 5]
    if asm == "general_arrangement":
        title, dtype = comp, "general_arrangement"
    else:
        word, dtype = TYPEWORDS[(i // 10 + i) % 5]
        title = f"{comp} {word}"
    refs = []
    for off in (1, 10):
        j = i + off
        if j < 50 and rnd.random() < 0.55:
            refs.append(f"D-{1100 + 7 * j}")
    if i in MISSING_REFS:
        refs.append(MISSING_REFS[i])
    parts, dims = [], []
    if dtype == "parts_list":
        parts = [f"{n} {rnd.choice(PARTS)} QTY {rnd.randint(1, 8)}" for n in range(1, 5)]
    elif dtype == "detail_drawing":
        dims = [f"DIM {c} {rnd.randint(2, 40)}.{rnd.choice(['00', '25', '50', '75'])} IN" for c in "AB"]
    return {"drawing_no": f"D-{1100 + 7 * i}", "title": title, "railroad_works": rnd.choice(WORKS),
            "locomotive_class": "N4" if i < 40 else "M2", "date": f"{rnd.randint(1920, 1955)}-{rnd.randint(1, 12):02d}-{rnd.randint(1, 28):02d}",
            "revision": "A", "scale": rnd.choice(SCALES), "drawn_by": rnd.choice(PEOPLE), "checked_by": rnd.choice(PEOPLE),
            "assembly": asm, "drawing_type": dtype, "xrefs": refs, "parts": parts, "dims": dims, "body_seed": 1000 + i}


def render(rec: dict, noise=4.0, angle=0.0, brightness=0, poor=False) -> Image.Image:
    img = Image.new("RGB", (W, H), PAPER)
    d = ImageDraw.Draw(img)
    d.rectangle([50, 50, W - 50, H - 50], outline=(30, 30, 30), width=5)
    br = random.Random(rec["body_seed"])
    for _ in range(34):                                     # pseudo-mechanical body, kept clear of the title block
        x0, y0 = br.randint(140, W - 700), br.randint(140, H - 1000)
        x1, y1 = min(x0 + br.randint(80, 520), W - 140), min(y0 + br.randint(60, 380), H - 600)
        kind = br.choice(("rect", "ell", "line"))
        col, wd = (40, 40, 40), br.choice((3, 4, 6))
        if kind == "rect":
            d.rectangle([x0, y0, x1, y1], outline=col, width=wd)
        elif kind == "ell":
            d.ellipse([x0, y0, x1, y1], outline=col, width=wd)
        else:
            d.line([x0, y0, x1, y1], fill=col, width=wd)
    f = font(34)
    y = H - 540
    for row in rec["parts"]:
        d.text((130, y), row, fill=(20, 20, 20), font=f); y += 46
    y = H - 540
    for row in rec["dims"]:
        d.text((130, y), row, fill=(20, 20, 20), font=f); y += 46
    y = H - 240
    for ref in rec["xrefs"]:
        d.text((130, y), f"SEE DWG {ref}", fill=(20, 20, 20), font=f); y += 46
    x0, y0 = W - 1120, H - 470
    d.rectangle([x0 - 20, y0 - 20, W - 70, H - 70], outline=(30, 30, 30), width=4)
    lines = [("DWG NO", rec["drawing_no"]), ("TITLE", rec["title"]), ("WORKS", rec["railroad_works"]),
             ("CLASS", rec["locomotive_class"]), ("DATE", rec["date"]), ("REV", rec["revision"]),
             ("SCALE", rec["scale"]), ("DRAWN", rec["drawn_by"]), ("CHECKED", rec["checked_by"])]
    for label, value in lines:
        d.text((x0, y0), f"{label}: {value}", fill=(15, 15, 15), font=f)
        y0 += 44
    if poor:
        img = img.filter(ImageFilter.GaussianBlur(8))
        img = Image.blend(img, Image.new("RGB", img.size, (170, 168, 160)), 0.5)
    if angle:
        img = img.rotate(angle, resample=Image.BICUBIC, fillcolor=PAPER)
    arr = np.asarray(img.convert("L"), dtype=np.float32) + brightness   # grayscale keeps PNGs small
    arr += np.random.RandomState(rec["body_seed"] + int(abs(angle) * 100)).normal(0, noise, arr.shape)
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "L")


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "data/synthetic")
    out.mkdir(parents=True, exist_ok=True)
    rnd = random.Random(SEED)
    base = [base_record(i, rnd) for i in range(50)]
    gold: list[dict] = []

    def save(img, name, dpi, rec, kind, **extra):
        img.save(out / name, dpi=(dpi, dpi))
        entry = {"file": name, "kind": kind, **{k: rec[k] for k in (
            "drawing_no", "title", "railroad_works", "locomotive_class", "date", "revision", "scale", "drawn_by",
            "checked_by", "assembly", "drawing_type")}, "xrefs": rec["xrefs"], "parts": rec["parts"], "dims": rec["dims"]}
        entry.update(extra)
        gold.append(entry)

    for i, rec in enumerate(base):
        save(render(rec), f"base_{i:02d}_{rec['drawing_no']}.png", 300, rec, "base")
    name_of = {i: f"base_{i:02d}_{base[i]['drawing_no']}.png" for i in range(50)}

    dup_ids = [2, 7, 14, 21, 28, 35, 44, 48]
    for k, i in enumerate(dup_ids):
        ang = rnd.choice((-0.7, -0.5, 0.5, 0.7))
        save(render(base[i], noise=7.0, angle=ang, brightness=rnd.choice((-8, 8))), f"dup_{k}_{base[i]['drawing_no']}.png",
             300, base[i], "duplicate", dup_of=name_of[i])

    rev_ids = [1, 9, 19, 29, 39, 45]
    for k, i in enumerate(rev_ids):
        r = dict(base[i], revision="B", body_seed=5000 + i, xrefs=[],
                 date=f"{int(base[i]['date'][:4]) + 3}{base[i]['date'][4:]}")
        save(render(r), f"rev_{k}_{r['drawing_no']}_B.png", 300, r, "revision", supersedes=name_of[i])

    for k in range(10):
        r = {"drawing_no": f"D-{2000 + 11 * k}", "title": f"{rnd.choice(COMPONENTS['boiler'])} DETAIL",
             "railroad_works": rnd.choice(WORKS), "locomotive_class": "N4", "date": "1938-05-04", "revision": "A",
             "scale": "1:8", "drawn_by": "J SMITH", "checked_by": "R CLARKE", "assembly": "boiler",
             "drawing_type": "detail_drawing", "xrefs": [], "parts": [], "dims": [], "body_seed": 7000 + k}
        save(render(r, noise=16.0, poor=True), f"poor_{k}_{r['drawing_no']}.png", 100, r, "poor")

    conf_a_ids = [5, 31]
    for k, i in enumerate(conf_a_ids):
        r = dict(base[i], locomotive_class="M2" if base[i]["locomotive_class"] == "N4" else "N4")
        save(render(r, noise=6.0, angle=0.5), f"conflictA_{k}_{r['drawing_no']}.png", 300, r, "conflict_class",
             dup_of=name_of[i])
    conf_b_ids = [12, 37]
    for k, i in enumerate(conf_b_ids):
        r = dict(base[i], body_seed=9000 + i, title=base[i]["title"].split()[0] + " WRONG SHEET DETAIL",
                 xrefs=[], parts=[], dims=[])
        save(render(r), f"conflictB_{k}_{r['drawing_no']}.png", 300, r, "conflict_number", same_number_as=name_of[i])

    expected_wanted = sorted(set(MISSING_REFS.values()))
    (out / "gold.json").write_text(json.dumps({"seed": SEED, "expected_wanted": expected_wanted, "sheets": gold}, indent=2))
    print(f"wrote {len(gold)} sheets and gold.json to {out}")


if __name__ == "__main__":
    main()
