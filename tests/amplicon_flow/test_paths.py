"""Pure-logic tests for AmpliconFlow path configuration and run-ID naming."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from WorkflowHub.apps.amplicon_flow.core.paths import (
    build_project_paths,
    display_run_name,
    make_run_id,
    sanitize_run_name,
)


class TestPaths(unittest.TestCase):
    def test_precedence_cli_over_env_over_yaml_over_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_yaml = root / "project.yaml"
            cfg_yaml.write_text(
                f"workspace_root: {root}\n"
                "results_dir: yaml_results\n"
                "ref_dir: yaml_refs\n"
                "max_cores: 12\n"
                "snakemake_conda_env: yaml_env\n",
                encoding="utf-8",
            )
            paths = build_project_paths(
                argv=["--results-dir", "cli_results", "--max-cores", "8"],
                env={
                    "CVG_PROJECT_CONFIG": str(cfg_yaml),
                    "CVG_RESULTS_DIR": "env_results",
                    "CVG_REF_DIR": "env_refs",
                    "CVG_SNAKEMAKE_ENV": "env_conda",
                },
            )
            self.assertEqual(paths.workspace_root, root.resolve())
            self.assertEqual(paths.results_dir, root.resolve() / "cli_results")
            self.assertEqual(paths.ref_dir, root.resolve() / "env_refs")
            self.assertEqual(paths.max_cores, 8)
            self.assertEqual(paths.snakemake_conda_env, "env_conda")
            self.assertEqual(paths.display_rel(root.resolve() / "cli_results"), "cli_results")

    def test_run_naming_and_unique_run_id(self) -> None:
        self.assertEqual(sanitize_run_name("Run 194 / HSV!"), "Run_194_HSV")
        self.assertEqual(display_run_name("Run_194__20261204_095944"), "Run_194")
        self.assertEqual(display_run_name("Run_194__20261204_095944_2"), "Run_194")
        self.assertEqual(display_run_name("PlainRun"), "PlainRun")

        with tempfile.TemporaryDirectory() as tmp:
            res_dir = Path(tmp) / "results"
            runs_dir = Path(tmp) / "runs"
            res_dir.mkdir()
            runs_dir.mkdir()

            rid1 = make_run_id("Run_194", results_root=res_dir, ui_runs_dir=runs_dir)
            self.assertTrue(rid1.startswith("Run_194__"))
            (res_dir / rid1).mkdir()
            rid2 = make_run_id("Run_194", results_root=res_dir, ui_runs_dir=runs_dir)
            self.assertNotEqual(rid1, rid2)


if __name__ == "__main__":
    unittest.main()
