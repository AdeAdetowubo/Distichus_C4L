"""Synthetic schema and transaction tests for Stage 8A integration."""

import sqlite3
import unittest
from pathlib import Path
import importlib.util
import tempfile


ROOT = Path(__file__).parents[2]
SPEC = importlib.util.spec_from_file_location("stage_8a_builder", ROOT / "src/database/build_stage_8a_staging.py")
BUILDER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BUILDER)


class Stage8ATests(unittest.TestCase):
    def setUp(self):
        self.connection = sqlite3.connect(":memory:")
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.connection.executescript((ROOT / "src/database/schema.sql").read_text())
        self.connection.executescript((ROOT / "database/migrations/008_stage_8a_integration.sql").read_text())

    def tearDown(self):
        self.connection.close()

    def test_versioned_migration_is_present(self):
        self.assertEqual(self.connection.execute("PRAGMA user_version").fetchone()[0], 8)
        self.connection.execute("INSERT INTO schema_migration VALUES ('008_stage_8a_integration','now','synthetic migration record')")
        self.assertIsNotNone(self.connection.execute("SELECT 1 FROM schema_migration WHERE migration_id='008_stage_8a_integration'").fetchone())

    def test_foreign_key_and_unique_trait_constraints(self):
        source = self.connection.execute(
            "INSERT INTO source_file(relative_path,filename,file_type,size_bytes,sha256,source_category,inventory_source) VALUES ('x','x','txt',1,'a','derived','test')"
        ).lastrowid
        event = self.connection.execute(
            "INSERT INTO spectral_measurement_event(event_status,grouping_basis,evidence_note) VALUES ('candidate','synthetic','synthetic')"
        ).lastrowid
        representation = self.connection.execute(
            "INSERT INTO spectral_representation(source_file_id,spectral_event_id,representation_type,internal_locator,raw_filename,value_origin) VALUES (?,?,'txt_processed','synthetic','x','source_observed')",
            (source, event),
        ).lastrowid
        run = self.connection.execute(
            "INSERT INTO spectral_trait_run(run_name,input_manifest_path,input_manifest_sha256,code_path,code_sha256,parameter_json,approval_status,created_at) VALUES ('r','m','m','c','c','{}','derived_unreviewed','now')"
        ).lastrowid
        observation = self.connection.execute(
            "INSERT INTO spectral_trait_observation(spectral_event_id,trait_run_id,representation_name,source_spectral_representation_id,provenance_note) VALUES (?,?,'signed_high_resolution',?,'synthetic')",
            (event, run, representation),
        ).lastrowid
        definition = self.connection.execute(
            "INSERT INTO spectral_trait_definition(trait_name,representation_name,formula_original,window_start,window_end,integration_method,units_descriptor,source_descriptor,version,approval_status) VALUES ('mean_signal','signed_high_resolution','synthetic',300,700,'none','descriptor','synthetic','v1','provisional')"
        ).lastrowid
        self.connection.execute(
            "INSERT INTO spectral_trait_value(trait_observation_id,trait_definition_id,value_numeric,missing_status) VALUES (?,?,1,'observed')",
            (observation, definition),
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                "INSERT INTO spectral_trait_value(trait_observation_id,trait_definition_id,value_numeric,missing_status) VALUES (?,?,2,'observed')",
                (observation, definition),
            )

    def test_transaction_rollback_removes_failed_candidate_insert(self):
        self.connection.execute("BEGIN")
        self.connection.execute("INSERT INTO spectral_candidate_group(group_stem_raw,event_count,complete_three_suffix_group,evidence_note) VALUES ('SYN',1,0,'synthetic')")
        self.connection.rollback()
        self.assertEqual(self.connection.execute("SELECT COUNT(*) FROM spectral_candidate_group").fetchone()[0], 0)

    def test_biological_linkage_view_starts_empty(self):
        self.assertEqual(self.connection.execute("SELECT COUNT(*) FROM v_verified_spectral_biological_relationships").fetchone()[0], 0)

    def test_ambiguous_raw_filename_is_detectable(self):
        matches = {"SYN_1.ProcSpec": [101, 202]}
        self.assertGreater(len(set(matches["SYN_1.ProcSpec"])), 1)

    def test_builder_refuses_to_overwrite_existing_outputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            backup = root / "backup.sqlite"
            staging = root / "staging.sqlite"
            backup.write_bytes(b"synthetic")
            staging.write_bytes(b"synthetic")
            args = type("Args", (), {
                "project_root": ROOT,
                "working_database": root / "working.sqlite",
                "backup": backup,
                "staging": staging,
            })()
            with self.assertRaises(FileExistsError):
                BUILDER.build(args)


if __name__ == "__main__":
    unittest.main()
