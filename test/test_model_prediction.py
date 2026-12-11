"""Frozen inference keeps encoding, missing cells, dates and daily quantiles intact."""

import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import call, patch

import joblib
import numpy as np
import pandas as pd
from shapely.geometry import box
from sklearn.base import clone
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder
import xarray as xr
from xgboost import XGBClassifier

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import run_pipeline
from src import config, model_prediction
from src.preprocessing import create_grid


class FrozenPredictionTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        processed = self.root / "processed"
        processed.mkdir()
        self.grid = create_grid(box(-100, 50, -98, 51))
        self.grid.to_netcdf(processed / "grid.nc")
        self.enterContext(patch.object(config, "PROCESSED_DATA_DIR", processed))
        self.enterContext(patch.object(config, "TIME_WINDOWS", {
            **config.TIME_WINDOWS, "forecasting": ("2026-09-01", "2026-09-03")}))
        self.dates = pd.date_range(*config.TIME_WINDOWS["forecasting"])
        training = pd.DataFrame({"tas": np.arange(12), "landcover": [1, 2] * 6}).astype(np.float32)
        encoder = ColumnTransformer([
            ("numerical", "passthrough", ["tas"]),
            ("nominal", OneHotEncoder(handle_unknown="ignore", sparse_output=False), ["landcover"]),
        ])
        self.model = Pipeline([("preprocessing", encoder),
                               ("model", XGBClassifier(n_estimators=4, max_depth=1,
                                                       n_jobs=1, random_state=config.RANDOM_SEED))])
        self.model.fit(training, (training.tas > 5).astype(int))
        self.model_path = self.root / "model.joblib"
        joblib.dump(self.model, self.model_path)
        self.input_path = self.root / "input.nc"
        self.output_dir = self.root / "outputs"
        source = xr.Dataset(
            {"landcover": ("observation", [1, 2, 1, 2, 1, np.nan]),
             "tas": ("observation", [1, 8, 3, np.nan, 5, 10]),
             "partition": ("observation", ["forecasting"] * 6)},
            coords={"observation": np.arange(6), "time": ("observation", np.repeat(self.dates.values, 2)),
                    **{name: ("observation", np.tile(self.grid[name], 3)) for name in ("cell", "lat", "lon")}},
            attrs={**self.grid.attrs, "selected_predictors": json.dumps(["landcover", "tas"]),
                   "climate_source": "CanESM5"},
        )
        source.to_netcdf(self.input_path)

    def test_frozen_inference_matches_saved_pipeline_without_fit_or_missing_value_filling(self):
        original = {path: path.read_bytes() for path in (self.input_path, self.model_path)}
        with patch.object(Pipeline, "fit", side_effect=AssertionError("Must not refit")), \
                patch.object(XGBClassifier, "fit", side_effect=AssertionError("Must not refit")):
            path, plot = model_prediction.predict_model(self.input_path, self.model_path, self.output_dir, model_name="xgboost")
        with xr.open_dataset(self.input_path) as source:
            frame = pd.DataFrame({name: source[name].values for name in self.model.feature_names_in_}).astype(np.float32)
        complete = np.isfinite(frame.to_numpy()).all(axis=1)
        expected = self.model.predict_proba(frame.loc[complete])[:, 1]
        with xr.open_dataset(path) as result:
            self.assertEqual(dict(result.sizes), {"time": 3, "cell": 2})
            self.assertEqual(set(result.data_vars), {model_prediction.PROBABILITY, "partition"})
            np.testing.assert_array_equal(result.time, self.dates)
            np.testing.assert_array_equal(result.cell, self.grid.cell)
            actual = result[model_prediction.PROBABILITY].values.reshape(-1)
            np.testing.assert_array_equal(actual[complete], expected)
            self.assertTrue(np.isnan(actual[~complete]).all())
            self.assertEqual(result.attrs["scored_cell_days"], 4)
            self.assertEqual(result.attrs["unscored_cell_days"], 2)
            self.assertEqual(result.attrs["model_sha256"], hashlib.sha256(original[self.model_path]).hexdigest())
        self.assertEqual({path: path.read_bytes() for path in original}, original)
        self.assertTrue(plot.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertFalse(list(self.output_dir.glob("*.partial.*")))

    def test_bad_grid_is_rejected_without_outputs(self):
        with xr.open_dataset(self.input_path) as opened:
            changed = opened.load().assign_coords(lon=("observation", opened.lon.values + 0.1))
        changed.to_netcdf(self.input_path)
        with self.assertRaisesRegex(ValueError, "lon values differ"):
            model_prediction.predict_model(self.input_path, self.model_path, self.output_dir, model_name="xgboost")
        self.assertFalse(self.output_dir.exists())

    def baseline_artifacts(self):
        coefficients = self.root / config.BASELINE_COEFFICIENTS_PATH.name
        pd.DataFrame({"variable": ["intercept", "tas", "landcover"],
                      "coefficient": [-2., -1., -2.], "target": "became_large"}).to_csv(coefficients, index=False)
        rows = [["tas", 0, "interval", -np.inf, 5, np.nan, .5],
                ["tas", 1, "interval", 5, np.inf, np.nan, -.5],
                ["landcover", 0, "category", np.nan, np.nan, 1, .25],
                ["landcover", 1, "category", np.nan, np.nan, 2, -.25]]
        bins = pd.DataFrame(rows, columns=["variable", "bin_id", "bin_type", "lower_bound", "upper_bound", "category", "woe"])
        bins["target"] = "became_large"
        woe = coefficients.with_name(config.BASELINE_WOE_FILENAME)
        bins.to_csv(woe, index=False)
        return coefficients, woe

    def test_baseline_uses_saved_coefficients_and_woe_without_fitting(self):
        coefficients, woe = self.baseline_artifacts()
        original = {path: path.read_bytes() for path in (coefficients, woe, self.input_path)}
        with patch.object(LogisticRegression, "fit", side_effect=AssertionError("Must not refit")):
            path, plot = model_prediction.predict_model(self.input_path, coefficients, self.output_dir, model_name="baseline")
        with xr.open_dataset(path) as result:
            values = result[model_prediction.PROBABILITY].values.reshape(-1)
            # Independent margins: -2 - tas_woe - 2*landcover_woe, including the exact tas=5 boundary.
            np.testing.assert_allclose(values[[0, 1, 2, 4]], 1 / (1 + np.exp([3., 1., 3., 2.])), rtol=1e-14)
            self.assertTrue(np.isnan(values[[3, 5]]).all())
            self.assertEqual(result.attrs["woe_sha256"], hashlib.sha256(original[woe]).hexdigest())
            self.assertEqual(result.attrs["scored_cell_days"], 4)
        self.assertEqual({path: path.read_bytes() for path in original}, original)
        self.assertEqual(path.name, "baseline_prediction.nc")
        self.assertEqual(plot.name, "baseline_prediction.png")
        self.assertTrue(plot.is_file())

    def test_baseline_unseen_category_is_reported_without_filling(self):
        coefficients, _ = self.baseline_artifacts()
        with xr.open_dataset(self.input_path) as opened:
            changed = opened.load()
        changed.landcover.values[0] = 99
        changed.to_netcdf(self.input_path)
        with self.assertRaisesRegex(ValueError, "unseen category"):
            model_prediction.predict_model(self.input_path, coefficients, self.output_dir, model_name="baseline")
        self.assertFalse(self.output_dir.exists())

    def test_selected_frozen_random_forest_matches_saved_pipeline(self):
        training = pd.DataFrame({"tas": np.arange(12), "landcover": [1, 2] * 6}).astype(np.float32)
        forest = Pipeline([("preprocessing", clone(self.model.named_steps["preprocessing"])),
                           ("model", RandomForestClassifier(n_estimators=5, max_depth=2, n_jobs=1,
                                                            random_state=config.RANDOM_SEED))])
        forest.fit(training, (training.tas > 5).astype(int))
        joblib.dump(forest, self.model_path)
        original = self.model_path.read_bytes()
        report = self.root / "flagging_performance.csv"
        pd.DataFrame({"model": ["baseline", "randomforest", "xgboost"], "partition": "validation",
                      "recall": [.5, .9, .8]}).to_csv(report, index=False)
        with patch.object(config, "CIFFC_FLAGGING_PERFORMANCE_PATH", report), \
                patch.object(RandomForestClassifier, "fit", side_effect=AssertionError("Must not refit")):
            path, plot = model_prediction.predict_model(self.input_path, self.model_path, self.output_dir)
        with xr.open_dataset(self.input_path) as source:
            frame = pd.DataFrame({name: source[name].values for name in forest.feature_names_in_}).astype(np.float32)
        complete = np.isfinite(frame.to_numpy()).all(axis=1)
        with xr.open_dataset(path) as result:
            values = result[model_prediction.PROBABILITY].values.reshape(-1)
            np.testing.assert_array_equal(values[complete], forest.predict_proba(frame.loc[complete])[:, 1])
            self.assertTrue(np.isnan(values[~complete]).all())
        self.assertEqual(self.model_path.read_bytes(), original)
        self.assertEqual(path.name, "randomforest_prediction.nc")
        self.assertEqual(plot.name, "randomforest_prediction.png")

    def test_cli_can_score_all_models(self):
        with patch("src.model_prediction.predict_model") as predict:
            self.assertEqual(run_pipeline.main(["predict", "--model", "all", "--input", str(self.input_path),
                                               "--output-dir", str(self.output_dir)]), 0)
            self.assertEqual(predict.call_args_list, [call(self.input_path, None, self.output_dir, model_name=name)
                                                     for name in ("baseline", "randomforest", "xgboost")])
        self.assertFalse(self.output_dir.exists())

    def test_cli_reports_missing_frozen_model_without_training(self):
        with self.assertLogs("run_pipeline", level="ERROR") as logs:
            result = run_pipeline.main(["predict", "--model", "xgboost", "--input", str(self.input_path),
                                        "--model-path", str(self.root / "missing.joblib"),
                                        "--output-dir", str(self.output_dir)])
        self.assertEqual(result, 1)
        self.assertIn("Frozen XGBoost prediction failed", logs.output[0])
        self.assertFalse(self.output_dir.exists())


class DailySummaryTests(unittest.TestCase):
    def test_all_six_statistics_exclude_missing_cells_and_leave_missing_days_blank(self):
        array = xr.DataArray([[0, .1, .2, 1], [np.nan, .2, .8, np.nan], [np.nan] * 4],
                             dims=("time", "cell"), coords={"time": pd.date_range("2026-09-01", periods=3)})
        result = model_prediction.daily_probability_summary(array)
        np.testing.assert_allclose(result.iloc[0, :6], [0, .075, .15, .4, .76, 1])
        np.testing.assert_allclose(result.iloc[1, :6], [.2, .35, .5, .65, .74, .8])
        self.assertTrue(result.iloc[2, :6].isna().all())
        self.assertEqual(result.scored_cells.tolist(), [4, 2, 0])
        for value in (-.1, 1.1, np.inf):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "in \\[0, 1\\]"):
                model_prediction.daily_probability_summary(array.where(array != 0, value))


if __name__ == "__main__":
    unittest.main()
