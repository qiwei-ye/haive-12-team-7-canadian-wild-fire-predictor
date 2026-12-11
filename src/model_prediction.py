"""Score future inputs with the frozen CIFFC models and summarize probabilities."""

import hashlib
import json
import logging
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from scipy.special import expit
import xarray as xr
from threadpoolctl import threadpool_limits

from . import config
from .baseline_ciffc import PROBABILITY


LOGGER = logging.getLogger(__name__)
MODEL_LABELS = {"baseline": "Logistic baseline", "randomforest": "Random Forest", "xgboost": "XGBoost"}


def daily_probability_summary(probabilities):
    """Summarize available cell probabilities; an entirely missing day stays NaN."""
    if probabilities.dims != ("time", "cell"):
        raise ValueError("Expected probabilities with (time, cell) dimensions")
    values = probabilities.values
    finite = np.isfinite(values)
    if np.isinf(values).any() or ((values[finite] < 0) | (values[finite] > 1)).any():
        raise ValueError("Probabilities must be missing or finite values in [0, 1]")
    counts = finite.sum(axis=1)
    statistics = np.full((values.shape[0], 6), np.nan)
    available = counts > 0
    statistics[available] = np.nanpercentile(values[available], [0, 25, 50, 75, 90, 100], axis=1).T
    frame = pd.DataFrame(statistics, index=pd.DatetimeIndex(probabilities.time.values),
                         columns=["min", "p25", "median", "p75", "p90", "max"])
    frame["scored_cells"] = counts
    return frame


def plot_daily_probabilities(probability_path, output_path, model_name="xgboost"):
    """Plot daily cell distributions on the same log-probability scale as rankings."""
    from matplotlib import dates as mdates
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from matplotlib.ticker import FuncFormatter, LogLocator, NullFormatter

    with xr.open_dataset(probability_path) as opened:
        summary = daily_probability_summary(opened[PROBABILITY])
        cell_count = opened.sizes["cell"]
    values = summary[["min", "p25", "median", "p75", "p90", "max"]].to_numpy()
    positive = values[np.isfinite(values) & (values > 0)]
    if not positive.size:
        raise ValueError("No positive finite probabilities to plot on a log scale")
    figure = Figure(figsize=(14, 6), constrained_layout=True)
    FigureCanvasAgg(figure)
    axis = figure.subplots()
    styles = (("min", "Minimum", "#7c91a7", ":"),
              ("p25", "25th percentile", "#6aaed6", "--"),
              ("median", "Median", "#175b94", "-"),
              ("p75", "75th percentile", "#159785", "--"),
              ("p90", "90th percentile", "#e38b2c", "-."),
              ("max", "Maximum", "#bb3b3d", "-"))
    axis.fill_between(summary.index, summary.p25, summary.p75, color="#6aaed6", alpha=.12)
    for name, label, color, linestyle in styles:
        axis.plot(summary.index, summary[name], color=color, linestyle=linestyle,
                  linewidth=1.5 if name in ("median", "max") else 1.1, label=label)
    axis.set(xlim=(summary.index[0], summary.index[-1]), xlabel="Forecast date",
             ylabel="Conditional growth probability (log scale)",
             title=f"CIFFC {MODEL_LABELS[model_name]}: {summary.index[0]:%Y-%m-%d} to {summary.index[-1]:%Y-%m-%d}")
    axis.set_yscale("log", nonpositive="mask")
    axis.set_ylim(max(float(positive.min()) / 1.25, np.finfo(float).tiny), 1.)
    axis.yaxis.set_major_locator(LogLocator(base=10, numticks=12))
    axis.yaxis.set_major_formatter(FuncFormatter(
        lambda value, _: np.format_float_positional(value * 100, precision=6, fractional=False, trim="-") + "%"))
    axis.yaxis.set_minor_formatter(NullFormatter())
    axis.xaxis.set_major_locator(mdates.MonthLocator())
    axis.xaxis.set_major_formatter(mdates.DateFormatter("%b\n%Y"))
    axis.grid(alpha=.2)
    axis.legend(loc="upper left", ncol=3, fontsize=9)
    minimum, maximum = int(summary.scored_cells.min()), int(summary.scored_cells.max())
    coverage = str(minimum) if minimum == maximum else f"{minimum}-{maximum}"
    note = (f"Daily summaries across {coverage} of {cell_count:,} Canadian cells; missing predictions excluded. Shading: 25th-75th percentiles.\n"
            "Frozen training-fitted model: probability of later large growth given a hypothetical first-small fire observation today.")
    if (values == 0).any():
        note += " Zero probabilities are omitted on the log axis."
    figure.supxlabel(note, fontsize=9)
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_path.with_suffix(".partial.png")
    try:
        figure.savefig(temporary, dpi=160, format="png")
        temporary.replace(output_path)
    finally:
        figure.clear()
        temporary.unlink(missing_ok=True)
    LOGGER.info("Saved daily prediction distribution to %s", output_path)
    return output_path


