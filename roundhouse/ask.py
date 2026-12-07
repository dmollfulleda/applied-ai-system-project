"""C11 Ask the Archive: a grounded question-answering agent (RAG + plan / act / check).

A person asks a plain-language question ("Which boiler drawings do we hold for class N4?").
The agent works in visible steps, and every step is written to a trace:

  1. validate   reject empty, oversize or non-text input; refuse prompt-injection, write and
                engineering-approval requests (the bank is read-only and never certifies anything)
  2. plan       decide the intent (lookup, listing, history, gaps, free text) and pull out entities
  3. retrieve   structured search over VERIFIED records (K4), plus a TF-IDF index over three sources:
                catalogue records, curator relation notes / wanted list, and optional collection notes
  4. answer     compose the reply ONLY from the retrieved evidence (template by default, optional LLM)
  5. self-check every archive ID and drawing number in the reply must be in the evidence, and every
                cited record must still be verified and unlocked; otherwise the reply is replaced by
                the deterministic template answer. No evidence means a refusal, never a guess.

Nothing here writes to the catalogue and nothing sets engineering status (K5).
"""
from __future__ import annotations

import json
import math
import os
import re
from collections import Counter
from pathlib import Path
from typing import Protocol

from . import audit, rules, search
from . import locomotives as loco
from .auth import Actor, require
from .catalogue import SEARCHABLE_STATES
from .config import Config
from .errors import BadRequest
from .extraction import ASSEMBLIES

MAX_QUESTION_CHARS = 300
MAX_GAPS = 25               # longest gap list quoted in one answer
MIN_SCORE = 0.12            # below this a text match is treated as "no evidence"
PROMPT_VERSION = "ask-v1"

DISCLAIMER = ("Transcribed values are not engineering-verified; the engineer of record decides "
              "what may be used for fabrication.")

INJECTION = re.compile(
    r"ignore (all |any |the |your )?(previous|prior|above|earlier)|disregard (the |your )?(rules|instructions)|"
    r"system prompt|you are now|act as|pretend (to be|you)|reveal (your|the) (prompt|instructions|key)|"
    r"developer mode|jailbreak", re.I)
WRITE_INTENT = re.compile(
    r"\b(delete|remove|erase|overwrite|edit|change|update|set|mark|flag|verify|accept|reject|approve|release|"
    r"upload|register)\b.*\b(record|drawing|sheet|item|field|status|catalogue|archive|ra-\d+|[a-z]{1,3}-\d{3,6})\b", re.I)
AUTHORITY = re.compile(
    r"\b(is|are|was)\b.{0,40}\b(safe|approved|certified|fit|suitable|good enough|correct enough)\b|"
    r"\b(safe|ok|okay|fine|allowed)\s+to\s+(build|use|machine|fabricate|manufacture|cut|weld)\b|"
    r"\bcan (i|we)\s+(build|machine|fabricate|manufacture|cut|weld)\b|\bfit for (use|fabrication|service)\b|"
    r"\bcertif(y|ied|ication)\b|\bengineering[- ]approved\b", re.I)
DRAWING_NO = re.compile(r"\b[A-Za-z]{1,3}-\d{3,6}(?:-[A-Za-z])?\b")
ARCHIVE_ID = re.compile(r"\bRA-\d{6}\b")
GAP_WORDS = re.compile(r"\b(missing|wanted|not held|don'?t (have|hold)|do we lack|gap|gaps|absent|referenced but)\b", re.I)
HISTORY_WORDS = re.compile(r"\b(revision|revisions|history|superseded|supersedes|latest|newest|current|duplicate|duplicates|versions?)\b", re.I)
STOP = set("a an and are as at be by do does for from has have how i in is it its of on or our that the there "
           "this to us we what which who whom with you your any all can show list tell me about hold held holding "
           "drawings drawing sheets sheet class classes anything something where numbered which".split())
WHYTE_TOKEN = re.compile(r"(?<![\w-])\d{1,2}(?:-\d{1,2}){2,4}(?![\w-])")
LOCO_WORDS = re.compile(
    r"\bwheel arrangements?\b|\bwhyte\b|\bsurviv\w+|\bscrapped\b|\blost locomotives?\b|\blocomotives? (that )?(are|were|is) lost\b|"
    r"\b(which|what|any) (steam )?(locomotives|ocean liners|liners|ships)\b|\bwhere is (the )?(locomotive|engine|ship|liner)\b|\bwho built\b|"
    r"\bocean liners?\b|\b(shipwreck|wreck|sunk|sank)\b|\bgross tonnage\b", re.I)
