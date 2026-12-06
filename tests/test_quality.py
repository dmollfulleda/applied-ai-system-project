"""FR-02, NFR-12: legibility score and rescan routing."""
from helpers import sheet_png


def test_poor_scans_are_flagged_for_rescan(api):
    """10 deliberately poor scans: at least 9 score < 0.6 and become RESCAN_NEEDED."""
    flagged = 0
    for i in range(10):
        r = api.intake(sheet_png("poor", i), f"poor{i}.png")
        assert r.status_code == 201
        body = r.get_json()
        if body["state"] == "RESCAN_NEEDED" and body["legibility"] < 0.6:
            flagged += 1
    assert flagged >= 9


def test_good_scans_pass_and_low_ppi_is_flagged(api):
    for i in range(3):
        body = api.intake(sheet_png("base", i), f"good{i}.png").get_json()
        assert body["state"] == "PREPARED" and body["legibility"] >= 0.6
    low = api.intake(sheet_png("poor", 0), "low.png").get_json()
    assert "low_ppi" in low["flags"]                    # 100 ppi is under the 300 ppi minimum (NFR-12)


def test_rescan_is_registered_as_a_new_version_of_the_same_item(api, db):
    bad = api.register(sheet_png("poor", 1), "poor.png")
    good = api.register(sheet_png("base", 1), "rescan.png", replaces=bad)
    rel = db.execute("SELECT * FROM relations WHERE from_id=? AND to_id=?", (good, bad)).fetchone()
    assert rel["type"] == "supersedes" and rel["status"] == "candidate"
    assert api.req("post", f"/items/{bad}/extract", role="Curator").status_code == 409   # a bad scan cannot be extracted


def test_lossy_master_is_accepted_but_flagged(api):
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.open(io.BytesIO(sheet_png("base", 0))).save(buf, "JPEG", dpi=(300, 300))
    body = api.intake(buf.getvalue(), "scan.jpg").get_json()
    assert "lossy_master" in body["flags"]