def predict_model(input_path=None, model_path=None, output_dir=None, model_name=None):
    """Use saved coefficients/WoE or a fitted tree pipeline; never fit on future data."""
    if model_name is None:
        from .flagging import select_model

        report = config.CIFFC_FLAGGING_PERFORMANCE_PATH
        if not report.is_file():
            raise FileNotFoundError(f"Flagging report missing: {report}; run run_pipeline.py flagging first")
        model_name = select_model(pd.read_csv(report, float_precision="round_trip"))
    if model_name not in MODEL_LABELS:
        raise ValueError(f"Unknown prediction model: {model_name}")
    label = MODEL_LABELS[model_name]
    input_path = Path(input_path) if input_path is not None else config.PREDICTION_DATA_DIR / "ciffc.nc"
    filename = config.BASELINE_COEFFICIENTS_PATH.name if model_name == "baseline" else f"{model_name}_model.joblib"
    model_path = Path(model_path) if model_path is not None else config.source_paths("ciffc")[model_name] / filename
    output_dir = Path(output_dir) if output_dir is not None else config.PREDICTION_OUTPUTS_DIR
    if output_dir.resolve().is_relative_to(config.DATA_DIR.resolve()):
        raise ValueError("Prediction outputs must be separate from source data")
    model_hash = hashlib.sha256(model_path.read_bytes()).hexdigest()
    encoding_metadata = {}
    if model_name == "baseline":
        from .baseline import transform_woe

        coefficients = pd.read_csv(model_path, float_precision="round_trip")
        if not {"variable", "coefficient", "target"}.issubset(coefficients.columns):
            raise ValueError("Saved baseline coefficients require variable, coefficient, and target fields")
        if (coefficients.variable.duplicated().any() or coefficients.variable.eq("intercept").sum() != 1
                or not np.isfinite(coefficients.coefficient).all()
                or not coefficients.target.eq(config.FIRE_EVENT_COLUMNS[-1]).all()):
            raise ValueError("Saved baseline must have unique finite coefficients, one intercept, and the CIFFC growth target")
        coefficients = coefficients.set_index("variable").coefficient
        intercept = float(coefficients.loc["intercept"])
        coefficients = coefficients.drop("intercept")
        names = coefficients.index.tolist()
        woe_path = model_path.with_name(config.BASELINE_WOE_FILENAME)
        woe_hash = hashlib.sha256(woe_path.read_bytes()).hexdigest()
        bins = pd.read_csv(woe_path, float_precision="round_trip")
        required = {"variable", "bin_id", "bin_type", "lower_bound", "upper_bound", "category", "woe", "target"}
        if not required.issubset(bins.columns):
            raise ValueError(f"Saved model WoE fields missing: {sorted(required - set(bins.columns))}")
        if set(bins.variable) != set(names) or not bins.target.eq(config.FIRE_EVENT_COLUMNS[-1]).all():
            raise ValueError("Saved model WoE must match the baseline predictors and CIFFC growth target")
        encoding_metadata = {"woe_path": str(woe_path.resolve()), "woe_sha256": woe_hash}
    else:
        model = joblib.load(model_path)
        names = list(model.feature_names_in_)
        positive = np.flatnonzero(np.asarray(model.classes_) == 1)
        if positive.size != 1:
            raise ValueError("The frozen model must have a positive class labelled 1")
    with xr.open_dataset(config.PROCESSED_DATA_DIR / "grid.nc") as opened:
        grid = opened.load()
    dates = pd.date_range(*config.TIME_WINDOWS["forecasting"], freq=config.TARGET_FREQUENCY)
    cell_count = grid.sizes["cell"]
    values = np.full((len(dates), cell_count), np.nan)
    with xr.open_dataset(input_path) as source:
        selected = json.loads(source.attrs["selected_predictors"])
        if set(selected) != set(names) or set(source.data_vars) != {*names, "partition"}:
            raise ValueError("Future predictors must match the frozen model, without a target")
        if dict(source.sizes) != {"observation": len(dates) * cell_count}:
            raise ValueError("Future inputs must contain every configured forecast cell-day exactly once")
        if source.attrs.get("crs") != config.TARGET_CRS:
            raise ValueError("Future input CRS differs from the configured CRS")
        if not np.array_equal(source.time.values, np.repeat(dates.values, cell_count)):
            raise ValueError("Future dates must be ordered, daily, and cover the full prediction window")
        for name in ("cell", "lat", "lon"):
            if not np.array_equal(source[name].values, np.tile(grid[name].values, len(dates))):
                raise ValueError(f"Future {name} values differ from the common grid")
        if set(source.partition.values) != {"forecasting"}:
            raise ValueError("Future input partition must be forecasting")
        for start in range(0, len(dates), config.PROCESSING_TIME_CHUNK):
            stop = min(start + config.PROCESSING_TIME_CHUNK, len(dates))
            subset = source.isel(observation=slice(start * cell_count, stop * cell_count))
            frame = pd.DataFrame({name: subset[name].values for name in names})
            if model_name != "baseline":
                frame = frame.astype(np.float32)
            complete = np.isfinite(frame.to_numpy()).all(axis=1)
            for name in set(config.VARIABLE_SELECTION_NOMINAL_PREDICTORS) & set(names):
                categories = frame.loc[complete, name].to_numpy()
                if not np.equal(categories, np.rint(categories)).all():
                    raise ValueError(f"Nominal predictor {name} must retain integer category codes")
            if complete.any():
                with threadpool_limits(limits=1):
                    if model_name == "baseline":
                        # Use the saved smoothed WoE directly, retaining raw precision at bin boundaries.
                        encoded = transform_woe(frame.loc[complete], bins)
                        probabilities = expit(intercept + encoded @ coefficients.to_numpy())
                    else:
                        probabilities = model.predict_proba(frame.loc[complete])[:, positive[0]]
                if not np.isfinite(probabilities).all() or ((probabilities < 0) | (probabilities > 1)).any():
                    raise ValueError("Frozen-model probabilities must be finite values in [0, 1]")
                values[start:stop].reshape(-1)[complete] = probabilities
            LOGGER.info("Frozen %s scoring: %s/%s dates", label, stop, len(dates))
        attributes = {name: source.attrs[name] for name in
                      ("crs", "latitude_resolution_degrees", "longitude_resolution_degrees", "climate_source")}
    if hashlib.sha256(model_path.read_bytes()).hexdigest() != model_hash:
        raise ValueError("Frozen model file changed during prediction")
    if model_name == "baseline" and hashlib.sha256(woe_path.read_bytes()).hexdigest() != woe_hash:
        raise ValueError("Frozen model WoE changed during prediction")
    dataset = xr.Dataset(
        {PROBABILITY: (("time", "cell"), values, {"units": "1", "valid_min": 0., "valid_max": 1.,
                      "long_name": "Conditional probability of later large growth given a first-small fire observation today"}),
         "partition": ("time", np.repeat("forecasting", len(dates)), {"labels": "forecasting"})},
        coords={"time": dates, **grid.coords},
        attrs={**attributes, "title": f"Frozen CIFFC {label} future conditional-growth probabilities",
               "model_path": str(model_path.resolve()), "model_sha256": model_hash,
               **encoding_metadata,
               "input_path": str(input_path.resolve()), "selected_predictors": json.dumps(names),
               "prediction_start_date": config.TIME_WINDOWS["forecasting"][0],
               "prediction_end_date": config.TIME_WINDOWS["forecasting"][1],
               "fitting": ("No refitting or encoding changes; saved training-fitted coefficients and WoE only" if model_name == "baseline"
                           else "No refitting, calibration or encoding changes; saved training-fitted pipeline only"),
               "probability_definition": f"P(later size >= {config.LARGE_FIRE_THRESHOLD_HA} ha | a first-small fire observed in this cell-day, selected predictors); not a fire-occurrence probability",
               "missing_value_handling": "Incomplete predictor rows retain NaN probability; no imputation",
               "scored_cell_days": int(np.isfinite(values).sum()),
               "unscored_cell_days": int(np.isnan(values).sum())},
    )
    dataset.time.attrs = {"standard_name": "time", "long_name": "Forecast calendar date"}
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"{model_name}_prediction.nc"
    temporary = path.with_suffix(".partial.nc")
    try:
        dataset.to_netcdf(temporary, engine="netcdf4", encoding={
            PROBABILITY: {"dtype": "float64", "zlib": True, "complevel": 4}})
        temporary.replace(path)
    finally:
        dataset.close()
        temporary.unlink(missing_ok=True)
    plot_path = plot_daily_probabilities(path, output_dir / f"{model_name}_prediction.png", model_name)
    LOGGER.info("Saved %s: %s scored and %s missing cell-days", path,
                int(np.isfinite(values).sum()), int(np.isnan(values).sum()))
    return path, plot_path