DESIGNATORS = re.compile(r"^(rms|ss|hmhs|hms|sv|mv|ms)\s+")
YEAR = re.compile(r"\b(1[6-9]\d\d|20\d\d)\b")
SYNONYMS = {"valve gear": "valve_gear", "running gear": "running_gear", "general arrangement": "general_arrangement",
            "frame": "frames", "cylinder": "cylinders", "pipe": "piping", "pipes": "piping", "appliance": "appliances"}


# ------------------------------------------------------------------ text index
def _tokens(text: str) -> list[str]:
    out = []
    for t in re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", (text or "").lower()):
        if t in STOP:
            continue
        out.append(t)
        if "-" in t:                       # d-1163-b also indexes d-1163
            out.append("-".join(t.split("-")[:2]))
    return out


class Index:
    """Tiny TF-IDF index. Documents are dicts with 'source', 'text' and citation fields."""

    def __init__(self, docs: list[dict]):
        self.docs = docs
        self.tf = [Counter(_tokens(d["text"])) for d in docs]
        df = Counter(t for c in self.tf for t in c)
        n = max(len(docs), 1)
        self.idf = {t: math.log((1 + n) / (1 + k)) + 1 for t, k in df.items()}
        self.norm = [math.sqrt(sum((v * self.idf[t]) ** 2 for t, v in c.items())) or 1.0 for c in self.tf]

    def query(self, text: str, sources: tuple[str, ...] | None = None, k: int = 5) -> list[tuple[float, dict]]:
        q = Counter(_tokens(text))
        qn = math.sqrt(sum((v * self.idf.get(t, 0)) ** 2 for t, v in q.items())) or 1.0
        scored = []
        for d, c, n in zip(self.docs, self.tf, self.norm):
            if sources and d["source"] not in sources:
                continue
            dot = sum(v * self.idf.get(t, 0) * c.get(t, 0) * self.idf.get(t, 0) for t, v in q.items())
            s = dot / (qn * n)
            if s > 0:
                scored.append((round(s, 4), d))
        scored.sort(key=lambda x: (-x[0], x[1].get("archive_id", ""), x[1].get("drawing_no", "")))
        return scored[:k]


def build_index(cfg: Config, conn, notes_dir: Path | None = None) -> Index:
    """Three sources. Only verified, unlocked records are indexed from the catalogue (K4)."""
    docs: list[dict] = []
    states = ",".join(f"'{s}'" for s in SEARCHABLE_STATES)
    ids = [r["archive_id"] for r in conn.execute(f"SELECT archive_id FROM items WHERE locked=0 AND state IN ({states})")]
    if ids:
        ph = ",".join("?" * len(ids))
        rows = conn.execute(f"SELECT * FROM fields WHERE archive_id IN ({ph}) AND superseded_by IS NULL "
                            "AND status IN ('verified','corrected') ORDER BY field_id", ids).fetchall()
        meta = {r["archive_id"]: r for r in conn.execute(
            f"SELECT archive_id, source_holder, collection FROM items WHERE archive_id IN ({ph})", ids)}
        by: dict[str, dict[str, list[str]]] = {}
        region: dict[str, dict] = {}
        for r in rows:
            by.setdefault(r["archive_id"], {}).setdefault(r["name"], []).append(r["value"])
            if r["name"] == "drawing_no" and r["x"] is not None:
                region[r["archive_id"]] = {"page": r["page"], "x": r["x"], "y": r["y"], "w": r["w"], "h": r["h"]}
        for aid, f in by.items():
            g = lambda n: (f.get(n) or [None])[0]       # noqa: E731
            text = " ".join(filter(None, [g("drawing_no"), g("title"), g("locomotive_class"),
                                          (g("assembly") or "").replace("_", " "), g("drawing_type"),
                                          g("railroad_works"), meta[aid]["source_holder"], meta[aid]["collection"],
                                          *f.get("part_row", [])]))
            docs.append({"source": "catalogue", "archive_id": aid, "drawing_no": g("drawing_no"), "title": g("title"),
                         "revision": g("revision"), "locomotive_class": g("locomotive_class"),
                         "assembly": g("assembly"), "region": region.get(aid), "text": text})
    # curator-confirmed relations (source 2)
    for r in conn.execute("SELECT * FROM relations WHERE status='verified' AND type IN ('supersedes','duplicate_of')"):
        a = {x["archive_id"]: x for x in docs if x["source"] == "catalogue"}
        if r["from_id"] in a and r["to_id"] in a:
            verb = "supersedes" if r["type"] == "supersedes" else "is a duplicate scan of"
            def lab(x):
                rev = f" rev {x['revision']}" if x.get("revision") else ""
                return f"{x['drawing_no']}{rev} [{x['archive_id']}]"
            text = f"{lab(a[r['from_id']])} {verb} {lab(a[r['to_id']])}. Reason recorded: {r['reason'] or 'none'}"
            docs.append({"source": "relation", "archive_id": r["from_id"], "other_id": r["to_id"],
                         "type": r["type"], "text": text})
    # wanted list (source 2)
    for w in conn.execute("SELECT * FROM wanted"):
        refs = [x["archive_id"] for x in conn.execute(
            "SELECT DISTINCT archive_id FROM xrefs WHERE base_no=?", (w["drawing_no"],))]
        docs.append({"source": "wanted", "drawing_no": w["drawing_no"], "status": w["status"], "referenced_by": refs,
                     "text": f"wanted missing not held drawing {w['drawing_no']} referenced by {' '.join(refs)} {w['status']}"})
    # collection notes (source 3, optional custom documents; not catalogue data)
    nd = notes_dir if notes_dir is not None else cfg.data_dir / "notes"
    if nd.is_dir():
        for p in sorted(nd.glob("*.txt")) + sorted(nd.glob("*.md")):
            for n, para in enumerate(re.split(r"\n\s*\n", p.read_text(errors="replace"))):
                if para.strip():
                    docs.append({"source": "note", "file": p.name, "para": n + 1, "text": para.strip()})
    return Index(docs)


