"""Pure-logic tests for AmpliconFlow dynamic config.yaml parsing, diffing, and atomic updates."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from WorkflowHub.apps.amplicon_flow.core.config_io import (
    diff_configs,
    parse_workflow_config_schema,
    read_config_yaml,
    sync_config_with_workflow_defaults,
    update_config_yaml_in_place,
)

SAMPLE_WORKFLOW_YAML = """\
# Paths
sample_sheet: input/sample_sheet.csv
res_dir: results/default

# Alignment & Trimming
min_depth: 20 # minimum read depth
min_af: 0.05 # minimum allele frequency
enable_masking: True # mask primers
extra_args: "--foo # not a comment" # real inline comment
targets: ["UL23", "UL30"]
"""


class TestConfigIO(unittest.TestCase):
    def test_parse_schema_sections_and_inline_comments(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wf_cfg = Path(tmp) / "workflow_config.yaml"
            wf_cfg.write_text(SAMPLE_WORKFLOW_YAML, encoding="utf-8")

            sections, defaults = parse_workflow_config_schema(wf_cfg)
            self.assertEqual(len(sections), 1)
            self.assertEqual(sections[0].title, "Alignment & Trimming")
            keys = [f.key for f in sections[0].fields]
            self.assertEqual(keys, ["min_depth", "min_af", "enable_masking", "extra_args", "targets"])
            self.assertNotIn("sample_sheet", keys)
            self.assertNotIn("res_dir", keys)

            by_key = {f.key: f for f in sections[0].fields}
            self.assertEqual(by_key["min_depth"].help_text, "minimum read depth")
            self.assertEqual(by_key["extra_args"].help_text, "real inline comment")
            self.assertEqual(defaults["targets"], ["UL23", "UL30"])

    def test_update_in_place_preserves_comments_and_roundtrips_special_strings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "active_config.yaml"
            cfg.write_text(SAMPLE_WORKFLOW_YAML, encoding="utf-8")

            update_config_yaml_in_place(
                {
                    "min_depth": 50,
                    "enable_masking": False,
                    "extra_args": 'val: with # hash and "quote" and \\slash',
                    "new_key": "added",
                },
                config_path=cfg,
                remove_keys={"targets"},
            )
            raw = cfg.read_text(encoding="utf-8")
            self.assertIn("# Alignment & Trimming", raw)
            self.assertIn("# minimum read depth", raw)
            self.assertIn("# real inline comment", raw)

            parsed = read_config_yaml(cfg)
            self.assertEqual(parsed["min_depth"], 50)
            self.assertFalse(parsed["enable_masking"])
            self.assertEqual(parsed["extra_args"], 'val: with # hash and "quote" and \\slash')
            self.assertEqual(parsed["new_key"], "added")
            self.assertNotIn("targets", parsed)

    def test_diff_and_sync_preserves_path_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wf_cfg = Path(tmp) / "workflow.yaml"
            active_cfg = Path(tmp) / "active.yaml"
            wf_cfg.write_text(SAMPLE_WORKFLOW_YAML, encoding="utf-8")
            active_cfg.write_text(
                "sample_sheet: custom/sheet.csv\n"
                "res_dir: custom/res\n"
                "min_depth: 99\n"
                "obsolete_param: 123\n",
                encoding="utf-8",
            )

            diff = diff_configs(read_config_yaml(wf_cfg), read_config_yaml(active_cfg))
            self.assertIn("min_depth", diff["modified"])
            self.assertIn("min_af", diff["missing_in_active"])
            self.assertIn("obsolete_param", diff["only_in_active"])

            res = sync_config_with_workflow_defaults(
                config_path=active_cfg,
                workflow_config_path=wf_cfg,
                reset_all=False,
                prune_removed=True,
            )
            self.assertEqual(res["removed"], 1)
            self.assertGreaterEqual(res["updated"], 3)

            synced = read_config_yaml(active_cfg)
            self.assertEqual(synced["sample_sheet"], "custom/sheet.csv")
            self.assertEqual(synced["res_dir"], "custom/res")
            self.assertEqual(synced["min_depth"], 99)  # custom value preserved
            self.assertEqual(synced["min_af"], 0.05)  # missing default added
            self.assertNotIn("obsolete_param", synced)


if __name__ == "__main__":
    unittest.main()
