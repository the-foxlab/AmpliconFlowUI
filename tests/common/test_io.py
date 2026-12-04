"""Pure-logic tests for WorkflowHub.common.io."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from WorkflowHub.common.io import (
    sanitize_slug,
    utc_now_iso,
    write_json_atomic,
    write_text_atomic,
)


class TestCommonIO(unittest.TestCase):
    def test_sanitize_slug(self) -> None:
        self.assertEqual(sanitize_slug("  Run 194 / Test! ", allow_dot=True), "Run_194_Test")
        self.assertEqual(sanitize_slug("My Plate (E6442)", lower=True), "my_plate_e6442")
        self.assertEqual(sanitize_slug("...---...", allow_dot=True, fallback="fb"), "fb")
        self.assertEqual(sanitize_slug("a.b-c_1", allow_dot=True), "a.b-c_1")
        self.assertEqual(sanitize_slug("a.b-c_1", allow_dot=False), "a_b-c_1")

    def test_write_text_and_json_atomic(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "nested" / "config.txt"
            write_text_atomic(target, "hello\n")
            self.assertEqual(target.read_text(encoding="utf-8"), "hello\n")

            # Overwrite leaves no temp files behind
            write_text_atomic(target, "updated\n")
            self.assertEqual(target.read_text(encoding="utf-8"), "updated\n")
            self.assertEqual([p.name for p in target.parent.iterdir()], ["config.txt"])

            json_target = root / "status.json"
            write_json_atomic(json_target, {"status": "running", "pid": 123})
            self.assertEqual(json.loads(json_target.read_text(encoding="utf-8")), {"status": "running", "pid": 123})

    def test_utc_now_iso(self) -> None:
        ts = utc_now_iso()
        parsed = datetime.fromisoformat(ts)
        self.assertIsNotNone(parsed.tzinfo)


if __name__ == "__main__":
    unittest.main()
