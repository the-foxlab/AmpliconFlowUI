"""Result discovery, static report URLs, curated ZIP exports, and paired storage cleanup."""

from __future__ import annotations

import io
import json
import os
import shutil
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import quote

from WorkflowHub.apps.amplicon_flow.core.paths import display_run_name, get_paths, sanitize_run_name
from WorkflowHub.apps.amplicon_flow.core.runner import get_active_run, list_ui_runs


def _is_dedicated_run_dir(child: Path) -> bool:
    """Return True if a directory under results_dir represents a dedicated run folder."""
    if not child.is_dir() or child.name in {"references", ".snakemake", "_ui_exports", "logs"}:
        return False
    if (child / f"{child.name}.consensus.fasta").is_file() or (child / f"{child.name}.bam").is_file():
        return False
    if (child / "report_summary.html").is_file() or (child / "references").is_dir():
        return True
    try:
        return any(
            (sub / f"{sub.name}.consensus.fasta").is_file() or (sub / f"{sub.name}.bam").is_file()
            for sub in child.iterdir()
            if sub.is_dir()
        )
    except OSError:
        return False


def discover_result_directories(results_root: Path | None = None) -> list[dict[str, Any]]:
    """Find completed or in-progress run output directories under results_dir."""
    root = results_root or get_paths().results_dir
    found: list[dict[str, Any]] = []
    if not root.is_dir():
        return found

    def _summarize(path: Path, display_label: str, is_legacy_root: bool = False) -> dict[str, Any] | None:
        report = path / "report_summary.html"
        sample_dirs = [
            d
            for d in path.iterdir()
            if d.is_dir()
            and d.name not in {"references", ".snakemake", "logs", "_ui_exports"}
            and not (is_legacy_root and _is_dedicated_run_dir(d))
            and any(d.glob("*.consensus.fasta"))
        ]
        if not report.is_file() and not sample_dirs:
            return None
        mtime = report.stat().st_mtime if report.is_file() else path.stat().st_mtime
        return {
            "label": display_label,
            "folder_name": path.name,
            "is_legacy_root": is_legacy_root,
            "path": path,
            "has_report": report.is_file(),
            "report_path": report if report.is_file() else None,
            "sample_count": len(sample_dirs),
            "mtime": mtime,
        }

    for child in root.iterdir():
        if _is_dedicated_run_dir(child):
            summary = _summarize(child, display_run_name(child.name), is_legacy_root=False)
            if summary:
                found.append(summary)

    root_summary = _summarize(root, f"{root.name} (default root)", is_legacy_root=True)
    if root_summary:
        found.append(root_summary)

    found.sort(key=lambda item: item["mtime"], reverse=True)
    return found


def list_run_deliverables(res_dir: Path, results_root: Path | None = None) -> list[dict[str, Any]]:
    """Collect per-sample output artifacts from a completed run directory."""
    rows: list[dict[str, Any]] = []
    if not res_dir.is_dir():
        return rows

    root = results_root or get_paths().results_dir
    is_root = res_dir.resolve() == root.resolve()
    for child in sorted(res_dir.iterdir()):
        if not child.is_dir() or child.name in {"references", ".snakemake", "logs", "_ui_exports"}:
            continue
        if is_root and _is_dedicated_run_dir(child):
            continue
        sample = child.name
        consensus = child / f"{sample}.consensus.fasta"
        vcf = child / f"{sample}.vcf"
        variants = child / f"{sample}_variants.tsv"
        plot = child / f"{sample}_plot.html"
        respro = child / f"{sample}.respro.html"
        bam = child / f"{sample}.bam"
        if not any(p.is_file() for p in (consensus, vcf, plot, respro, bam)):
            continue
        rows.append(
            {
                "sample": sample,
                "consensus": consensus if consensus.is_file() else None,
                "vcf": vcf if vcf.is_file() else None,
                "variants": variants if variants.is_file() else None,
                "plot": plot if plot.is_file() else None,
                "respro": respro if respro.is_file() else None,
                "bam": bam if bam.is_file() else None,
            }
        )
    return rows


