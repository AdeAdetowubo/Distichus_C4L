import json
import unittest

from src.exports.export_stage_9a import json_value, value_bundle


class Stage9AExportHelpersTest(unittest.TestCase):
    def test_agreeing_values_have_scalar_and_agreement_state(self):
        scalar, state, values, count = value_bundle(["E001", "E001"])
        self.assertEqual(scalar, "E001")
        self.assertEqual(state, "agreeing_sources")
        self.assertEqual(count, 2)
        self.assertEqual(json.loads(values), ["E001"])

    def test_conflicting_values_do_not_select_authority(self):
        scalar, state, values, count = value_bundle(["CTAATC", "ACAGTG"])
        self.assertEqual(scalar, "")
        self.assertEqual(state, "conflicting_sources")
        self.assertEqual(count, 2)
        self.assertEqual(json.loads(values), ["CTAATC", "ACAGTG"])

    def test_missing_values_are_not_agreement(self):
        scalar, state, values, count = value_bundle([])
        self.assertEqual(scalar, "")
        self.assertEqual(state, "missing_observed")
        self.assertEqual(count, 0)
        self.assertEqual(json.loads(values), [])

    def test_json_preserves_p090_and_pp090_as_distinct(self):
        value = json_value(["P090", "PP090"])
        self.assertEqual(json.loads(value), ["P090", "PP090"])


if __name__ == "__main__":
    unittest.main()
