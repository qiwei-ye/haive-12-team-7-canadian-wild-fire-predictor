"""Future inputs retain the CIFFC row schema, source gaps, and weather lookback."""

import json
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
from src import config, data_prediction
from src.preprocessing import create_grid


class PredictionTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.processed = self.root / "processed"
        self.processed.mkdir()
        self.input = self.root / "inputs.nc"
        self.output = self.root / "prediction" / "ciffc.nc"
        self.boundary = box(-100, 50, -98, 51)
        self.grid = create_grid(self.boundary)
        self.grid.to_netcdf(self.processed / "grid.nc")
        windows = {**config.TIME_WINDOWS, "forecasting": ("2026-09-01", "2026-09-03")}
        self.enterContext(patch.object(config, "TIME_WINDOWS", windows))
        self.enterContext(patch("src.data_prediction.load_boundary", return_value=self.boundary))
        self.dates = pd.date_range(config.FORECAST_PROCESSING_START_DATE, windows["forecasting"][1])
        for name in config.CLIMATE_VARIABLES:
            values = np.column_stack([np.arange(1, len(self.dates) + 1), np.full(len(self.dates), np.nan)])
            dataset = xr.Dataset(
                {name: (("time", "cell"), values, {"units": config.CLIMATE_UNITS[name]})},
                coords={"time": self.dates, **self.grid.coords},
                attrs={**self.grid.attrs, "source": "CanESM5"},
            )
            path = self.climate_path(name)
            path.parent.mkdir(parents=True, exist_ok=True)
            dataset.to_netcdf(path)
        for folder, names in config.MERGE_STATIC_PREDICTORS.items():
            dataset = xr.Dataset(
                {name: ("cell", [1.0, np.nan] if name == "landcover" else [10.0, 20.0],
                        {"units": "1" if name == "landcover" else "m"}) for name in names},
                coords=self.grid.coords,
            )
            path = self.processed / "static" / folder / "predictors.nc"
            path.parent.mkdir(parents=True)
            dataset.to_netcdf(path)
        self.names = ["MIN_ELEV", "MAX_ELEV", "landcover", *config.CLIMATE_VARIABLES, "30_day_pr"]
        units = {**config.CLIMATE_UNITS, "MIN_ELEV": "m", "MAX_ELEV": "m", "landcover": "1", "30_day_pr": "mm"}
        schema = xr.Dataset(
            {**{name: ("observation", [0.0], {"units": units[name]}) for name in self.names},
             "became_large": ("observation", [1]), "partition": ("observation", ["training"])},
            attrs={"target": "became_large", "target_definition": "historical outcome",
                   "selected_predictors": json.dumps(self.names)},
        )
        schema.landcover.attrs["variable_type"] = "categorical"
        schema.to_netcdf(self.input)

    def climate_path(self, name):
        return self.processed / "climate" / "CanESM5" / "forecasting" / f"{name}.nc"

    def test_full_grid_without_target_matches_schema_and_keeps_lookback_and_missing_values(self):
        originals = {path: path.read_bytes() for path in self.root.rglob("*.nc")}
        self.assertEqual(data_prediction.build_ciffc(self.processed, self.input, self.output), self.output)
        with xr.open_dataset(self.output) as result:
            self.assertEqual(dict(result.sizes), {"observation": 6})
            self.assertEqual(list(result.data_vars), [*self.names, "partition"])
            self.assertFalse({"target", "target_definition"} & result.attrs.keys())
            self.assertNotIn("became_large", result.attrs["source_columns"])
            np.testing.assert_array_equal(result.time, np.repeat(pd.date_range("2026-09-01", "2026-09-03").values, 2))
            np.testing.assert_array_equal(result.cell, np.tile(self.grid.cell, 3))
            np.testing.assert_array_equal(result.lat, np.tile(self.grid.lat, 3))
            np.testing.assert_array_equal(result.lon, np.tile(self.grid.lon, 3))
            self.assertEqual(result.partition.values.tolist(), ["forecasting"] * 6)
            np.testing.assert_allclose(result["30_day_pr"].values[::2], [525, 555, 585])
            self.assertTrue(np.isnan(result["30_day_pr"].values[1::2]).all())
            np.testing.assert_allclose(result.pr.values[::2], [32, 33, 34])
            np.testing.assert_allclose(result.MIN_ELEV.values, [10, 20] * 3)
            np.testing.assert_allclose(result.landcover.values[::2], 1)
            self.assertTrue(np.isnan(result.landcover.values[1::2]).all())
            self.assertEqual(result.landcover.attrs["variable_type"], "categorical")
            self.assertEqual(result.attrs["crs"], config.TARGET_CRS)
        self.assertEqual({path: path.read_bytes() for path in originals}, originals)
        self.assertFalse(list(self.root.rglob("*.partial.nc")))

    def test_misaligned_source_rejected_before_replacing_existing_output(self):
        path = self.climate_path("pr")
        with xr.open_dataset(path) as opened:
            changed = opened.load().assign_coords(lon=opened.lon.values + 0.1)
        changed.to_netcdf(path)
        self.output.parent.mkdir()
        self.output.write_bytes(b"existing output")
        with self.assertRaisesRegex(ValueError, "coordinates differ"):
            data_prediction.build_ciffc(self.processed, self.input, self.output)
        self.assertEqual(self.output.read_bytes(), b"existing output")

    def test_missing_lookback_is_reported(self):
        path = self.climate_path("pr")
        with xr.open_dataset(path) as opened:
            truncated = opened.isel(time=slice(3, None)).load()
        truncated.to_netcdf(path)
        with self.assertRaisesRegex(ValueError, "Incomplete forecast processing dates"):
            data_prediction.build_ciffc(self.processed, self.input, self.output)
        self.assertFalse(self.output.exists())

    def test_cli_reports_missing_input_without_creating_prediction(self):
        with self.assertLogs("run_pipeline", level="ERROR") as logs:
            result = run_pipeline.main(["prediction", "--input", str(self.root / "missing.nc"),
                                        "--processed-dir", str(self.processed), "--output-dir", str(self.output.parent)])
        self.assertEqual(result, 1)
        self.assertIn("Prediction input preparation failed", logs.output[0])
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