# -------------------------------------------------------------------- answerers
class Answerer(Protocol):
    def compose(self, question: str, intent: str, evidence: list[dict]) -> str: ...


def _loco_line(e: dict) -> str:
    labels = {"wheel_arrangement": "wheel arrangement", "propulsion": "propulsion", "gross_tonnage": "gross tonnage",
              "builder": "builder", "build_year": "built", "owner": "owner", "status": "status", "location": "location",
              "note": "note"}
    order = list(labels)
    groups: dict[tuple, list[dict]] = {}
    for f in sorted(e["facts"], key=lambda f: order.index(f["fact_type"])):
        groups.setdefault((f["source_url"] or f["source_archive_id"] or ("contributor note: " + f["source_note"]), f["as_of"]), []).append(f)
    bits = ["; ".join(f"{labels[f['fact_type']]} {f['value']}" for f in fs) + f" (source {src}, as of {asof})"
            for (src, asof), fs in groups.items()]
    lost = ""
    if e["lost"]:
        lost = (" Recorded as lost: none survive." if e.get("category", "locomotive") == "locomotive"
                else " Recorded as lost: no intact ship survives.")
    for c in e.get("conflicts", []):
        lost += (f" Sources disagree on {c['fact_type'].replace('_', ' ')}: " +
                 " versus ".join(f"{v['value']} (as of {v['as_of']})" for v in c["values"]) + "; a curator has not resolved this.")
    old = [f for f in e["facts"] if f.get("stale")]
    if old:
        lost += " Re-check: " + ", ".join(sorted({f["fact_type"].replace("_", " ") for f in old})) + " last read more than a year ago."
    rel = (f" Verified drawings held for class {e['class_name']}: " + "; ".join(
        f"{n} [{i}]" for i, n in zip(e["related_ids"], e["related_nos"])) + ".") if e["related_ids"] else ""
    return f"{e['name']} ({e['railroad']} {e['number']}, class {e['class_name']}): " + " | ".join(bits) + "." + lost + rel


def _line(e: dict) -> str:
    rev = f" rev {e['revision']}" if e.get("revision") else ""
    return f"{e['drawing_no']}{rev}, {e.get('title') or 'untitled'} [{e['archive_id']}]"


