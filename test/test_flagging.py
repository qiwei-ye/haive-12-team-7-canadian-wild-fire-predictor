"""Seasonal quotas, cutoff ties, cohort accounting, and validation-only selection."""

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd
from shapely.geometry import box
import xarray as xr

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import run_pipeline
from src import config, flagging
from src.baseline_ciffc import PROBABILITY
from src.preprocessing import create_grid


class FlagQuotaTests(unittest.TestCase):
    def test_calendar_peak_rounding_and_cutoff_ties(self):
        scores = xr.DataArray([[.9, .8, .8, .2, .1], [.6, .5, .4, .3, .2], [.4] * 5],
                              dims=("time", "cell"),
                              coords={"time": pd.to_datetime(["2024-06-28", "2025-06-29", "2026-01-01"])})
        flags, fraction, quota = flagging.daily_flags(scores)
        # Day 180 is June 28 in a leap year and June 29 otherwise; 40% of five is two.
        np.testing.assert_array_equal(quota, [2, 2, 1])
        np.testing.assert_array_equal(fraction[:2], [.4, .4])
        np.testing.assert_array_equal(flags, [[True, True, True, False, False],
                                             [True, True, False, False, False], [True] * 5])
        with self.assertRaisesRegex(ValueError, "finite probabilities"):
            flagging.daily_flags(scores.where(scores != .9))
        with patch.object(config, "FLAGGING_POLICY", {**config.FLAGGING_POLICY, "width_days": 0}), \
                self.assertRaisesRegex(ValueError, "Invalid seasonal"):
            flagging.daily_flags(scores)

    def test_selection_uses_validation_recall_instead_of_auc_or_test_recall(self):
        report = pd.DataFrame({"model": list(flagging.MODELS) * 2,
                               "partition": ["validation"] * 3 + ["test"] * 3,
                               "recall": [.6, .9, .8, 1., .1, 1.],
                               "roc_auc": [.8, .7, .99, 1., .9, 1.]})
        self.assertEqual(flagging.select_model(report), "randomforest")
        report.loc[report.partition.eq("test"), "recall"] = 0.
        self.assertEqual(flagging.select_model(report), "randomforest")
        report.loc[(report.partition == "validation") & (report.model == "xgboost"), "recall"] = .95
        self.assertEqual(flagging.select_model(report), "xgboost")
        with self.assertRaisesRegex(ValueError, "one finite validation recall"):
            flagging.select_model(report.iloc[[0, 2]])


