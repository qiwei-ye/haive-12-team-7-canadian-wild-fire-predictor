"""Sparse CIFFC cell-day eligibility, predictor joins, and chronological exports."""

from contextlib import redirect_stderr
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd
import xarray as xr
from shapely.geometry import box

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import run_pipeline
from src import config, data_merge, data_merge_ciffc
from src.preprocessing import create_grid


class CiffcMergeTests(unittest.TestCase):
    def records(self):
        return pd.DataFrame([
            ["a", 50.2, -99.8, "2020-09-01", 0, 0],
            ["b", 50.3, -99.7, "2020-09-01", 0, 1],
            ["b", 51.2, -98.8, "2020-09-02", 1, 0],
            ["c", 50.2, -98.8, "2020-09-02", 0, 0],
            ["d", 51.2, -99.8, "2020-09-05", 0, 1],
            ["e", 51.2, -98.8, "2020-09-06", 0, 0],
            ["same_day", 51.2, -99.8, "2020-09-02", 0, 1],
            ["excluded_date", 50.2, -99.8, "2020-09-04", 0, 1],
            ["outside", 49.9, -99.8, "2020-09-01", 0, 0],
            ["too_late", 50.2, -99.8, "2020-09-08", 0, 0],
        ], columns=config.FIRE_EVENT_COLUMNS)

    def test_sparse_csvs_and_netcdf_match_predictors_without_fabricated_negatives(self):
        windows = {"training_validation": ("2020-09-01", "2020-09-05"),
                   "testing": ("2020-09-06", "2020-09-07")}
        boundary = box(-100, 50, -98, 52)
        grid = create_grid(boundary)
        with TemporaryDirectory() as directory, patch.object(config, "TIME_WINDOWS", windows), \
                patch.object(config, "EXCLUDED_HISTORICAL_DATES", ("2020-09-04",)), \
                patch.object(data_merge_ciffc, "load_boundary", return_value=boundary):
            root = Path(directory)
            processed, predictors, output = root / "processed", root / "cwfis", root / "ciffc"
            (processed / "fire").mkdir(parents=True)
            predictors.mkdir()
            fire_path = processed / "fire" / config.FIRE_EVENT_SOURCE["output_filename"]
            self.records().to_csv(fire_path, index=False)
            partitions = data_merge.partition_dates()
            days = pd.DatetimeIndex([d for dates in partitions.values() for d in dates])
            labels = [name for name, dates in partitions.items() for _ in dates]
            source = grid.copy()
            source = source.assign_coords(time=days)
            for fields in config.MERGE_STATIC_PREDICTORS.values():
                for name in fields:
                    values = np.array([1, 2, 3, np.nan]) if name == "landcover" else np.arange(4, dtype=float)
                    source[name] = ("cell", values, {"units": "1" if name == "landcover" else "m"})
            for index, name in enumerate([*config.CLIMATE_VARIABLES, *config.ROLLING_WEATHER_FEATURES, *config.ROLLING_FIRE_FEATURES]):
                source[name] = (("time", "cell"), np.arange(len(days)*4, dtype=float).reshape(len(days), 4) + index,
                                {"units": "test"})
            source["is_large_fire"] = (("time", "cell"), np.ones((len(days), 4), dtype=np.int8))
            source["partition"] = ("time", labels)
            source.attrs["crs"] = config.TARGET_CRS
            predictor_path = predictors / config.CLEAN_MERGED_FILENAME
            source.to_netcdf(predictor_path)
            originals = [p.read_bytes() for p in (fire_path, predictor_path)]
            (output / "training").mkdir(parents=True)
            (output / "training" / "2020-09-03.csv").write_text("stale\n")
            (output / "training" / "notes.csv").write_text("keep\n")
            paths = data_merge_ciffc.merge(processed, predictors, output)
            self.assertEqual(len(paths), 4)
            frames = [pd.read_csv(p, float_precision="round_trip") for p in paths]
            combined = pd.concat(frames, ignore_index=True)
            self.assertEqual(len(combined), 5)
            self.assertEqual(combined.became_large.tolist(), [1, 0, 1, 1, 0])
            self.assertFalse(combined.duplicated(["date", "cell"]).any())
            self.assertNotIn("is_large_fire", combined)
            self.assertFalse(set(config.ROLLING_FIRE_FEATURES) & set(combined))
            self.assertFalse((output / "training" / "2020-09-03.csv").exists())
            self.assertTrue((output / "training" / "notes.csv").exists())
            self.assertEqual(sorted(p.parent.name for p in paths), ["test", "training", "training", "validation"])
            with xr.open_dataset(output / config.CLEAN_MERGED_FILENAME) as result:
                self.assertEqual(dict(result.sizes), {"observation": 5})
                self.assertEqual(result.partition.values.tolist(), ["training", "training", "training", "validation", "test"])
                np.testing.assert_array_equal(result.became_large.values, combined.became_large.values)
                np.testing.assert_array_equal(result.cell.values, combined.cell.values)
                np.testing.assert_array_equal(result.time.values, pd.to_datetime(combined.date).values)
                self.assertTrue(np.isnan(result.landcover.values[-1]))
                for _, row in combined.iterrows():
                    for name in [*config.CLIMATE_VARIABLES, *config.ROLLING_WEATHER_FEATURES]:
                        expected = source[name].sel(time=row["date"], cell=int(row["cell"])).item()
                        self.assertEqual(row[name], expected)
            summary = json.loads((output / "merge_summary.json").read_text())
            self.assertEqual(summary["retained_small_fire_records"], 6)
            self.assertEqual(summary["partitions"]["training"]["rows"], 3)
            self.assertEqual(summary["missing_predictors"]["landcover"], 1)
            self.assertEqual(len(summary["excluded_fire_records"]), 3)
            self.assertEqual([p.read_bytes() for p in (fire_path, predictor_path)], originals)
            with self.assertRaisesRegex(ValueError, "separate"):
                data_merge_ciffc.merge(processed, predictors, predictors)
            self.assertFalse(list(output.rglob("*.partial.*")))

    def test_spatial_rejections_and_missing_targets_are_not_imputed(self):
        boundary = box(-100, 50, -98, 52)
        grid = create_grid(boundary).isel(cell=[0, 1, 2])
        records = self.records()
        retained, excluded = data_merge_ciffc.small_fire_cells(records, grid, boundary)
        self.assertIn("outside_canadian_boundary", set(excluded.exclusion_reason))
        self.assertIn("containing_cell_not_in_retained_grid", set(excluded.exclusion_reason))
        self.assertFalse(retained.is_large.eq(1).any())
        records.loc[0, "became_large"] = np.nan
        with self.assertRaisesRegex(ValueError, "complete and binary"):
            data_merge_ciffc.small_fire_cells(records, grid, boundary)

    def test_cli_dispatch_keeps_cwfis_default_and_ciffc_destination_separate(self):
        with patch.object(data_merge, "merge") as cwfis, patch.object(data_merge_ciffc, "merge") as ciffc:
            self.assertEqual(run_pipeline.main(["merge"]), 0)
            cwfis.assert_called_once_with(config.PROCESSED_DATA_DIR, config.CLEAN_DATA_DIR, config.ECODISTRICTS_PATH)
            ciffc.assert_not_called()
            self.assertEqual(run_pipeline.main(["merge", "--source", "ciffc"]), 0)
            ciffc.assert_called_once_with(config.PROCESSED_DATA_DIR, config.CLEAN_DATA_DIR,
                                          config.CIFFC_CLEAN_DATA_DIR, config.ECODISTRICTS_PATH)
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                run_pipeline.main(["merge", "--source", "ciffc", "--netcdf-only"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