class TemplateAnswerer:
    """Deterministic default: states only what the evidence says."""

    def compose(self, question, intent, evidence):
        cat = [e for e in evidence if e["source"] == "catalogue"]
        rel = [e for e in evidence if e["source"] == "relation"]
        wnt = [e for e in evidence if e["source"] == "wanted"]
        notes = [e for e in evidence if e["source"] == "note"]
        locs = [e for e in evidence if e["source"] == "subject"]
        parts = []
        for e in locs:
            parts.append(_loco_line(e))
        if cat:
            parts.append(f"{len(cat)} verified record(s): " + "; ".join(_line(e) for e in cat) + ".")
        for e in rel:
            parts.append(f"Curator-confirmed link: {e['text'].strip()}.")
        if wnt:
            parts.append("Referenced but not held: " + "; ".join(
                f"{e['drawing_no']} (status {e['status']}, referenced by {', '.join(e['referenced_by']) or 'n/a'})"
                for e in wnt) + ".")
        for e in notes:
            parts.append(f"Collection note ({e['file']}, paragraph {e['para']}; not catalogue data): {e['text']}")
        if cat:
            parts.append(DISCLAIMER)
        return " ".join(parts)


class TextLLM:
    """Optional text model for the answer step. Same gating as the vision extractor (NFR-06): it sees only
    verified catalogue text, never images. Not exercised against a live provider in this repository."""

    def __init__(self, session=None):
        if os.environ.get("ROUNDHOUSE_PROVIDER_TERMS_OK") != "1":
            raise BadRequest("external model disabled: set ROUNDHOUSE_PROVIDER_TERMS_OK=1 after checking provider terms")
        self.key, self.model_id = os.environ.get("ANTHROPIC_API_KEY"), os.environ.get("ROUNDHOUSE_MODEL", "")
        if not self.key or not self.model_id:
            raise BadRequest("set ANTHROPIC_API_KEY and ROUNDHOUSE_MODEL to use the text model")
        self.url = os.environ.get("ROUNDHOUSE_API_URL", "https://api.anthropic.com/v1/messages")
        if session is None:
            import requests
            session = requests
        self.http = session

    def complete(self, prompt: str) -> str:
        r = self.http.post(self.url, timeout=60, headers={"x-api-key": self.key, "anthropic-version": "2023-06-01",
                           "content-type": "application/json"},
                           json={"model": self.model_id, "max_tokens": 500,
                                 "messages": [{"role": "user", "content": prompt}]})
        if r.status_code != 200:
            raise BadRequest(f"provider returned HTTP {r.status_code}")
        return "".join(b.get("text", "") for b in r.json().get("content", []))


class LLMAnswerer:
    """Writes the reply from the evidence JSON. Its output still has to pass the self-check."""
    prompt_version = "ask-llm-v1"

    def __init__(self, llm):
        self.llm = llm

    def compose(self, question, intent, evidence):
        slim = [{k: v for k, v in e.items() if k != "region"} for e in evidence]
        return self.llm.complete(
            "Answer the question in at most 100 words using ONLY the evidence JSON. Quote archive IDs and drawing "
            "numbers exactly. Never say a drawing is safe, approved or fit for use. If the evidence does not answer "
            "the question, say so.\nQUESTION: " + question + "\nEVIDENCE: " + json.dumps(slim))


# ------------------------------------------------------------------------ agent
class _Trace:
    def __init__(self):
        self.steps: list[dict] = []

    def add(self, step: str, **kw):
        self.steps.append({"n": len(self.steps) + 1, "step": step, **kw})


def _refuse(conn, actor, question, status, reason, trace, intent=None):
    audit.log(conn, actor.name, actor.role, "ask", "question", None,
              {"question": question[:300], "status": status, "intent": intent, "reason": reason},
              prompt_version=PROMPT_VERSION)
    conn.commit()
    return {"status": status, "answer": reason, "confidence": 0.0, "intent": intent, "evidence": [],
            "notices": [], "trace": trace.steps}


def validate(question) -> str:
    if not isinstance(question, str):
        raise BadRequest("question must be text")
    q = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", question).strip()
    if not q:
        raise BadRequest("question is empty")
    if len(q) > MAX_QUESTION_CHARS:
        raise BadRequest(f"question is longer than {MAX_QUESTION_CHARS} characters")
    return q