class FlaggingReportTests(unittest.TestCase):
    def test_full_grid_ranking_cohort_confusion_counts_and_saved_report(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            processed = root / "processed"
            processed.mkdir()
            grid = create_grid(box(-100, 50, -95, 51))
            grid.to_netcdf(processed / "grid.nc")
            dates = pd.date_range("2025-06-28", periods=3)
            positions = np.array([0, 2, 4, 0, 1, 4, 1, 2, 4])
            labels = np.repeat(["training", "validation", "test"], 3)
            cohort = xr.Dataset({"became_large": ("observation", [1, 0, 1, 1, 1, 0, 0, 1, 1]),
                                 "partition": ("observation", labels)},
                coords={"observation": np.arange(9), "time": ("observation", np.repeat(dates.values, 3)),
                        **{name: ("observation", grid[name].values[positions]) for name in ("cell", "lat", "lon")}},
                attrs={"crs": config.TARGET_CRS})
            input_path = root / "inputs.nc"
            cohort.to_netcdf(input_path)
            scores = {
                "baseline": [[.9, .8, .1, .05, .01], [.9, .1, .8, .2, .01], [.3, .2, .1, .8, .9]],
                "randomforest": [[.9, .1, .2, .3, .8], [.9, .8, .2, .1, .01], [.1, .9, .8, .2, .05]],
                "xgboost": [[.2, .9, .8, .1, .05], [.8, .1, .2, .3, .9], [.1, .2, .9, .3, .8]],
            }
            for model, values in scores.items():
                path = root / "models" / model / f"{model}_probabilities_full.nc"
                path.parent.mkdir(parents=True)
                xr.Dataset({PROBABILITY: (("time", "cell"), values),
                            "partition": ("time", ["training", "validation", "test"])},
                           coords={"time": dates, **grid.coords}, attrs={"crs": config.TARGET_CRS}).to_netcdf(path)
            originals = {path: path.read_bytes() for path in root.rglob("*.nc")}
            windows = {**config.TIME_WINDOWS, "training_validation": ("2025-06-28", "2025-06-29"),
                       "testing": ("2025-06-30", "2025-06-30")}
            report_path = root / "results" / "flagging_performance.csv"
            with patch.object(config, "TIME_WINDOWS", windows), patch.object(config, "TRAIN_FRACTION", .5), \
                    patch.object(config, "VALIDATION_FRACTION", .5), patch.object(config, "PROCESSED_DATA_DIR", processed):
                result = flagging.evaluate_models(input_path, root / "models", report_path)
            self.assertEqual(len(result), 9)
            rows = result.set_index(["model", "partition"])
            forest = rows.loc[("randomforest", "validation")]
            self.assertEqual(forest.true_positive, 2)
            self.assertEqual(forest.false_positive, 0)
            self.assertEqual(forest.false_negative, 0)
            self.assertEqual(forest.true_negative, 1)
            self.assertEqual(forest.recall, 1.)
            self.assertEqual(rows.loc[("baseline", "validation"), "recall"], .5)
            self.assertEqual(rows.loc[("xgboost", "test"), "recall"], 1.)
            self.assertTrue(result.loc[result.selected_for_prediction, "model"].eq("randomforest").all())
            self.assertEqual(rows.loc[("randomforest", "test"), "false_positive_rate"], 1.)
            np.testing.assert_array_equal(result.true_positive + result.false_positive + result.true_negative + result.false_negative, result.rows)
            np.testing.assert_array_equal(result.full_grid_cell_days, 5)
            np.testing.assert_array_equal(result.flagged_full_grid_cell_days, 2)
            pd.testing.assert_frame_equal(result, pd.read_csv(report_path, float_precision="round_trip"), check_exact=True)
            self.assertEqual({path: path.read_bytes() for path in originals}, originals)
            self.assertFalse(list(report_path.parent.glob("*.partial.*")))

    def test_cli_exposes_a_separate_flagging_step(self):
        with TemporaryDirectory() as directory, patch("src.flagging.evaluate_models") as evaluate:
            root = Path(directory)
            self.assertEqual(run_pipeline.main(["flagging", "--input", str(root / "input.nc"),
                                               "--probability-dir", str(root / "models"), "--output-dir", str(root)]), 0)
            evaluate.assert_called_once_with(root / "input.nc", root / "models", root / config.FLAGGING_PERFORMANCE_FILENAME,
                                            source="ciffc")
            evaluate.reset_mock()
            self.assertEqual(run_pipeline.main(["flagging", "--source", "cwfis"]), 0)
            evaluate.assert_called_once_with(None, None, config.OUTPUTS_DIR / config.FLAGGING_PERFORMANCE_FILENAME,
                                            source="cwfis")

    def test_cwfis_counts_all_grid_cells_including_days_without_fires(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            processed = root / "processed"
            processed.mkdir()
            grid = create_grid(box(-100, 50, -95, 51))
            grid.to_netcdf(processed / "grid.nc")
            dates = pd.date_range("2025-06-28", periods=3)
            labels = ["training", "validation", "test"]
            targets = np.array([[0, 0, 1, 0, 0], [1, 0, 1, 0, 0], [0, 0, 0, 0, 0]])
            inputs = xr.Dataset({"is_large_fire": (("time", "cell"), targets),
                                 "partition": ("time", labels)},
                                coords={"time": dates, **grid.coords}, attrs={"crs": config.TARGET_CRS})
            input_path = root / "inputs.nc"
            inputs.to_netcdf(input_path)
            scores = {
                "baseline": [[.9, .8, .8, .1, .05], [.9, .8, .7, .1, .05], [.9, .8, .7, .1, .05]],
                "randomforest": [[.9, .8, .7, .1, .05], [.9, .7, .8, .1, .05], [.9, .8, .7, .1, .05]],
                "xgboost": [[.05, .1, .7, .8, .9]] * 3,
            }
            for model, values in scores.items():
                path = root / "models" / model / f"{model}_probabilities.nc"
                path.parent.mkdir(parents=True)
                xr.Dataset({"large_fire_probability": (("time", "cell"), values),
                            "partition": ("time", labels)},
                           coords={"time": dates, **grid.coords}, attrs={"crs": config.TARGET_CRS}).to_netcdf(path)
            originals = {path: path.read_bytes() for path in root.rglob("*.nc")}
            windows = {**config.TIME_WINDOWS, "training_validation": ("2025-06-28", "2025-06-29"),
                       "testing": ("2025-06-30", "2025-06-30")}
            report_path = root / "results" / config.FLAGGING_PERFORMANCE_FILENAME
            with patch.object(config, "TIME_WINDOWS", windows), patch.object(config, "TRAIN_FRACTION", .5), \
                    patch.object(config, "VALIDATION_FRACTION", .5), patch.object(config, "PROCESSED_DATA_DIR", processed):
                result = flagging.evaluate_models(input_path, root / "models", report_path, source="cwfis")
                # Missing labels cannot silently become non-events.
                invalid = inputs.copy(deep=True)
                invalid["is_large_fire"] = invalid.is_large_fire.astype(float)
                invalid.is_large_fire.values[0, 0] = np.nan
                invalid.to_netcdf(root / "invalid.nc")
                with self.assertRaisesRegex(ValueError, "binary without missing"):
                    flagging.evaluate_models(root / "invalid.nc", root / "models", report_path, source="cwfis")
                inputs.isel(time=[0, 1]).to_netcdf(root / "incomplete.nc")
                with self.assertRaisesRegex(ValueError, "full historical grid"):
                    flagging.evaluate_models(root / "incomplete.nc", root / "models", report_path, source="cwfis")
            rows = result.set_index(["model", "partition"])
            np.testing.assert_array_equal(result.rows, 5)
            np.testing.assert_array_equal(result.cohort_days, result.full_grid_days)
            np.testing.assert_array_equal(result.flagged_cohort_rows, result.flagged_full_grid_cell_days)
            np.testing.assert_array_equal(result.true_positive + result.false_positive + result.true_negative + result.false_negative,
                                          result.full_grid_cell_days)
            self.assertEqual(rows.loc[("baseline", "training"), "false_positive"], 2)
            self.assertEqual(rows.loc[("baseline", "training"), "cutoff_tie_extra_cell_days"], 1)
            self.assertEqual(rows.loc[("baseline", "validation"), "recall"], .5)
            self.assertEqual(rows.loc[("randomforest", "validation"), "recall"], 1.)
            self.assertEqual(rows.loc[("baseline", "test"), "false_positive"], 2)
            self.assertTrue(np.isnan(rows.loc[("baseline", "test"), "recall"]))
            self.assertEqual(flagging.select_model(result), "randomforest")
            self.assertFalse(result.selected_for_prediction.any())
            self.assertTrue(result.target.eq("is_large_fire").all())
            pd.testing.assert_frame_equal(result, pd.read_csv(report_path, float_precision="round_trip"), check_exact=True)
            self.assertEqual({path: path.read_bytes() for path in originals}, originals)


if __name__ == "__main__":
    unittest.main()
