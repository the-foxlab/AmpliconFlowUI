"""Pure-logic unit tests for Illumina MiSeq i100 Series Sample Sheet Generator."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from WorkflowHub.apps.sample_sheet_generator.core import (
    RunSettings,
    SampleRecord,
    apply_affix,
    compute_override_cycles,
    delete_custom_plate,
    discover_plates,
    evaluate_two_channel_balance,
    find_compatible_next_wells,
    generate_sample_sheet_csv,
    normalize_well_id,
    ordered_wells,
    parse_plate_csv,
    plate_template_csv,
    resolve_index2_for_output,
    reverse_complement,
    save_custom_plate,
    sort_wells,
    validate_sample_sheet,
)


class TestPlates(unittest.TestCase):
    def test_builtin_neb_e6440_plate_complete_and_unique(self) -> None:
        plates = discover_plates()
        neb = next((p for p in plates if p.id == "neb_e6440_set1"), None)
        self.assertIsNotNone(neb)
        assert neb is not None
        self.assertEqual(len(neb.wells), 96)
        self.assertEqual(neb.index1_cycles, 8)
        self.assertEqual(neb.index2_cycles, 8)
        self.assertEqual(neb.adapter_read1, "AGATCGGAAGAGCACACGTCTGAACTCCAGTCA")
        self.assertEqual(neb.adapter_read2, "AGATCGGAAGAGCGTCGTGTAGGGAAAGAGTGT")
        self.assertEqual(len({w.i7_seq for w in neb.wells.values()}), 96)
        self.assertEqual(len({w.i5_seq for w in neb.wells.values()}), 96)
        self.assertEqual(neb.wells["A1"].i7_seq, "TTACCGAC")
        self.assertEqual(neb.wells["A1"].i5_seq, "CGAATACG")
        self.assertEqual(neb.wells["D12"].i7_seq, "TGGTGAAG")
        self.assertEqual(neb.wells["D12"].i5_seq, "CTTACAGC")

    def test_column_ordering_and_affix(self) -> None:
        self.assertEqual(normalize_well_id("a01"), "A1")
        self.assertEqual(normalize_well_id("H12"), "H12")
        with self.assertRaises(ValueError):
            normalize_well_id("I1")

        col_order = ordered_wells()
        self.assertEqual(col_order[:3], ["A1", "B1", "C1"])
        self.assertEqual(col_order[8], "A2")
        self.assertEqual(sort_wells(["B1", "A2", "A1"]), ["A1", "B1", "A2"])

        names = {"A1": "1588791-CMV", "B1": "1591860-CMV-194", "C1": ""}
        out = apply_affix(names, ["A1", "B1", "C1"], prefix="CVG-", suffix="-194")
        self.assertEqual(out["A1"], "CVG-1588791-CMV-194")
        self.assertEqual(out["B1"], "CVG-1591860-CMV-194")
        self.assertEqual(out["C1"], "")

    def test_custom_plate_import_save_delete_and_edge_cases(self) -> None:
        plate = parse_plate_csv(plate_template_csv(), name="My Custom Kit", vendor="Lab")
        self.assertEqual(len(plate.wells), 3)
        self.assertEqual(plate.index1_cycles, 8)
        self.assertEqual(plate.index2_cycles, 8)

        # Semicolon-delimited + UTF-8 BOM support
        semi = "\ufeffWell;Index;Index2\nA1;TTACCGAC;CGAATACG\nB1;TCGTCTGA;GTCCTTGA\n"
        semi_plate = parse_plate_csv(semi, name="Semi Kit")
        self.assertEqual(len(semi_plate.wells), 2)

        # Reject legacy non-template CSV, inconsistent lengths, and partial Index2
        with self.assertRaises(ValueError):
            parse_plate_csv("[Header]\nExperiment Name,Dummy\n[Data]\nSample_Well,index\nA1,TTACCGAC\n", name="Bad")
        with self.assertRaises(ValueError):
            parse_plate_csv("Well,Index\nA1,ACGTACGT\nB1,ACGT\n", name="MismatchLen")
        with self.assertRaises(ValueError):
            parse_plate_csv("Well,Index,Index2\nA1,TTACCGAC,CGAATACG\nB1,TCGTCTGA,\n", name="PartialI5")

        with tempfile.TemporaryDirectory() as tmp:
            custom_dir = Path(tmp) / "custom"
            saved_path = save_custom_plate(plate, custom_dir=custom_dir)
            self.assertTrue(saved_path.is_file())
            reloaded = discover_plates(plates_dir=Path(tmp))
            self.assertEqual(len(reloaded), 1)
            self.assertEqual(reloaded[0].id, plate.id)
            self.assertTrue(delete_custom_plate(plate.id, custom_dir=custom_dir))
            self.assertEqual(discover_plates(plates_dir=Path(tmp)), [])


class TestColorBalanceAndGenerator(unittest.TestCase):
    def test_two_channel_balance_and_bitmask_next_wells(self) -> None:
        neb = next(p for p in discover_plates() if p.id == "neb_e6440_set1")

        def check(wells: list[str]):
            return evaluate_two_channel_balance(
                [neb.wells[w].i7_seq for w in wells],
                [neb.wells[w].i5_seq for w in wells],
            )

        self.assertEqual(check(["A8"]).status, "fail")
        self.assertEqual(check(["A8", "B8"]).status, "fail")
        self.assertFalse(check(["A8", "B8"]).meets_minimum)

        h2 = check(["H2"])
        self.assertEqual(h2.status, "fail")
        self.assertTrue(any("cycles 1 & 2" in msg for msg in h2.critical))
        self.assertIn("GG start", h2.compact_summary())

        a1_a5 = check(["A1", "A5"])
        self.assertEqual(a1_a5.status, "suboptimal")
        self.assertTrue(a1_a5.meets_minimum)

        col5 = check([f"{r}5" for r in "ABCDEFGH"])
        self.assertEqual(col5.status, "suboptimal")
        self.assertTrue(any("Index2 / i5" in msg and "blue signal only" in msg for msg in col5.advisory))

        self.assertEqual(check(["A1", "A2", "B9"]).status, "optimal")
        self.assertEqual(check(["A6", "B6", "C6", "D6"]).status, "optimal")
        self.assertEqual(check([f"{r}8" for r in "ABCDEFGH"]).status, "optimal")

        # Verify fast bitmask next-well suggestions match full evaluation exactly
        well_seqs = {w_id: (w.i7_seq, w.i5_seq) for w_id, w in neb.wells.items()}
        s1 = find_compatible_next_wells(["A1"], well_seqs)
        self.assertEqual(len(s1.optimal_wells), 0)
        self.assertEqual(len(s1.valid_min_wells), 49)
        self.assertIn("A5", s1.valid_min_wells)

        s2 = find_compatible_next_wells(["A1", "A5"], well_seqs)
        self.assertEqual(len(s2.optimal_wells), 1)
        self.assertEqual(len(s2.valid_min_wells), 0)
        opt_well = next(iter(s2.optimal_wells))
        self.assertEqual(check(["A1", "A5", opt_well]).status, "optimal")

        # Once optimal or >= max_guided_plex, no extra highlights
        self.assertEqual(find_compatible_next_wells(["A1", "A2", "B9"], well_seqs).optimal_wells, set())
        self.assertEqual(
            find_compatible_next_wells([f"{r}5" for r in "ABCDEFGH"], well_seqs, max_guided_plex=8).optimal_wells,
            set(),
        )

    def test_override_cycles_and_rc(self) -> None:
        self.assertEqual(compute_override_cycles(151, 151, 8, 8), "R1:Y151;I1:I8;I2:I8;R2:Y151")
        self.assertEqual(compute_override_cycles(301, 301, 8, 8), "R1:Y301;I1:I8;I2:I8;R2:Y301")
        self.assertEqual(compute_override_cycles(101, 0, 8, 8), "R1:Y101;I1:I8;I2:I8")
        self.assertEqual(reverse_complement("CGAATACG"), "CGTATTCG")
        self.assertEqual(resolve_index2_for_output("CGAATACG", "Forward", "Forward"), "CGAATACG")
        self.assertEqual(resolve_index2_for_output("CGAATACG", "Forward", "ReverseComplement"), "CGTATTCG")

    def test_generate_csv_and_rc_orientation(self) -> None:
        settings = RunSettings(run_name="Run_194")
        recs = [
            SampleRecord("A8", "1588791-CMV-194", "S791", "TCTAGGAG", "S529", "AGTGACCT"),
            SampleRecord("B8", "1591860-CMV-194", "S726", "TGCGTAAC", "S577", "AGCCTATC"),
        ]
        csv_fwd = generate_sample_sheet_csv(settings, recs, plate_index2_orientation="Forward")
        self.assertIn("[Header]\nFileFormatVersion,2\nRunName,Run_194\n", csv_fwd)
        self.assertIn("OverrideCycles,R1:Y151;I1:I8;I2:I8;R2:Y151\n", csv_fwd)
        self.assertIn("1588791-CMV-194,TCTAGGAG,AGTGACCT\n", csv_fwd)

        settings.index_orientation = "ReverseComplement"
        csv_rc = generate_sample_sheet_csv(settings, recs, plate_index2_orientation="Forward")
        self.assertIn("IndexOrientation,ReverseComplement\n", csv_rc)
        self.assertIn(f"1588791-CMV-194,TCTAGGAG,{reverse_complement('AGTGACCT')}\n", csv_rc)

    def test_validation_errors_warnings_and_hamming_collisions(self) -> None:
        settings = RunSettings(
            run_name="",
            override_cycles_manual=True,
            override_cycles="R1:Y150;I1:I8;I2:I8;R2:Y151",
        )
        recs = [
            SampleRecord("A1", "Bad Sample!", "S762", "TTACCGAC", "S512", "CGAATACG"),
            SampleRecord("B1", "Trailing-", "S713", "TCGTCTGA", "S586", "GTCCTTGA"),
        ]
        res = validate_sample_sheet(settings, recs)
        self.assertFalse(res.is_valid)
        self.assertTrue(any("RunName" in e for e in res.errors))
        self.assertTrue(any("OverrideCycles R1 sums to 150" in e for e in res.errors))
        self.assertTrue(any("Bad Sample!" in e for e in res.errors))
        self.assertTrue(any("cannot end with" in e for e in res.errors))

        # Unprefixed OverrideCycles + masked index cycles
        masked_settings = RunSettings(
            run_name="Run_Masked",
            index1_cycles=10,
            index2_cycles=10,
            override_cycles_manual=True,
            override_cycles="Y151;I8N2;I8N2;Y151",
        )
        good_recs = [
            SampleRecord("A1", "Sample_1", "S762", "TTACCGAC", "S512", "CGAATACG"),
            SampleRecord("B1", "Sample_2", "S713", "TCGTCTGA", "S586", "GTCCTTGA"),
        ]
        self.assertTrue(validate_sample_sheet(masked_settings, good_recs).is_valid)

        # Hamming distance == 1 collision warning + dark cycle + >40 char Sample_ID warning
        close_recs = [
            SampleRecord("A1", "A" * 45, "i7_1", "GTTACCGA", "i5_1", "CGAATACG"),
            SampleRecord("B1", "Sample_Two", "i7_2", "GTTACCGT", "i5_2", "CGAATACA"),
        ]
        close_res = validate_sample_sheet(RunSettings(run_name="Run_Close"), close_recs)
        self.assertTrue(close_res.is_valid)
        self.assertTrue(any("Hamming distance" in w for w in close_res.warnings))
        self.assertTrue(any("all-'G'" in w for w in close_res.warnings))
        self.assertTrue(any("40 characters" in w for w in close_res.warnings))


if __name__ == "__main__":
    unittest.main()
