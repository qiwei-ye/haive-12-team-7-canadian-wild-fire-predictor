"""Conditional-growth fitting, fixed training encoding and incident ranking."""

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd
import shapely
import xarray as xr

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import baseline, baseline_ciffc, config
from src.preprocessing import cell_ids


class CiffcBaselineTests(unittest.TestCase):
    def test_smoothing_is_training_count_based_and_preserves_singletons_and_empirical_iv(self):
        bins = baseline.fit_variable('landcover', [12] * 8 + [13] + [1] * 10,
                                     [0] * 8 + [1] + [0, 1] * 5, 'categorical')
        original = bins.copy(deep=True)
        encoded = baseline.model_woe(bins, .5)
        expected = np.log(((bins.non_event + .5) / (bins.non_event.sum() + 1.5)) /
                          ((bins.event + .5) / (bins.event.sum() + 1.5)))
        np.testing.assert_allclose(encoded.woe, expected)
        self.assertTrue(np.isfinite(encoded.woe).all())
        pd.testing.assert_frame_equal(bins, original)
        pd.testing.assert_series_equal(encoded.iv, bins.iv)
        pd.testing.assert_series_equal(baseline.model_woe(bins, 0).woe, bins.woe)
        self.assertEqual(encoded.category.tolist(), [1, 12, 13])

    def test_ciffc_fit_exports_sparse_and_full_predictions_without_refitting_on_full_grid(self):
        windows = {'training_validation': ('2020-09-01', '2020-09-05'),
                   'testing': ('2020-09-06', '2020-09-07')}
        rng = np.random.RandomState(config.RANDOM_SEED)
        dates = pd.date_range('2020-09-01', periods=7)
        latitude = np.full(20, 50.5)
        longitude = -120.5 + np.arange(20)
        cells = cell_ids(latitude, longitude)
        labels = np.array(['training'] * 4 + ['validation'] + ['test'] * 2)
        tas = rng.normal(size=(7, 20))
        day = np.repeat(np.arange(7), 15)
        cell = np.tile(np.arange(15), 7)
        target = rng.binomial(1, .35, size=len(day))
        # One pure singleton category exercises the finite model encoding.
        landcover = np.ones(20)
        landcover[0] = 13
        target[cell == 0] = 1
        cohort = xr.Dataset(
            {'tas': ('observation', tas[day, cell]), 'landcover': ('observation', landcover[cell]),
             'became_large': ('observation', target), 'partition': ('observation', labels[day])},
            coords={'observation': np.arange(len(day)), 'time': ('observation', dates[day]),
                    'cell': ('observation', cells[cell]), 'lat': ('observation', latitude[cell]),
                    'lon': ('observation', longitude[cell])},
            attrs={'crs': config.TARGET_CRS, 'selected_predictors': json.dumps(['tas', 'landcover']),
                   'target_definition': 'Later large growth given a first-small observation'})
        grid = xr.Dataset({'tas': (('time', 'cell'), tas), 'landcover': ('cell', landcover),
                           'partition': ('time', labels)},
                          coords={'time': dates, 'cell': cells, 'lat': ('cell', latitude),
                                  'lon': ('cell', longitude)}, attrs={'crs': config.TARGET_CRS})
        with TemporaryDirectory() as directory, patch.object(config, 'TIME_WINDOWS', windows), \
                patch.object(config, 'BASELINE_C_GRID', (.01, 1.)), \
                patch.object(config, 'SHAP_SAMPLE_ROWS', 12), patch.object(config, 'SHAP_BACKGROUND_ROWS', 5):
            root = Path(directory)
            input_path, grid_path, bin_path = root / 'cohort.nc', root / 'grid.nc', root / 'bins.csv'
            cohort.to_netcdf(input_path)
            grid.to_netcdf(grid_path)
            frame, y, coverage = baseline.load_model_partition(input_path, 'training', source='ciffc')
            self.assertEqual(coverage['days'], 4)
            self.assertEqual(coverage['rows'], 60)
            # Fixed numerical intervals let this small test exercise fitting rather than OptBinning feasibility.
            groups = np.digitize(frame.tas, [-1, -.3, .3, 1])
            bounds = [-np.inf, -1, -.3, .3, 1, np.inf]
            numerical = []
            for i in range(5):
                count = int((groups == i).sum())
                event = int(y[groups == i].sum())
                numerical.append({'variable': 'tas', 'bin_id': i, 'bin_type': 'interval',
                                  'lower_bound': bounds[i], 'upper_bound': bounds[i+1],
                                  'count': count, 'event': event, 'non_event': count-event, 'woe': 0.})
            bins = pd.concat([pd.DataFrame(numerical), baseline.fit_variable('landcover', frame.landcover, y, 'categorical')], ignore_index=True)
            for key, value in {'fit_partition': 'training', **{'training_' + k: v for k, v in coverage.items()}}.items():
                bins[key] = value
            bins.to_csv(bin_path, index=False)
            original = [p.read_bytes() for p in (input_path, grid_path, bin_path)]
            with patch.object(baseline_ciffc, 'export_ranking_plots') as ranking:
                model, coefficients, performance = baseline.run_classifier(
                    input_path, bin_path, root / 'outputs', source='ciffc', full_input_path=grid_path)
            ranking.assert_called_once()
            self.assertEqual(performance.rows.tolist(), [60, 15, 30])
            self.assertTrue(performance.target.eq('became_large').all())
            with xr.open_dataset(root / 'outputs/baseline_probabilities.nc') as sparse, \
                    xr.open_dataset(root / 'outputs/baseline_probabilities_full.nc') as full:
                self.assertEqual(sparse[baseline_ciffc.PROBABILITY].dims, ('observation',))
                self.assertEqual(full[baseline_ciffc.PROBABILITY].dims, ('time', 'cell'))
                self.assertEqual(set(full.data_vars), {baseline_ciffc.PROBABILITY, 'partition'})
                np.testing.assert_allclose(sparse[baseline_ciffc.PROBABILITY], full[baseline_ciffc.PROBABILITY].values[day, cell])
                encoded = baseline.transform_woe(frame, baseline.model_woe(bins, .5))
                np.testing.assert_allclose(model.predict_proba(encoded)[:, 1], sparse[baseline_ciffc.PROBABILITY].values[:60])
            changed_grid = grid.copy(deep=True)
            changed_grid['tas'].values[0, 0] += 1
            changed_grid.to_netcdf(root / 'different_grid.nc')
            with self.assertRaisesRegex(ValueError, 'predictor values differ'):
                baseline_ciffc.export_full_grid(model, frame.columns.tolist(), baseline.model_woe(bins, .5),
                    input_path, root / 'invalid', {}, root / 'different_grid.nc')
            heldout = cohort.copy(deep=True)
            heldout['became_large'].values[60:] = 1 - heldout.became_large.values[60:]
            heldout.to_netcdf(root / 'changed.nc')
            with patch.object(baseline, 'evaluate_classifier', return_value=(None, None)):
                repeated, _, _ = baseline.run_classifier(root / 'changed.nc', bin_path, root / 'again', source='ciffc')
            self.assertEqual(model.C, repeated.C)
            np.testing.assert_array_equal(model.coef_, repeated.coef_)
            np.testing.assert_array_equal(model.intercept_, repeated.intercept_)
            self.assertEqual(original, [p.read_bytes() for p in (input_path, grid_path, bin_path)])
            self.assertFalse(list(root.rglob('*.partial.*')))

    def test_ranking_uses_first_known_small_status_dates_and_daily_medians_only(self):
        from matplotlib.figure import Figure
        dates = pd.date_range('2020-09-01', periods=4)
        cells = cell_ids([50.5, 50.5], [-100.5, -99.5])
        full = xr.Dataset({baseline_ciffc.PROBABILITY: (('time', 'cell'), [[.1, .2], [.3, .4], [.5, .6], [.7, .8]])},
                          coords={'time': dates, 'cell': cells})
        cohort = xr.Dataset({'became_large': ('observation', [1, 1])},
                            coords={'time': ('observation', dates[[0, 2]]), 'cell': ('observation', cells[[0, 1]])})
        records = pd.DataFrame([
            ['grew', 50.5, -100.5, '2020-09-01', 0, 1],
            ['grew', 50.5, -99.5, '2020-09-02', 1, 0],
            ['large', 50.5, -100.5, '2020-09-02', 1, 0],
            ['future', 50.5, -99.5, '2020-09-03', 0, 1],
            ['small', 50.5, -99.5, '2020-09-04', 0, 0],
        ], columns=config.FIRE_EVENT_COLUMNS)
        raw = pd.DataFrame([
            [1, 'grew', 50.5, -100.5, '2020-08-30T12:00:00', -1, '2020-08-29T12:00:00'],
            [2, 'grew', 50.5, -100.5, '2020-09-01T12:00:00', 10, '2020-09-02T01:00:00'],
            [3, 'grew', 50.5, -99.5, '2020-09-02T12:00:00', 2000, '2020-08-28T12:00:00'],
            [4, 'large', 50.5, -100.5, '2020-09-02T12:00:00', 2000, '2020-09-02T12:00:00'],
            [5, 'future', 50.5, -99.5, '2020-09-03T12:00:00', 20, '2020-09-04T10:00:00'],
        ], columns=['id', 'national_fire_id', 'latitude', 'longitude', 'record_start', 'fire_size', 'status_date'])
        with TemporaryDirectory() as directory, patch.object(baseline_ciffc, 'load_boundary', return_value=shapely.box(-102, 50, -99, 52)):
            root = Path(directory)
            full.to_netcdf(root / 'full.nc')
            cohort.to_netcdf(root / 'cohort.nc')
            records.to_csv(root / 'fire.csv', index=False)
            raw.to_csv(root / 'raw.csv', index=False)
            events, summary = baseline_ciffc.ranking_events(root / 'full.nc', root / 'cohort.nc', root / 'fire.csv', raw_path=root / 'raw.csv')
            self.assertEqual(events.fire_id.tolist(), ['grew', 'future'])
            self.assertEqual(events.date.tolist(), list(dates[[1, 3]]))
            np.testing.assert_allclose(events.probability, [.3, .8])
            self.assertEqual(summary['status_date_differs_from_observation_date'], 2)
            self.assertEqual(summary['unique_incident_markers'], 2)
            self.assertEqual(summary['growth_without_in_window_large_row'], 1)
            captures = {}
            original_save = Figure.savefig
            def capture(figure, filename, **kwargs):
                axis = figure.axes[0]
                captures['median'] = axis.lines[1].get_ydata()
                captures['median_style'] = axis.lines[1].get_linestyle()
                captures['percentile_75'] = axis.lines[2].get_ydata()
                captures['percentile_75_style'] = axis.lines[2].get_linestyle()
                captures['event_collections'] = len(axis.collections)
                original_save(figure, filename, **kwargs)
            with patch.object(Figure, 'savefig', autospec=True, side_effect=capture):
                paths = baseline_ciffc.export_ranking_plots(root / 'full.nc', root / 'cohort.nc', root / 'plots', root / 'fire.csv', raw_path=root / 'raw.csv')
            self.assertEqual(len(paths), 1)
            self.assertTrue(paths[0].read_bytes().startswith(b'\x89PNG'))
            np.testing.assert_allclose(captures['median'][:4], [.15, .35, .55, .75])
            self.assertEqual(captures['median_style'], '--')
            np.testing.assert_allclose(captures['percentile_75'][:4], [.175, .375, .575, .775])
            self.assertEqual(captures['percentile_75_style'], '--')
            self.assertEqual(captures['event_collections'], 1)
            unavailable = raw.copy()
            unavailable.loc[unavailable.id.eq(5), 'status_date'] = '2020-08-20T12:00:00'
            unavailable.to_csv(root / 'unavailable_status.csv', index=False)
            retained, counts = baseline_ciffc.ranking_events(root / 'full.nc', root / 'cohort.nc', root / 'fire.csv', raw_path=root / 'unavailable_status.csv')
            self.assertEqual(retained.fire_id.tolist(), ['grew'])
            self.assertEqual(counts['excluded_unavailable_status_date'], 1)
            raw.loc[raw.id.eq(2), 'status_date'] = None
            raw.to_csv(root / 'missing_status.csv', index=False)
            with self.assertRaisesRegex(ValueError, 'no date fallback'):
                baseline_ciffc.ranking_events(root / 'full.nc', root / 'cohort.nc', root / 'fire.csv', raw_path=root / 'missing_status.csv')


if __name__ == '__main__':
    unittest.main()
