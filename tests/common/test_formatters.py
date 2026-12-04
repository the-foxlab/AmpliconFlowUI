"""Pure-logic tests for WorkflowHub.common.formatters."""

from __future__ import annotations

import unittest

from WorkflowHub.common.formatters import format_elapsed, format_mtime, format_size


class TestCommonFormatters(unittest.TestCase):
    def test_format_elapsed(self) -> None:
        self.assertEqual(format_elapsed(None), "—")
        self.assertEqual(format_elapsed("not-a-date"), "—")
        self.assertEqual(
            format_elapsed("2026-01-01T10:00:00+00:00", "2026-01-01T10:05:09+00:00"),
            "5m 09s",
        )
        self.assertEqual(
            format_elapsed("2026-01-01T10:00:00+00:00", "2026-01-01T12:03:04+00:00"),
            "2h 03m 04s",
        )

    def test_format_size(self) -> None:
        self.assertEqual(format_size(0), "0 B")
        self.assertEqual(format_size(512), "512 B")
        self.assertEqual(format_size(2048), "2.0 KB")
        self.assertEqual(format_size(5 * 1024 * 1024), "5.0 MB")

    def test_format_mtime(self) -> None:
        self.assertEqual(format_mtime(0), "")
        self.assertTrue(len(format_mtime(1_700_000_000.0)) > 0)


if __name__ == "__main__":
    unittest.main()
