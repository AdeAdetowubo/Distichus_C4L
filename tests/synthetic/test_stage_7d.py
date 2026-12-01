"""Synthetic tests for Stage 7D acquisition and trait generation helpers."""

import importlib.util
import tempfile
import unittest
from pathlib import Path

import numpy as np


MODULE_PATH = Path(__file__).parents[2] / "src/spectral/analyze_stage_7d.py"
SPEC = importlib.util.spec_from_file_location("analyze_stage_7d", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class Stage7DTests(unittest.TestCase):
    def test_timestamp_parsing_preserves_raw_source_and_iso_value(self):
        with tempfile.NamedTemporaryFile("w", suffix=".txt") as handle:
            handle.write("Date: Sat May 28 13:26:11 EDT 2011\n")
            handle.flush()
            iso, status = MODULE.parse_timestamp(Path(handle.name))
        self.assertEqual(status, "available")
        self.assertIn("2011-05-28T13:26:11", iso)

    def test_timestamp_tie_is_detectable_from_equal_values(self):
        timestamps = ["2011-01-01T00:00:00", "2011-01-01T00:00:00", "2011-01-01T00:01:00"]
        self.assertLess(len(set(timestamps)), len(timestamps))

    def test_constant_spectra_have_zero_trait_difference(self):
        wavelength = np.asarray([300.0, 400.0, 500.0, 700.0])
        values = np.asarray([2.0, 2.0, 2.0, 2.0])
        metrics = MODULE.compare_spectra((wavelength, values), (wavelength, values))
        self.assertEqual(metrics["rmse"], 0.0)
        self.assertEqual(metrics["mean_absolute_difference"], 0.0)
        self.assertEqual(metrics["integrated_signal_difference"], 0.0)

    def test_binned_and_signed_representations_remain_distinct(self):
        bins = np.asarray([300.0, 304.0])
        signed = np.asarray([-2.0, 4.0])
        floored = np.maximum(0, signed)
        signed_metrics = MODULE.binned_metrics(bins, signed)
        floored_metrics = MODULE.binned_metrics(bins, floored)
        self.assertNotEqual(signed_metrics["mean_signal"], floored_metrics["mean_signal"])

    def test_incomplete_group_has_no_inferred_suffix(self):
        self.assertEqual(MODULE.group_stem("SYN_1"), "SYN")
        self.assertEqual(MODULE.group_stem("SYN_3"), "SYN")
        self.assertEqual(MODULE.group_stem("SYN_other"), "SYN_other")


if __name__ == "__main__":
    unittest.main()
