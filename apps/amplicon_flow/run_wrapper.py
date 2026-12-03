#!/usr/bin/env python3
"""Detached runner wrapper for Snakemake jobs launched from the Streamlit UI.

Runs Snakemake inside its configured Conda environment (via `conda activate` +
`exec "$@"`, keeping Snakemake as the direct process-group leader), streams
combined stdout/stderr to a log file, handles graceful cancellation (SIGTERM)
with automatic escalation to process-group termination (SIGKILL) + --unlock if
Snakemake hangs or when SIGUSR1 (Force Stop) is received, and persists final
status to status.json.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

GRACEFUL_SHUTDOWN_TIMEOUT_SEC = 20.0


def find_conda_sh() -> str | None:
    """Locate Conda's `etc/profile.d/conda.sh` for non-interactive shell activation."""
    explicit = os.environ.get("CONDA_SH")
    if explicit and Path(explicit).is_file():
        return explicit

    candidates: list[Path] = []
    for exe in (os.environ.get("CONDA_EXE"), shutil.which("conda")):
        if exe:
            try:
                base = Path(exe).resolve().parent.parent
                candidates.append(base / "etc" / "profile.d" / "conda.sh")
            except OSError:
                pass

    candidates.extend(
        [
            Path("/opt/miniconda3/etc/profile.d/conda.sh"),
            Path("/opt/conda/etc/profile.d/conda.sh"),
            Path.home() / "miniconda3" / "etc" / "profile.d" / "conda.sh",
            Path.home() / "miniforge3" / "etc" / "profile.d" / "conda.sh",
            Path.home() / "anaconda3" / "etc" / "profile.d" / "conda.sh",
        ]
    )

    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)

    conda_bin = shutil.which("conda")
    if conda_bin:
        try:
            proc = subprocess.run(
                [conda_bin, "info", "--base"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                candidate = Path(proc.stdout.strip()) / "etc" / "profile.d" / "conda.sh"
                if candidate.is_file():
                    return str(candidate)
        except Exception:
            pass
    return None


def wrap_command_with_conda_env(cmd: list[str], conda_env: str | None) -> list[str]:
    """Wrap a command to activate `conda_env` and `exec` the command directly."""
    env_name = (conda_env or "").strip()
    if not env_name:
        return list(cmd)
    conda_sh = find_conda_sh()
    if not conda_sh:
        raise RuntimeError(
            f"Could not locate conda.sh to activate Conda environment '{env_name}'. "
            "Ensure Conda is installed or set CONDA_SH."
        )
    return [
        "bash",
        "-c",
        'source "$1" && conda activate "$2" && shift 2 && exec "$@"',
        "_",
        conda_sh,
        env_name,
        *cmd,
    ]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write_status(status_path: Path, data: dict[str, Any]) -> None:
    tmp_path = status_path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp_path.replace(status_path)


def _kill_process_group(child: subprocess.Popen[str], sig: int) -> None:
    try:
        os.killpg(child.pid, sig)
    except ProcessLookupError:
        pass
    except PermissionError:
        try:
            child.send_signal(sig)
        except ProcessLookupError:
            pass


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Snakemake and track status.")
    parser.add_argument("--status-file", required=True, type=Path)
    parser.add_argument("--log-file", required=True, type=Path)
    parser.add_argument("--cwd", required=True, type=Path)
    parser.add_argument("--conda-env", default="", help="Conda environment to activate before running command.")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()

    cmd = args.command
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if not cmd:
        print("No command provided to run_wrapper.py", file=sys.stderr)
        return 2

    conda_env = (args.conda_env or "").strip()
    status_path: Path = args.status_file
    log_path: Path = args.log_file
    log_path.parent.mkdir(parents=True, exist_ok=True)
    status_path.parent.mkdir(parents=True, exist_ok=True)

    status: dict[str, Any] = {}
    if status_path.exists():
        try:
            status = json.loads(status_path.read_text(encoding="utf-8"))
        except Exception:
            status = {}

    status.update(
        {
            "wrapper_pid": os.getpid(),
            "status": "running",
            "started_at": status.get("started_at") or _utc_now(),
            "command": cmd,
            "conda_env": conda_env,
            "log_file": str(log_path),
            "exit_code": None,
            "finished_at": None,
        }
    )
    _write_status(status_path, status)

    cancelled = False
    force_kill_requested = False
    cancel_requested_at: float | None = None
    child: subprocess.Popen[str] | None = None

    def _handle_stop(signum: int, _frame: Any) -> None:
        nonlocal cancelled, force_kill_requested, cancel_requested_at
        if signum == signal.SIGUSR1 or cancelled:
            force_kill_requested = True
        cancelled = True
        if cancel_requested_at is None:
            cancel_requested_at = time.monotonic()
        status["status"] = "cancelling"
        try:
            _write_status(status_path, status)
        except Exception:
            pass
        if child is not None and child.poll() is None:
            if force_kill_requested:
                _kill_process_group(child, signal.SIGKILL)
            else:
                try:
                    child.send_signal(signal.SIGTERM)
                except ProcessLookupError:
                    pass

    signal.signal(signal.SIGTERM, _handle_stop)
    signal.signal(signal.SIGINT, _handle_stop)
    signal.signal(signal.SIGUSR1, _handle_stop)

    forced_kill = False
    exit_code = 1
    with log_path.open("a", encoding="utf-8", buffering=1) as log_handle:
        log_handle.write(f"[UI Wrapper] Started at {_utc_now()}\n")
        log_handle.write(f"[UI Wrapper] Working dir: {args.cwd}\n")
        if conda_env:
            log_handle.write(f"[UI Wrapper] Conda env: {conda_env}\n")
        log_handle.write(f"[UI Wrapper] Command: {' '.join(cmd)}\n\n")
        log_handle.flush()

        try:
            exec_cmd = wrap_command_with_conda_env(cmd, conda_env)
        except Exception as exc:
            log_handle.write(f"[UI Wrapper] Failed to prepare Conda activation: {exc}\n")
            log_handle.flush()
            status.update(
                {
                    "status": "failed",
                    "exit_code": 1,
                    "finished_at": _utc_now(),
                }
            )
            _write_status(status_path, status)
            return 1

        # Put Snakemake in its own process group so force-stop cleans up all child tools.
        child = subprocess.Popen(
            exec_cmd,
            cwd=str(args.cwd),
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
        )
        status["child_pid"] = child.pid
        _write_status(status_path, status)

        while True:
            rc = child.poll()
            if rc is not None:
                exit_code = rc
                break
            if cancelled and cancel_requested_at is not None:
                elapsed = time.monotonic() - cancel_requested_at
                if force_kill_requested or elapsed >= GRACEFUL_SHUTDOWN_TIMEOUT_SEC:
                    forced_kill = True
                    log_handle.write(
                        f"\n[UI Wrapper] Escalating cancel to SIGKILL on process group {child.pid}\n"
                    )
                    log_handle.flush()
                    _kill_process_group(child, signal.SIGKILL)
                    exit_code = child.wait()
                    break
            time.sleep(0.4)

        # If Snakemake was force-killed, unlock the working directory automatically.
        if forced_kill and cmd:
            unlock_cmd = [c for c in cmd if c not in {"-n", "--notemp"}]
            if "--unlock" not in unlock_cmd:
                unlock_cmd.append("--unlock")
            log_handle.write("[UI Wrapper] Running snakemake --unlock after force stop...\n")
            log_handle.flush()
            try:
                exec_unlock = wrap_command_with_conda_env(unlock_cmd, conda_env)
                subprocess.run(
                    exec_unlock,
                    cwd=str(args.cwd),
                    stdout=log_handle,
                    stderr=subprocess.STDOUT,
                    text=True,
                    timeout=30,
                )
            except Exception as exc:
                log_handle.write(f"[UI Wrapper] Auto-unlock failed: {exc}\n")

        log_handle.write(f"\n[UI Wrapper] Finished at {_utc_now()} with exit code {exit_code}\n")
        log_handle.flush()

    final_state = "cancelled" if cancelled else ("completed" if exit_code == 0 else "failed")
    status.update(
        {
            "status": final_state,
            "exit_code": exit_code,
            "finished_at": _utc_now(),
        }
    )
    _write_status(status_path, status)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
