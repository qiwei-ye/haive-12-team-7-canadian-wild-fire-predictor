"""Frozen inference keeps encoding, missing cells, dates and daily quantiles intact."""

import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import joblib
import numpy as np
import pandas as pd
from shapely.geometry import box
from sklearn.compose import ColumnTransformer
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
            path, plot = model_prediction.predict_xgboost(self.input_path, self.model_path, self.output_dir)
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
            model_prediction.predict_xgboost(self.input_path, self.model_path, self.output_dir)
        self.assertFalse(self.output_dir.exists())

    def test_cli_reports_missing_frozen_model_without_training(self):
        with self.assertLogs("run_pipeline", level="ERROR") as logs:
            result = run_pipeline.main(["predict", "--input", str(self.input_path),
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