def _write_curated_zip(
    res_dir: Path,
    target: io.BytesIO | Path,
    include_bams: bool = False,
    results_root: Path | None = None,
) -> None:
    """Write curated final pipeline deliverables from res_dir into a ZIP file or buffer."""
    allowed_suffixes = {".html", ".fasta", ".vcf", ".tsv", ".pdf", ".json", ".csv", ".yaml"}
    if include_bams:
        allowed_suffixes.update({".bam", ".bai"})

    skip_dirs = {"references", "qc", "trimmed", "mapped", "_ui_exports"}
    root = results_root or get_paths().results_dir
    is_root = res_dir.resolve() == root.resolve()
    nested_run_dirs = {
        child.name for child in res_dir.iterdir() if is_root and _is_dedicated_run_dir(child)
    }
    archive_root = sanitize_run_name(display_run_name(res_dir.name))

    with zipfile.ZipFile(target, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(res_dir.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(res_dir)
            if rel.parts and rel.parts[0] in nested_run_dirs:
                continue
            if any(part.startswith(".") or part in skip_dirs for part in rel.parts):
                continue
            if path.suffix.lower() not in allowed_suffixes:
                continue
            zf.write(path, arcname=str(Path(archive_root) / rel))


def build_curated_results_zip(
    res_dir: Path,
    include_bams: bool = False,
    results_root: Path | None = None,
) -> bytes:
    """Create an in-memory ZIP bundle of curated final pipeline deliverables."""
    buf = io.BytesIO()
    _write_curated_zip(res_dir, buf, include_bams=include_bams, results_root=results_root)
    return buf.getvalue()


def ensure_static_results_link() -> bool:
    """Ensure WorkflowHub/static symlinks to the configured results_dir for live report rendering."""
    paths = get_paths()
    try:
        paths.results_dir.mkdir(parents=True, exist_ok=True)
        if paths.ui_static_link.is_symlink():
            if paths.ui_static_link.resolve() == paths.results_dir.resolve():
                return True
            paths.ui_static_link.unlink()
        elif paths.ui_static_link.exists():
            return False
        paths.ui_static_link.symlink_to(paths.results_dir)
        return True
    except OSError:
        return False


def get_static_report_url(file_path: Path, results_root: Path | None = None) -> str | None:
    """Return the Streamlit static URL (/app/static/...) for a file inside results_dir."""
    root = results_root or get_paths().results_dir
    try:
        rel = file_path.resolve().relative_to(root.resolve())
    except ValueError:
        return None
    encoded = "/".join(quote(part) for part in rel.parts)
    return f"/app/static/{encoded}"


def export_curated_results_zip(
    res_dir: Path,
    include_bams: bool = False,
    results_root: Path | None = None,
) -> tuple[Path, str, int]:
    """Write a curated ZIP archive into <results_dir>/_ui_exports for Save-As download."""
    root = results_root or get_paths().results_dir
    exports_dir = root / "_ui_exports"
    exports_dir.mkdir(parents=True, exist_ok=True)
    for old_zip in exports_dir.glob("*.zip"):
        try:
            old_zip.unlink()
        except OSError:
            pass

    clean_name = sanitize_run_name(display_run_name(res_dir.name))
    file_name = f"{clean_name}_results.zip"
    zip_path = exports_dir / file_name
    _write_curated_zip(res_dir, zip_path, include_bams=include_bams, results_root=root)
    static_url = get_static_report_url(zip_path, results_root=root) or ""
    return zip_path, static_url, zip_path.stat().st_size


def _dir_size_bytes(path: Path) -> int:
    if path.is_file() and not path.is_symlink():
        try:
            return path.stat().st_size
        except OSError:
            return 0
    if not path.is_dir():
        return 0
    total = 0
    for p in path.rglob("*"):
        if p.is_file() and not p.is_symlink():
            try:
                total += p.stat().st_size
            except OSError:
                pass
    return total


def get_results_storage_summary(results_root: Path | None = None) -> dict[str, Any]:
    """Return top-level entry count and total disk size (bytes) under results_dir."""
    root = results_root or get_paths().results_dir
    if not root.is_dir():
        return {"entry_count": 0, "total_bytes": 0}
    entries = list(root.iterdir())
    return {"entry_count": len(entries), "total_bytes": _dir_size_bytes(root)}


def list_cleanable_runs(
    results_root: Path | None = None,
    ui_runs_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """List every cleanable run under results_dir."""
    paths = get_paths()
    root = results_root or paths.results_dir
    runs_dir = ui_runs_dir or paths.ui_runs_dir

    items: list[dict[str, Any]] = []
    if not root.is_dir():
        return items

    active = get_active_run(runs_dir)
    active_run_id = active.get("run_id") if active else None
    active_res_real = str(Path(active["res_dir"]).resolve()) if active and active.get("res_dir") else None

    ui_runs_by_id = {r["run_id"]: r for r in list_ui_runs(runs_dir)}
    legacy_root_bytes = 0
    legacy_root_entries = 0
    legacy_mtime = 0.0

    for child in root.iterdir():
        if child.name == "_ui_exports":
            continue
        if _is_dedicated_run_dir(child):
            child_real = str(child.resolve())
            is_active = (child.name == active_run_id) or (child_real == active_res_real)
            meta = ui_runs_by_id.get(child.name)
            try:
                mtime = (
                    (child / "report_summary.html").stat().st_mtime
                    if (child / "report_summary.html").is_file()
                    else child.stat().st_mtime
                )
            except OSError:
                mtime = 0.0
            items.append(
                {
                    "key": child.name,
                    "display_name": display_run_name(child.name),
                    "is_legacy_root": False,
                    "path": child,
                    "size_bytes": _dir_size_bytes(child),
                    "mtime": mtime,
                    "has_report": (child / "report_summary.html").is_file(),
                    "has_ui_run": meta is not None,
                    "is_active": is_active,
                }
            )
        else:
            legacy_root_entries += 1
            legacy_root_bytes += _dir_size_bytes(child)
            try:
                legacy_mtime = max(legacy_mtime, child.stat().st_mtime)
            except OSError:
                pass

    if legacy_root_entries > 0:
        items.append(
            {
                "key": "__LEGACY_ROOT__",
                "display_name": f"{root.name} (default root)",
                "is_legacy_root": True,
                "path": root,
                "size_bytes": legacy_root_bytes,
                "mtime": legacy_mtime,
                "has_report": (root / "report_summary.html").is_file(),
                "has_ui_run": False,
                "is_active": active_res_real == str(root.resolve()),
            }
        )

    items.sort(key=lambda x: x["mtime"], reverse=True)
    return items


def _remove_matching_app_logs(
    folder_name: str,
    target_res_real: str,
    ui_runs_dir: Path | None = None,
) -> int:
    """Remove matching app log directory (.runs/<folder_name>) and any entry pointing at target_res_real."""
    runs_dir = ui_runs_dir or get_paths().ui_runs_dir
    if not runs_dir.is_dir():
        return 0
    ui_real = runs_dir.resolve()
    removed = 0
    for run_dir in list(runs_dir.iterdir()):
        if not run_dir.is_dir():
            continue
        matched = run_dir.name == folder_name
        if not matched:
            status_file = run_dir / "status.json"
            if status_file.is_file():
                try:
                    data = json.loads(status_file.read_text(encoding="utf-8"))
                    res_str = data.get("res_dir")
                    if res_str and str(Path(res_str).resolve()) == target_res_real:
                        matched = True
                except Exception:
                    pass
        if matched:
            run_real = run_dir.resolve()
            if os.path.commonpath([str(ui_real), str(run_real)]) == str(ui_real):
                shutil.rmtree(run_dir)
                removed += 1
    return removed


def delete_cleanable_runs(
    keys: list[str],
    results_root: Path | None = None,
    ui_runs_dir: Path | None = None,
) -> dict[str, int]:
    """Delete selected run result folders and their matching app logs."""
    paths = get_paths()
    root = results_root or paths.results_dir
    runs_dir = ui_runs_dir or paths.ui_runs_dir

    if get_active_run(runs_dir) is not None:
        raise RuntimeError("Cannot delete results while a pipeline run is active.")
    if not root.is_dir():
        return {"results_removed": 0, "app_logs_removed": 0}

    root_real = root.resolve()
    results_removed = 0
    app_logs_removed = 0

    for key in keys:
        if key == "__LEGACY_ROOT__":
            for child in list(root.iterdir()):
                if child.name == "_ui_exports" or _is_dedicated_run_dir(child):
                    continue
                if child.is_symlink() or child.is_file():
                    child.unlink()
                    results_removed += 1
                elif child.is_dir():
                    child_real = child.resolve()
                    if os.path.commonpath([str(root_real), str(child_real)]) == str(root_real):
                        shutil.rmtree(child)
                        results_removed += 1
            app_logs_removed += _remove_matching_app_logs("__LEGACY_ROOT__", str(root_real), runs_dir)
        else:
            child = root / key
            if not child.exists():
                continue
            child_real = child.resolve()
            if os.path.commonpath([str(root_real), str(child_real)]) != str(root_real):
                continue
            if child.is_symlink() or child.is_file():
                child.unlink()
            elif child.is_dir():
                shutil.rmtree(child)
            results_removed += 1
            app_logs_removed += _remove_matching_app_logs(key, str(child_real), runs_dir)

    return {"results_removed": results_removed, "app_logs_removed": app_logs_removed}


def clear_all_results(
    results_root: Path | None = None,
    ui_runs_dir: Path | None = None,
) -> dict[str, int]:
    """Remove all files/subdirectories inside results_dir and matching app logs."""
    paths = get_paths()
    root = results_root or paths.results_dir
    runs_dir = ui_runs_dir or paths.ui_runs_dir

    if get_active_run(runs_dir) is not None:
        raise RuntimeError("Cannot clear results while a pipeline run is active.")

    results_removed = 0
    if root.is_dir():
        root_real = root.resolve()
        for child in list(root.iterdir()):
            if child.is_symlink() or child.is_file():
                child.unlink()
                results_removed += 1
            elif child.is_dir():
                child_real = child.resolve()
                if os.path.commonpath([str(root_real), str(child_real)]) != str(root_real):
                    continue
                shutil.rmtree(child)
                results_removed += 1

    app_logs_removed = 0
    if runs_dir.is_dir():
        ui_real = runs_dir.resolve()
        for run_dir in list(runs_dir.iterdir()):
            if not run_dir.is_dir():
                continue
            run_real = run_dir.resolve()
            if os.path.commonpath([str(ui_real), str(run_real)]) == str(ui_real):
                shutil.rmtree(run_dir)
                app_logs_removed += 1

    return {"results_removed": results_removed, "app_logs_removed": app_logs_removed}
