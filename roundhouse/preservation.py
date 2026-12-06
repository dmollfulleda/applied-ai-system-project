"""C2 Preservation Store: write-once masters with SHA-256 fixity (FR-01, NFR-01).

The master is written exactly once ("xb" mode refuses to overwrite) and then
made read-only. Nothing else in the code base opens a master for writing; only
C3 reads it (to build a derivative).
"""
from __future__ import annotations

import hashlib
import os
import re
import sqlite3
from pathlib import Path

from .config import Config
from . import audit


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_name(name: str) -> str:
    name = os.path.basename(name or "scan")
    name = re.sub(r"[^A-Za-z0-9._-]", "_", name)
    return name[:120] or "scan"


def store_master(cfg: Config, archive_id: str, data: bytes, filename: str) -> tuple[Path, str]:
    """Write the master once. Returns (path, sha256). Raises FileExistsError on reuse."""
    folder = cfg.masters_dir / archive_id
    folder.mkdir(parents=True, exist_ok=False)
    path = folder / safe_name(filename)
    with open(path, "xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(path, 0o444)
    try:
        os.chmod(folder, 0o555)  # best effort; root and some filesystems ignore this
    except OSError:
        pass
    return path, sha256_file(path)


def check_fixity(cfg: Config, conn: sqlite3.Connection, actor: str = "system",
                 role: str = "Admin") -> list[dict]:
    """Recompute every checksum. Mismatches lock the item and are logged (NFR-01)."""
    problems = []
    for row in conn.execute("SELECT archive_id, sha256, master_path, locked FROM items").fetchall():
        p = Path(row["master_path"])
        try:
            actual = sha256_file(p)
        except OSError as e:
            actual = f"UNREADABLE: {e}"
        if actual != row["sha256"]:
            problems.append({"archive_id": row["archive_id"], "expected": row["sha256"], "actual": actual})
            if not row["locked"]:
                conn.execute("UPDATE items SET locked = 1 WHERE archive_id = ?", (row["archive_id"],))
            audit.log(conn, actor, role, "fixity_mismatch", "item", row["archive_id"],
                      {"expected": row["sha256"], "actual": actual})
    audit.log(conn, actor, role, "fixity_check", None, None,
              {"mismatches": len(problems)})
    conn.commit()
    return problems
