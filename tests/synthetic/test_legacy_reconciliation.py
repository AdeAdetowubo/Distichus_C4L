"""Synthetic tests for reconciliation evidence classification."""

import unittest

try:
    import xlrd  # noqa: F401
except ImportError:  # pragma: no cover
    xlrd = None


@unittest.skipIf(xlrd is None, "xlrd is not installed")
class LegacyReconciliationSyntheticTests(unittest.TestCase):
    from src.qc.analyze_legacy_reconciliation import spectral_date  # noqa: E402

    spectral_date = staticmethod(spectral_date)

    def test_spectral_date_preserves_raw_header_and_derives_date(self):
        raw, iso = self.spectral_date("Date: Mon Jan 02 03:04:05 EDT 2012\n")
        self.assertEqual(raw, "Mon Jan 02 03:04:05 EDT 2012")
        self.assertEqual(iso, "2012-01-02")

    def test_non_date_header_is_unresolved(self):
        self.assertEqual(self.spectral_date("User: synthetic\n"), ("", ""))
