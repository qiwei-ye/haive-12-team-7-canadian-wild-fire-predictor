"""Fixed WoE mapping, training-only C selection, and partition evaluation."""

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd
import xarray as xr
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import StratifiedKFold
from threadpoolctl import threadpool_limits

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import binning, baseline, config


class BaselineModelTests(unittest.TestCase):
    def test_existing_woe_mapping_respects_interval_edges_categories_and_missing_bin(self):
        bins = pd.DataFrame([
            {"variable": "tas", "bin_id": 0, "bin_type": "interval", "lower_bound": -np.inf, "upper_bound": 0, "woe": -2},
            {"variable": "tas", "bin_id": 1, "bin_type": "interval", "lower_bound": 0, "upper_bound": np.inf, "woe": 3},
            {"variable": "tas", "bin_id": 2, "bin_type": "missing", "woe": .25},
            {"variable": "landcover", "bin_id": 0, "bin_type": "category", "category": 1, "woe": -.5},
            {"variable": "landcover", "bin_id": 1, "bin_type": "category", "category": 2, "woe": 1},
        ])
        frame = pd.DataFrame({"tas": [-1, 0, 1, np.nan], "landcover": [1, 2, 1, 2]})
        encoded = baseline.transform_woe(frame, bins)
        np.testing.assert_equal(encoded, [[-2, -.5], [3, 1], [3, -.5], [.25, 1]])
        frame.loc[0, "landcover"] = 99
        with self.assertRaisesRegex(ValueError, "unseen category"):
            baseline.transform_woe(frame, bins)
        frame.loc[0, "landcover"] = 1
        bins.loc[0, "woe"] = np.inf
        with self.assertRaisesRegex(ValueError, "non-finite WoE"):
            baseline.transform_woe(frame, bins)

    def test_c_grid_and_seeded_folds_match_independent_l2_fits(self):
        self.assertEqual(config.BASELINE_CV_FOLDS, 5)
        self.assertEqual(config.BASELINE_C_GRID, tuple(10.0 ** i for i in range(-5, 6)))
        rng = np.random.default_rng(config.RANDOM_SEED)
        features = rng.normal(size=(250, 3))
        target = (features[:, 0] + rng.normal(size=250) > .6).astype(int)
        with patch.object(config, "BASELINE_C_GRID", (0.001, 1., 1000.)):
            model, results = baseline.fit_logistic_regression(features, target)
            expected = np.empty((config.BASELINE_CV_FOLDS, 3))
            folds = StratifiedKFold(n_splits=5, shuffle=True, random_state=config.RANDOM_SEED)
            with threadpool_limits(limits=1):
                for fold, (train, valid) in enumerate(folds.split(features, target)):
                    for index, c in enumerate(config.BASELINE_C_GRID):
                        independent = LogisticRegression(C=c, l1_ratio=0., solver=config.BASELINE_SOLVER,
                            max_iter=config.BASELINE_MAX_ITER, tol=config.BASELINE_TOLERANCE,
                            random_state=config.RANDOM_SEED).fit(features[train], target[train])
                        expected[fold, index] = roc_auc_score(target[valid], independent.predict_proba(features[valid])[:, 1])
                refitted = LogisticRegression(C=model.C, l1_ratio=0., solver=config.BASELINE_SOLVER,
                    max_iter=config.BASELINE_MAX_ITER, tol=config.BASELINE_TOLERANCE,
                    random_state=config.RANDOM_SEED).fit(features, target)
            np.testing.assert_allclose(results.mean_roc_auc, expected.mean(axis=0))
            np.testing.assert_allclose(results.std_roc_auc, expected.std(axis=0))
            self.assertEqual(model.C, config.BASELINE_C_GRID[int(np.argmax(expected.mean(axis=0)))])
            np.testing.assert_allclose(model.coef_, refitted.coef_)
            np.testing.assert_allclose(model.intercept_, refitted.intercept_)

    def test_probability_metrics_without_binary_decisions(self):
        target, probabilities = np.array([0, 0, 1, 1]), np.array([.1, .9, .8, .2])
        metrics, curve = baseline.partition_performance(target, probabilities, "test")
        self.assertEqual(metrics["roc_auc"], .5)
        self.assertEqual(metrics["rows"], 4)
        self.assertEqual(metrics["actual_positive"], 2)
        self.assertAlmostEqual(metrics["brier_score"], np.mean((target - probabilities) ** 2))
        self.assertAlmostEqual(metrics["log_loss"], -np.mean(target*np.log(probabilities) + (1-target)*np.log(1-probabilities)))
        self.assertEqual(set(metrics), {"partition", "rows", "actual_positive", "roc_auc", "log_loss", "brier_score"})
        self.assertIsNotNone(curve)
        with self.assertRaisesRegex(ValueError, "at least one"):
            baseline.fit_logistic_regression(np.arange(12).reshape(6, 2), [0, 0, 0, 0, 0, 1])

    def test_probability_metrics_reject_invalid_inputs_and_handle_single_class(self):
        with self.assertRaisesRegex(ValueError, "finite"):
            baseline.partition_performance([0, 1], [np.nan, .2], "test")
        with self.assertRaisesRegex(ValueError, "between 0 and 1"):
            baseline.partition_performance([0, 1], [-.1, 1.1], "test")
        with self.assertRaisesRegex(ValueError, "binary targets"):
            baseline.partition_performance([0, 2], [.1, .2], "test")
        with self.assertRaisesRegex(ValueError, "matching"):
            baseline.partition_performance([0, 1], [.1], "test")
        metrics, curve = baseline.partition_performance([0, 0], [.1, .2], "test")
        self.assertTrue(np.isnan(metrics["roc_auc"]))
        self.assertIsNone(curve)
        self.assertTrue(np.isfinite(metrics["log_loss"]))

    def test_probability_shap_matches_enumerated_game_and_is_chunk_invariant(self):
        from math import comb
        from scipy.special import expit
        rng = np.random.default_rng(config.RANDOM_SEED)
        features = rng.normal(size=(207, 4))
        features[:, -1] = 3.
        names = ["tas", "hurs", "zero_coefficient", "constant"]
        coefficients = np.array([1.25, -.7, 0., 2.])
        intercept = -3.
        model = SimpleNamespace(coef_=coefficients[None, :], intercept_=np.array([intercept]),
                                decision_function=lambda values: intercept + values @ coefficients)
        mean = features.mean(axis=0)
        with TemporaryDirectory() as directory, patch.object(config, "SHAP_SAMPLE_ROWS", 61), \
                patch.object(config, "SHAP_BACKGROUND_ROWS", 19):
            root = Path(directory)
            sample_positions, background_positions = baseline.shap_training_positions(len(features))
            sample, background = features[sample_positions], features[background_positions]
            expected = np.zeros_like(sample)
            for row, values in enumerate(sample):
                coalition_values = {}
                for mask in range(2 ** len(names)):
                    present = [index for index in range(len(names)) if mask & (1 << index)]
                    hybrid = background.copy()
                    hybrid[:, present] = values[present]
                    coalition_values[mask] = expit(intercept + hybrid @ coefficients).mean()
                for index in range(len(names)):
                    for mask in range(2 ** len(names)):
                        if not mask & (1 << index):
                            weight = 1 / (len(names) * comb(len(names) - 1, mask.bit_count()))
                            expected[row, index] += weight * (coalition_values[mask | (1 << index)] - coalition_values[mask])
            with patch.object(config, "SHAP_CHUNK_ROWS", 17):
                report = baseline.export_shap(model, features, names, root / "first", {})
            with patch.object(config, "SHAP_CHUNK_ROWS", 29):
                repeated = baseline.export_shap(model, features, names, root / "second", {})
            indexed = report.set_index("variable").loc[names]
            np.testing.assert_allclose(indexed.mean_abs_shap, np.abs(expected).mean(axis=0))
            np.testing.assert_allclose(indexed.mean_shap, expected.mean(axis=0), atol=1e-14)
            np.testing.assert_allclose(indexed.std_shap, expected.std(axis=0), atol=1e-14)
            np.testing.assert_allclose(indexed.min_shap, expected.min(axis=0))
            np.testing.assert_allclose(indexed.max_shap, expected.max(axis=0))
            np.testing.assert_allclose(indexed.mean_training_woe, mean)
            self.assertTrue(report.background_rows.eq(len(background)).all())
            self.assertTrue(report.explained_rows.eq(len(sample)).all())
            self.assertTrue(report.available_training_rows.eq(len(features)).all())
            self.assertTrue(report.background_partition.eq("training").all())
            self.assertTrue(report.explained_partition.eq("training").all())
            self.assertTrue(report.shap_units.eq("probability").all())
            self.assertTrue(report.feature_perturbation.eq("interventional").all())
            np.testing.assert_allclose(report.base_value, expit(intercept + background @ coefficients).mean())
            self.assertLess(report.max_additivity_error.max(), 1e-12)
            self.assertAlmostEqual(report.importance_share.sum(), 1.)
            self.assertTrue(report.mean_abs_shap.is_monotonic_decreasing)
            pd.testing.assert_frame_equal(report, repeated, atol=1e-13)
            self.assertTrue((root / "first" / config.BASELINE_SHAP_PLOT_PATH.name).read_bytes().startswith(b"\x89PNG"))
            self.assertTrue((root / "first" / config.BASELINE_SHAP_PATH.name).is_file())
            self.assertFalse(list(root.rglob("*.partial.*")))

    def test_refresh_evaluation_preserves_probabilities_and_removes_legacy_decision_fields(self):
        windows = {"training_validation": ("2026-01-01", "2026-01-02"),
                   "testing": ("2026-01-03", "2026-01-03")}
        dates = pd.date_range("2026-01-01", periods=3)
        labels = ["training", "validation", "test"]
        probabilities = np.array([[.9, .9, .2, .1], [.1, .4, .3, .2], [.1, .1, .2, .9]])
        source = xr.Dataset({"is_large_fire": (("time", "cell"), [[0, 1, 0, 0]] * 3),
                             "partition": ("time", labels)},
                            coords={"time": dates, "cell": np.arange(4),
                                    "lat": ("cell", [50, 51, 52, 53]),
                                    "lon": ("cell", [-100, -101, -102, -103])})
        saved = source.drop_vars("is_large_fire").assign(large_fire_probability=(("time", "cell"), probabilities))
        saved["is_flagged"] = (("time", "cell"), np.ones((3, 4), dtype=np.int8))
        saved.attrs.update(probability_threshold=.5, cost_fp=1, flagging_rule="obsolete")
        with TemporaryDirectory() as directory, patch.object(config, "TIME_WINDOWS", windows):
            root = Path(directory)
            output = root / "baseline"
            output.mkdir()
            input_path = root / "inputs.nc"
            source.to_netcdf(input_path)
            original_input = input_path.read_bytes()
            saved.to_netcdf(output / "baseline_probabilities.nc")
            pd.DataFrame({"partition": labels, "probability_threshold": [.5] * 3,
                          "total_cost": [10] * 3, "recall": [.5] * 3, "tp": [1] * 3,
                          "flagged_percentage": [50] * 3, "fit_partition": ["training"] * 3}).to_csv(
                              output / "baseline_performance.csv", index=False)
            pd.DataFrame({"variable": ["tas"], "coefficient": [1.234], "cost_fp": [1]}).to_csv(
                output / "baseline_coefficients.csv", index=False)
            with patch.object(baseline, "fit_logistic_regression", side_effect=AssertionError("must not fit")):
                performance = baseline.refresh_evaluation("baseline", input_path, output)
            self.assertEqual(performance.actual_positive.tolist(), [1, 1, 1])
            self.assertFalse(any("cost" in c or "threshold" in c or "flag" in c for c in performance))
            self.assertNotIn("recall", performance)
            self.assertNotIn("tp", performance)
            coefficients = pd.read_csv(output / "baseline_coefficients.csv")
            self.assertEqual(coefficients.coefficient.tolist(), [1.234])
            self.assertNotIn("cost_fp", coefficients)
            with xr.open_dataset(output / "baseline_probabilities.nc") as result:
                np.testing.assert_array_equal(result.large_fire_probability.values, probabilities)
                self.assertEqual(set(result.data_vars), {"large_fire_probability", "partition"})
                self.assertFalse(any("cost" in c or "threshold" in c or "flag" in c for c in result.attrs))
            self.assertEqual(input_path.read_bytes(), original_input)
            self.assertFalse(list(output.glob("*.partial.*")))
            source.assign_coords(cell=[3, 2, 1, 0]).to_netcdf(input_path, mode="w")
            with self.assertRaisesRegex(ValueError, "coordinates differ"):
                baseline.refresh_evaluation("baseline", input_path, output)

    def test_end_to_end_exports_and_heldout_data_cannot_change_coefficients_or_c(self):
        windows = {**config.TIME_WINDOWS, "training_validation": ("2020-09-01", "2020-09-05"),
                   "testing": ("2020-09-06", "2020-09-07")}
        rng = np.random.default_rng(config.RANDOM_SEED)
        dates = pd.date_range("2020-09-01", "2020-09-07")
        values = rng.normal(size=(7, 200))
        category = np.tile([1, 2], 100)
        probabilities = 1 / (1 + np.exp(-(values + .4 * (category - 1) - .5)))
        target = rng.binomial(1, probabilities).astype(np.int8)
        ds = xr.Dataset({"tas": (("time", "cell"), values), "landcover": ("cell", category),
            "is_large_fire": (("time", "cell"), target),
            "partition": ("time", ["training"] * 4 + ["validation"] + ["test"] * 2)},
            coords={"time": dates, "cell": np.arange(200),
                    "lat": ("cell", np.linspace(50, 60, 200)),
                    "lon": ("cell", np.linspace(-120, -100, 200))},
            attrs={"selected_predictors": json.dumps(["tas", "landcover"])})
        with TemporaryDirectory() as directory, patch.object(config, "TIME_WINDOWS", windows), patch.object(config, "BASELINE_C_GRID", (.01, 1.)):
            root = Path(directory)
            source, report, output = root / "inputs.nc", root / "binning.csv", root / "outputs"
            ds.to_netcdf(source)
            frame, y, coverage = baseline.load_model_partition(source, "training")
            rows = []
            for name, kind in (("tas", "numerical"), ("landcover", "categorical")):
                rows.append(binning.fit_variable(name, frame[name], y, kind))
            bins = pd.concat(rows, ignore_index=True)
            for name, value in {"fit_partition": "training", **{"training_" + k: v for k, v in coverage.items()}}.items():
                bins[name] = value
            bins.to_csv(report, index=False)
            original_source, original_bins = source.read_bytes(), report.read_bytes()
            model, coefficients, performance = baseline.run_classifier(source, report, output)
            self.assertEqual(coefficients.variable.tolist(), ["intercept", "tas", "landcover"])
            self.assertEqual(performance.partition.tolist(), ["training", "validation", "test"])
            self.assertTrue(performance.roc_auc.between(0, 1).all())
            self.assertTrue(performance.log_loss.ge(0).all())
            self.assertTrue(performance.brier_score.between(0, 1).all())
            self.assertFalse(any("cost" in name or "threshold" in name or "flag" in name for name in performance))
            for row in performance.itertuples():
                cv = json.loads(row.cv_auc_by_C)
                self.assertEqual(len(cv), 2)
                self.assertEqual(len(cv[0]["fold_roc_auc"]), 5)
            self.assertTrue((output / config.BASELINE_COEFFICIENTS_PATH.name).is_file())
            self.assertTrue((output / config.BASELINE_PERFORMANCE_PATH.name).is_file())
            self.assertTrue((output / config.BASELINE_ROC_PATH.name).read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
            shap_report = pd.read_csv(output / config.BASELINE_SHAP_PATH.name)
            self.assertEqual(set(shap_report.variable), {"tas", "landcover"})
            self.assertTrue(shap_report.background_rows.eq(min(coverage["rows"], config.SHAP_BACKGROUND_ROWS)).all())
            self.assertTrue((output / config.BASELINE_SHAP_PLOT_PATH.name).read_bytes().startswith(b"\x89PNG"))
            with xr.open_dataset(output / config.BASELINE_PROBABILITIES_PATH.name) as exported:
                self.assertEqual(set(exported.data_vars), {"large_fire_probability", "partition"})
                self.assertEqual(exported.large_fire_probability.dims, ("time", "cell"))
                self.assertEqual(exported.large_fire_probability.dtype, np.dtype("float64"))
                self.assertEqual(exported.large_fire_probability.attrs["units"], "1")
                self.assertEqual(exported.attrs["fit_partition"], "training")
                self.assertNotIn("selected_predictors", exported.attrs)
                for name in ("time", "cell", "lat", "lon", "partition"):
                    np.testing.assert_array_equal(exported[name].values, ds[name].values)
                for partition in performance.partition:
                    raw, _, _ = baseline.load_model_partition(source, partition)
                    with threadpool_limits(limits=1):
                        expected = model.predict_proba(baseline.transform_woe(raw, bins))[:, 1]
                    actual = exported.large_fire_probability.where(exported.partition == partition, drop=True)
                    np.testing.assert_array_equal(actual.values.reshape(-1), expected)
            self.assertEqual(source.read_bytes(), original_source)
            self.assertEqual(report.read_bytes(), original_bins)

            ds.tas.values[4:] = 1e9
            ds.is_large_fire.values[4:] = 1 - ds.is_large_fire.values[4:]
            ds.to_netcdf(source, mode="w")
            repeated, coefficients_again, _ = baseline.run_classifier(source, report, root / "second")
            self.assertEqual(model.C, repeated.C)
            pd.testing.assert_frame_equal(coefficients, coefficients_again)
            pd.testing.assert_frame_equal(shap_report, pd.read_csv(root / "second" / config.BASELINE_SHAP_PATH.name))
            self.assertFalse(list(output.glob("*.partial.*")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
