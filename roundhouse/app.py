"""HTTP API and workbench host (Flask). One thin layer over the modules; no business rules live here.

Identity comes from X-User / X-Role headers: a PROTOTYPE stand-in (see auth.py).
"""
from __future__ import annotations

import io
import json
from pathlib import Path

from flask import Flask, Response, g, jsonify, render_template, request, send_file
from PIL import Image

from . import __version__, audit, catalogue, escalation, exporter, ops, packages, pipeline, review, search
from .auth import ROLES, Actor, require
from .config import Config
from .db import connect, init_db
from .errors import BadRequest, Forbidden, NotFound, RoundhouseError
from .extraction import get_extractor
from . import ask as ask_mod
from . import locomotives as loco
from .preservation import check_fixity


def create_app(cfg: Config | None = None, extractor_factory=None, finding_writer=None, sleep=None,
               ask_answerer=None) -> Flask:
    cfg = cfg or Config()
    cfg.ensure_dirs()
    init_db(cfg.db_path)
    app = Flask(__name__)
    app.config.update(CFG=cfg, EXTRACTOR_FACTORY=extractor_factory or (lambda: get_extractor(cfg)),
                      FINDING_WRITER=finding_writer, ASK_ANSWERER=ask_answerer, MAX_CONTENT_LENGTH=200 * 1024 * 1024)
    if sleep is not None:
        app.config["SLEEP"] = sleep

    def conn():
        if "conn" not in g:
            g.conn = connect(cfg.db_path)
        return g.conn

    @app.teardown_appcontext
    def _close(_exc):
        c = g.pop("conn", None)
        if c is not None:
            c.close()

    def actor() -> Actor:
        name, role = request.headers.get("X-User", "").strip(), request.headers.get("X-Role", "").strip()
        if not name or role not in ROLES:
            raise Forbidden("send X-User and X-Role (one of: " + ", ".join(ROLES) + ")")
        return Actor(name, role)

    @app.errorhandler(RoundhouseError)
    def _domain_error(e: RoundhouseError):
        body = {"error": e.code, "message": e.message}
        body.update(e.extra)
        return jsonify(body), e.status

    @app.errorhandler(404)
    def _nf(_e):
        return jsonify({"error": "NOT_FOUND", "message": "no such route"}), 404

    def flag(name: str) -> bool:
        return request.args.get(name, "").lower() in ("1", "true", "yes")

    # ------------------------------------------------------------- pages / health
    @app.get("/")
    def home():
        return render_template("workbench.html", version=__version__, roles=ROLES)

    @app.get("/health")
    def health():
        return jsonify({"status": "ok", "version": __version__})

    # ---------------------------------------------------------------------- items
    @app.post("/items")
    def post_item():
        a = actor()
        require(a, "intake")
        f = request.files.get("file")
        if f is None:
            raise BadRequest("multipart field 'file' is required")
        form = request.form
        item = pipeline.intake(cfg, conn(), a.name, a.role, f.read(), f.filename or "scan",
                               form.get("source_holder", ""), form.get("collection", ""),
                               form.get("accession_no", ""), form.get("rights_statement", ""),
                               form.get("rights_class", ""), form.get("replaces") or None)
        return jsonify({"archive_id": item["archive_id"], "sha256": item["sha256"], "state": item["state"],
                        "legibility": item["legibility"], "flags": item["flags"]}), 201

    @app.get("/items")
    def get_items():
        a = actor()
        require(a, "search")
        return jsonify(catalogue.list_items(conn(), request.args.get("state")))

    @app.get("/items/<archive_id>")
    def get_item(archive_id):
        a = actor()
        require(a, "queue")
        return jsonify(catalogue.get_item(conn(), archive_id))

    @app.post("/items/<archive_id>/extract")
    def post_extract(archive_id):
        a = actor()
        require(a, "extract")
        kw = {"sleep": app.config["SLEEP"]} if "SLEEP" in app.config else {}
        result = pipeline.run_extraction(cfg, conn(), app.config["EXTRACTOR_FACTORY"](), archive_id, a.name, a.role, **kw)
        code = 200 if result.get("state") != "EXTRACTION_FAILED" else 502
        return jsonify(result), code

    @app.get("/items/<archive_id>/image")
    def get_image(archive_id):
        a = actor()
        row = conn().execute("SELECT derivative_path, rights_class FROM items WHERE archive_id=?", (archive_id,)).fetchone()
        if not row:
            raise NotFound(f"no item {archive_id}")
        search.can_view_image(a, row["rights_class"])
        return send_file(row["derivative_path"], mimetype="image/jpeg")

    @app.get("/fields/<int:field_id>/crop")
    def get_crop(field_id):
        a = actor()
        row = conn().execute(
            "SELECT f.x,f.y,f.w,f.h,i.derivative_path,i.rights_class FROM fields f JOIN items i "
            "ON i.archive_id=f.archive_id WHERE f.field_id=?", (field_id,)).fetchone()
        if not row:
            raise NotFound(f"no field {field_id}")
        search.can_view_image(a, row["rights_class"])
        if row["x"] is None:
            raise NotFound("this field has no source region")
        with Image.open(row["derivative_path"]) as im:
            W, H = im.size
            pad_x, pad_y = 0.02, 0.015
            box = (max(0, int((row["x"] - pad_x) * W)), max(0, int((row["y"] - pad_y) * H)),
                   min(W, int((row["x"] + row["w"] + pad_x) * W)), min(H, int((row["y"] + row["h"] + pad_y) * H)))
            buf = io.BytesIO()
            im.crop(box).save(buf, "PNG")
        buf.seek(0)
        return send_file(buf, mimetype="image/png")

    # --------------------------------------------------------------------- review
    @app.get("/review/queue")
    def get_queue():
        a = actor()
        mc = request.args.get("max_confidence")
        return jsonify(review.review_queue(conn(), a, include_all=flag("all"), flag=request.args.get("flag"),
                                           max_confidence=float(mc) if mc else None))

    @app.post("/fields/<int:field_id>/review")
    def post_review(field_id):
        a = actor()
        b = request.get_json(silent=True) or {}
        return jsonify(review.review_field(cfg, conn(), a, field_id, b.get("action", ""), b.get("new_value"),
                                           b.get("reason"), b.get("region")))

    @app.post("/items/<archive_id>/fields")
    def post_add_field(archive_id):
        a = actor()
        b = request.get_json(silent=True) or {}
        return jsonify(review.add_field(cfg, conn(), a, archive_id, b.get("name", ""), b.get("value", ""),
                                        b.get("region"), b.get("reason", ""))), 201

    @app.post("/items/<archive_id>/reject")
    def post_reject_item(archive_id):
        a = actor()
        b = request.get_json(silent=True) or {}
        return jsonify(review.reject_item(conn(), a, archive_id, b.get("reason", "")))

    @app.post("/relations/<int:rel_id>/review")
    def post_relation_review(rel_id):
        a = actor()
        b = request.get_json(silent=True) or {}
        return jsonify(review.review_relation(cfg, conn(), a, rel_id, bool(b.get("accept")), b.get("reason", "")))

    # ----------------------------------------------------------------- escalation
    @app.post("/escalations")
    def post_escalation():
        a = actor()
        b = request.get_json(silent=True) or {}
        if "field_id" not in b:
            raise BadRequest("field_id is required")
        return jsonify(escalation.escalate(conn(), a, int(b["field_id"]), b.get("question", ""))), 201

    @app.get("/escalations")
    def get_escalations():
        a = actor()
        require(a, "queue")
        return jsonify(escalation.list_escalations(conn(), flag("pending")))

    @app.post("/escalations/<int:esc_id>/decision")
    def post_decision(esc_id):
        a = actor()
        b = request.get_json(silent=True) or {}
        return jsonify(escalation.decide(conn(), a, esc_id, b.get("decision", ""), b.get("engineering_status", "")))

    # --------------------------------------------------------------------- search
    @app.get("/search")
    def get_search():
        a = actor()
        r = request.args
        return jsonify(search.search(cfg, conn(), a, r.get("class"), r.get("assembly"), r.get("component"),
                                     r.get("drawing_no"), r.get("q"), flag("include_candidates")))

    # ------------------------------------------------------------- locomotives
    @app.get("/locomotives")
    def get_locos():
        a = actor()
        lost = request.args.get("lost")
        return jsonify(loco.search_locomotives(conn(), a, request.args.get("q"), request.args.get("wheel"),
                                               None if lost is None else flag("lost"), flag("include_candidates"),
                                               request.args.get("category")))

    @app.post("/locomotives")
    def post_loco():
        a, b = actor(), request.get_json(silent=True) or {}
        return jsonify(loco.add_locomotive(conn(), a, b.get("name"), b.get("railroad"), b.get("class_name"), b.get("number"),
                                         b.get("category") or "locomotive")), 201

    @app.get("/locomotives/<int:lid>")
    def get_loco(lid):
        return jsonify(loco.get_locomotive(conn(), actor(), lid, flag("include_candidates")))

    @app.get("/locomotives/<int:lid>/wheels.svg")
    def get_wheels(lid):
        l = loco.get_locomotive(conn(), actor(), lid, flag("include_candidates"))
        if not l["wheel_svg"]:
            raise NotFound("no wheel arrangement on record")
        return Response(l["wheel_svg"], mimetype="image/svg+xml")

    @app.post("/locomotives/<int:lid>/facts")
    def post_loco_fact(lid):
        a, b = actor(), request.get_json(silent=True) or {}
        return jsonify(loco.add_fact(conn(), a, lid, b.get("fact_type"), b.get("value"), b.get("source_url"),
                                     b.get("source_archive_id"), b.get("as_of", ""), bool(b.get("sensitive")),
                                     b.get("source_note"))), 201

    @app.get("/loco-facts/queue")
    def get_loco_queue():
        return jsonify(loco.contribution_queue(conn(), actor()))

    @app.post("/loco-facts/<int:fid>/review")
    def post_loco_review(fid):
        a, b = actor(), request.get_json(silent=True) or {}
        return jsonify(loco.review_fact(conn(), a, fid, b.get("action", ""), b.get("new_value"), b.get("reason"), b.get("as_of")))

    # ------------------------------------------------------------------------ ask
    @app.post("/ask")
    def post_ask():
        a = actor()
        b = request.get_json(silent=True) or {}
        return jsonify(ask_mod.ask(cfg, conn(), a, b.get("question"), app.config.get("ASK_ANSWERER")))

    # ------------------------------------------------------------------- packages
    @app.post("/packages")
    def post_package():
        a = actor()
        b = request.get_json(silent=True) or {}
        if not b.get("class") or not b.get("assembly"):
            raise BadRequest("class and assembly are required")
        return jsonify(packages.create_package(cfg, conn(), a, b["class"], b["assembly"],
                                               app.config["FINDING_WRITER"])), 201

    @app.get("/packages/<int:pid>")
    def get_package(pid):
        a = actor()
        require(a, "package_read")
        return jsonify(packages.get_package(conn(), pid))

    @app.post("/packages/<int:pid>/release")
    def post_release(pid):
        a = actor()
        return jsonify(packages.release_package(cfg, conn(), a, pid))

    # --------------------------------------------------------------------- wanted
    @app.get("/wanted")
    def get_wanted():
        a = actor()
        require(a, "search")
        rows = [dict(r) for r in conn().execute("SELECT * FROM wanted ORDER BY drawing_no")]
        for r in rows:
            r["referenced_by"] = [x["archive_id"] for x in conn().execute(
                "SELECT DISTINCT archive_id FROM xrefs WHERE base_no=? ORDER BY archive_id", (r["drawing_no"],))]
        return jsonify(rows)

    @app.post("/wanted/<drawing_no>")
    def post_wanted(drawing_no):
        a = actor()
        require(a, "wanted_update")
        b = request.get_json(silent=True) or {}
        row = conn().execute("SELECT * FROM wanted WHERE drawing_no=?", (drawing_no,)).fetchone()
        if not row:
            raise NotFound(f"{drawing_no} is not on the wanted list")
        status = b.get("status", row["status"])
        if status not in ("open", "requested", "received", "not_found"):
            raise BadRequest("invalid status")
        conn().execute("UPDATE wanted SET owner=?, status=? WHERE drawing_no=?", (b.get("owner", row["owner"]), status, drawing_no))
        audit.log(conn(), a.name, a.role, "wanted_update", "wanted", drawing_no, {"owner": b.get("owner"), "status": status})
        conn().commit()
        return jsonify(dict(conn().execute("SELECT * FROM wanted WHERE drawing_no=?", (drawing_no,)).fetchone()))

    # ------------------------------------------------------------- export / admin
    @app.get("/export")
    def get_export():
        a = actor()
        fmt = request.args.get("format", "json")
        if fmt == "csv":
            body = exporter.export_csv(cfg, conn(), a, request.args.get("table", "fields"))
            return Response(body, mimetype="text/csv")
        return jsonify(exporter.export_json(cfg, conn(), a))

    @app.get("/audit")
    def get_audit():
        a = actor()
        require(a, "audit_read")
        return jsonify(audit.read(conn(), int(request.args.get("limit", 500))))

    @app.post("/admin/fixity")
    def post_fixity():
        a = actor()
        require(a, "fixity")
        problems = check_fixity(cfg, conn(), a.name, a.role)
        return jsonify({"mismatches": problems}), (200 if not problems else 409)

    @app.post("/admin/backup")
    def post_backup():
        a = actor()
        require(a, "fixity")
        return jsonify({"path": str(ops.backup(cfg, conn()))}), 201

    return app
