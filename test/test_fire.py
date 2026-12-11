"""CIFFC first-known/first-large event selection and fire-stage integration."""

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import config, data_fire


def versions(rows):
    result = pd.DataFrame(rows, columns=["fire_id", "date", "size_ha"])
    result["record_start"] = result.date
    result["latitude"] = 50.0
    result["longitude"] = -100.0
    return result


class FireTests(unittest.TestCase):
    def test_status_dates_export_without_reordering_reviewed_archive_observations(self):
        records = versions([
            ("grow", "2020-08-31T23:00:00", 10),
            ("grow", "2020-09-03T12:00:00", 1000),
            ("old", "2020-09-02T12:00:00", 1),
            ("future", "2026-08-31T12:00:00", 1),
        ])
        records["date"] = ["2020-09-01T01:00:00", "2020-09-01T00:00:00",
                           "2020-08-31T12:00:00", "2026-09-01T12:00:00"]
        result = data_fire.standardize_records(records)
        self.assertEqual(result.fire_id.tolist(), ["grow", "grow"])
        self.assertEqual(result.date.tolist(), ["2020-09-01", "2020-09-01"])
        self.assertEqual(result.is_large.tolist(), [1, 0])
        self.assertEqual(result.became_large.tolist(), [0, 1])

    def test_three_histories_keep_only_initial_and_first_large_versions(self):
        records = versions([
            ("small", "2026-06-03T08:00:00", 900),
            ("large", "2026-06-02T08:00:00", 500),
            ("grow", "2026-06-04T08:00:00", 1100),
            ("small", "2026-06-01T08:00:00", 0),
            ("grow", "2026-06-01T08:00:00", 12),
            ("large", "2026-06-01T08:00:00", 1000),
            ("grow", "2026-06-02T08:00:00", 999.9),
            ("large", "2026-06-03T08:00:00", 2000),
            ("grow", "2026-06-03T08:00:00", 1000),
            ("grow", "2026-06-05T08:00:00", 10),
            ("grow", "2026-06-06T08:00:00", 2000),
        ])
        result = data_fire.standardize_records(records)
        self.assertEqual(list(result.columns), list(config.FIRE_EVENT_COLUMNS))
        self.assertEqual(len(result), 4)
        self.assertEqual(result.groupby("fire_id").is_large.apply(list).to_dict(),
                         {"grow": [0, 1], "large": [1], "small": [0]})
        self.assertEqual(result.groupby("fire_id").became_large.apply(list).to_dict(),
                         {"grow": [1, 0], "large": [0], "small": [0]})
        growing = result[result.fire_id.eq("grow")]
        self.assertEqual(growing.date.tolist(), ["2026-06-01", "2026-06-03"])
        self.assertTrue(result.groupby("fire_id").size().le(2).all())

    def test_unknown_sizes_are_skipped_and_leading_unknown_is_not_small(self):
        records = versions([
            ("grow", "2026-06-01", -1),
            ("grow", "2026-06-02", None),
            ("grow", "2026-06-03", 0),
            ("grow", "2026-06-04", -1),
            ("grow", "2026-06-05", 1000),
            ("large", "2026-06-01", ""),
            ("large", "2026-06-02", 1000),
            ("unknown", "2026-06-01", np.inf),
            ("unknown", "2026-06-02", -1),
        ])
        with self.assertLogs(data_fire.LOGGER, level="WARNING") as messages:
            result = data_fire.standardize_records(records)
        self.assertIn("no known size", " ".join(messages.output))
        growing = result[result.fire_id.eq("grow")]
        self.assertEqual(growing.date.tolist(), ["2026-06-03", "2026-06-05"])
        self.assertEqual(growing.is_large.tolist(), [0, 1])
        self.assertEqual(growing.became_large.tolist(), [1, 0])
        initially_large = result[result.fire_id.eq("large")]
        self.assertEqual(initially_large.date.tolist(), ["2026-06-02"])
        self.assertEqual(initially_large.is_large.tolist(), [1])
        self.assertEqual(initially_large.became_large.tolist(), [0])
        self.assertNotIn("unknown", result.fire_id.tolist())
        self.assertFalse(result.isna().any().any())

    def test_extinguished_versions_can_supply_first_large_observation(self):
        records = versions([("fire", "2021-06-28", 30), ("fire", "2021-07-04", 60),
                            ("fire", "2021-07-28", 1000), ("closed", "2021-08-01", 1200)])
        records["stage_of_control_status"] = ["OC", "OC", "EX", "EX"]
        result = data_fire.standardize_records(records)
        fire = result[result.fire_id.eq("fire")]
        self.assertEqual(fire.date.tolist(), ["2021-06-28", "2021-07-28"])
        self.assertEqual(fire.is_large.tolist(), [0, 1])
        self.assertEqual(fire.became_large.tolist(), [1, 0])
        self.assertEqual(result.loc[result.fire_id.eq("closed"), "is_large"].tolist(), [1])

    def test_intraday_transitions_keep_both_rows_and_their_own_coordinates(self):
        records = versions([("fire", "2026-06-01T18:00:00", 1000),
                            ("fire", "2026-06-01T06:00:00", 500)])
        records["latitude"] = [51, 50]
        records["longitude"] = [-101, -100]
        result = data_fire.standardize_records(records)
        self.assertEqual(result.date.tolist(), ["2026-06-01", "2026-06-01"])
        self.assertEqual(result.is_large.tolist(), [0, 1])
        self.assertEqual(result.became_large.tolist(), [1, 0])
        self.assertEqual(result.latitude.tolist(), [50, 51])
        self.assertEqual(result.longitude.tolist(), [-100, -101])

    def test_date_filter_follows_global_selection_and_future_growth_labelling(self):
        records = versions([
            ("old", "2020-04-09", 12), ("grow", "2026-08-31T23:59:59", 1),
            ("grow", "2026-09-03", 1000), ("late", "2026-12-03", 2),
            ("carry_small", "2020-08-31", 1), ("carry_small", "2020-09-02", 2),
            ("carry_small", "2020-09-03", 1000), ("carry_large", "2020-08-30", 1000),
            ("carry_large", "2020-09-02", 2000), ("first_day", "2020-09-01T00:00:00", 0),
        ])
        result = data_fire.standardize_records(records)
        self.assertEqual(result.date.tolist(), ["2020-09-01", "2020-09-03", "2026-08-31"])
        self.assertEqual(result.fire_id.tolist(), ["first_day", "carry_small", "grow"])
        self.assertEqual(result.is_large.tolist(), [0, 1, 0])
        self.assertEqual(result.became_large.tolist(), [0, 0, 1])

    def test_export_dates_come_from_configured_time_windows(self):
        records = versions([("first", "2026-06-01", 1), ("inside", "2026-06-02", 1),
                            ("last", "2026-06-05T23:59:59", 1), ("after", "2026-06-06", 1)])
        windows = {"training_validation": ("2026-06-02", "2026-06-03"),
                   "testing": ("2026-06-04", "2026-06-05")}
        with patch.dict(config.TIME_WINDOWS, windows):
            result = data_fire.standardize_records(records)
        self.assertEqual(result.fire_id.tolist(), ["inside", "last"])
        self.assertEqual(result.date.tolist(), ["2026-06-02", "2026-06-05"])

    def test_threshold_comes_from_shared_configuration(self):
        with patch.object(config, "LARGE_FIRE_THRESHOLD_HA", 50):
            result = data_fire.standardize_records(versions([("fire", "2026-06-01", 49.9),
                                                            ("fire", "2026-06-02", 50)]))
        self.assertEqual(result.is_large.tolist(), [0, 1])
        self.assertEqual(result.became_large.tolist(), [1, 0])

    def test_invalid_source_version_is_skipped_without_backdating_a_corrected_point(self):
        records = versions([("reviewed", "2026-06-01", 10), ("reviewed", "2026-06-02", 10),
                            ("reviewed", "2026-06-03", 1000)])
        records["version_id"] = [10, 11, 12]
        records["latitude"] = [50, 51, 51]
        rules = {10: ("reviewed", "2026-06-01T00:00:00", 50, -100, None)}
        with patch.object(config, "FIRE_EVENT_VERSION_RESOLUTIONS", rules):
            result = data_fire.standardize_records(records)
        self.assertEqual(result.date.tolist(), ["2026-06-02", "2026-06-03"])
        self.assertEqual(result.latitude.tolist(), [51, 51])
        self.assertEqual(result.became_large.tolist(), [1, 0])

    def test_shared_alias_is_resolved_to_existing_incidents_before_growth_labelling(self):
        records = versions([("alias", "2026-06-01", 15), ("alias", "2026-06-02", 2000),
                            ("small", "2026-06-03", 15), ("large", "2026-06-03", 3000)])
        records["version_id"] = [10, 11, 12, 13]
        records["latitude"] = [50, 60, 50, 60]
        rules = {10: ("alias", "2026-06-01T00:00:00", 50, -100, "small"),
                 11: ("alias", "2026-06-02T00:00:00", 60, -100, "large")}
        with patch.object(config, "FIRE_EVENT_VERSION_RESOLUTIONS", rules):
            result = data_fire.standardize_records(records)
        self.assertEqual(result.fire_id.tolist(), ["small", "large"])
        self.assertEqual(result.date.tolist(), ["2026-06-01", "2026-06-02"])
        self.assertEqual(result.latitude.tolist(), [50, 60])
        self.assertEqual(result.became_large.tolist(), [0, 0])

    def test_incompatible_early_episode_is_excluded_without_a_false_growth_link(self):
        records = versions([("shared", "2026-05-01", 5), ("shared", "2026-05-02", 5),
                            ("shared", "2026-06-01", 10),
                            ("shared", "2026-06-02", 1000)])
        records["version_id"] = [10, 11, 12, 13]
        records["latitude"] = [50, 50, 60, 60]
        rules = {10: ("shared", "2026-05-01T00:00:00", 50, -100, None),
                 11: ("shared", "2026-05-02T00:00:00", 50, -100, None)}
        with patch.object(config, "FIRE_EVENT_VERSION_RESOLUTIONS", rules):
            result = data_fire.standardize_records(records)
        self.assertEqual(result.fire_id.tolist(), ["shared", "shared"])
        self.assertEqual(result.date.tolist(), ["2026-06-01", "2026-06-02"])
        self.assertEqual(result.latitude.tolist(), [60, 60])
        self.assertEqual(result.became_large.tolist(), [1, 0])

    def test_reviewed_resolutions_require_version_ids_and_matching_source_metadata(self):
        records = versions([("reviewed", "2026-06-01", 10)])
        rules = {10: ("reviewed", "2026-06-01T00:00:00", 50, -100, None)}
        with patch.object(config, "FIRE_EVENT_VERSION_RESOLUTIONS", rules):
            with self.assertRaisesRegex(ValueError, "version IDs are required"):
                data_fire.standardize_records(records)
            records["version_id"] = [10]
            records["latitude"] = 51
            with self.assertRaisesRegex(ValueError, "source signature"):
                data_fire.standardize_records(records)

    def test_invalid_dates_identifiers_and_ambiguous_versions_fail(self):
        for field, value, message in (("date", "invalid", "status_date"),
                                       ("record_start", "invalid", "record_start"),
                                       ("fire_id", " ", "identifiers")):
            with self.subTest(field=field):
                records = versions([("fire", "2026-06-01", 1000)])
                records.loc[0, field] = value
                with self.assertRaisesRegex(ValueError, message):
                    data_fire.standardize_records(records)
        records = versions([("fire", "2026-06-01T12:00:00", 10),
                            ("fire", "2026-06-01T12:00:00", 1000)])
        with self.assertRaisesRegex(ValueError, "Duplicate CIFFC versions"):
            data_fire.standardize_records(records)

    def test_empty_unknown_only_and_small_only_inputs_have_no_fabricated_growth(self):
        empty = data_fire.standardize_records(versions([]))
        self.assertTrue(empty.empty)
        self.assertEqual(list(empty.columns), list(config.FIRE_EVENT_COLUMNS))
        with self.assertLogs(data_fire.LOGGER, level="WARNING"):
            result = data_fire.standardize_records(versions([("fire", "2026-06-01", None)]))
        self.assertTrue(result.empty)
        small_only = data_fire.standardize_records(versions([("small", "2026-06-01", 10),
                                                             ("small", "2026-06-02", 20)]))
        self.assertEqual(small_only.is_large.tolist(), [0])
        self.assertEqual(small_only.became_large.tolist(), [0])

    def test_missing_columns_are_reported_and_invalid_coordinates_remain_unknown(self):
        records = versions([("fire", "2026-06-01", 1000)])
        with self.assertRaisesRegex(ValueError, "latitude"):
            data_fire.standardize_records(records.drop(columns="latitude"))
        records.loc[0, "latitude"] = 999
        with self.assertLogs(data_fire.LOGGER, level="WARNING"):
            result = data_fire.standardize_records(records)
        self.assertTrue(pd.isna(result.latitude.iloc[0]))
        self.assertEqual(result.is_large.tolist(), [1])

    def test_preprocess_reads_ciffc_versions_and_writes_exact_six_column_csv(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            raw = root / "raw" / "fire"
            source = raw / config.FIRE_EVENT_SOURCE["relative_path"]
            source.parent.mkdir(parents=True)
            pd.DataFrame({
                "id": [1, 2, 3, 4],
                "national_fire_id": ["2026_NT_fire"] * 4,
                "latitude": [60] * 4, "longitude": [-115] * 4,
                "record_start": ["2026-06-03T10:00:00", "2026-06-01T10:00:00",
                                 "2026-06-02T10:00:00", "2026-06-04T10:00:00"],
                "status_date": ["2026-06-04T10:00:00", "2026-06-02T10:00:00",
                                "2026-06-02T10:00:00", "2026-06-04T10:00:00"],
                "fire_size": [1000, 0, -1, 2000],
                "situation_report_date": ["2026-01-01"] * 4,
                "stage_of_control_status": ["EX"] * 4,
            }).to_csv(source, index=False)
            original = source.read_bytes()
            legacy = root / "processed" / "fire" / "cwfis.csv"
            legacy.parent.mkdir(parents=True)
            legacy.write_text("legacy snapshot\n", encoding="utf-8")
            with patch.object(config, "FIRE_DATA_DIR", raw):
                outputs = data_fire.preprocess(root / "processed")
            target = root / "processed" / "fire" / "ciffc.csv"
            self.assertEqual(outputs, [target])
            actual = pd.read_csv(target)
            self.assertEqual(actual.columns.tolist(), list(config.FIRE_EVENT_COLUMNS))
            self.assertEqual(actual.date.tolist(), ["2026-06-02", "2026-06-04"])
            self.assertEqual(actual.is_large.tolist(), [0, 1])
            self.assertEqual(actual.became_large.tolist(), [1, 0])
            self.assertEqual(source.read_bytes(), original)
            self.assertEqual(legacy.read_text(encoding="utf-8"), "legacy snapshot\n")
            self.assertFalse(target.with_suffix(".partial.csv").exists())

    def test_missing_source_is_reported_without_writing_outputs(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(config, "FIRE_DATA_DIR", root / "missing"), \
                    self.assertLogs(data_fire.LOGGER, level="WARNING") as messages:
                result = data_fire.preprocess(root / "processed")
            self.assertEqual(result, [])
            self.assertIn("Missing CIFFC fire input", " ".join(messages.output))
            self.assertFalse((root / "processed").exists())

    def test_raw_output_directory_is_rejected(self):
        with TemporaryDirectory() as directory:
            raw = Path(directory) / "raw"
            with patch.object(config, "RAW_DATA_DIR", raw):
                with self.assertRaisesRegex(ValueError, "raw input"):
                    data_fire.preprocess(raw)

    def test_cli_fire_stage_does_not_require_boundary_or_run_predictors(self):
        from run_pipeline import main
        with TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(data_fire, "preprocess", return_value=[]) as stage:
                result = main(["preprocess", "--only", "fire", "--boundary", str(root / "missing.shp"),
                               "--output-dir", str(root / "processed")])
            self.assertEqual(result, 0)
            stage.assert_called_once_with(root / "processed")
            self.assertFalse((root / "processed" / "grid.nc").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