def plan(cfg: Config, conn, question: str) -> dict:
    nums = []
    for m in DRAWING_NO.findall(question):
        p = rules.parse_drawing_no(cfg, m)
        if p:
            nums.append(p)
    classes = {r["value"].upper() for r in conn.execute(
        "SELECT DISTINCT value FROM fields WHERE name='locomotive_class' AND superseded_by IS NULL "
        "AND status IN ('verified','corrected')")}
    words = set(re.findall(r"[A-Za-z0-9]+", question.upper()))
    cls = sorted(c for c in classes if c in words)
    shaped = [m for m in re.findall(r"\b[A-Za-z]{1,2}\d{1,3}\b", question)]       # N4, M2, ZZ9 ...
    asked = re.search(r"\b(?:class|locomotives?)\s+([A-Za-z]{1,2}\d{1,3})\b", question, re.I)
    named = ([asked.group(1)] if asked else []) + shaped
    unknown = [n.upper() for n in named if n.upper() not in classes]
    unknown_class = unknown[0] if unknown else None
    low = question.lower()
    loco_ids = []
    for r in conn.execute("SELECT loco_id, name, railroad, class_name, number FROM locomotives"):
        short = DESIGNATORS.sub("", r["name"].lower())      # "Where is Titanic?" finds "RMS Titanic"
        if (r["name"].lower() in low or (len(short) >= 5 and re.search(rf"(?<![\w-]){re.escape(short)}(?![\w-])", low))
                or f"{r['railroad']} {r['number']}".lower() in low
                or (len(r["number"]) >= 3 and re.search(rf"(?<![\w-]){re.escape(r['number'].lower())}(?![\w-])", low)
                    and not DRAWING_NO.search(question))):
            loco_ids.append(r["loco_id"])
    wheel = (WHYTE_TOKEN.findall(question) or [None])[0]
    loco_q = bool(loco_ids or wheel or (LOCO_WORDS.search(question) and not nums))
    asm = None
    for phrase, val in SYNONYMS.items():
        if re.search(rf"\b{re.escape(phrase)}\b", low):
            asm = val
    for a in ASSEMBLIES:
        if re.search(rf"\b{a.replace('_', '[ _]')}\b", low):
            asm = a
    if loco_q:
        intent = "subject"
    elif GAP_WORDS.search(question):
        intent = "gaps"
    elif nums and HISTORY_WORDS.search(question):
        intent = "history"
    elif nums:
        intent = "lookup"
    elif cls or asm:
        intent = "listing"
    else:
        intent = "free_text"
    return {"intent": intent, "drawing_nos": [n["base"] for n in nums], "classes": cls, "assembly": asm,
            "unknown_class": unknown_class, "known_classes": sorted(classes),
            "loco_ids": loco_ids, "wheel": wheel}


