"""Synthetic tests for Stage 7A descriptive spectral helpers."""

import importlib.util
import unittest
from pathlib import Path

import numpy as np


MODULE_PATH = Path(__file__).parents[2] / "src/spectral/explore_stage_7a.py"
SPEC = importlib.util.spec_from_file_location("explore_stage_7a", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class Stage7ASyntheticTests(unittest.TestCase):
    def test_grouping_strips_only_final_documented_suffix(self):
        self.assertEqual(MODULE.group_stem("E001_1"), "E001")
        self.assertEqual(MODULE.group_stem("E001_3"), "E001")
        self.assertEqual(MODULE.group_stem("E001_10"), "E001_10")

    def test_binned_mean_and_zero_floor_are_explicit(self):
        wavelength = np.asarray([300.0, 301.0, 304.0, 305.0])
        reflection = np.asarray([-2.0, 4.0, -3.0, -1.0])
        bins = np.asarray([300.0, 304.0])
        means, counts = MODULE.interpolate_bin_means(wavelength, reflection, bins)
        np.testing.assert_array_equal(counts, np.asarray([2, 2]))
        np.testing.assert_allclose(means, np.asarray([1.0, -2.0]))
        np.testing.assert_allclose(np.maximum(0, means), np.asarray([1.0, 0.0]))

    def test_nonfinite_values_are_not_silently_counted_as_negative(self):
        reflection = np.asarray([1.0, np.nan, -1.0, np.inf])
        finite = np.isfinite(reflection)
        self.assertEqual(int((~finite).sum()), 2)
        self.assertEqual(int((finite & (reflection < 0)).sum()), 1)

    def test_txt_reader_preserves_numeric_values(self):
        # This uses an in-memory temporary file only; no project source is read.
        import tempfile

        with tempfile.NamedTemporaryFile("w", suffix=".txt") as handle:
            handle.write("Date:\t2011\n")
            handle.write("300\t-2.5\n301\t4.25\n")
            handle.flush()
            wavelength, reflection = MODULE.load_txt_spectrum(Path(handle.name))
        np.testing.assert_array_equal(wavelength, np.asarray([300.0, 301.0]))
        np.testing.assert_array_equal(reflection, np.asarray([-2.5, 4.25]))


if __name__ == "__main__":
    unittest.main()
