"""Pure-logic tests for AmpliconFlow result discovery, curated ZIP export, and safe cleanup."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path

from WorkflowHub.apps.amplicon_flow.core.results import (
    clear_all_results,
    delete_cleanable_runs,
    discover_result_directories,
    export_curated_results_zip,
    get_static_report_url,
    list_cleanable_runs,
    list_run_deliverables,
)


class TestResults(unittest.TestCase):
    def _make_run_tree(self, results_root: Path, run_id: str) -> Path:
        run_dir = results_root / run_id
        sample_dir = run_dir / "Sample1"
        (sample_dir / "mapped").mkdir(parents=True)
        (run_dir / "report_summary.html").write_text("<html>report</html>", encoding="utf-8")
        (sample_dir / "Sample1.consensus.fasta").write_text(">s1\nACGT\n", encoding="utf-8")
        (sample_dir / "Sample1.vcf").write_text("##vcf\n", encoding="utf-8")
        (sample_dir / "Sample1.bam").write_bytes(b"BAMDATA")
        (sample_dir / "mapped" / "temp.fastq").write_text("skip me", encoding="utf-8")
        return run_dir

    def test_discovery_deliverables_and_curated_zip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "results"
            run_dir = self._make_run_tree(root, "Run_194__20261204_100000")

            found = discover_result_directories(root)
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0]["label"], "Run_194")
            self.assertEqual(found[0]["sample_count"], 1)
            self.assertTrue(found[0]["has_report"])

            delivs = list_run_deliverables(run_dir, results_root=root)
            self.assertEqual(len(delivs), 1)
            self.assertEqual(delivs[0]["sample"], "Sample1")
            self.assertIsNotNone(delivs[0]["consensus"])
            self.assertIsNotNone(delivs[0]["bam"])

            url = get_static_report_url(run_dir / "report_summary.html", results_root=root)
            self.assertEqual(url, "/app/static/Run_194__20261204_100000/report_summary.html")
            self.assertIsNone(get_static_report_url(Path(tmp) / "outside.html", results_root=root))

            # Curated ZIP without BAMs skips .bam and mapped/ intermediates
            zip_no_bam, _, _ = export_curated_results_zip(run_dir, include_bams=False, results_root=root)
            with zipfile.ZipFile(zip_no_bam) as zf:
                names = zf.namelist()
            self.assertTrue(any(n.endswith("report_summary.html") for n in names))
            self.assertTrue(any(n.endswith("Sample1.consensus.fasta") for n in names))
            self.assertFalse(any(n.endswith(".bam") for n in names))
            self.assertFalse(any("mapped/" in n for n in names))

            # With BAMs included
            zip_with_bam, _, _ = export_curated_results_zip(run_dir, include_bams=True, results_root=root)
            with zipfile.ZipFile(zip_with_bam) as zf:
                self.assertTrue(any(n.endswith("Sample1.bam") for n in zf.namelist()))

    def test_cleanup_paired_logs_blocks_active_run_and_prevents_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "results"
            runs_dir = Path(tmp) / ".runs"
            outside = Path(tmp) / "must_survive"
            outside.mkdir()
            (outside / "important.txt").write_text("keep", encoding="utf-8")

            run_id = "Run_194__20261204_100000"
            run_dir = self._make_run_tree(root, run_id)
            meta_dir = runs_dir / run_id
            meta_dir.mkdir(parents=True)
            (meta_dir / "status.json").write_text(
                json.dumps({"run_id": run_id, "status": "completed", "res_dir": str(run_dir)}),
                encoding="utf-8",
            )

            cleanable = list_cleanable_runs(results_root=root, ui_runs_dir=runs_dir)
            self.assertEqual([c["key"] for c in cleanable], [run_id])

            # Path traversal key must be ignored safely
            res_trav = delete_cleanable_runs(["../must_survive"], results_root=root, ui_runs_dir=runs_dir)
            self.assertEqual(res_trav["results_removed"], 0)
            self.assertTrue((outside / "important.txt").is_file())

            # Active run blocks deletion
            (meta_dir / "status.json").write_text(
                json.dumps(
                    {"run_id": run_id, "status": "running", "wrapper_pid": os.getpid(), "res_dir": str(run_dir)}
                ),
                encoding="utf-8",
            )
            with self.assertRaises(RuntimeError):
                delete_cleanable_runs([run_id], results_root=root, ui_runs_dir=runs_dir)
            with self.assertRaises(RuntimeError):
                clear_all_results(results_root=root, ui_runs_dir=runs_dir)

            # Mark completed -> paired delete removes both result folder and .runs entry
            (meta_dir / "status.json").write_text(
                json.dumps({"run_id": run_id, "status": "completed", "res_dir": str(run_dir)}),
                encoding="utf-8",
            )
            deleted = delete_cleanable_runs([run_id], results_root=root, ui_runs_dir=runs_dir)
            self.assertEqual(deleted, {"results_removed": 1, "app_logs_removed": 1})
            self.assertFalse(run_dir.exists())
            self.assertFalse(meta_dir.exists())


if __name__ == "__main__":
    unittest.main()
