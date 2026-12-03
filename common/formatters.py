"""Shared human-readable formatting helpers."""

from __future__ import annotations

from datetime import datetime, timezone


def format_elapsed(started_iso: str | None, finished_iso: str | None = None) -> str:
    if not started_iso:
        return "—"
    try:
        start = datetime.fromisoformat(started_iso)
        end = datetime.fromisoformat(finished_iso) if finished_iso else datetime.now(timezone.utc)
        secs = max(0, int((end - start).total_seconds()))
        mins, rem = divmod(secs, 60)
        hrs, mins = divmod(mins, 60)
        return f"{hrs}h {mins:02d}m {rem:02d}s" if hrs else f"{mins}m {rem:02d}s"
    except Exception:
        return "—"


def format_mtime(mtime: float) -> str:
    if not mtime:
        return ""
    try:
        return datetime.fromtimestamp(mtime).strftime("%b %d, %H:%M")
    except Exception:
        return ""


def format_size(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024.0 or unit == "TB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024.0
    return f"{num_bytes} B"
