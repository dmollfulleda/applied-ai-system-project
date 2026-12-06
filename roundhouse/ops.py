"""Operational helpers: backup (NFR-09) and master restore after a fixity incident (NFR-01)."""
from __future__ import annotations

import os
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from . import audit
from .config import Config
from .errors import Conflict, NotFound
from .preservation import sha256_file


def backup(cfg: Config, conn: sqlite3.Connection) -> Path:
    """Consistent copy of the database plus all masters. Copy the result off-site (see README)."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dest = cfg.backup_dir / stamp
    dest.mkdir(parents=True, exist_ok=False)
    out = sqlite3.connect(str(dest / "roundhouse.db"))
    try:
        conn.backup(out)
    finally:
        out.close()
    shutil.copytree(cfg.masters_dir, dest / "masters")
    audit.log(conn, "system", "Admin", "backup", None, None, {"path": str(dest)})
    conn.commit()
    return dest


def restore_master(cfg: Config, conn: sqlite3.Connection, archive_id: str, backup_path: Path,
                   actor: str = "admin") -> None:
    """Replace a corrupted master with the backup copy, but only if its checksum matches the catalogue."""
    row = conn.execute("SELECT * FROM items WHERE archive_id=?", (archive_id,)).fetchone()
    if not row:
        raise NotFound(f"no item {archive_id}")
    src = Path(backup_path) / "masters" / archive_id / Path(row["master_path"]).name
    if not src.exists() or sha256_file(src) != row["sha256"]:
        raise Conflict("backup copy is missing or does not match the recorded checksum")
    dst = Path(row["master_path"])
    folder = dst.parent
    os.chmod(folder, 0o755)
    if dst.exists():
        os.chmod(dst, 0o644)
        dst.unlink()
    shutil.copy2(src, dst)
    os.chmod(dst, 0o444)
    os.chmod(folder, 0o555)
    conn.execute("UPDATE items SET locked=0 WHERE archive_id=?", (archive_id,))
    audit.log(conn, actor, "Admin", "master_restored", "item", archive_id, {"from": str(backup_path)})
    conn.commit()
