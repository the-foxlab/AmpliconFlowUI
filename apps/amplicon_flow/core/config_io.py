"""Dynamic workflow config.yaml schema parsing, diffing, and comment-preserving I/O."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from WorkflowHub.apps.amplicon_flow.core.paths import get_paths

PATH_KEYS = {"sample_sheet", "res_dir"}
_KEY_LINE_RE = re.compile(r"^([A-Za-z0-9_.-]+)\s*:\s*(.*)$")


@dataclass(frozen=True)
class ConfigFieldSpec:
    """Metadata for a single parameter parsed from the workflow's config.yaml."""

    key: str
    default: Any
    help_text: str


@dataclass(frozen=True)
class ConfigSectionSpec:
    """A logical section of parameters parsed from comment headers in workflow config.yaml."""

    title: str
    fields: list[ConfigFieldSpec]


def read_config_yaml(config_path: Path | None = None) -> dict[str, Any]:
    """Read top-level key-value pairs from a YAML file."""
    import yaml

    path = config_path or get_paths().config_file
    if not path.is_file():
        return {}
    with path.open("r", encoding="utf-8") as handle:
        return yaml.safe_load(handle) or {}


def _extract_inline_comment(value_and_comment: str) -> str:
    """Extract a trailing `# comment` outside quoted strings or brackets."""
    in_single = False
    in_double = False
    depth = 0
    for idx, ch in enumerate(value_and_comment):
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif not in_single and not in_double:
            if ch in "[{":
                depth += 1
            elif ch in "]}" and depth > 0:
                depth -= 1
            elif ch == "#" and depth == 0:
                return value_and_comment[idx + 1 :].strip()
    return ""


def parse_workflow_config_schema(
    workflow_config_path: Path | None = None,
) -> tuple[list[ConfigSectionSpec], dict[str, Any]]:
    """Dynamically parse sections, defaults, and inline help from the workflow's config.yaml.

    Falls back to the active config file if the workflow's base config.yaml does not exist.
    Returns (sections, defaults_dict).
    """
    paths = get_paths()
    template_path = workflow_config_path or paths.workflow_config
    if not template_path.is_file():
        template_path = paths.config_file
    if not template_path.is_file():
        return [], {}

    defaults = read_config_yaml(template_path)
    raw_lines = template_path.read_text(encoding="utf-8").splitlines()

    sections: list[ConfigSectionSpec] = []
    current_title: str | None = None
    current_fields: list[ConfigFieldSpec] = []
    pending_comments: list[str] = []
    seen_keys: set[str] = set()

    def _flush_section() -> None:
        nonlocal current_fields
        if current_fields:
            title = current_title or "General parameters"
            sections.append(ConfigSectionSpec(title=title, fields=current_fields))
            current_fields = []

    for line in raw_lines:
        stripped = line.strip()
        if not stripped:
            pending_comments = []
            continue
        if stripped.startswith("#"):
            text = stripped.lstrip("#").strip()
            if text:
                pending_comments.append(text)
            continue

        match = _KEY_LINE_RE.match(line)
        if not match:
            pending_comments = []
            continue

        key = match.group(1)
        rest = match.group(2)
        if key in PATH_KEYS:
            pending_comments = []
            continue

        if pending_comments:
            new_title = pending_comments[-1]
            if new_title != current_title:
                _flush_section()
                current_title = new_title
            pending_comments = []

        if key in seen_keys:
            continue
        seen_keys.add(key)

        inline_help = _extract_inline_comment(rest)
        current_fields.append(
            ConfigFieldSpec(
                key=key,
                default=defaults.get(key),
                help_text=inline_help,
            )
        )

    _flush_section()
    return sections, defaults


