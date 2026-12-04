"""Pure-logic tests for AmpliconFlow Snakemake CLI builder, progress/error log parsing, and PID reconciliation."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from WorkflowHub.apps.amplicon_flow.core.runner import (
    build_snakemake_command,
    extract_snakemake_rule_errors,
    list_ui_runs,
    parse_snakemake_progress,
)


class TestRunner(unittest.TestCase):
    def test_build_snakemake_command_flags(self) -> None:
        cmd = build_snakemake_command(cores=16, dry_run=True, notemp=True, snakemake_bin="snakemake")
        self.assertEqual(cmd[0], "snakemake")
        self.assertIn("--cores", cmd)
        self.assertIn("16", cmd)
        self.assertIn("-n", cmd)
        self.assertIn("--notemp", cmd)
        self.assertNotIn("--unlock", cmd)

    def test_parse_snakemake_progress_small_and_large_logs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "snakemake.log"
            log.write_text(
                "Job stats:\n"
                "job    count\n"
                "total  42\n"
                "1 of 42 steps (2%) done\n"
                "15 of 42 steps (36%) done\n",
                encoding="utf-8",
            )
            prog = parse_snakemake_progress(log)
            self.assertEqual(prog["completed_steps"], 15)
            self.assertEqual(prog["total_steps"], 42)
            self.assertEqual(prog["percent"], 36)

            # Large log where total is only in head and progress hasn't emitted yet
            big_log = Path(tmp) / "big.log"
            big_log.write_text("total  18\n" + ("x" * 20000), encoding="utf-8")
            big_prog = parse_snakemake_progress(big_log, tail_bytes=2048, head_bytes=512)
            self.assertEqual(big_prog["total_steps"], 18)
            self.assertEqual(big_prog["completed_steps"], 0)

    def test_extract_snakemake_rule_errors_and_respro_hint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stderr_file = root / "sample1_respro.stderr.log"
            stderr_file.write_text("ValueError: Selected=[] empty alignment\n", encoding="utf-8")

            snakemake_log = root / "snakemake.log"
            snakemake_log.write_text(
                f"[Fri Dec 4 10:00:00 2026]\n"
                f"Error in rule profile_with_respro:\n"
                f"    jobid: 12\n"
                f"    output: results/Run_194/SampleA/SampleA.respro.html\n"
                f"    log: {stderr_file} (check log file(s) for error details)\n"
                f"Shutting down, this might take some time.\n",
                encoding="utf-8",
            )

            errors = extract_snakemake_rule_errors(snakemake_log)
            self.assertEqual(len(errors), 1)
            self.assertEqual(errors[0]["rule"], "profile_with_respro")
            self.assertEqual(errors[0]["sample"], "SampleA")
            self.assertIn("Selected=[]", errors[0]["stderr_text"])
            self.assertIn("0 reads mapped", errors[0]["hint"])

    def test_list_ui_runs_reconciles_dead_pids(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runs_dir = Path(tmp)
            # Use an almost-certainly non-existent high PID
            dead_pid = 999_999_991

            r1 = runs_dir / "RunA__20261204_100000"
            r1.mkdir()
            (r1 / "status.json").write_text(
                json.dumps({"run_id": r1.name, "status": "running", "wrapper_pid": dead_pid, "started_at": "2026-12-04T10:00:00+00:00"}),
                encoding="utf-8",
            )
            r2 = runs_dir / "RunB__20261204_110000"
            r2.mkdir()
            (r2 / "status.json").write_text(
                json.dumps({"run_id": r2.name, "status": "cancelling", "wrapper_pid": dead_pid, "started_at": "2026-12-04T11:00:00+00:00"}),
                encoding="utf-8",
            )

            runs = list_ui_runs(runs_dir)
            self.assertEqual([r["display_name"] for r in runs], ["RunB", "RunA"])
            self.assertEqual(runs[0]["status"], "cancelled")
            self.assertEqual(runs[1]["status"], "interrupted")


if __name__ == "__main__":
    unittest.main()
