"""Native tree probabilities, model persistence, and TreeSHAP export checks."""

from contextlib import ExitStack
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
import joblib
import pandas as pd
import xarray as xr
from sklearn.metrics import brier_score_loss, log_loss
from sklearn.pipeline import Pipeline

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import config, randomforest, tree_models, xgboost


class TreeExportTests(unittest.TestCase):
    def test_rf_shap_preserves_split_between_adjacent_float32_values(self):
        from sklearn.ensemble import RandomForestClassifier
        left = np.nextafter(np.float32(490.), np.float32(-np.inf))
        features = pd.DataFrame({'MAX_ELEV': np.array([left, 490.], dtype=np.float32)})
        preprocessing = tree_models.build_preprocessor(features.columns)
        forest = RandomForestClassifier(n_estimators=1, bootstrap=False, max_depth=1,
                                        random_state=config.RANDOM_SEED).fit(preprocessing.fit_transform(features), [0, 1])
        pipeline = Pipeline([('preprocessing', preprocessing), ('model', forest)])
        thresholds = forest.estimators_[0].tree_.threshold.copy()
        self.assertEqual(np.float32(thresholds[0]), np.float32(490.))
        with TemporaryDirectory() as directory, patch.object(config, 'SHAP_SAMPLE_ROWS', 2), \
                patch.object(config, 'SHAP_BACKGROUND_ROWS', 2):
            report = tree_models.export_tree_shap(pipeline, features, ['MAX_ELEV'], 'randomforest', Path(directory), {})
        np.testing.assert_array_equal(forest.estimators_[0].tree_.threshold, thresholds)
        self.assertAlmostEqual(report.mean_abs_shap.iloc[0], .5)
        self.assertLess(report.max_additivity_error.max(), 1e-7)

    def test_ciffc_rf_fits_only_small_cohort_and_exports_matching_sparse_and_full_scores(self):
        self.ciffc_tree_exports('randomforest', randomforest)

    def test_ciffc_xgb_fits_only_small_cohort_and_exports_matching_sparse_and_full_scores(self):
        self.ciffc_tree_exports('xgboost', xgboost)

    def ciffc_tree_exports(self, model_name, module):
        from src import baseline_ciffc
        from src.preprocessing import cell_ids
        dates = pd.date_range('2020-09-01', periods=7)
        labels = np.array(['training'] * 4 + ['validation'] + ['test'] * 2)
        lat = np.full(20, 50.5)
        lon = np.arange(20) - 110.5
        cells = cell_ids(lat, lon)
        rng = np.random.RandomState(config.RANDOM_SEED)
        values = rng.normal(size=(7, 20)).astype(np.float32)
        categories = np.tile([1, 2], (7, 10)).astype(np.float32)
        categories[4:, -1] = 99  # Heldout-only category must not enter fitted encoding.
        day = np.repeat(np.arange(7), 12)
        column = np.tile(np.r_[np.arange(11), 19], 7)
        y = np.tile([0, 1], len(day) // 2)
        names = ['tas', 'landcover']
        cohort = xr.Dataset(
            {'tas': ('observation', values[day, column]), 'landcover': ('observation', categories[day, column]),
             'became_large': ('observation', y), 'partition': ('observation', labels[day])},
            coords={'observation': np.arange(len(day)), 'time': ('observation', dates[day]),
                    'cell': ('observation', cells[column]), 'lat': ('observation', lat[column]),
                    'lon': ('observation', lon[column])},
            attrs={'crs': config.TARGET_CRS, 'selected_predictors': json.dumps(names)})
        grid = xr.Dataset({'tas': (('time', 'cell'), values), 'landcover': (('time', 'cell'), categories),
                           'partition': ('time', labels)},
                          coords={'time': dates, 'cell': cells, 'lat': ('cell', lat), 'lon': ('cell', lon)},
                          attrs={'crs': config.TARGET_CRS})
        windows = {'training_validation': ('2020-09-01', '2020-09-05'), 'testing': ('2020-09-06', '2020-09-07')}
        with TemporaryDirectory() as directory, ExitStack() as stack:
            root = Path(directory)
            source, full_source, output = root / 'cohort.nc', root / 'grid.nc', root / 'outputs'
            cohort.to_netcdf(source)
            grid.to_netcdf(full_source)
            stack.enter_context(patch.object(config, 'TIME_WINDOWS', windows))
            stack.enter_context(patch.object(config, 'RANDOM_FOREST_PARAMETERS', {**config.RANDOM_FOREST_PARAMETERS, 'n_estimators': 5}))
            stack.enter_context(patch.object(config, 'CIFFC_RANDOM_FOREST_PARAM_GRID', {'max_depth': (3,), 'min_samples_leaf': (2,)}))
            stack.enter_context(patch.object(config, 'XGBOOST_PARAMETERS', {**config.XGBOOST_PARAMETERS, 'n_estimators': 12, 'early_stopping_rounds': 3}))
            stack.enter_context(patch.object(config, 'CIFFC_XGBOOST_PARAM_GRID', {'max_depth': (2,), 'min_child_weight': (1,), 'reg_lambda': (1,)}))
            stack.enter_context(patch.object(config, 'TREE_MODEL_N_JOBS', 1))
            stack.enter_context(patch.object(config, 'SHAP_SAMPLE_ROWS', 20))
            stack.enter_context(patch.object(config, 'SHAP_BACKGROUND_ROWS', 10))
            stack.enter_context(patch('src.baseline.transform_woe', side_effect=AssertionError('Trees must use raw predictors')))
            plots = stack.enter_context(patch.object(baseline_ciffc, 'export_ranking_plots'))
            fit_name = 'fit_random_forest' if model_name == 'randomforest' else 'fit_xgboost'
            fit = stack.enter_context(patch.object(module, fit_name, wraps=getattr(module, fit_name)))
            model, _, performance = module.run_classifier(source, output, source='ciffc', full_input_path=full_source)
            self.assertEqual(len(fit.call_args.args[0]), 48)
            np.testing.assert_array_equal(fit.call_args.args[1], y[:48])
            self.assertEqual(fit.call_args.kwargs, {'source': 'ciffc'})
            self.assertTrue(performance.target.eq('became_large').all())
            self.assertEqual(performance.rows.tolist(), [48, 12, 24])
            self.assertEqual(plots.call_args.kwargs, {'model_name': model_name})
            encoded_categories = model.named_steps['preprocessing'].named_transformers_['nominal'].categories_[0]
            np.testing.assert_array_equal(encoded_categories, [1, 2])
            with xr.open_dataset(output / f'{model_name}_probabilities.nc') as sparse, \
                    xr.open_dataset(output / f'{model_name}_probabilities_full.nc') as full:
                self.assertEqual(set(sparse.data_vars), {'became_large_probability', 'partition'})
                self.assertEqual(sparse.became_large_probability.dims, ('observation',))
                self.assertEqual(full.became_large_probability.dims, ('time', 'cell'))
                np.testing.assert_array_equal(sparse.became_large_probability, full.became_large_probability.values[day, column])
            shap_report = pd.read_csv(output / f'{model_name}_shap.csv')
            self.assertTrue(shap_report.explained_output.eq('became_large_probability').all())
            self.assertTrue(shap_report.shap_units.eq('probability').all())
            loaded = joblib.load(output / f'{model_name}_model.joblib')
            frame, _, _ = tree_models.load_selected_partition(source, 'test', source_name='ciffc')
            np.testing.assert_array_equal(loaded.predict_proba(frame), model.predict_proba(frame))
            self.assertFalse(list(root.rglob('*.partial.*')))

    def test_shap_sums_dummy_contributions_before_taking_absolute_importance(self):
        features = pd.DataFrame({"landcover": [1, 2, 1, 2], "tas": [1., 2., 3., 4.]})
        preprocessing = tree_models.build_preprocessor(features.columns)
        preprocessing.fit(features)

        def contributions(encoded):
            return np.column_stack((.01 * (encoded[:, 0] - 2.5),
                                    .06 * encoded[:, 1] - .03,
                                    .04 * encoded[:, 2] - .02))

        def probabilities(encoded):
            positive = .3 + contributions(encoded).sum(axis=1)
            return np.column_stack((1 - positive, positive))

        estimator = SimpleNamespace(predict_proba=probabilities)
        pipeline = SimpleNamespace(named_steps={"preprocessing": preprocessing, "model": estimator})
        explainer = SimpleNamespace(expected_value=np.array([.7, .3]),
            shap_values=lambda values, check_additivity: np.stack((-contributions(values), contributions(values)), axis=-1))
        with TemporaryDirectory() as directory, patch("shap.TreeExplainer", return_value=explainer), \
                patch.object(config, "SHAP_SAMPLE_ROWS", 4), patch.object(config, "SHAP_CHUNK_ROWS", 2):
            report = tree_models.export_tree_shap(pipeline, features, list(features), "randomforest", Path(directory), {})
            original = explainer.shap_values
            explainer.shap_values = lambda values, check_additivity: original(values, check_additivity) + .1
            with self.assertRaisesRegex(ValueError, "do not reconstruct model probabilities"):
                tree_models.export_tree_shap(pipeline, features, list(features), "randomforest", Path(directory), {})
        indexed = report.set_index("variable")
        self.assertAlmostEqual(indexed.loc["landcover", "mean_abs_shap"], .01)
        self.assertAlmostEqual(indexed.loc["tas", "mean_abs_shap"], .01)
        self.assertEqual(indexed.loc["landcover", "encoded_columns"], 2)
        self.assertLess(report.max_additivity_error.max(), 1e-12)

    def test_both_real_ensembles_export_native_probabilities_and_shap(self):
        windows = {**config.TIME_WINDOWS, "training_validation": ("2020-09-01", "2020-09-05"),
                   "testing": ("2020-09-06", "2020-09-07")}
        rng = np.random.default_rng(config.RANDOM_SEED)
        values = rng.normal(size=(7, 60))
        target = rng.binomial(1, 1 / (1 + np.exp(-(values - .5)))).astype(np.int8)
        names = ["tas", "landcover", "14_day_fire_size"]
        categories = np.tile([1, 2], (7, 30))
        categories[4:, -1] = 99
        source = xr.Dataset({
            "tas": (("time", "cell"), values),
            "landcover": (("time", "cell"), categories),
            "14_day_fire_size": (("time", "cell"), rng.uniform(0, 100, size=(7, 60))),
            "is_large_fire": (("time", "cell"), target),
            "partition": ("time", ["training"] * 4 + ["validation"] + ["test"] * 2),
        }, coords={"time": pd.date_range("2020-09-01", periods=7), "cell": np.arange(60),
                   "lat": ("cell", np.linspace(50, 60, 60)), "lon": ("cell", np.linspace(-120, -100, 60))},
            attrs={"selected_predictors": json.dumps(names), "crs": config.TARGET_CRS})
        with TemporaryDirectory() as directory, ExitStack() as stack:
            root = Path(directory)
            input_path = root / "inputs.nc"
            source.to_netcdf(input_path)
            original = input_path.read_bytes()
            stack.enter_context(patch.object(config, "TIME_WINDOWS", windows))
            stack.enter_context(patch.object(config, "TREE_MODEL_N_JOBS", 1))
            stack.enter_context(patch.object(config, "SHAP_SAMPLE_ROWS", 80))
            stack.enter_context(patch.object(config, "SHAP_BACKGROUND_ROWS", 20))
            stack.enter_context(patch.object(config, "SHAP_CHUNK_ROWS", 23))
            stack.enter_context(patch.object(config, "BINNING_OUTPUT_PATH", root / "no-bins.csv"))
            stack.enter_context(patch.object(config, "RANDOM_FOREST_PARAMETERS", {
                **config.RANDOM_FOREST_PARAMETERS, "n_estimators": 5,
            }))
            stack.enter_context(patch.object(config, "RANDOM_FOREST_PARAM_GRID", {
                "max_depth": (2,), "max_features": (2,), "min_samples_leaf": (2,),
            }))
            stack.enter_context(patch.object(config, "XGBOOST_PARAMETERS", {
                **config.XGBOOST_PARAMETERS, "n_estimators": 12, "early_stopping_rounds": 3,
            }))
            stack.enter_context(patch.object(config, "XGBOOST_PARAM_GRID", {
                "learning_rate": (.1,), "max_depth": (2,), "min_child_weight": (1,),
                "colsample_bytree": (.8,), "reg_lambda": (1,),
            }))
            for name, module in (("randomforest", randomforest), ("xgboost", xgboost)):
                with self.subTest(model=name):
                    output = root / name
                    model, importance, performance = module.run_classifier(input_path, output)
                    self.assertIsInstance(model, Pipeline)
                    self.assertEqual(set(importance.variable), set(names))
                    shap_report = pd.read_csv(output / f"{name}_shap.csv")
                    self.assertEqual(set(shap_report.variable), set(names))
                    self.assertTrue(shap_report.explained_rows.eq(80).all())
                    self.assertTrue(shap_report.available_training_rows.eq(240).all())
                    self.assertTrue(shap_report.explained_partition.eq("training").all())
                    self.assertTrue(shap_report.probability_type.eq("raw").all())
                    self.assertAlmostEqual(shap_report.importance_share.sum(), 1.)
                    self.assertLess(shap_report.max_additivity_error.max(), 1e-4)
                    self.assertTrue(shap_report.shap_units.eq("probability").all())
                    self.assertTrue(shap_report.background_rows.eq(20).all())
                    self.assertTrue(shap_report.feature_perturbation.eq("interventional").all())
                    positions, background_positions = tree_models.shap_training_positions(240)
                    training, _, _ = tree_models.load_selected_partition(input_path, "training")
                    expected_base = model.predict_proba(training.iloc[background_positions])[:, 1].mean()
                    np.testing.assert_allclose(shap_report.base_value, expected_base, rtol=1e-5, atol=1e-7)
                    loaded = joblib.load(output / f"{name}_model.joblib")
                    self.assertTrue(performance.probability_type.eq("raw").all())
                    self.assertFalse(any("calibrat" in name for name in performance.columns))
                    self.assertFalse(any("cost" in column or "threshold" in column or "flag" in column for column in performance))
                    with xr.open_dataset(output / f"{name}_probabilities.nc") as exported:
                        self.assertEqual(set(exported.data_vars), {"large_fire_probability", "partition"})
                        self.assertEqual(exported.attrs["probability_type"], "raw")
                        for coordinate in ("time", "cell", "lat", "lon", "partition"):
                            np.testing.assert_array_equal(exported[coordinate].values, source[coordinate].values)
                        for row in performance.itertuples():
                            frame, y, _ = tree_models.load_selected_partition(input_path, row.partition)
                            expected = model.predict_proba(frame)[:, 1]
                            np.testing.assert_array_equal(loaded.predict_proba(frame)[:, 1], expected)
                            actual = exported.large_fire_probability.values[exported.partition.values == row.partition].reshape(-1)
                            np.testing.assert_array_equal(actual, expected)
                            self.assertAlmostEqual(row.log_loss, log_loss(y, expected, labels=[0, 1]))
                            self.assertAlmostEqual(row.brier_score, brier_score_loss(y, expected))
                    for suffix in ("performance.png", "shap.png"):
                        self.assertTrue((output / f"{name}_{suffix}").read_bytes().startswith(b"\x89PNG"))
                    self.assertTrue((output / f"{name}_ranking_2020_2021.png").read_bytes().startswith(b"\x89PNG"))
                    self.assertEqual(len(list(output.iterdir())), 9)
                    self.assertFalse(list(output.glob("*calibrat*")))
                    self.assertFalse(list(output.glob("*.partial.*")))
                    self.assertEqual(input_path.read_bytes(), original)


if __name__ == "__main__":
    unittest.main(verbosity=2)
