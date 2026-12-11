"""CIFFC training-only preparation and unchanged sparse selected-input exports."""

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd
import xarray as xr

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import binning as binning_module
from src import config, variable_selection


WINDOWS = {"training_validation": ("2020-09-01", "2020-09-05"),
           "testing": ("2020-09-06", "2020-09-07")}


class CiffcPreparationTests(unittest.TestCase):
    def fixture(self, root):
        clean = root / "clean"
        clean.mkdir()
        dates = np.concatenate([np.repeat(np.datetime64(day), n) for day, n in
                                [("2020-09-01", 200), ("2020-09-03", 200),
                                 ("2020-09-05", 80), ("2020-09-06", 90), ("2020-09-07", 90)]])
        labels = np.array(["training"] * 400 + ["validation"] * 80 + ["test"] * 180)
        cells = np.concatenate([np.arange(n) for n in [200, 200, 80, 90, 90]])
        rng = np.random.default_rng(config.RANDOM_SEED)
        types = binning_module.predictor_types("ciffc")
        fields = {name: ("observation", np.tile([1, 2], len(dates)//2) if kind == "categorical"
                         else rng.normal(size=len(dates)), {"units": "1"}) for name, kind in types.items()}
        fields["7_day_min_avg_tas"] = fields["tas"]
        values = fields["tas"][1]
        fields["became_large"] = ("observation", rng.binomial(1, 1/(1+np.exp(-values+.5))).astype(np.int8))
        fields["partition"] = ("observation", labels)
        dataset = xr.Dataset(fields, coords={"observation": np.arange(len(dates)), "time": ("observation", dates),
                            "cell": ("observation", cells), "lat": ("observation", np.full(len(dates), 50.5)),
                            "lon": ("observation", cells/100-110)}, attrs={"crs": config.TARGET_CRS, "target": "became_large"})
        self.write_clean(clean, dataset)
        return clean, dataset

    def write_clean(self, clean, dataset):
        dataset.to_netcdf(clean/config.CLEAN_MERGED_FILENAME, mode="w")
        columns = ["date", "cell", "lat", "lon", *binning_module.predictor_types("ciffc"), "became_large"]
        for partition in ("training", "validation", "test"):
            (clean/partition).mkdir(exist_ok=True)
            subset = dataset.isel(observation=np.flatnonzero(dataset.partition.values == partition))
            frame = subset.to_dataframe().reset_index()
            frame["date"] = pd.to_datetime(frame.time).dt.strftime("%Y-%m-%d")
            for day, rows in frame.groupby("date", sort=True):
                rows[columns].to_csv(clean/partition/(day+".csv"), index=False)
        summary = {"target": "became_large", "columns": columns, "units": {name: "1" for name in columns},
                   "definitions": {}, "partitions": {}, "missing_predictors": {name: 0 for name in binning_module.predictor_types("ciffc")},
                   "merged_netcdf": {"file": config.CLEAN_MERGED_FILENAME, "dimensions": dict(dataset.sizes),
                                     "partition_variable": "partition(observation)"}}
        (clean/"merge_summary.json").write_text(json.dumps(summary), encoding="utf-8")

    def test_source_defaults_and_predictors_keep_ciFFC_separate(self):
        types = binning_module.predictor_types("ciffc")
        self.assertEqual(types["landcover"], "categorical")
        self.assertFalse(set(config.ROLLING_FIRE_FEATURES) & set(types))
        self.assertNotIn("became_large", types)
        defaults = config.source_paths("ciffc")
        self.assertEqual(defaults["clean"], config.CIFFC_CLEAN_DATA_DIR)
        self.assertEqual(defaults["inputs"], config.CIFFC_INPUT_DATA_DIR)
        self.assertEqual(defaults["binning"].parent, config.CIFFC_OUTPUTS_DIR)
        self.assertEqual(defaults["selection"].parent, config.CIFFC_OUTPUTS_DIR)

    def test_sparse_binning_uses_only_training_even_with_invalid_heldout_values(self):
        with TemporaryDirectory() as directory, patch.object(config, "TIME_WINDOWS", WINDOWS):
            root = Path(directory)
            clean, dataset = self.fixture(root)
            first = binning_module.run_binning(clean/"merged.nc", root/"first.csv", source="ciffc")
            self.assertTrue(first.target.eq("became_large").all())
            self.assertTrue(first.training_rows.eq(400).all())
            self.assertTrue(first.training_days.eq(2).all())
            self.assertEqual(first.loc[first.variable.eq("landcover"), "category"].tolist(), [1, 2])
            self.assertTrue(first.loc[first.variable_type.eq("numerical"), "regular_bins"].eq(5).all())
            for _, bins in first.groupby("variable"):
                self.assertEqual(bins["count"].sum(), 400)
            for name in binning_module.predictor_types("ciffc"):
                dataset[name].values[400:] = 99 if name == "landcover" else 1e12
            dataset.became_large.values[400:] = 2
            self.write_clean(clean, dataset)
            repeated = binning_module.run_binning(clean/"merged.nc", root/"second.csv", source="ciffc")
            pd.testing.assert_frame_equal(first, repeated)
            dataset.partition.values[-1] = "training"
            dataset.to_netcdf(clean/"merged.nc", mode="w")
            with self.assertRaisesRegex(ValueError, "Training dates"):
                binning_module.load_training_data(clean/"merged.nc", source="ciffc")

    def test_selection_preserves_sparse_rows_values_and_target_and_ignores_heldout_changes(self):
        with TemporaryDirectory() as directory, patch.object(config, "TIME_WINDOWS", WINDOWS):
            root = Path(directory)
            clean, dataset = self.fixture(root)
            binning = root/"binning.csv"
            binning_module.run_binning(clean/"merged.nc", binning, source="ciffc")
            originals = {p: p.read_bytes() for p in clean.rglob("*") if p.is_file()}
            original_bins = binning.read_bytes()
            stale = root/"inputs"/"training"/"2020-09-02.csv"
            stale.parent.mkdir(parents=True)
            stale.write_text("old archive-date cohort\n")
            result = variable_selection.run_selection(clean, root/"inputs", binning, root/"selection.csv", source="ciffc")
            selected = result.loc[result.selected, "variable"].tolist()
            self.assertFalse(result.set_index("variable").loc["7_day_min_avg_tas", "selected"])
            self.assertTrue(result.target.eq("became_large").all())
            with xr.open_dataset(clean/"merged.nc") as source, xr.open_dataset(root/"inputs"/"merged.nc") as output:
                keep = [name for name in source.data_vars if name in {*selected, "became_large", "partition"}]
                xr.testing.assert_equal(source[keep], output)
                self.assertEqual(dict(output.sizes), {"observation": 660})
                self.assertEqual(json.loads(output.attrs["selected_predictors"]), selected)
                self.assertEqual(output.became_large.encoding["dtype"], source.became_large.encoding["dtype"])
            for path in clean.rglob("*.csv"):
                frame = pd.read_csv(path, dtype=str, keep_default_na=False)
                expected = frame[[c for c in frame if c not in binning_module.predictor_types("ciffc") or c in selected]]
                actual = pd.read_csv(root/"inputs"/path.relative_to(clean), dtype=str, keep_default_na=False)
                pd.testing.assert_frame_equal(expected, actual)
            self.assertFalse((root/"inputs"/"training"/"2020-09-02.csv").exists())
            self.assertEqual(len(list((root/"inputs").rglob("*.csv"))), 5)
            self.assertEqual(binning.read_bytes(), original_bins)
            for path, data in originals.items():
                self.assertEqual(path.read_bytes(), data)
            for name in binning_module.predictor_types("ciffc"):
                dataset[name].values[400:] = 99 if name == "landcover" else 1e12
            dataset.became_large.values[400:] = 1-dataset.became_large.values[400:]
            self.write_clean(clean, dataset)
            repeated = variable_selection.run_selection(clean, root/"inputs_second", binning, root/"second.csv", source="ciffc")
            pd.testing.assert_frame_equal(result, repeated)
            self.assertFalse(list((root/"inputs").rglob("*.partial.*")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
