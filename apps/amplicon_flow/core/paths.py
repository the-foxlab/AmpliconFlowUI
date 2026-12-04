"""Configurable workspace paths and run-naming helpers for AmpliconFlow.

Paths default to the standard CVG_Amplicon_Flow layout and can be overridden at
startup via CLI arguments (after `--` in `streamlit run`), environment variables
(`CVG_*`), or a YAML file (`--project-config` / `CVG_PROJECT_CONFIG`).
"""

from __future__ import annotations

import argparse
import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

import yaml

from WorkflowHub.common.io import sanitize_slug, write_json_atomic

AMPLICON_FLOW_DIR = Path(__file__).resolve().parents[1]
UI_DIR = Path(__file__).resolve().parents[3]
DEFAULT_WORKSPACE_ROOT = Path(__file__).resolve().parents[4]

VALID_SAMPLE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
RUN_ID_SUFFIX_RE = re.compile(r"__\d{8}_\d{6}(?:_\d+)?$")

# (field_name, cli_flag, env_var, yaml_key)
_PATH_OPTION_SPECS: tuple[tuple[str, str, str, str], ...] = (
    ("snakefile", "--snakefile", "CVG_SNAKEFILE", "snakefile"),
    ("workflow_config", "--workflow-config", "CVG_WORKFLOW_CONFIG", "workflow_config"),
    ("input_dir", "--input-dir", "CVG_INPUT_DIR", "input_dir"),
    ("fastq_dir", "--fastq-dir", "CVG_FASTQ_DIR", "fastq_dir"),
    ("ref_dir", "--ref-dir", "CVG_REF_DIR", "ref_dir"),
    ("bed_dir", "--bed-dir", "CVG_BED_DIR", "bed_dir"),
    ("respro_dir", "--respro-dir", "CVG_RESPRO_DIR", "respro_dir"),
    ("sample_sheets_dir", "--sample-sheets-dir", "CVG_SAMPLE_SHEETS_DIR", "sample_sheets_dir"),
    ("config_file", "--config-file", "CVG_CONFIG_FILE", "config_file"),
    ("results_dir", "--results-dir", "CVG_RESULTS_DIR", "results_dir"),
)

__all__ = [
    "AMPLICON_FLOW_DIR",
    "DEFAULT_WORKSPACE_ROOT",
    "ProjectPaths",
    "RUN_ID_SUFFIX_RE",
    "UI_DIR",
    "VALID_SAMPLE_NAME_RE",
    "build_project_paths",
    "configure_paths",
    "display_run_name",
    "get_paths",
    "make_run_id",
    "sanitize_run_name",
    "write_json_atomic",
]


@dataclass(frozen=True)
class ProjectPaths:
    """Resolved filesystem paths for the pipeline and UI workspace."""

    workspace_root: Path
    snakefile: Path
    workflow_config: Path
    input_dir: Path
    fastq_dir: Path
    ref_dir: Path
    bed_dir: Path
    respro_dir: Path
    sample_sheets_dir: Path
    config_file: Path
    results_dir: Path
    ui_static_link: Path
    ui_runs_dir: Path
    max_cores: int = 45
    snakemake_conda_env: str = "cvg_amp_flow_base"

    def display_rel(self, path: Path) -> str:
        """Return path relative to workspace_root when inside it, else absolute."""
        try:
            return str(path.resolve().relative_to(self.workspace_root.resolve()))
        except ValueError:
            return str(path)


def _resolve_opt(value: str | Path | None, base: Path, default: Path) -> Path:
    if value is None or str(value).strip() == "":
        return default
    p = Path(str(value)).expanduser()
    return p if p.is_absolute() else base / p


