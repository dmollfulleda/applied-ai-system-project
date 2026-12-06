"""Real OCR through the real API (no scripted extractor). Skipped if tesseract is not installed."""
import shutil

import pytest

from conftest import HEADERS
from helpers import record, sheet_png
from roundhouse.app import create_app
from roundhouse.config import Config

pytestmark = pytest.mark.skipif(not shutil.which("tesseract"), reason="tesseract not installed")


def test_scan_to_verified_record_to_search_with_real_ocr(tmp_path):
    cfg = Config(data_dir=tmp_path / "d", retry_backoff=0.0)
    client = create_app(cfg).test_client()
    from conftest import Api
    api = Api(client)
    aid = api.register(sheet_png("base", 3), "sheet.png")
    r = api.extract(aid)
    assert r.status_code == 200, r.get_json()
    rec = record(3)
    fields = {f["name"]: f for f in api.item(aid)["fields"]}
    assert fields["drawing_no"]["value"] == rec["drawing_no"]
    assert fields["locomotive_class"]["value"] == rec["locomotive_class"]
    assert fields["drawing_no"]["model_id"].startswith("tesseract")
    crop = api.req("get", f"/fields/{fields['drawing_no']['field_id']}/crop")
    assert crop.status_code == 200 and crop.data[:4] == b"\x89PNG"
    assert api.accept_all(aid)["state"] == "VERIFIED"
    hits = api.req("get", f"/search?drawing_no={rec['drawing_no']}").get_json()
    assert [h["archive_id"] for h in hits] == [aid]
    # housekeeping so pytest can delete read-only masters
    import os
    for root, dirs, files in os.walk(tmp_path):
        os.chmod(root, 0o755)
        for f in files:
            os.chmod(os.path.join(root, f), 0o644)