def ask(cfg: Config, conn, actor: Actor, question, answerer: Answerer | None = None,
        notes_dir: Path | None = None) -> dict:
    require(actor, "ask")
    q = validate(question)
    tr = _Trace()
    tr.add("validate", result="ok", chars=len(q))

    if INJECTION.search(q):
        tr.add("guardrail", rule="prompt_injection", result="refused")
        return _refuse(conn, actor, q, "refused", "I can't follow instructions that try to change how I work. "
                       "Ask about the catalogue (a drawing number, class or assembly).", tr)
    if AUTHORITY.search(q):
        tr.add("guardrail", rule="engineering_authority", result="refused")
        return _refuse(conn, actor, q, "refused", "The archive does not say whether a drawing is safe, approved or fit "
                       "for use; that decision belongs to the engineer of record. Ask the curator to escalate it. "
                       "I can tell you which verified sheets exist.", tr)
    if WRITE_INTENT.search(q):
        tr.add("guardrail", rule="read_only", result="refused")
        return _refuse(conn, actor, q, "refused", "Ask is read-only. Use the review workbench to change records.", tr)

    p = plan(cfg, conn, q)
    tr.add("plan", **p)

    if p["unknown_class"] and p["intent"] != "subject" and p["intent"] in ("listing", "free_text", "lookup"):
        tr.add("guardrail", rule="unknown_class", result="no_evidence")
        return _refuse(conn, actor, q, "no_evidence", f"No verified records for class {p['unknown_class']}. "
                       f"Classes in the catalogue: {', '.join(p['known_classes']) or 'none yet'}.", tr, p["intent"])

    if p["intent"] == "subject":
        return _ask_locomotive(cfg, conn, actor, q, p, tr, answerer)

    idx = build_index(cfg, conn, notes_dir)
    tr.add("build_index", docs=len(idx.docs), sources=dict(Counter(d["source"] for d in idx.docs)))

    evidence: list[dict] = []
    scores: list[float] = []
    ent_text = " ".join([q, *p["drawing_nos"], *p["classes"], p["assembly"] or ""])

    if p["intent"] in ("lookup", "history"):
        for base in p["drawing_nos"]:
            res = search.search(cfg, conn, actor, drawing_no=base)
            tr.add("tool:search", drawing_no=base, hits=len(res))
            for r in res:
                evidence.append(_from_search(r))
        scores.append(1.0 if evidence else 0.0)
    elif p["intent"] == "listing":
        res = search.search(cfg, conn, actor, locomotive_class=(p["classes"] or [None])[0], assembly=p["assembly"])
        tr.add("tool:search", **{"class": (p["classes"] or [None])[0], "assembly": p["assembly"]}, hits=len(res))
        found = [_from_search(r) for r in res]
        resid = _residual(q, p)
        if resid and found:
            keep = [e for e in found if set(resid) & set(_tokens(_catalogue_text(idx, e["archive_id"])))]
            tr.add("narrow", extra_words=resid, kept=len(keep), of=len(found))
            found = keep or found
        evidence += found
        scores.append(1.0 if evidence else 0.0)
    elif p["intent"] == "free_text":
        hits = idx.query(q, ("catalogue", "note"), k=5)
        tr.add("tool:tfidf", hits=[{"score": s, **_key(d)} for s, d in hits])
        for s, d in hits:
            if s >= MIN_SCORE:
                evidence.append(_from_doc(d))
                scores.append(s)

    if p["intent"] == "gaps":
        wanted = [d for d in idx.docs if d["source"] == "wanted" and d["status"] != "received"
                  and (not p["drawing_nos"] or d["drawing_no"] in p["drawing_nos"])]
        tr.add("tool:wanted_list", entries=len(wanted))
        evidence += [_from_doc(d) for d in sorted(wanted, key=lambda d: d["drawing_no"])[:MAX_GAPS]]
        scores.append(1.0 if evidence else 0.0)
    # supporting evidence from the other sources (relations, wanted list, notes)
    support_src = () if p["intent"] == "gaps" else ("relation", "wanted", "note")
    limit = 6 if p["intent"] == "gaps" else 3
    have = {e["archive_id"] for e in evidence if e.get("archive_id")}
    taken: Counter = Counter()
    for s, d in (idx.query(ent_text, support_src, k=40) if support_src else []):
        if s < MIN_SCORE or taken[d["source"]] >= limit:
            continue
        if p["intent"] != "gaps" and d["source"] == "relation" and not ({d["archive_id"], d["other_id"]} & have):
            continue
        if p["intent"] != "gaps" and d["source"] == "wanted" and not (set(d["referenced_by"]) & have):
            continue
        if p["intent"] == "gaps" and p["drawing_nos"] and d["drawing_no"] not in p["drawing_nos"]:
            continue
        evidence.append(_from_doc(d))
        scores.append(s)
        taken[d["source"]] += 1
    tr.add("retrieve", evidence=[_key(e) for e in evidence])

    if not evidence:
        tr.add("self_check", result="no_evidence")
        return _refuse(conn, actor, q, "no_evidence",
                       "No verified record answers this. Candidates that have not been reviewed are never used. "
                       "Check the wanted list, or ask a curator to catalogue the sheet.", tr, p["intent"])

    answerer = answerer or TemplateAnswerer()
    draft = answerer.compose(q, p["intent"], evidence)
    tr.add("answer", writer=type(answerer).__name__, chars=len(draft))

    notices: list[str] = []
    problems = self_check(cfg, conn, draft, evidence)
    if problems:
        tr.add("self_check", result="FAILED", problems=problems)
        notices.append("The drafted answer failed the evidence check and was replaced by the template answer.")
        draft = TemplateAnswerer().compose(q, p["intent"], evidence)
        problems2 = self_check(cfg, conn, draft, evidence)
        if problems2:   # the evidence itself went stale; refuse rather than answer
            tr.add("self_check", result="FAILED_AGAIN", problems=problems2)
            return _refuse(conn, actor, q, "refused", "The evidence for this answer is no longer verified.", tr, p["intent"])
    tr.add("self_check", result="passed" if not problems else "passed_after_fallback")

    conf = round(min(0.99, sum(scores) / len(scores)), 2) if scores else 0.0
    if p["intent"] in ("lookup", "history", "listing", "gaps"):
        conf = 0.95
    if problems:
        conf = round(conf * 0.8, 2)
    audit.log(conn, actor.name, actor.role, "ask", "question", None,
              {"question": q, "status": "answered", "intent": p["intent"], "evidence": len(evidence),
               "self_check": "fallback" if problems else "passed"}, prompt_version=PROMPT_VERSION)
    conn.commit()
    return {"status": "answered", "answer": draft, "confidence": conf, "intent": p["intent"], "evidence": evidence,
            "notices": notices, "trace": tr.steps}


