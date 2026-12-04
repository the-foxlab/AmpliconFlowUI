"""Snakemake execution, detached run management, progress & error log parsing."""

from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any

from WorkflowHub.apps.amplicon_flow.core.paths import (
    AMPLICON_FLOW_DIR,
    display_run_name,
    get_paths,
    make_run_id,
)
from WorkflowHub.apps.amplicon_flow.run_wrapper import wrap_command_with_conda_env
from WorkflowHub.common.io import utc_now_iso, write_json_atomic

SNAKEMAKE_PROGRESS_RE = re.compile(r"(\d+)\s+of\s+(\d+)\s+steps\s+\((\d+)%\)\s+done")
SNAKEMAKE_TOTAL_JOBS_RE = re.compile(r"^\s*total\s+(\d+)\s*$", re.MULTILINE)
_RULE_ERROR_BLOCK_RE = re.compile(
    r"Error in rule (?P<rule>[^\s:]+):(?P<body>.*?)(?=\n\[|\nShutting down|\nExiting because|\Z)",
    re.DOTALL,
)


def find_snakemake_executable() -> str:
    """Find snakemake executable when running without an explicit Conda env activation."""
    paths = get_paths()
    if paths.snakemake_conda_env:
        return "snakemake"
    found = shutil.which("snakemake")
    if found:
        return found
    for candidate in (
        Path(sys.executable).parent / "snakemake",
        Path.home() / ".conda" / "envs" / "cvg_amp_flow_base" / "bin" / "snakemake",
    ):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return "snakemake"


def build_snakemake_command(
    cores: int = 45,
    dry_run: bool = False,
    unlock: bool = False,
    notemp: bool = False,
    snakemake_bin: str | None = None,
) -> list[str]:
    """Build the Snakemake CLI command using the configured Snakefile and config.yaml."""
    paths = get_paths()
    exe = snakemake_bin or find_snakemake_executable()
    cmd = [
        exe,
        "-s",
        paths.display_rel(paths.snakefile),
        "--configfile",
        paths.display_rel(paths.config_file),
        "--cores",
        str(cores),
        "--use-conda",
        "--verbose",
        "--conda-frontend",
        "conda",
    ]
    if notemp:
        cmd.append("--notemp")
    if dry_run:
        cmd.append("-n")
    if unlock:
        cmd.append("--unlock")
    return cmd


def run_snakemake_sync(
    cores: int = 45,
    dry_run: bool = True,
    unlock: bool = False,
    notemp: bool = False,
    timeout_sec: int = 180,
) -> tuple[int, str, dict[str, Any]]:
    """Run Snakemake synchronously (for dry-run or unlock) inside its Conda env."""
    paths = get_paths()
    cmd = build_snakemake_command(cores=cores, dry_run=dry_run, unlock=unlock, notemp=notemp)
    try:
        exec_cmd = wrap_command_with_conda_env(cmd, paths.snakemake_conda_env)
        proc = subprocess.run(
            exec_cmd,
            cwd=str(paths.workspace_root),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout_sec,
        )
        output = proc.stdout or ""
        returncode = proc.returncode
    except subprocess.TimeoutExpired as exc:
        output = (exc.stdout or "") + f"\n[Timed out after {timeout_sec}s]"
        returncode = 124
    except FileNotFoundError:
        output = f"Snakemake executable not found: {cmd[0]}"
        returncode = 127
    except Exception as exc:
        output = f"Could not invoke Snakemake: {exc}"
        returncode = 1

    m_total = SNAKEMAKE_TOTAL_JOBS_RE.search(output)
    return returncode, output, {
        "command": " ".join(cmd),
        "total_jobs": int(m_total.group(1)) if m_total else None,
        "nothing_to_do": "Nothing to be done" in output,
    }


def _pid_is_alive(pid: int | None) -> bool:
    if not pid or pid <= 0:
        return False
    stat_path = Path(f"/proc/{pid}/stat")
    if stat_path.is_file():
        try:
            content = stat_path.read_text(encoding="utf-8", errors="replace")
            rparen = content.rfind(")")
            if rparen != -1 and content[rparen + 2 : rparen + 3] in {"Z", "X"}:
                return False
        except OSError:
            pass
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _read_tail_bytes(path: Path, max_bytes: int) -> str:
    """Read at most the trailing ``max_bytes`` from a UTF-8 log file."""
    size = path.stat().st_size
    with path.open("rb") as fh:
        if size > max_bytes:
            fh.seek(size - max_bytes)
        return fh.read().decode("utf-8", errors="replace")


