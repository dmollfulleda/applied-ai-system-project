import os
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from helpers import MappedExtractor  # noqa: E402
from roundhouse.app import create_app  # noqa: E402
from roundhouse.config import Config  # noqa: E402
from roundhouse.db import connect  # noqa: E402

HEADERS = {
    "Volunteer": {"X-User": "vera", "X-Role": "Volunteer"},
    "Curator": {"X-User": "cora", "X-Role": "Curator"},
    "Engineer": {"X-User": "enzo", "X-Role": "Engineer"},
    "Viewer": {"X-User": "vic", "X-Role": "Viewer"},
    "Admin": {"X-User": "ada", "X-Role": "Admin"},
}


def _writable(path: Path):
    for root, dirs, files in os.walk(path):
        os.chmod(root, 0o755)
        for f in files:
            os.chmod(os.path.join(root, f), 0o644)


@pytest.fixture
def cfg(tmp_path):
    c = Config(data_dir=tmp_path / "data", retry_backoff=0.0)
    c.ensure_dirs()
    yield c
    _writable(tmp_path)   # masters are read-only by design; let pytest clean up


@pytest.fixture
def extractor():
    return MappedExtractor()


@pytest.fixture
def app(cfg, extractor):
    return create_app(cfg, extractor_factory=lambda: extractor, sleep=lambda s: None)


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def db(cfg, app):
    conn = connect(cfg.db_path)
    yield conn
    conn.close()


class Api:
    """Small wrapper so tests read like the workflow."""

    def __init__(self, client):
        self.c = client

    def req(self, method, path, role="Curator", **kw):
        return getattr(self.c, method)(path, headers=HEADERS[role], **kw)

    def intake(self, png: bytes, name="sheet.png", role="Volunteer", rights_class="public_domain", **over):
        import io
        data = {"file": (io.BytesIO(png), name), "source_holder": "Test Archive", "collection": "Synthetic",
                "accession_no": name, "rights_statement": "synthetic test data", "rights_class": rights_class}
        data.update(over)
        return self.req("post", "/items", role=role, data=data, content_type="multipart/form-data")

    def register(self, png, name="sheet.png", **kw):
        r = self.intake(png, name, **kw)
        assert r.status_code == 201, r.get_json()
        return r.get_json()["archive_id"]

    def extract(self, aid):
        return self.req("post", f"/items/{aid}/extract")

    def item(self, aid):
        return self.req("get", f"/items/{aid}").get_json()

    def accept_all(self, aid, only_names=None):
        """Accept every reviewable field of an item that has a region (what a diligent curator does)."""
        for f in self.item(aid)["fields"]:
            if f["status"] in ("candidate",) and f["region"] and (only_names is None or f["name"] in only_names):
                r = self.req("post", f"/fields/{f['field_id']}/review", json={"action": "accept"})
                assert r.status_code == 200, r.get_json()
        return self.item(aid)


@pytest.fixture
def api(client):
    return Api(client)
