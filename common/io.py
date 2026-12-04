"""Shared pure-Python I/O, timestamp, and identifier helpers (zero Streamlit imports)."""

from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_SLUG_RE = re.compile(r"[^A-Za-z0-9_-]+")
_SLUG_DOT_RE = re.compile(r"[^A-Za-z0-9._-]+")


def utc_now_iso() -> str:
    """Return the current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


def sanitize_slug(
    value: str,
    *,
    lower: bool = False,
    allow_dot: bool = False,
    fallback: str = "item",
) -> str:
    """Turn a free-form string into a filesystem-safe identifier."""
    text = value.strip()
    if lower:
        text = text.lower()
    pattern = _SLUG_DOT_RE if allow_dot else _SLUG_RE
    strip_chars = "._-" if allow_dot else "_-"
    cleaned = pattern.sub("_", text).strip(strip_chars)
    return cleaned or fallback


def write_text_atomic(path: Path, content: str, *, encoding: str = "utf-8") -> Path:
    """Atomically write text to ``path`` via a unique temp file + ``os.replace``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding=encoding) as handle:
            handle.write(content)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return path


def write_json_atomic(path: Path, data: Any) -> Path:
    """Atomically write JSON to ``path`` via a unique temp file + ``os.replace``."""
    return write_text_atomic(path, json.dumps(data, indent=2) + "\n")