def parse_snakemake_progress(
    log_path: Path,
    tail_bytes: int = 262144,
    head_bytes: int = 16384,
) -> dict[str, Any]:
    """Extract latest progress metrics and tail lines in O(1) memory via bounded seeks."""
    if not log_path.is_file():
        return {"completed_steps": 0, "total_steps": 0, "percent": 0, "tail": ""}

    try:
        file_size = log_path.stat().st_size
        with log_path.open("rb") as fh:
            if file_size <= tail_bytes:
                tail_text = fh.read().decode("utf-8", errors="replace")
                head_text = tail_text
            else:
                head_text = fh.read(head_bytes).decode("utf-8", errors="replace")
                fh.seek(max(0, file_size - tail_bytes))
                tail_text = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return {"completed_steps": 0, "total_steps": 0, "percent": 0, "tail": ""}

    completed = total = percent = 0
    for match in SNAKEMAKE_PROGRESS_RE.finditer(tail_text):
        completed = int(match.group(1))
        total = int(match.group(2))
        percent = int(match.group(3))

    if total == 0:
        m_total = SNAKEMAKE_TOTAL_JOBS_RE.search(tail_text) or SNAKEMAKE_TOTAL_JOBS_RE.search(head_text)
        if m_total:
            total = int(m_total.group(1))

    lines = tail_text.splitlines()
    return {
        "completed_steps": completed,
        "total_steps": total,
        "percent": percent,
        "tail": "\n".join(lines[-100:]),
        "total_lines": len(lines),
    }


def list_ui_runs(ui_runs_dir: Path | None = None) -> list[dict[str, Any]]:
    """Return tracked app runs sorted newest-first, reconciling live PID state."""
    runs_dir = ui_runs_dir or get_paths().ui_runs_dir
    if not runs_dir.is_dir():
        return []

    runs: list[dict[str, Any]] = []
    for run_dir in runs_dir.iterdir():
        if not run_dir.is_dir():
            continue
        status_file = run_dir / "status.json"
        if not status_file.is_file():
            continue
        try:
            data = json.loads(status_file.read_text(encoding="utf-8"))
        except Exception:
            continue

        raw_status = data.get("status")
        if raw_status in {"running", "cancelling"}:
            alive = _pid_is_alive(data.get("wrapper_pid")) or _pid_is_alive(data.get("child_pid"))
            if not alive:
                data["status"] = "cancelled" if raw_status == "cancelling" else "interrupted"

        data["run_id"] = data.get("run_id") or run_dir.name
        data["display_name"] = display_run_name(data.get("run_name") or run_dir.name)
        data["status_file"] = str(status_file)
        data["ui_run_dir"] = str(run_dir)
        local_log = run_dir / "snakemake.log"
        if (not data.get("log_file") or not Path(data["log_file"]).is_file()) and local_log.is_file():
            data["log_file"] = str(local_log)
        runs.append(data)

    runs.sort(key=lambda r: r.get("started_at") or "", reverse=True)
    return runs


def get_active_run(ui_runs_dir: Path | None = None) -> dict[str, Any] | None:
    return next(
        (run for run in list_ui_runs(ui_runs_dir) if run.get("status") in {"running", "cancelling"}),
        None,
    )


