"""Pure-logic tests for AmpliconFlow FASTA/BED validation, FASTQ pairing, and sample sheet resolution."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from WorkflowHub.apps.amplicon_flow.core.discovery import TargetPanel
from WorkflowHub.apps.amplicon_flow.core.sample_sheet import (
    collect_fastq_pairs,
    load_existing_sheet_as_rows,
    prefill_sample_rows,
    read_bed_names,
    read_fasta_names,
    resolve_rows_to_sheet_records,
    validate_fasta_bed_pair,
    write_sample_sheet,
)


class TestSampleSheet(unittest.TestCase):
    def test_fasta_bed_validation_and_cache_invalidation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fasta = root / "HSV1.fasta"
            bed_ok = root / "HSV1.bed"
            bed_bad = root / "bad.bed"

            fasta.write_text(">UL23 desc\nACGT\n>UL30\nTGCA\n", encoding="utf-8")
            bed_ok.write_text("# comment\nUL23\t0\t100\nUL30\t10\t200\n", encoding="utf-8")
            bed_bad.write_text("UL97\t0\t100\n", encoding="utf-8")

            self.assertEqual(read_fasta_names(fasta), ["UL23", "UL30"])
            self.assertEqual(read_bed_names(bed_ok), ["UL23", "UL30"])

            ok, _, _, unknown = validate_fasta_bed_pair(fasta, bed_ok)
            self.assertTrue(ok)
            self.assertEqual(unknown, [])

            ok_bad, _, _, unknown_bad = validate_fasta_bed_pair(fasta, bed_bad)
            self.assertFalse(ok_bad)
            self.assertEqual(unknown_bad, ["UL97"])

            # Modifying FASTA content invalidates cached stat key
            fasta.write_text(">UL23\nACGT\n>UL30\nTGCA\n>UL97\nAAAA\n", encoding="utf-8")
            ok_after, _, _, _ = validate_fasta_bed_pair(fasta, bed_bad)
            self.assertTrue(ok_after)

    def test_fastq_pairing_prefill_resolve_and_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fq = root / "Fastq"
            fq.mkdir()
            for name in (
                "SampleA_S1_L001_R1_001.fastq.gz",
                "SampleA_S1_L001_R2_001.fastq.gz",
                "SampleB_R1.fastq.gz",
                "SampleB_R2.fastq.gz",
                "Orphan_S2_L001_R1_001.fastq.gz",
                "Undetermined_S0_L001_R1_001.fastq.gz",
                "Undetermined_S0_L001_R2_001.fastq.gz",
            ):
                (fq / name).write_bytes(b"")

            pairs = collect_fastq_pairs(fq)
            self.assertNotIn("Undetermined", pairs)
            self.assertEqual(set(pairs.keys()), {"SampleA", "SampleB", "Orphan"})

            fasta = root / "HSV1_UL23.fasta"
            bed = root / "HSV1_UL23.bed"
            db = root / "herpes.db"
            fasta.write_text(">UL23\nACGT\n", encoding="utf-8")
            bed.write_text("UL23\t0\t10\n", encoding="utf-8")
            db.write_bytes(b"")

            panel = TargetPanel(name="HSV1_UL23", fasta_path=fasta, bed_path=bed)
            rows, incomplete = prefill_sample_rows(fq, default_panel=panel, default_respro_db=db)
            self.assertEqual(incomplete, ["Orphan"])
            self.assertEqual([r["sample"] for r in rows], ["SampleA", "SampleB"])

            records, errs = resolve_rows_to_sheet_records(
                rows=rows, panels=[panel], respro_dbs=[db], all_beds=[bed], use_bed_override=False
            )
            self.assertEqual(errs, [])
            self.assertEqual(len(records), 2)

            # Write and reload roundtrip
            out_csv = root / "sheet.csv"
            write_sample_sheet(records, out_csv)
            reloaded = load_existing_sheet_as_rows(out_csv, panels=[panel], respro_dbs=[db])
            self.assertEqual([r["sample"] for r in reloaded], ["SampleA", "SampleB"])
            self.assertEqual(reloaded[0]["target"], "HSV1_UL23")
            self.assertEqual(reloaded[0]["respro_db"], "herpes.db")

            # Validation catches bad sample name & duplicates
            bad_rows = [
                {**rows[0], "sample": "bad name!"},
                {**rows[1], "sample": "Dup"},
                {**rows[1], "sample": "Dup"},
            ]
            _, bad_errs = resolve_rows_to_sheet_records(
                rows=bad_rows, panels=[panel], respro_dbs=[db], all_beds=[bed]
            )
            self.assertTrue(any("invalid sample name" in e for e in bad_errs))
            self.assertTrue(any("Duplicate sample name" in e for e in bad_errs))


if __name__ == "__main__":
    unittest.main()
