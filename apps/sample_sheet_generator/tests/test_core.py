"""Unit tests for Illumina MiSeq i100 Series Sample Sheet Generator core and Streamlit UI."""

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
        self.assertEqual(len({w.i7_name for w in neb.wells.values()}), 96)
        self.assertEqual(len({w.i5_name for w in neb.wells.values()}), 96)
        self.assertEqual(neb.wells["A1"].i7_seq, "TTACCGAC")
        self.assertEqual(neb.wells["A1"].i5_seq, "CGAATACG")
        self.assertEqual(neb.wells["A8"].i7_seq, "TCTAGGAG")
        self.assertEqual(neb.wells["A8"].i5_seq, "AGTGACCT")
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
        out = apply_affix(names, ["A1", "B1", "C1"], suffix="-194")
        self.assertEqual(out["A1"], "1588791-CMV-194")
        self.assertEqual(out["B1"], "1591860-CMV-194")
        self.assertEqual(out["C1"], "")

    def test_custom_plate_template_import_save_and_delete(self) -> None:
        plate = parse_plate_csv(plate_template_csv(), name="My Custom Kit", vendor="Lab")
        self.assertEqual(len(plate.wells), 3)
        self.assertEqual(plate.index1_cycles, 8)
        self.assertEqual(plate.index2_cycles, 8)

        # Reject non-template CSVs cleanly (no legacy MiSeq [Data] parser)
        with self.assertRaises(ValueError):
            parse_plate_csv("[Header]\nExperiment Name,Dummy\n[Data]\nSample_Well,index\nA1,TTACCGAC\n", name="Bad")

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
    def test_two_channel_balance_neb_e6440(self) -> None:
        neb = next(p for p in discover_plates() if p.id == "neb_e6440_set1")

        def check(wells: list[str]):
            return evaluate_two_channel_balance(
                [neb.wells[w].i7_seq for w in wells],
                [neb.wells[w].i5_seq for w in wells],
            )

        # 1-plex & A8+B8 have dark all-G cycles -> fail (red)
        self.assertEqual(check(["A8"]).status, "fail")
        self.assertEqual(check(["A8", "B8"]).status, "fail")
        self.assertFalse(check(["A8", "B8"]).meets_minimum)
        # GG at start (e.g. H2 starts with GG in i7) -> explicit registration risk callout
        h2 = check(["H2"])
        self.assertEqual(h2.status, "fail")
        self.assertTrue(any("cycles 1 & 2" in msg for msg in h2.critical))
        # Valid 2-plex (A1+A5 has >=1 channel active on every cycle, no dark cycles) -> suboptimal (amber)
        a1_a5 = check(["A1", "A5"])
        self.assertEqual(a1_a5.status, "suboptimal")
        self.assertTrue(a1_a5.meets_minimum)
        # Column 5 alone meets minimum (blue active at i5 cycle 1) -> suboptimal (amber), not fail
        col5 = check([f"{r}5" for r in "ABCDEFGH"])
        self.assertEqual(col5.status, "suboptimal")
        self.assertTrue(col5.meets_minimum)
        self.assertTrue(any("Index2 / i5" in msg and "blue signal only" in msg for msg in col5.advisory))
        # Balanced 3-plex (A1+A2+B9), 4-plex (A6-D6), & full column 8 -> optimal (teal)
        self.assertEqual(check(["A1", "A2", "B9"]).status, "optimal")
        self.assertEqual(check(["A6", "B6", "C6", "D6"]).status, "optimal")
        self.assertEqual(check([f"{r}8" for r in "ABCDEFGH"]).status, "optimal")

        # Compatible next-well guidance up to 8-plex (stops once optimal)
        well_seqs = {w_id: (w.i7_seq, w.i5_seq) for w_id, w in neb.wells.items()}
        s1 = find_compatible_next_wells(["A1"], well_seqs)
        self.assertEqual(len(s1.optimal_wells), 0)
        self.assertEqual(len(s1.valid_min_wells), 49)
        self.assertIn("A5", s1.valid_min_wells)

        s2 = find_compatible_next_wells(["A1", "A5"], well_seqs)
        self.assertEqual(len(s2.optimal_wells), 1)
        self.assertEqual(len(s2.valid_min_wells), 0)

        # Once optimal (or >= 8 wells), no extra highlights are shown
        s_opt = find_compatible_next_wells(["A1", "A2", "B9"], well_seqs)
        self.assertEqual(s_opt.optimal_wells, set())
        self.assertEqual(s_opt.valid_min_wells, set())
        s_8 = find_compatible_next_wells([f"{r}5" for r in "ABCDEFGH"], well_seqs, max_guided_plex=8)
        self.assertEqual(s_8.optimal_wells, set())
        self.assertEqual(s_8.valid_min_wells, set())

    def test_override_cycles_and_rc(self) -> None:
        self.assertEqual(compute_override_cycles(151, 151, 8, 8), "R1:Y151;I1:I8;I2:I8;R2:Y151")
        self.assertEqual(compute_override_cycles(301, 301, 8, 8), "R1:Y301;I1:I8;I2:I8;R2:Y301")
        self.assertEqual(compute_override_cycles(151, 151, 10, 10), "R1:Y151;I1:I10;I2:I10;R2:Y151")
        self.assertEqual(compute_override_cycles(101, 0, 8, 8), "R1:Y101;I1:I8;I2:I8")
        self.assertEqual(reverse_complement("CGAATACG"), "CGTATTCG")
        self.assertEqual(resolve_index2_for_output("CGAATACG", "Forward", "Forward"), "CGAATACG")
        self.assertEqual(
            resolve_index2_for_output("CGAATACG", "Forward", "ReverseComplement"), "CGTATTCG"
        )

    def test_generate_csv_and_rc_orientation(self) -> None:
        settings = RunSettings(run_name="Run_194")
        recs = [
            SampleRecord("A8", "1588791-CMV-194", "S791", "TCTAGGAG", "S529", "AGTGACCT"),
            SampleRecord("B8", "1591860-CMV-194", "S726", "TGCGTAAC", "S577", "AGCCTATC"),
        ]
        csv_fwd = generate_sample_sheet_csv(settings, recs, plate_index2_orientation="Forward")
        self.assertIn("[Header]\nFileFormatVersion,2\nRunName,Run_194\n", csv_fwd)
        self.assertIn(
            "InstrumentPlatform,MiSeqi100Series\nIndexOrientation,Forward\nAnalysisLocation,Local\n",
            csv_fwd,
        )
        self.assertIn("OverrideCycles,R1:Y151;I1:I8;I2:I8;R2:Y151\n", csv_fwd)
        self.assertIn("1588791-CMV-194,TCTAGGAG,AGTGACCT\n", csv_fwd)

        settings.index_orientation = "ReverseComplement"
        csv_rc = generate_sample_sheet_csv(settings, recs, plate_index2_orientation="Forward")
        self.assertIn("IndexOrientation,ReverseComplement\n", csv_rc)
        self.assertIn(f"1588791-CMV-194,TCTAGGAG,{reverse_complement('AGTGACCT')}\n", csv_rc)

    def test_validation_errors_and_warnings(self) -> None:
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

        masked_settings = RunSettings(
            run_name="Run_Masked",
            index1_cycles=10,
            index2_cycles=10,
            override_cycles_manual=True,
            override_cycles="R1:Y151;I1:I8N2;I2:I8N2;R2:Y151",
        )
        good_recs = [
            SampleRecord("A1", "Sample_1", "S762", "TTACCGAC", "S512", "CGAATACG"),
            SampleRecord("B1", "Sample_2", "S713", "TCGTCTGA", "S586", "GTCCTTGA"),
        ]
        masked_res = validate_sample_sheet(masked_settings, good_recs)
        self.assertTrue(masked_res.is_valid, f"Unexpected errors: {masked_res.errors}")

        dark_recs = [
            SampleRecord("A1", "A" * 45, "i7_1", "GTTACCGA", "i5_1", "CGAATACG"),
            SampleRecord("B1", "Sample_Two", "i7_2", "GTCGTCTG", "i5_2", "GTCCTTGA"),
        ]
        dark_res = validate_sample_sheet(RunSettings(run_name="Run_Dark"), dark_recs)
        self.assertTrue(dark_res.is_valid)
        self.assertTrue(any("all-'G'" in w for w in dark_res.warnings))
        self.assertTrue(any("40 characters" in w for w in dark_res.warnings))