def start_full_run(
    run_name: str,
    sample_sheet_path: Path,
    res_dir: Path,
    cores: int = 45,
    notemp: bool = False,
    run_id: str | None = None,
) -> dict[str, Any]:
    """Launch Snakemake as a detached background process via run_wrapper.py."""
    paths = get_paths()
    runs_dir = paths.ui_runs_dir
    runs_dir.mkdir(parents=True, exist_ok=True)
    lock_path = runs_dir / ".launch.lock"

    with lock_path.open("a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            active = get_active_run(runs_dir)
            if active is not None:
                raise RuntimeError(
                    f"A run is already active ({active.get('display_name')}, PID {active.get('wrapper_pid')}). "
                    "Wait for it to finish or cancel it before starting another."
                )

            resolved_run_id = run_id or res_dir.name or make_run_id(run_name)
            base_display = display_run_name(run_name)
            run_meta_dir = runs_dir / resolved_run_id
            run_meta_dir.mkdir(parents=True, exist_ok=True)

            # Save provenance snapshots alongside status.json and snakemake.log.
            if sample_sheet_path.is_file():
                shutil.copy2(sample_sheet_path, run_meta_dir / "sample_sheet.csv")
            if paths.config_file.is_file():
                shutil.copy2(paths.config_file, run_meta_dir / "config.yaml")

            status_file = run_meta_dir / "status.json"
            log_file = run_meta_dir / "snakemake.log"

            snakemake_cmd = build_snakemake_command(cores=cores, dry_run=False, notemp=notemp)
            initial_status: dict[str, Any] = {
                "run_id": resolved_run_id,
                "run_name": base_display,
                "sample_sheet": str(sample_sheet_path),
                "res_dir": str(res_dir),
                "cores": cores,
                "notemp": bool(notemp),
                "conda_env": paths.snakemake_conda_env,
                "status": "running",
                "started_at": utc_now_iso(),
                "command": snakemake_cmd,
                "log_file": str(log_file),
            }
            write_json_atomic(status_file, initial_status)

            wrapper_cmd = [
                sys.executable,
                str(AMPLICON_FLOW_DIR / "run_wrapper.py"),
                "--status-file",
                str(status_file),
                "--log-file",
                str(log_file),
                "--cwd",
                str(paths.workspace_root),
            ]
            if paths.snakemake_conda_env:
                wrapper_cmd.extend(["--conda-env", paths.snakemake_conda_env])
            wrapper_cmd.extend(["--", *snakemake_cmd])

            with (run_meta_dir / "wrapper.stderr.log").open("a", encoding="utf-8") as err_handle:
                proc = subprocess.Popen(
                    wrapper_cmd,
                    cwd=str(paths.workspace_root),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=err_handle,
                    start_new_session=True,
                )

            initial_status["wrapper_pid"] = proc.pid
            write_json_atomic(status_file, initial_status)
            return initial_status
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _update_status_file(status_file_str: str | None, updates: dict[str, Any]) -> None:
    if not status_file_str:
        return
    status_path = Path(status_file_str)
    if not status_path.is_file():
        return
    try:
        cur = json.loads(status_path.read_text(encoding="utf-8"))
        for k, v in updates.items():
            cur[k] = v(cur) if callable(v) else v
        write_json_atomic(status_path, cur)
    except Exception:
        pass


def cancel_run(run_record: dict[str, Any], force: bool = False) -> bool:
    """Cancel an active run gracefully (SIGTERM) or immediately (force=True -> SIGUSR1 / SIGKILL)."""
    wrapper_pid = run_record.get("wrapper_pid")
    child_pid = run_record.get("child_pid")
    status_file_str = run_record.get("status_file")

    if force:
        signalled = False
        if wrapper_pid and _pid_is_alive(wrapper_pid):
            try:
                os.kill(int(wrapper_pid), signal.SIGUSR1)
                signalled = True
            except ProcessLookupError:
                pass
        if child_pid and _pid_is_alive(child_pid):
            try:
                os.killpg(int(child_pid), signal.SIGKILL)
                signalled = True
            except (ProcessLookupError, PermissionError):
                try:
                    os.kill(int(child_pid), signal.SIGKILL)
                    signalled = True
                except ProcessLookupError:
                    pass
        if not signalled:
            _update_status_file(
                status_file_str,
                {"status": "cancelled", "finished_at": lambda cur: cur.get("finished_at") or utc_now_iso()},
            )
        return signalled

    pid = wrapper_pid or child_pid
    if not pid or not _pid_is_alive(pid):
        return False
    _update_status_file(status_file_str, {"status": "cancelling"})
    try:
        os.kill(int(pid), signal.SIGTERM)
        return True
    except ProcessLookupError:
        return False


def extract_snakemake_rule_errors(
    log_path: Path,
    max_errors: int = 5,
    max_read_bytes: int = 1_048_576,
) -> list[dict[str, str]]:
    """Parse failing Snakemake rule blocks from the trailing log chunk and read rule stderr logs."""
    if not log_path.is_file():
        return []
    try:
        text = _read_tail_bytes(log_path, max_read_bytes)
    except OSError:
        return []

    errors: list[dict[str, str]] = []
    seen_keys: set[tuple[str, str]] = set()

    for match in _RULE_ERROR_BLOCK_RE.finditer(text):
        rule = match.group("rule").strip()
        body = match.group("body")

        log_match = re.search(r"^\s*log:\s*(.+)$", body, re.MULTILINE)
        out_match = re.search(r"^\s*output:\s*(.+)$", body, re.MULTILINE)

        stderr_path = ""
        stderr_text = ""
        if log_match:
            raw_logs = re.sub(r"\s*\(check log file.*$", "", log_match.group(1)).strip()
            candidates = [part.strip() for part in raw_logs.split(",") if part.strip()]
            stderr_candidates = [c for c in candidates if "stderr" in Path(c).name.lower()]
            chosen = stderr_candidates[0] if stderr_candidates else (candidates[-1] if candidates else "")
            if chosen:
                p = Path(chosen)
                if not p.is_absolute():
                    p = get_paths().workspace_root / p
                stderr_path = str(p)
                if p.is_file():
                    try:
                        stderr_text = p.read_text(encoding="utf-8", errors="replace").strip()
                    except OSError:
                        stderr_text = ""

        sample = Path(out_match.group(1).split(",")[0].strip()).parent.name if out_match else ""
        dedup_key = (rule, stderr_path or sample)
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        hint = (
            "No variants or aligned reference contigs were matched for this sample. "
            "This typically means 0 reads mapped to the assigned reference FASTA "
            "(for example, an HSV sample assigned to a CMV reference/DB)."
            if rule == "profile_with_respro" and "Selected=[]" in stderr_text
            else ""
        )

        errors.append(
            {
                "rule": rule,
                "sample": sample,
                "stderr_path": stderr_path,
                "stderr_text": "\n".join(stderr_text.splitlines()[-25:]) if stderr_text else "",
                "hint": hint,
            }
        )
        if len(errors) >= max_errors:
            break

    return errors
