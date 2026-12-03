"""Configurable workspace paths, naming helpers, and atomic JSON helpers.

Paths default to the standard CVG_Amplicon_Flow layout and can be overridden at
startup via CLI arguments (after `--` in `streamlit run`), environment variables
(`CVG_*`), or a YAML file (`--project-config` / `CVG_PROJECT_CONFIG`).
"""

from __future__ import annotations

import argparse
import json
import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

AMPLICON_FLOW_DIR = Path(__file__).resolve().parents[1]
UI_DIR = Path(__file__).resolve().parents[3]
DEFAULT_WORKSPACE_ROOT = Path(__file__).resolve().parents[4]

VALID_RUN_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
VALID_SAMPLE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
RUN_ID_SUFFIX_RE = re.compile(r"__\d{8}_\d{6}(?:_\d+)?$")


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
    if not p.is_absolute():
        p = base / p
    return p


def build_project_paths(
    argv: Sequence[str] | None = None,
    env: dict[str, str] | None = None,
) -> ProjectPaths:
    """Build ProjectPaths from CLI args > env vars > project YAML > defaults."""
    environ = os.environ if env is None else env

    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--project-config", default=None)
    parser.add_argument("--workspace-root", default=None)
    parser.add_argument("--snakefile", default=None)
    parser.add_argument("--workflow-config", default=None)
    parser.add_argument("--input-dir", default=None)
    parser.add_argument("--fastq-dir", default=None)
    parser.add_argument("--ref-dir", default=None)
    parser.add_argument("--bed-dir", default=None)
    parser.add_argument("--respro-dir", default=None)
    parser.add_argument("--sample-sheets-dir", default=None)
    parser.add_argument("--config-file", default=None)
    parser.add_argument("--results-dir", default=None)
    parser.add_argument("--max-cores", type=int, default=None)
    parser.add_argument("--snakemake-env", default=None)

    args, _ = parser.parse_known_args(list(argv) if argv is not None else [])

    # Optional YAML project file (lowest override priority, above built-in defaults).
    yaml_cfg: dict[str, Any] = {}
    project_cfg_path = args.project_config or environ.get("CVG_PROJECT_CONFIG")
    if project_cfg_path:
        cfg_file = Path(project_cfg_path).expanduser()
        if cfg_file.is_file():
            import yaml

            yaml_cfg = yaml.safe_load(cfg_file.read_text(encoding="utf-8")) or {}

    def _pick(cli_val: Any, env_key: str, yaml_key: str) -> Any:
        if cli_val is not None and str(cli_val).strip() != "":
            return cli_val
        env_val = environ.get(env_key)
        if env_val is not None and env_val.strip() != "":
            return env_val
        y_val = yaml_cfg.get(yaml_key)
        if y_val is not None and str(y_val).strip() != "":
            return y_val
        return None

    workspace_root = _resolve_opt(
        _pick(args.workspace_root, "CVG_WORKSPACE_ROOT", "workspace_root"),
        Path.cwd(),
        DEFAULT_WORKSPACE_ROOT,
    ).resolve()

    snakefile = _resolve_opt(
        _pick(args.snakefile, "CVG_SNAKEFILE", "snakefile"),
        workspace_root,
        workspace_root / "pipelines" / "CVG_Amplicon_Flow" / "Snakefile",
    )

    workflow_config = _resolve_opt(
        _pick(args.workflow_config, "CVG_WORKFLOW_CONFIG", "workflow_config"),
        workspace_root,
        snakefile.parent / "config.yaml",
    )

    input_dir = _resolve_opt(
        _pick(args.input_dir, "CVG_INPUT_DIR", "input_dir"),
        workspace_root,
        workspace_root / "input",
    )

    fastq_dir = _resolve_opt(
        _pick(args.fastq_dir, "CVG_FASTQ_DIR", "fastq_dir"),
        workspace_root,
        input_dir / "fastq",
    )

    ref_dir = _resolve_opt(
        _pick(args.ref_dir, "CVG_REF_DIR", "ref_dir"),
        workspace_root,
        input_dir / "reference",
    )

    bed_dir = _resolve_opt(
        _pick(args.bed_dir, "CVG_BED_DIR", "bed_dir"),
        workspace_root,
        input_dir / "bed",
    )

    respro_dir = _resolve_opt(
        _pick(args.respro_dir, "CVG_RESPRO_DIR", "respro_dir"),
        workspace_root,
        input_dir / "respro_db",
    )

    sample_sheets_dir = _resolve_opt(
        _pick(args.sample_sheets_dir, "CVG_SAMPLE_SHEETS_DIR", "sample_sheets_dir"),
        workspace_root,
        input_dir / "sample_sheets" / "amplicon_flow",
    )

    config_file = _resolve_opt(
        _pick(args.config_file, "CVG_CONFIG_FILE", "config_file"),
        workspace_root,
        input_dir / "configs" / "amplicon_flow" / "config.yaml",
    )

    results_dir = _resolve_opt(
        _pick(args.results_dir, "CVG_RESULTS_DIR", "results_dir"),
        workspace_root,
        workspace_root / "results" / "amplicon_flow",
    )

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
        workflow_config=workflow_config,
        input_dir=input_dir,
        fastq_dir=fastq_dir,
        ref_dir=ref_dir,
        bed_dir=bed_dir,
        respro_dir=respro_dir,
        sample_sheets_dir=sample_sheets_dir,
        config_file=config_file,
        results_dir=results_dir,
        ui_static_link=UI_DIR / "static",
        ui_runs_dir=UI_DIR / ".runs",
        max_cores=max_cores,
        snakemake_conda_env=snakemake_conda_env,
    )


_ACTIVE_PATHS: ProjectPaths = build_project_paths()


def configure_paths(
    argv: Sequence[str] | None = None,
    env: dict[str, str] | None = None,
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
    cleaned = VALID_RUN_NAME_RE.sub("_", name.strip()).strip("._-")
    return cleaned or f"run_{datetime.now().strftime('%Y%m%d_%H%M%S')}"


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


def write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    """Write JSON atomically via temp file + rename in the same directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp_path.replace(path)
