"""Annual probability plots preserve event scores, dates, and missing-day gaps."""

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd
import xarray as xr

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import baseline


class RankingPlotTests(unittest.TestCase):
    def inputs(self):
        dates = pd.to_datetime(["2020-08-31", "2020-09-01", "2020-09-03", "2021-08-31", "2021-09-01"])
        source = xr.Dataset(
            {"is_large_fire": (("time", "cell"), [[0, 1], [1, 0], [0, 1], [0, 0], [1, 1]]),
             "partition": ("time", ["training"] * 3 + ["validation", "test"])},
            coords={"time": dates, "cell": [1, 2], "lat": ("cell", [50.5, 51.5]),
                    "lon": ("cell", [-100.5, -100.5])})
        probabilities = source.drop_vars("is_large_fire").assign(
            large_fire_probability=(("time", "cell"), [[.05, .15], [.2, .9], [.4, .3], [.1, .2], [.6, .7]]))
        return source, probabilities

    def test_season_boundaries_daily_maxima_event_scores_and_missing_day_gaps(self):
        from matplotlib.figure import Figure
        from matplotlib import dates as mdates

        source, probabilities = self.inputs()
        captures = {}
        original_save = Figure.savefig

        def capture(figure, filename, **kwargs):
            axis = figure.axes[0]
            captures[Path(filename).name] = {
                "dates": pd.DatetimeIndex(axis.lines[0].get_xdata()),
                "maxima": np.array(axis.lines[0].get_ydata()),
                "medians": np.array(axis.lines[1].get_ydata()),
                "median_style": axis.lines[1].get_linestyle(),
                "percentiles_75": np.array(axis.lines[2].get_ydata()),
                "percentile_75_style": axis.lines[2].get_linestyle(),
                "events": np.array(axis.collections[0].get_offsets()),
                "limits": axis.get_xlim(),
                "style": axis.lines[0].get_linestyle(),
                "yscale": axis.get_yscale(),
                "ylimits": axis.get_ylim(),
                "probability_label": axis.yaxis.get_major_formatter()(.001, 0),
            }
            original_save(figure, filename, **kwargs)

        with TemporaryDirectory() as directory:
            root = Path(directory)
            input_path, probability_path = root / "inputs.nc", root / "probabilities.nc"
            source.to_netcdf(input_path)
            probabilities.to_netcdf(probability_path)
            originals = [path.read_bytes() for path in (input_path, probability_path)]
            with patch.object(Figure, "savefig", autospec=True, side_effect=capture):
                paths = baseline.export_ranking_plots(input_path, probability_path, "baseline", root / "plots")
            self.assertEqual([p.name for p in paths], ["baseline_ranking_2019_2020.png",
                             "baseline_ranking_2020_2021.png", "baseline_ranking_2021_2022.png"])
            middle = captures["baseline_ranking_2020_2021.partial.png"]
            self.assertEqual(middle["dates"][0], pd.Timestamp("2020-09-01"))
            self.assertEqual(middle["dates"][-1], pd.Timestamp("2021-08-31"))
            self.assertEqual(len(middle["dates"]), 365)
            np.testing.assert_allclose(middle["maxima"][[0, 2, -1]], [.9, .4, .2])
            self.assertTrue(np.isnan(middle["maxima"][1]))
            np.testing.assert_allclose(middle["medians"][[0, 2, -1]], [.55, .35, .15])
            self.assertTrue(np.isnan(middle["medians"][1]))
            self.assertEqual(middle["median_style"], '--')
            np.testing.assert_allclose(middle['percentiles_75'][[0, 2, -1]], [.725, .375, .175])
            self.assertTrue(np.isnan(middle['percentiles_75'][1]))
            self.assertEqual(middle['percentile_75_style'], '--')
            np.testing.assert_allclose(middle["events"][:, 0], mdates.date2num(pd.to_datetime(["2020-09-01", "2020-09-03"])))
            np.testing.assert_allclose(middle["events"][:, 1], [.2, .3])
            np.testing.assert_allclose(middle["limits"], mdates.date2num(pd.to_datetime(["2020-09-01", "2021-08-31"])))
            self.assertEqual(middle["style"], "-")
            self.assertEqual(middle["yscale"], "log")
            np.testing.assert_allclose(middle["ylimits"], [1e-7, 1])
            self.assertEqual(middle["probability_label"], "0.1%")
            self.assertEqual(len(captures["baseline_ranking_2019_2020.partial.png"]["dates"]), 366)
            self.assertEqual(len(captures["baseline_ranking_2021_2022.partial.png"]["events"]), 2)
            for path in paths:
                self.assertTrue(path.read_bytes().startswith(b"\x89PNG"))
            self.assertEqual([p.read_bytes() for p in (input_path, probability_path)], originals)
            self.assertFalse(list(root.rglob("*.partial.*")))

    def test_mismatched_cells_are_rejected_before_any_plot_is_written(self):
        source, probabilities = self.inputs()
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source.to_netcdf(root / "inputs.nc")
            probabilities.assign_coords(cell=[2, 1]).to_netcdf(root / "probabilities.nc")
            with self.assertRaisesRegex(ValueError, "coordinates differ"):
                baseline.export_ranking_plots(root / "inputs.nc", root / "probabilities.nc", "baseline", root / "plots")
            self.assertFalse((root / "plots").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
