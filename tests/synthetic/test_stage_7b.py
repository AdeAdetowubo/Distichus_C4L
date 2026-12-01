"""Synthetic tests for Stage 7B exploratory metric helpers."""

import importlib.util
import unittest
from pathlib import Path

import numpy as np


MODULE_PATH = Path(__file__).parents[2] / "src/spectral/pilot_stage_7b.py"
SPEC = importlib.util.spec_from_file_location("pilot_stage_7b", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class Stage7BSyntheticTests(unittest.TestCase):
    def test_window_selection_is_explicit_and_inclusive(self):
        wavelength = np.asarray([299.0, 300.0, 500.0, 700.0, 701.0])
        reflection = np.asarray([1.0, -2.0, 3.0, 4.0, 5.0])
        selected_wavelength, selected_reflection = MODULE.select_window(
            wavelength, reflection
        )
        np.testing.assert_array_equal(
            selected_wavelength, np.asarray([300.0, 500.0, 700.0])
        )
        np.testing.assert_array_equal(
            selected_reflection, np.asarray([-2.0, 3.0, 4.0])
        )

    def test_metrics_preserve_negative_values(self):
        wavelength = np.asarray([300.0, 400.0, 500.0, 700.0])
        reflection = np.asarray([-2.0, 4.0, -1.0, 5.0])
        metrics = MODULE.calculate_metrics(wavelength, reflection)
        self.assertEqual(metrics["window_negative_count"], 2)
        self.assertAlmostEqual(metrics["window_mean"], 1.5)
        self.assertAlmostEqual(
            metrics["window_integrated_signal"], 650.0
        )

    def test_nonfinite_window_values_are_counted_and_excluded_from_metrics(self):
        wavelength = np.asarray([300.0, 400.0, 500.0])
        reflection = np.asarray([1.0, np.nan, -1.0])
        metrics = MODULE.calculate_metrics(wavelength, reflection)
        self.assertEqual(metrics["window_raw_observation_count"], 3)
        self.assertEqual(metrics["window_nonfinite_count"], 1)
        self.assertEqual(metrics["window_observation_count"], 2)
        self.assertEqual(metrics["window_negative_count"], 1)

    def test_incomplete_suffix_groups_are_not_filled(self):
        arrays = {"SYN_1": (None, None), "SYN_3": (None, None)}
        metrics = {
            "SYN_1": {
                "window_mean": 1.0,
                "window_integrated_signal": 2.0,
                "window_peak_reflection": 3.0,
                "window_peak_wavelength": 4.0,
            },
            "SYN_3": {
                "window_mean": 1.5,
                "window_integrated_signal": 2.5,
                "window_peak_reflection": 3.5,
                "window_peak_wavelength": 4.5,
            },
        }
        rows = MODULE.suffix_comparisons(arrays, metrics)
        one_two = next(row for row in rows if row["left_suffix"] == "1" and row["right_suffix"] == "2")
        one_three = next(row for row in rows if row["left_suffix"] == "1" and row["right_suffix"] == "3")
        self.assertEqual(one_two["comparison_status"], "incomplete_group")
        self.assertEqual(one_three["comparison_status"], "comparable")


if __name__ == "__main__":
    unittest.main()