def diff_configs(
    workflow_defaults: dict[str, Any],
    active_config: dict[str, Any],
) -> dict[str, Any]:
    """Compare active config.yaml against the workflow's base config.yaml.

    Ignores runtime path keys (`sample_sheet`, `res_dir`).
    Returns dict with keys: `modified`, `missing_in_active`, `only_in_active`.
    """
    modified: dict[str, dict[str, Any]] = {}
    missing_in_active: dict[str, Any] = {}
    only_in_active: dict[str, Any] = {}

    for key, default_val in workflow_defaults.items():
        if key in PATH_KEYS:
            continue
        if key not in active_config:
            missing_in_active[key] = default_val
        elif active_config[key] != default_val:
            modified[key] = {"default": default_val, "active": active_config[key]}

    for key, active_val in active_config.items():
        if key in PATH_KEYS:
            continue
        if key not in workflow_defaults:
            only_in_active[key] = active_val

    return {
        "modified": modified,
        "missing_in_active": missing_in_active,
        "only_in_active": only_in_active,
    }


def _format_yaml_value(val: Any) -> str:
    if isinstance(val, bool):
        return "True" if val else "False"
    if isinstance(val, (int, float)):
        return str(val)
    if isinstance(val, list):
        return json.dumps(val)
    text = str(val)
    needs_quote = (
        text == ""
        or text.lower() in {"true", "false", "null", "none", "yes", "no"}
        or bool(re.fullmatch(r"[+-]?\d+(?:\.\d+)?", text))
        or any(ch in text for ch in (":", "#", "{", "}", "[", "]", "\n", " "))
    )
    if needs_quote:
        escaped = text.replace('"', '\\"')
        return f'"{escaped}"'
    return text


def update_config_yaml_in_place(
    updates: dict[str, Any],
    config_path: Path | None = None,
    remove_keys: set[str] | None = None,
) -> None:
    """Atomically update top-level keys in config.yaml while preserving comments and layout."""
    target = config_path or get_paths().config_file
    if not target.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        wf_cfg = get_paths().workflow_config
        if wf_cfg.is_file():
            target.write_text(wf_cfg.read_text(encoding="utf-8"), encoding="utf-8")
        else:
            target.write_text("", encoding="utf-8")

    lines = target.read_text(encoding="utf-8").splitlines(keepends=True)
    remaining = dict(updates)
    to_remove = set(remove_keys or set())
    new_lines: list[str] = []

    for line in lines:
        stripped = line.lstrip()
        if not stripped or stripped.startswith("#"):
            new_lines.append(line)
            continue

        key_match = _KEY_LINE_RE.match(line)
        key_name = key_match.group(1) if key_match else None

        if key_name and key_name in to_remove and key_name not in remaining:
            continue

        if key_name and key_name in remaining:
            comment = ""
            inline = _extract_inline_comment(key_match.group(2) if key_match else "")
            if inline:
                comment = f" # {inline}"
            val_str = _format_yaml_value(remaining.pop(key_name))
            eol = "\n" if line.endswith("\n") else ""
            new_lines.append(f"{key_name}: {val_str}{comment}{eol}")
        else:
            new_lines.append(line)

    for key, val in remaining.items():
        if new_lines and not new_lines[-1].endswith("\n"):
            new_lines[-1] += "\n"
        new_lines.append(f"{key}: {_format_yaml_value(val)}\n")

    tmp_path = target.with_suffix(".yaml.tmp")
    tmp_path.write_text("".join(new_lines), encoding="utf-8")
    tmp_path.replace(target)


def sync_config_with_workflow_defaults(
    config_path: Path | None = None,
    workflow_config_path: Path | None = None,
    reset_all: bool = False,
    prune_removed: bool = False,
) -> dict[str, int]:
    """Sync active config.yaml with workflow defaults while preserving sample_sheet and res_dir."""
    paths = get_paths()
    target = config_path or paths.config_file
    wf_path = workflow_config_path or paths.workflow_config
    if not wf_path.is_file():
        return {"updated": 0, "removed": 0}

    active = read_config_yaml(target)
    wf_defaults = read_config_yaml(wf_path)
    diff = diff_configs(wf_defaults, active)

    updates: dict[str, Any] = {}
    if reset_all:
        for k, v in wf_defaults.items():
            if k not in PATH_KEYS:
                updates[k] = v
    else:
        for k, v in diff["missing_in_active"].items():
            updates[k] = v

    remove_keys = set(diff["only_in_active"].keys()) if (prune_removed or reset_all) else set()
    if updates or remove_keys:
        update_config_yaml_in_place(updates, config_path=target, remove_keys=remove_keys)
    return {"updated": len(updates), "removed": len(remove_keys)}
