"""Runtime configuration. Everything tunable lives here, not in code paths.

Thresholds come from the Assignment 2 requirements (NFR-05, NFR-09, NFR-12,
FR-02). They are *assumptions until measured*; see docs/VALIDATION.md.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# Rights classes. Only these may be sent to an external model (K1 / NFR-07).
RIGHTS_CLASSES = ("public_domain", "permission_granted", "in_copyright", "restricted")
EXTERNAL_PROCESSING_OK = ("public_domain", "permission_granted")
# Viewer role may not download items in these classes (NFR-07).
VIEWER_DOWNLOAD_BLOCKED = ("in_copyright", "restricted")

# Railroad drawing-number profile (configurable per collection, see 2.3).
DEFAULT_NUMBER_PROFILE = r"^(?P<prefix>[A-Z]{1,3})-(?P<num>\d{3,6})(?:-(?P<rev>[A-Z]))?$"


@dataclass
class Config:
    data_dir: Path = field(default_factory=lambda: Path(os.environ.get("ROUNDHOUSE_DATA", "./var")))
    extractor: str = field(default_factory=lambda: os.environ.get("ROUNDHOUSE_EXTRACTOR", "tesseract"))
    legibility_threshold: float = 0.6      # FR-02
    confidence_threshold: float = 0.80     # NFR-05
    min_ppi: int = 300                     # NFR-12
    max_retries: int = 3                   # NFR-09
    retry_backoff: float = 1.0             # seconds, doubled each retry
    phash_max_distance: int = 10           # duplicate similarity (FR-06)
    number_profile: str = DEFAULT_NUMBER_PROFILE
    date_min_year: int = 1825
    backup_dir: Path | None = None

    def __post_init__(self):
        self.data_dir = Path(self.data_dir).resolve()
        if self.backup_dir is None:
            self.backup_dir = Path(os.environ.get("ROUNDHOUSE_BACKUP", self.data_dir / "backups"))
        self.backup_dir = Path(self.backup_dir)

    @property
    def masters_dir(self) -> Path:
        return self.data_dir / "masters"

    @property
    def derivatives_dir(self) -> Path:
        return self.data_dir / "derivatives"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "roundhouse.db"

    def ensure_dirs(self) -> None:
        for d in (self.data_dir, self.masters_dir, self.derivatives_dir):
            d.mkdir(parents=True, exist_ok=True)