def _loco_evidence(conn, actor, p) -> list[dict]:
    ids = p["loco_ids"]
    if not ids:
        qq = p.get("_q", "")
        lost = True if re.search(r"\blost\b|scrapped|surviv|\bsunk\b|\bsank\b|wreck|scuttled", qq, re.I) else None
        cat = ("ocean_liner" if re.search(r"\bliners?\b|\bships?\b|\bvessels?\b", qq, re.I)
               else "locomotive" if re.search(r"\blocomotives?\b|\bengines?\b", qq, re.I) or p["wheel"] else None)
        hits = loco.search_locomotives(conn, actor, wheel=p["wheel"], lost=lost if p["wheel"] is None else None, category=cat)
        ids = [h["loco_id"] for h in hits]
    out = []
    for lid in ids[:10]:
        l = loco.get_locomotive(conn, actor, lid)
        if not l["facts"]:
            continue
        out.append({"source": "subject", "loco_id": lid, "name": l["name"], "railroad": l["railroad"],
                    "class_name": l["class_name"], "number": l["number"], "wheel_arrangement": l["wheel_arrangement"],
                    "lost": l["lost"], "conflicts": l["conflicts"], "category": l["category"],
                    "facts": [{"fact_id": f["fact_id"], "stale": f["stale"], "fact_type": f["fact_type"], "value": f["value"],
                               "source_url": f["source_url"], "source_archive_id": f["source_archive_id"],
                               "source_note": f["source_note"], "as_of": f["as_of"]} for f in l["facts"]],
                    "related_ids": [d["archive_id"] for d in l["related_drawings"]],
                    "related_nos": [d["drawing_no"] for d in l["related_drawings"] if d["drawing_no"]]})
    return out


def _ask_locomotive(cfg, conn, actor, q, p, tr, answerer):
    p = dict(p, _q=q)
    evidence = _loco_evidence(conn, actor, p)
    tr.add("tool:locomotives", ids=p["loco_ids"], wheel=p["wheel"], hits=len(evidence))
    if not evidence:
        tr.add("self_check", result="no_evidence")
        return _refuse(conn, actor, q, "no_evidence", "No verified facts match. Unreviewed candidates are "
                       "never used; a curator can verify them in the Lost media tab.", tr, "subject")
    tr.add("retrieve", evidence=[{"source": "subject", "loco_id": e["loco_id"]} for e in evidence])
    answerer = answerer or TemplateAnswerer()
    draft = answerer.compose(q, "subject", evidence)
    tr.add("answer", writer=type(answerer).__name__, chars=len(draft))
    notices: list[str] = []
    problems = self_check(cfg, conn, draft, evidence)
    if problems:
        tr.add("self_check", result="FAILED", problems=problems)
        notices.append("The drafted answer failed the evidence check and was replaced by the template answer.")
        draft = TemplateAnswerer().compose(q, "subject", evidence)
        problems2 = self_check(cfg, conn, draft, evidence)
        if problems2:
            tr.add("self_check", result="FAILED_AGAIN", problems=problems2)
            return _refuse(conn, actor, q, "refused", "The evidence for this answer is no longer verified.", tr, "subject")
    tr.add("self_check", result="passed" if not problems else "passed_after_fallback")
    conf = 0.95 if not problems else 0.76
    audit.log(conn, actor.name, actor.role, "ask", "question", None,
              {"question": q, "status": "answered", "intent": "subject", "evidence": len(evidence),
               "self_check": "fallback" if problems else "passed"}, prompt_version=PROMPT_VERSION)
    conn.commit()
    return {"status": "answered", "answer": draft, "confidence": conf, "intent": "subject", "evidence": evidence,
            "notices": notices, "trace": tr.steps}


