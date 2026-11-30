"""Workspace paths, naming helpers, and atomic JSON helpers."""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent.parent
SNAKEFILE_REL = Path("pipelines/CVG_Amplicon_Flow/Snakefile")
CONFIG_REL = Path("input/configs/amplicon_flow/config.yaml")
INPUT_DIR = WORKSPACE_ROOT / "input"
FASTQ_ROOT = INPUT_DIR / "fastq"
REF_DIR = INPUT_DIR / "reference"
BED_DIR = INPUT_DIR / "bed"
RESPRO_DIR = INPUT_DIR / "respro_db"
SAMPLE_SHEETS_DIR = INPUT_DIR / "sample_sheets" / "amplicon_flow"
RESULTS_ROOT = WORKSPACE_ROOT / "results" / "amplicon_flow"
UI_STATIC_LINK = WORKSPACE_ROOT / "workflow_ui" / "static"
UI_RUNS_DIR = WORKSPACE_ROOT / "workflow_ui" / ".runs"

VALID_RUN_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
VALID_SAMPLE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
RUN_ID_SUFFIX_RE = re.compile(r"__\d{8}_\d{6}(?:_\d+)?$")


def sanitize_run_name(name: str) -> str:
    """Sanitize a run name for safe directory and file naming."""
    cleaned = VALID_RUN_NAME_RE.sub("_", name.strip()).strip("._-")
    return cleaned or f"run_{datetime.now().strftime('%Y%m%d_%H%M%S')}"


def display_run_name(folder_or_id: str) -> str:
    """Strip the internal appended run ID suffix for clean UI display."""
    cleaned = RUN_ID_SUFFIX_RE.sub("", folder_or_id.strip())
    return cleaned or folder_or_id


def make_run_id(
    base_name: str,
    results_root: Path = RESULTS_ROOT,
    ui_runs_dir: Path = UI_RUNS_DIR,
) -> str:
    """Generate a unique run ID (<base_name>__YYYYMMDD_HHMMSS) shared by results and .runs."""
    base = sanitize_run_name(display_run_name(base_name))
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    candidate = f"{base}__{stamp}"
    counter = 1
    while (results_root / candidate).exists() or (ui_runs_dir / candidate).exists():
        candidate = f"{base}__{stamp}_{counter}"
        counter += 1
    return candidate


def write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    """Write JSON atomically via temp file + rename in the same directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp_path.replace(path)
