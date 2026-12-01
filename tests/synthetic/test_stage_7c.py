"""Synthetic tests for Stage 7C comparison and processing helpers."""

import importlib.util
import unittest
from pathlib import Path

import numpy as np


MODULE_PATH = Path(__file__).parents[2] / "src/spectral/analyze_stage_7c.py"
SPEC = importlib.util.spec_from_file_location("analyze_stage_7c", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class Stage7CSyntheticTests(unittest.TestCase):
    def test_constant_spectra_have_zero_pairwise_error_and_unit_correlation(self):
        wavelength = np.asarray([300.0, 400.0, 500.0, 700.0])
        reflection = np.asarray([2.0, 2.0, 2.0, 2.0])
        metrics = MODULE.compare_spectra(wavelength, reflection, wavelength, reflection)
        self.assertAlmostEqual(metrics["rmse"], 0.0)
        self.assertAlmostEqual(metrics["mean_absolute_difference"], 0.0)
        self.assertAlmostEqual(metrics["integrated_signal_difference"], 0.0)
        self.assertTrue(np.isnan(metrics["spectral_correlation"]) or metrics["spectral_correlation"] == 1.0)

    def test_comparison_metrics_preserve_negative_differences(self):
        wavelength = np.asarray([300.0, 400.0, 500.0, 700.0])
        left = np.asarray([-2.0, 1.0, -1.0, 4.0])
        right = np.asarray([0.0, 1.0, 1.0, 2.0])
        metrics = MODULE.compare_spectra(wavelength, left, wavelength, right)
        self.assertGreater(metrics["rmse"], 0)
        self.assertNotEqual(metrics["integrated_signal_difference"], 0)

    def test_binned_processing_respects_integration_boundaries(self):
        bins = np.asarray([296.0, 300.0, 304.0, 700.0, 704.0])
        values = np.asarray([100.0, 2.0, 4.0, 6.0, 100.0])
        metrics = MODULE.binned_metrics(bins, values)
        # Only 300--700 contributes; 296 and 704 are outside the window.
        self.assertAlmostEqual(metrics["integrated_signal"], 2 * 4 + 4 * 4 + 6 * 0)
        self.assertAlmostEqual(metrics["mean_signal"], 3.0)

    def test_zero_floor_is_separate_from_signed_values(self):
        bins = np.asarray([300.0, 304.0])
        signed = np.asarray([-2.0, 4.0])
        floored = np.maximum(0, signed)
        signed_metrics = MODULE.binned_metrics(bins, signed)
        floored_metrics = MODULE.binned_metrics(bins, floored)
        self.assertNotEqual(signed_metrics["mean_signal"], floored_metrics["mean_signal"])

    def test_incomplete_groups_are_representable_without_filling(self):
        self.assertEqual(MODULE.group_stem("SYN_1"), "SYN")
        self.assertEqual(MODULE.group_stem("SYN_3"), "SYN")
        self.assertEqual(MODULE.group_stem("SYN_4"), "SYN_4")


if __name__ == "__main__":
    unittest.main()
