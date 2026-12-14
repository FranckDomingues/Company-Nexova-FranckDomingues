"""Uploaded incident CSVs waiting for the worker (ticket DEV-55).

The queue message carries only the upload_id (32 hex chars). The file itself sits in INCIDENT_UPLOAD_DIR, a
directory shared by the API and the worker (a Compose volume), and the worker deletes it once analysed.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from uuid import uuid4

DEFAULT_UPLOAD_DIR = Path(__file__).resolve().parents[1] / "data" / "uploads"
_UPLOAD_ID = re.compile(r"^[0-9a-f]{32}$")


def upload_dir() -> Path:
    directory = Path(os.getenv("INCIDENT_UPLOAD_DIR") or DEFAULT_UPLOAD_DIR)
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def new_upload_id() -> str:
    return uuid4().hex


def upload_path(upload_id: str) -> Path:
    """Path of an upload. Only well-formed ids map to a file, so a message can never point outside the dir."""
    if not _UPLOAD_ID.match(upload_id or ""):
        raise ValueError("invalid upload_id")
    return upload_dir() / f"{upload_id}.csv"