def build_project_paths(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] | None = None,
) -> ProjectPaths:
    """Build ProjectPaths from CLI args > env vars > project YAML > defaults."""
    environ = os.environ if env is None else env

    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--project-config", default=None)
    parser.add_argument("--workspace-root", default=None)
    for _, flag, _, _ in _PATH_OPTION_SPECS:
        parser.add_argument(flag, default=None)
    parser.add_argument("--max-cores", type=int, default=None)
    parser.add_argument("--snakemake-env", default=None)

    args, _ = parser.parse_known_args(list(argv) if argv is not None else [])

    yaml_cfg: dict[str, Any] = {}
    project_cfg_path = args.project_config or environ.get("CVG_PROJECT_CONFIG")
    if project_cfg_path:
        cfg_file = Path(project_cfg_path).expanduser()
        if cfg_file.is_file():
            yaml_cfg = yaml.safe_load(cfg_file.read_text(encoding="utf-8")) or {}

    def _pick(cli_val: Any, env_key: str, yaml_key: str) -> Any:
        for candidate in (cli_val, environ.get(env_key), yaml_cfg.get(yaml_key)):
            if candidate is not None and str(candidate).strip() != "":
                return candidate
        return None

    workspace_root = _resolve_opt(
        _pick(args.workspace_root, "CVG_WORKSPACE_ROOT", "workspace_root"),
        Path.cwd(),
        DEFAULT_WORKSPACE_ROOT,
    ).resolve()

    raw_opts = {
        name: _pick(getattr(args, name), env_key, yaml_key)
        for name, _, env_key, yaml_key in _PATH_OPTION_SPECS
    }

    snakefile = _resolve_opt(
        raw_opts["snakefile"],
        workspace_root,
        workspace_root / "pipelines" / "CVG_Amplicon_Flow" / "Snakefile",
    )
    input_dir = _resolve_opt(raw_opts["input_dir"], workspace_root, workspace_root / "input")

    defaults: dict[str, Path] = {
        "workflow_config": snakefile.parent / "config.yaml",
        "fastq_dir": input_dir / "fastq",
        "ref_dir": input_dir / "reference",
        "bed_dir": input_dir / "bed",
        "respro_dir": input_dir / "respro_db",
        "sample_sheets_dir": input_dir / "sample_sheets" / "amplicon_flow",
        "config_file": input_dir / "configs" / "amplicon_flow" / "config.yaml",
        "results_dir": workspace_root / "results" / "amplicon_flow",
    }
    resolved = {
        key: _resolve_opt(raw_opts[key], workspace_root, default_path)
        for key, default_path in defaults.items()
    }

    raw_max_cores = _pick(args.max_cores, "CVG_MAX_CORES", "max_cores")
    try:
        max_cores = max(1, int(raw_max_cores)) if raw_max_cores is not None else 45
    except (TypeError, ValueError):
        max_cores = 45

    raw_snakemake_env = _pick(args.snakemake_env, "CVG_SNAKEMAKE_ENV", "snakemake_conda_env")
    snakemake_conda_env = (
        str(raw_snakemake_env).strip() if raw_snakemake_env is not None else "cvg_amp_flow_base"
    )

    return ProjectPaths(
        workspace_root=workspace_root,
        snakefile=snakefile,
        input_dir=input_dir,
        ui_static_link=UI_DIR / "static",
        ui_runs_dir=UI_DIR / ".runs",
        max_cores=max_cores,
        snakemake_conda_env=snakemake_conda_env,
        **resolved,
    )


_ACTIVE_PATHS: ProjectPaths = build_project_paths()


def configure_paths(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] | None = None,
) -> ProjectPaths:
    """Configure global active ProjectPaths at app startup."""
    global _ACTIVE_PATHS
    _ACTIVE_PATHS = build_project_paths(argv=argv, env=env)
    return _ACTIVE_PATHS


def get_paths() -> ProjectPaths:
    """Return the active ProjectPaths."""
    return _ACTIVE_PATHS


def sanitize_run_name(name: str) -> str:
    """Sanitize a run name for safe directory and file naming."""
    return sanitize_slug(
        name,
        lower=False,
        allow_dot=True,
        fallback=f"run_{datetime.now().strftime('%Y%m%d_%H%M%S')}",
    )


def display_run_name(folder_or_id: str) -> str:
    """Strip the internal appended run ID suffix for clean UI display."""
    cleaned = RUN_ID_SUFFIX_RE.sub("", folder_or_id.strip())
    return cleaned or folder_or_id


def make_run_id(
    base_name: str,
    results_root: Path | None = None,
    ui_runs_dir: Path | None = None,
) -> str:
    """Generate a unique run ID (<base_name>__YYYYMMDD_HHMMSS) shared by results and .runs."""
    p = get_paths()
    res_dir = results_root or p.results_dir
    runs_dir = ui_runs_dir or p.ui_runs_dir
    base = sanitize_run_name(display_run_name(base_name))
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    candidate = f"{base}__{stamp}"
    counter = 1
    while (res_dir / candidate).exists() or (runs_dir / candidate).exists():
        candidate = f"{base}__{stamp}_{counter}"
        counter += 1
    return candidate