class TestStreamlitAppSmoke(unittest.TestCase):
    def test_end_to_end_wizard_flow(self) -> None:
        from streamlit.testing.v1 import AppTest

        app_path = Path(__file__).resolve().parents[3] / "app.py"
        at = AppTest.from_file(str(app_path), default_timeout=20)
        at.run()
        self.assertEqual(len(at.exception), 0, f"Home exception: {at.exception}")

        # Open Illumina Sample Sheet Generator from Hub home
        at.button(key="open_app_sample_sheet_generator").click().run()
        self.assertEqual(len(at.exception), 0, f"Step 1 exception: {at.exception}")
        self.assertEqual(at.session_state["active_app"], "sample_sheet_generator")
        self.assertEqual(at.session_state["ssg_step"], "plate")

        # Select 2 wells with dark all-G cycle (A8+B8) -> single-line dark-cycle pill, no bulky banner, Next still enabled
        at.button(key="ssg_well_A8").click().run()
        at.button(key="ssg_well_B8").click().run()
        self.assertEqual(at.session_state["ssg_selected_wells"], {"A8", "B8"})
        self.assertEqual(len(at.error), 0)
        self.assertEqual(len(at.warning), 0)
        self.assertTrue(any("Dark cycle(s):" in m.value for m in at.markdown))
        self.assertFalse(at.button(key="ssg_step1_next").disabled)

        # Toggle column 8 header -> selects all 8 wells in col 8 -> optimal pill!
        at.button(key="ssg_hdr_col_8").click().run()
        self.assertEqual(len(at.session_state["ssg_selected_wells"]), 8)
        self.assertTrue(any("2-ch optimal" in m.value for m in at.markdown))

        # Advance to Step 2: Sample Names
        at.button(key="ssg_step1_next").click().run()
        self.assertEqual(len(at.exception), 0, f"Step 2 exception: {at.exception}")
        self.assertEqual(at.session_state["ssg_step"], "samples")

        # Populate names & apply suffix via toolbar
        for idx, row_letter in enumerate("ABCDEFGH", start=1):
            at.session_state["ssg_sample_names"][f"{row_letter}8"] = f"Sample{idx}"
        at.run()
        at.text_input(key="ssg_batch_suffix").input("-194").run()
        at.button(key="ssg_apply_affix_btn").click().run()
        self.assertEqual(len(at.exception), 0, f"Step 2 affix exception: {at.exception}")
        self.assertEqual(at.session_state["ssg_sample_names"]["A8"], "Sample1-194")

        # Advance to Step 3: Run Options
        at.button(key="ssg_step2_next").click().run()
        self.assertEqual(len(at.exception), 0, f"Step 3 exception: {at.exception}")
        self.assertEqual(at.session_state["ssg_step"], "options")

        # Enter RunName and switch preset to 2x301
        at.text_input(key="ssg_opt_run_name").input("Run_194").run()
        at.selectbox(key="ssg_opt_cycle_preset").select("2 × 301 bp (600-cycle kit)").run()
        self.assertEqual(at.session_state["ssg_settings"].read1_cycles, 301)
        self.assertEqual(
            at.session_state["ssg_settings"].effective_override_cycles,
            "R1:Y301;I1:I8;I2:I8;R2:Y301",
        )

        # Advance to Step 4: Review & Download
        at.button(key="ssg_step3_review").click().run()
        self.assertEqual(len(at.exception), 0, f"Step 4 exception: {at.exception}")
        self.assertEqual(at.session_state["ssg_step"], "review")
        code_blocks = [c.value for c in at.code]
        self.assertTrue(any("Sample1-194,TCTAGGAG,AGTGACCT" in b for b in code_blocks))
        self.assertTrue(any("OverrideCycles,R1:Y301;I1:I8;I2:I8;R2:Y301" in b for b in code_blocks))


if __name__ == "__main__":
    unittest.main()