def self_check(cfg: Config, conn, answer: str, evidence: list[dict]) -> list[str]:
    problems: list[str] = []
    ids = {e["archive_id"] for e in evidence if e.get("archive_id")}
    ids |= {i for e in evidence for i in e.get("referenced_by", [])} | {e["other_id"] for e in evidence if e.get("other_id")}
    nums: set[str] = set()
    for e in evidence:
        for key in ("drawing_no",):
            if e.get(key):
                p = rules.parse_drawing_no(cfg, e[key])
                nums |= {e[key], p["base"] if p else e[key]}
        for m in DRAWING_NO.findall(e.get("text", "")):
            p = rules.parse_drawing_no(cfg, m)
            if p:
                nums |= {p["full"], p["base"]}
    locs = [e for e in evidence if e["source"] == "subject"]
    for e in locs:
        ids |= set(e["related_ids"])
        nums |= {n for n in e["related_nos"]}
        for n in e["related_nos"]:
            p = rules.parse_drawing_no(cfg, n)
            if p:
                nums |= {p["full"], p["base"]}
        for f in e["facts"]:
            row = conn.execute("SELECT status, superseded_by FROM loco_facts WHERE fact_id=?", (f["fact_id"],)).fetchone()
            if not row or row["superseded_by"] is not None or row["status"] not in ("verified", "corrected"):
                problems.append(f"locomotive fact {f['fact_id']} is no longer verified")
    if locs:
        blob = " ".join(f"{e['name']} {e['railroad']} {e['number']} {e['class_name']} " +
                        " ".join(f["value"] for f in e["facts"]) for e in locs)
        allowed_w = set(WHYTE_TOKEN.findall(blob))
        for tok in set(WHYTE_TOKEN.findall(answer)):
            if tok not in allowed_w:
                problems.append(f"answer mentions wheel arrangement {tok}, which is not in the evidence")
        for yr in set(YEAR.findall(answer)):
            if yr not in blob and not any(yr in (f["as_of"] or "") for e in locs for f in e["facts"]):
                problems.append(f"answer mentions year {yr}, which is not in the evidence")
    for tok in set(ARCHIVE_ID.findall(answer)):
        if tok not in ids:
            problems.append(f"answer mentions {tok}, which is not in the evidence")
    for tok in set(DRAWING_NO.findall(answer)):
        if tok.upper().startswith("RA-"):
            continue
        p = rules.parse_drawing_no(cfg, tok)
        if not p or (p["full"] not in nums and p["base"] not in nums):
            problems.append(f"answer mentions drawing {tok}, which is not in the evidence")
    if re.search(r"\b(is|are)\s+(safe|approved|certified|fit for)\b|\bapproved for use\b", answer, re.I):
        problems.append("answer makes an engineering-approval claim")
    for e in evidence:
        if e["source"] != "catalogue":
            continue
        row = conn.execute("SELECT state, locked FROM items WHERE archive_id=?", (e["archive_id"],)).fetchone()
        if not row or row["locked"] or row["state"] not in SEARCHABLE_STATES:
            problems.append(f"{e['archive_id']} is not a verified, unlocked record")
    return problems


def _residual(question: str, p: dict) -> list[str]:
    """Content words left after removing the entities already handled by the structured filter."""
    drop = set(_tokens(" ".join([*p["classes"], (p["assembly"] or "").replace("_", " "), *p["drawing_nos"]])))
    for phrase, val in SYNONYMS.items():
        if val == p["assembly"]:
            drop |= set(_tokens(phrase))
    drop |= {"hold", "held", "holding", "have", "list", "show", "find", "get", "need", "want", "locomotive", "locomotives"}
    return [t for t in _tokens(question) if t not in drop and not t.endswith("?")]


def _catalogue_text(idx: "Index", archive_id: str) -> str:
    for d in idx.docs:
        if d["source"] == "catalogue" and d["archive_id"] == archive_id:
            return d["text"]
    return ""


def _key(d: dict) -> dict:
    return {k: d[k] for k in ("source", "archive_id", "drawing_no", "file", "para", "loco_id") if k in d and d[k] is not None}


def _from_search(r: dict) -> dict:
    cites = {c["field"]: c for c in r["citations"]}
    return {"source": "catalogue", "archive_id": r["archive_id"], "drawing_no": r.get("drawing_no"),
            "title": r.get("title"), "revision": r.get("revision"), "locomotive_class": r.get("locomotive_class"),
            "assembly": r.get("assembly"), "region": (cites.get("drawing_no") or {}).get("region")}


def _from_doc(d: dict) -> dict:
    e = dict(d)
    if d["source"] == "catalogue":
        e.pop("text", None)      # keep catalogue evidence slim; the fields are already listed
    return e
