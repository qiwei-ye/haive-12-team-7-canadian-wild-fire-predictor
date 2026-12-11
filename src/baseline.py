"""Training-only predictor binning and an L2 logistic regression baseline.

Bin: .venv/Scripts/python.exe -m src.baseline
CIFFC bins: .venv/Scripts/python.exe -m src.baseline --source ciffc
Fit: .venv/Scripts/python.exe -m src.baseline --fit
CIFFC fit: .venv/Scripts/python.exe -m src.baseline --fit --source ciffc

Numerical predictors use exactly five OptBinning intervals. Categorical
predictors keep one bin per observed training category. Regression uses selected
data/inputs/<source> predictors and fixed training bins, with five-fold
stratified CV to select C. CIFFC uses configured training-count smoothing for
finite model WoE while empirical binning reports remain unchanged. Bins and prior
variable selection are fixed, so CV is conditional on full-training preprocessing.
SHAP feature importance explains fitted probabilities using the same sampled
training rows and background as the tree models; heldout rows are excluded.
"""

import argparse
import json
import logging
from pathlib import Path
import warnings

import numpy as np
from optbinning import OptimalBinning
import pandas as pd
from scipy.special import expit
import xarray as xr
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, log_loss, roc_auc_score, roc_curve
from sklearn.model_selection import StratifiedKFold
from threadpoolctl import threadpool_limits

from . import config
from .data_merge import partition_dates


LOGGER = logging.getLogger(__name__)


def preparation_paths(source="cwfis"):
    """Resolve preparation defaults without changing the existing model defaults."""
    if source == "cwfis":
        return {"clean": config.CLEAN_DATA_DIR, "inputs": config.INPUT_DATA_DIR,
                "binning": config.BINNING_OUTPUT_PATH, "selection": config.VARIABLE_SELECTION_OUTPUT_PATH}
    if source == "ciffc":
        return {"clean": config.CIFFC_CLEAN_DATA_DIR, "inputs": config.CIFFC_INPUT_DATA_DIR,
                "binning": config.CIFFC_OUTPUTS_DIR / config.BINNING_OUTPUT_PATH.name,
                "selection": config.CIFFC_OUTPUTS_DIR / config.VARIABLE_SELECTION_OUTPUT_PATH.name}
    raise ValueError(f"Unknown preparation source: {source}")


def predictor_types(source="cwfis"):
    """Derive the predictor list from the existing merge configuration."""
    if source not in ("cwfis", "ciffc"):
        raise ValueError(f"Unknown preparation source: {source}")
    names = (
        *(name for fields in config.MERGE_STATIC_PREDICTORS.values() for name in fields),
        *config.CLIMATE_VARIABLES,
        *config.ROLLING_WEATHER_FEATURES,
        *(config.ROLLING_FIRE_FEATURES if source == "cwfis" else ()),
    )
    return {name: "categorical" if name in config.BINNING_CATEGORICAL_PREDICTORS else "numerical"
            for name in names}


def load_training_data(input_path=None, source="cwfis"):
    """Select training times/observations before reading predictor or target values."""
    path = Path(input_path) if input_path is not None else preparation_paths(source)["clean"] / config.CLEAN_MERGED_FILENAME
    target_name = config.FIRE_EVENT_COLUMNS[-1] if source == "ciffc" else config.FIRE_OUTPUT_COLUMNS[-1]
    types = predictor_types(source)
    names = [*types, target_name]
    if not path.is_file():
        raise FileNotFoundError(f"Clean merged data is missing: {path}; run the merge stage first")
    with xr.open_dataset(path) as dataset:
        if source == "ciffc":
            if "partition" not in dataset or dataset.partition.dims != ("observation",):
                raise ValueError("CIFFC merged data must contain partition(observation)")
            missing = set(names) - set(dataset.data_vars)
            if missing:
                raise ValueError(f"Merged data is missing predictors/target: {sorted(missing)}")
            positions = np.flatnonzero(dataset.partition.values == "training")
            training = dataset[names].isel(observation=positions)
            dates = pd.DatetimeIndex(training.time.values)
            if dates.empty or dates.hasnans or not dates.isin(partition_dates()["training"]).all():
                raise ValueError("Training dates do not match the configured chronological training partition")
            if pd.MultiIndex.from_arrays([dates, training.cell.values]).has_duplicates:
                raise ValueError("CIFFC training cell-days must be unique")
            if any(training[name].dims != ("observation",) for name in names):
                raise ValueError("CIFFC predictors and target must use observation dimensions")
            frame = pd.DataFrame({name: training[name].values for name in names})
            metadata = {"fit_partition": "training", "training_start": dates.min().date().isoformat(),
                        "training_end": dates.max().date().isoformat(), "training_days": dates.nunique(),
                        "training_rows": len(frame), "target": target_name}
            units = {name: training[name].attrs.get("units", "1") for name in types}
            return frame, metadata, units
        if "partition" not in dataset or dataset.partition.dims != ("time",):
            raise ValueError("Merged data must contain partition(time)")
        missing = set(names) - set(dataset.data_vars)
        if missing:
            raise ValueError(f"Merged data is missing predictors/target: {sorted(missing)}")
        positions = np.flatnonzero(dataset.partition.values == "training")
        dates = pd.DatetimeIndex(dataset.time.values[positions])
        if not dates.equals(partition_dates()["training"]):
            raise ValueError("Training dates do not match the configured chronological training partition")
        training = dataset[names].isel(time=positions)
        target = training[target_name]
        if target.dims != ("time", "cell"):
            raise ValueError(f"Expected {target_name}(time, cell)")
        frame = pd.DataFrame({name: training[name].broadcast_like(target).transpose("time", "cell")
                              .values.reshape(-1) for name in names})
        metadata = {
            "fit_partition": "training", "training_start": dates[0].date().isoformat(),
            "training_end": dates[-1].date().isoformat(), "training_days": len(dates),
            "training_rows": len(frame), "target": target_name,
        }
        units = {name: training[name].attrs.get("units", "1") for name in types}
    return frame, metadata, units


def fit_variable(name, values, target, variable_type):
    """Build one predictor's bins, counts, empirical WoE, and IV.

    WoE = log(non-event distribution / event distribution), with target 1
    denoting the configured event. No smoothing or artificial observations are added.
    A populated bin with no events/non-events has +inf/-inf WoE and infinite IV.
    Missing observations, when present, have their own additional bin.
    """
    values = np.asarray(values, dtype=float)
    target = np.asarray(target)
    if values.ndim != 1 or target.ndim != 1 or len(values) != len(target) or not len(values):
        raise ValueError(f"{name}: expected nonempty, equally sized predictor and target vectors")
    if not np.isin(target, [0, 1]).all() or np.unique(target).size != 2:
        raise ValueError("Training target must contain both 0 and 1, without missing values")
    if np.isinf(values).any():
        raise ValueError(f"{name}: infinite predictor values are unsupported")
    observed = values[~np.isnan(values)]
    if not observed.size:
        raise ValueError(f"{name}: no observed training values")

    rows = []
    minimum_prebin_size = np.nan
    if variable_type == "numerical":
        count = config.BINNING_NUMERICAL_BINS
        if np.unique(observed).size < count:
            raise ValueError(f"{name}: fewer than {count} distinct values; cannot construct {count} numerical bins")
        model = OptimalBinning(
            name=name, dtype="numerical", min_n_bins=count, max_n_bins=count,
            monotonic_trend=None, random_state=config.RANDOM_SEED,
            **config.BINNING_PREDICTOR_PARAMETERS.get(name, {}),
        ).fit(values, target)
        if model.status != "OPTIMAL" or len(model.splits) + 1 != count:
            raise ValueError(f"{name}: exactly {count} optimal numerical bins unavailable (status={model.status})")
        table = model.binning_table.build(add_totals=False)
        minimum_prebin_size = model.min_prebin_size
        bounds = np.r_[-np.inf, model.splits, np.inf]
        for i in range(count):
            lower, upper = map(float, bounds[i:i + 2])
            rows.append({"bin_type": "interval", "bin": f"[{lower!r}, {upper!r})",
                         "lower_bound": lower, "upper_bound": upper, "category": np.nan,
                         "non_event": int(table.iloc[i]["Non-event"]), "event": int(table.iloc[i]["Event"])})
        method, status = "OptBinning", model.status
    elif variable_type == "categorical":
        # Direct singleton bins prevent OptBinning's pure-bin refinement from
        # merging categories with zero events or zero non-events.
        for category in np.unique(observed):
            selected = values == category
            events = int(target[selected].sum())
            rows.append({"bin_type": "category", "bin": str(category),
                         "lower_bound": np.nan, "upper_bound": np.nan, "category": category,
                         "non_event": int(selected.sum()) - events, "event": events})
        method, status = "one_category_per_bin", "FIXED"
    else:
        raise ValueError(f"Unknown predictor type: {variable_type}")

    missing = np.isnan(values)
    regular_bins = len(rows)
    if missing.any():
        events = int(target[missing].sum())
        rows.append({"bin_type": "missing", "bin": "Missing", "lower_bound": np.nan,
                     "upper_bound": np.nan, "category": np.nan,
                     "non_event": int(missing.sum()) - events, "event": events})
    result = pd.DataFrame(rows)
    result.insert(0, "bin_id", np.arange(len(result)))
    result.insert(0, "variable_type", variable_type)
    result.insert(0, "variable", name)
    result["count"] = result.non_event + result.event
    result["count_fraction"] = result["count"] / len(target)
    result["event_rate"] = result.event / result["count"]
    result["non_event_distribution"] = result.non_event / (target == 0).sum()
    result["event_distribution"] = result.event / (target == 1).sum()
    with np.errstate(divide="ignore"):
        result["woe"] = np.log(result.non_event_distribution / result.event_distribution)
    result["iv"] = (result.non_event_distribution - result.event_distribution) * result.woe
    result["variable_iv"] = result.iv.sum()
    result["woe_status"] = np.select([result.event.eq(0), result.non_event.eq(0)],
                                     ["zero_events", "zero_non_events"], default="finite")
    result["regular_bins"] = regular_bins
    result["min_prebin_size"] = minimum_prebin_size
    result["method"], result["solver_status"] = method, status
    if result["count"].sum() != len(target):
        raise ValueError(f"{name}: bin counts do not cover every training row")
    return result


def run_binning(input_path=None, output_path=None, source="cwfis"):
    """Fit on all training rows and write the bin documentation atomically."""
    defaults = preparation_paths(source)
    input_path = Path(input_path) if input_path is not None else defaults["clean"] / config.CLEAN_MERGED_FILENAME
    destination = Path(output_path) if output_path is not None else defaults["binning"]
    if any(destination.resolve().is_relative_to(path.resolve()) for path in
           (config.RAW_DATA_DIR, config.PROCESSED_DATA_DIR, config.CLEAN_DATA_DIR.parent)) or destination.resolve() == input_path.resolve():
        raise ValueError("Binning output must be separate from raw, processed, and cleaned data")
    training, metadata, units = load_training_data(input_path, source=source)
    target = training[metadata["target"]].to_numpy()
    LOGGER.info("Fitting bins on %s training rows (%s to %s; %s positive targets)",
                len(training), metadata["training_start"], metadata["training_end"], int(target.sum()))
    tables = []
    for name, variable_type in predictor_types(source).items():
        table = fit_variable(name, training[name].to_numpy(), target, variable_type)
        table["units"] = units[name]
        tables.append(table)
        LOGGER.info("%s: %s %s bins; IV=%s", name, table.regular_bins.iloc[0], variable_type,
                    table.variable_iv.iloc[0])
    result = pd.concat(tables, ignore_index=True)
    for name, value in metadata.items():
        result[name] = value
    result["training_events"] = int(target.sum())
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(".partial.csv")
    try:
        result.to_csv(temporary, index=False, encoding="utf-8")
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    LOGGER.info("Saved %s (%s predictors, %s bin rows)", destination, len(tables), len(result))
    return result


def load_model_partition(input_path, partition, source="cwfis"):
    """Read one selected-input partition, keeping metadata out of predictors."""
    target_name = config.FIRE_EVENT_COLUMNS[-1] if source == "ciffc" else config.FIRE_OUTPUT_COLUMNS[-1]
    dimension = "observation" if source == "ciffc" else "time"
    with xr.open_dataset(input_path) as dataset:
        if "partition" not in dataset or dataset.partition.dims != (dimension,):
            raise ValueError(f"Model inputs must contain partition({dimension})")
        names = [name for name in dataset.data_vars if name in predictor_types(source)]
        if not names or set(dataset.data_vars) != {*names, target_name, "partition"}:
            raise ValueError("Model input schema must contain selected predictors, target, and partition")
        if "selected_predictors" in dataset.attrs and set(json.loads(dataset.attrs["selected_predictors"])) != set(names):
            raise ValueError("Model inputs disagree with their selected-predictor metadata")
        positions = np.flatnonzero(dataset.partition.values == partition)
        dates = pd.DatetimeIndex(dataset.time.values[positions])
        expected = partition_dates()[partition]
        valid_dates = dates.isin(expected).all() if source == 'ciffc' else dates.equals(expected)
        if dates.empty or dates.hasnans or not valid_dates:
            raise ValueError(f"Model input dates differ from the configured {partition} partition")
        subset = dataset[names + [target_name]].isel({dimension: positions})
        target = subset[target_name]
        dimensions = ("observation",) if source == "ciffc" else ("time", "cell")
        if target.dims != dimensions:
            raise ValueError(f"Expected {target_name}{dimensions}")
        if source == "ciffc" and pd.MultiIndex.from_arrays([dates, subset.cell.values]).has_duplicates:
            raise ValueError("CIFFC model cell-days must be unique")
        frame = pd.DataFrame({name: subset[name].broadcast_like(target).transpose(*dimensions)
                              .values.reshape(-1) for name in names})
        y = target.values.reshape(-1)
        if not np.isin(y, [0, 1]).all():
            raise ValueError(f"{partition} target must contain only 0 and 1 without missing values")
        metadata = {"start": dates.min().date().isoformat(), "end": dates.max().date().isoformat(),
                    "days": dates.nunique(), "rows": len(y), "events": int(y.sum())}
    return frame, y, metadata


def model_woe(bins, smoothing):
    """Derive finite model encoding from fixed training counts, without changing bins/IV."""
    if not np.isfinite(smoothing) or smoothing < 0:
        raise ValueError("WoE smoothing must be finite and nonnegative")
    result = bins.copy()
    result["empirical_woe"] = result.woe
    if 'woe_status' in result:
        result['empirical_woe_status'] = result.woe_status
    result["smoothing_per_class"] = smoothing
    if smoothing:
        for _, table in result.groupby("variable", sort=False):
            if (table['count'] <= 0).any() or (table[['non_event', 'event']] < 0).any().any():
                raise ValueError("Model smoothing requires populated bins with nonnegative training counts")
            non_event = table.non_event + smoothing
            event = table.event + smoothing
            result.loc[table.index, 'woe'] = np.log((non_event / non_event.sum()) / (event / event.sum()))
    result['woe_status'] = np.where(np.isfinite(result.woe), 'finite', 'non_finite')
    return result


def transform_woe(frame, bins):
    """Apply exact existing intervals/categories; never fit or invent a WoE."""
    transformed = np.empty(frame.shape, dtype=np.float64)
    for column, name in enumerate(frame.columns):
        table = bins.loc[bins.variable.eq(name)].sort_values("bin_id")
        if table.empty or table.bin_id.duplicated().any():
            raise ValueError(f"Missing or duplicate WoE bins: {name}")
        regular = table.loc[table.bin_type.ne("missing")]
        if regular.empty:
            raise ValueError(f"No regular WoE bins available: {name}")
        values = frame[name].to_numpy(dtype=float)
        missing = np.isnan(values)
        encoded = np.full(len(values), np.nan)
        if np.isinf(values).any():
            raise ValueError(f"Infinite model predictor: {name}")
        if regular.bin_type.eq("interval").all():
            lower, upper = regular.lower_bound.to_numpy(), regular.upper_bound.to_numpy()
            if (not np.isneginf(lower[0]) or not np.isposinf(upper[-1])
                    or not np.array_equal(lower[1:], upper[:-1]) or not (lower < upper).all()):
                raise ValueError(f"WoE intervals have gaps, overlaps, or invalid bounds: {name}")
            indices = np.searchsorted(upper[:-1], values[~missing], side="right")
            encoded[~missing] = regular.woe.to_numpy()[indices]
        elif regular.bin_type.eq("category").all():
            if regular.category.isna().any() or regular.category.duplicated().any():
                raise ValueError(f"Invalid singleton category bins: {name}")
            lookup = pd.Series(regular.woe.to_numpy(), index=regular.category.to_numpy())
            encoded[~missing] = pd.Series(values[~missing]).map(lookup).to_numpy()
        else:
            raise ValueError(f"Invalid regular WoE bin types: {name}")
        if missing.any():
            missing_bin = table.loc[table.bin_type.eq("missing"), "woe"]
            if len(missing_bin) == 1:
                encoded[missing] = missing_bin.iloc[0]
        if not np.isfinite(encoded).all():
            raise ValueError(f"Unavailable/non-finite WoE or unseen category for {name}; rebuild or review binning")
        transformed[:, column] = encoded
    return transformed


def fit_logistic_regression(features, target):
    """Select C using only stratified training folds, then refit all training rows."""
    features = np.asarray(features, dtype=np.float64, order="C")
    target = np.asarray(target)
    if not np.isfinite(features).all() or not np.isin(target, [0, 1]).all():
        raise ValueError("Logistic regression requires finite WoE and binary targets")
    if np.unique(target).size != 2 or np.bincount(target.astype(int)).min() < config.BASELINE_CV_FOLDS:
        raise ValueError("Each target class must have at least one observation per CV fold")
    candidates = np.asarray(config.BASELINE_C_GRID, dtype=float)
    if not candidates.size or not np.isfinite(candidates).all() or not (candidates > 0).all():
        raise ValueError("The baseline C grid must contain positive finite values")
    candidates = np.sort(np.unique(candidates))
    splitter = StratifiedKFold(n_splits=config.BASELINE_CV_FOLDS, shuffle=True, random_state=config.RANDOM_SEED)
    scores = np.empty((config.BASELINE_CV_FOLDS, len(candidates)))

    def estimator(c, warm_start=False):
        return LogisticRegression(
            C=c, l1_ratio=0.0, solver=config.BASELINE_SOLVER,
            max_iter=config.BASELINE_MAX_ITER, tol=config.BASELINE_TOLERANCE,
            random_state=config.RANDOM_SEED, warm_start=warm_start,
        )

    # One fold at a time avoids duplicating millions of rows in worker processes.
    # Warm starts share coefficients only between C values within the same fold.
    with threadpool_limits(limits=1), warnings.catch_warnings():
        warnings.simplefilter("error", ConvergenceWarning)
        try:
            for fold, (train, valid) in enumerate(splitter.split(features, target)):
                x_train, x_valid = features[train], features[valid]
                y_train, y_valid = target[train], target[valid]
                model = estimator(candidates[0], warm_start=True)
                for column, c in enumerate(candidates):
                    model.set_params(C=c).fit(x_train, y_train)
                    scores[fold, column] = roc_auc_score(y_valid, model.predict_proba(x_valid)[:, 1])
                    LOGGER.info("CV fold %s/%s: C=%g; ROC-AUC=%.6f", fold + 1, config.BASELINE_CV_FOLDS,
                                c, scores[fold, column])
            means, deviations = scores.mean(axis=0), scores.std(axis=0)
            best = int(np.argmax(means))  # Equal means favour the smallest C.
            fitted = estimator(candidates[best]).fit(features, target)
        except ConvergenceWarning as error:
            raise ValueError(f"Logistic regression did not converge: {error}") from error
    cv = pd.DataFrame({"C": candidates, "mean_roc_auc": means, "std_roc_auc": deviations})
    cv["fold_roc_auc"] = [scores[:, i].tolist() for i in range(len(candidates))]
    LOGGER.info("Selected C=%g; mean CV ROC-AUC=%.6f (+/- %.6f)", fitted.C, means[best], deviations[best])
    return fitted, cv


def partition_performance(target, probabilities, partition):
    """Evaluate probabilities directly, without converting them to decisions."""
    target, probabilities = np.asarray(target), np.asarray(probabilities)
    if (target.ndim != 1 or probabilities.shape != target.shape or not len(target)
            or not np.isin(target, [0, 1]).all()):
        raise ValueError("Evaluation requires nonempty binary targets and matching probabilities")
    if not np.isfinite(probabilities).all() or ((probabilities < 0) | (probabilities > 1)).any():
        raise ValueError("Predicted probabilities must be finite values between 0 and 1")
    both_classes = np.unique(target).size == 2
    auc = roc_auc_score(target, probabilities) if both_classes else np.nan
    return {"partition": partition, "rows": len(target), "actual_positive": int(target.sum()),
            "roc_auc": auc, "log_loss": log_loss(target, probabilities, labels=[0, 1]),
            "brier_score": brier_score_loss(target, probabilities),
            }, (roc_curve(target, probabilities)[:2] if both_classes else None)


def save_roc(performance, curves, title, output_path):
    """Plot probability ROC curves without decision operating points."""
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    figure = Figure(figsize=(8, 7), layout="constrained")
    FigureCanvasAgg(figure)
    axis = figure.subplots()
    for row in performance.itertuples():
        curve = curves[row.partition]
        if curve is not None:
            label = "Training (in-sample)" if row.partition == "training" else row.partition.capitalize()
            axis.plot(*curve, linewidth=2, label=f"{label}: AUC = {row.roc_auc:.4f}")
    axis.plot([0, 1], [0, 1], "--", color="gray", linewidth=1, label="Chance")
    axis.set(xlim=(0, 1), ylim=(0, 1.01), xlabel="False positive rate", ylabel="True positive rate",
             title=title)
    axis.legend(loc="lower right")
    axis.grid(alpha=.2)
    output_path = Path(output_path)
    temporary = output_path.with_suffix(".partial.png")
    try:
        figure.savefig(temporary, dpi=160, format="png")
        temporary.replace(output_path)
    finally:
        temporary.unlink(missing_ok=True)
        figure.clear()


def export_ranking_plots(input_path, probability_path, model_name, output_dir=None):
    """Plot daily maximum, median and 75th percentile with event scores on log axes."""
    from matplotlib import dates as mdates
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.ticker import FuncFormatter, LogLocator, NullFormatter

    probability_path = Path(probability_path)
    output_dir = Path(output_dir) if output_dir is not None else probability_path.parent
    if any(output_dir.resolve().is_relative_to(path.resolve()) for path in
           (config.RAW_DATA_DIR, config.PROCESSED_DATA_DIR, config.CLEAN_DATA_DIR, config.INPUT_DATA_DIR)):
        raise ValueError("Ranking plots must be separate from source data directories")
    if not model_name or Path(model_name).name != model_name:
        raise ValueError("Ranking plot model names must be single filename components")
    with xr.open_dataset(input_path) as source, xr.open_dataset(probability_path) as saved:
        for name in ("time", "cell", "lat", "lon", "partition"):
            if name not in source or name not in saved or not source[name].equals(saved[name]):
                raise ValueError(f"Saved probability coordinates differ from model inputs: {name}")
        target = source[config.FIRE_OUTPUT_COLUMNS[-1]]
        if target.dims != ("time", "cell") or saved.large_fire_probability.dims != ("time", "cell"):
            raise ValueError("Ranking plots require target and probabilities with dimensions (time, cell)")
        dates = pd.DatetimeIndex(source.time.values)
        probabilities = saved.large_fire_probability.values
        outcomes = target.values
    if not len(dates) or dates.hasnans or dates.has_duplicates or not dates.is_monotonic_increasing:
        raise ValueError("Ranking plots require nonempty, unique, ordered dates")
    if (not np.isfinite(probabilities).all() or ((probabilities < 0) | (probabilities > 1)).any()
            or not np.isin(outcomes, [0, 1]).all()):
        raise ValueError("Ranking plots require finite probabilities in [0, 1] and binary outcomes")
    season_year = dates.year - (dates.month < 9)
    daily_median = np.median(probabilities, axis=1)
    daily_percentile_75 = np.percentile(probabilities, 75, axis=1)
    displayed = np.r_[probabilities.max(axis=1), daily_median, daily_percentile_75, probabilities[outcomes == 1]]
    positive = displayed[displayed > 0]
    # Shared limits for the current models; expand downward if new scores need it.
    lower = min(1e-7, float(positive.min())) if len(positive) else 1e-7
    output_dir.mkdir(parents=True, exist_ok=True)
    outputs = []
    for year in np.unique(season_year):
        start = pd.Timestamp(year=int(year), month=9, day=1)
        end = start + pd.DateOffset(years=1) - pd.Timedelta(days=1)
        selected = season_year == year
        observed_dates = dates[selected]
        calendar = pd.date_range(start, end, freq="D")
        maxima = pd.Series(probabilities[selected].max(axis=1), index=observed_dates).reindex(calendar)
        medians = pd.Series(daily_median[selected], index=observed_dates).reindex(calendar)
        percentiles_75 = pd.Series(daily_percentile_75[selected], index=observed_dates).reindex(calendar)
        event_day, event_cell = np.nonzero(outcomes[selected] == 1)
        event_probabilities = probabilities[selected][event_day, event_cell]
        figure = Figure(figsize=(14, 5), layout="constrained")
        FigureCanvasAgg(figure)
        axis = figure.subplots()
        axis.plot(calendar, maxima.to_numpy(), linestyle="-", linewidth=1.5, color="tab:blue",
                  label="Daily maximum probability (all cells)")
        axis.plot(calendar, medians.to_numpy(), linestyle="--", linewidth=1.5, color="tab:green",
                  label="Daily median probability (all cells)")
        axis.plot(calendar, percentiles_75.to_numpy(), linestyle="--", linewidth=1.5, color="tab:purple",
                  label="Daily 75th-percentile probability (all cells)")
        axis.scatter(observed_dates[event_day], event_probabilities, s=18, alpha=.7,
                     color="tab:red", edgecolors="none", zorder=3,
                     label=f"Observed large-fire cell-days (n={len(event_probabilities):,})")
        axis.set(xlim=(start, end), xlabel="Date", ylabel="Large-fire probability (log scale)",
                 title=f"{model_name}: {start:%Y-%m-%d} to {end:%Y-%m-%d}")
        axis.set_yscale("log", nonpositive="mask")
        axis.set_ylim(lower, 1.)
        axis.yaxis.set_major_locator(LogLocator(base=10, numticks=12))
        axis.yaxis.set_major_formatter(FuncFormatter(
            lambda value, _: np.format_float_positional(value * 100, precision=6, fractional=False, trim="-") + "%"))
        axis.yaxis.set_minor_formatter(NullFormatter())
        axis.xaxis.set_major_locator(mdates.MonthLocator())
        axis.xaxis.set_major_formatter(mdates.DateFormatter("%b"))
        axis.grid(alpha=.2)
        axis.legend(loc="best")
        figure.supxlabel(
            f"{len(observed_dates):,}/{len(calendar):,} dates available; omitted dates remain gaps. "
            "Training probabilities are in-sample; validation/test are held out."
            + (f" Zero probabilities not shown: {int((maxima == 0).sum())} daily maxima, "
               f"{int((medians == 0).sum())} daily medians, "
               f"{int((percentiles_75 == 0).sum())} daily 75th percentiles, "
               f"{int((event_probabilities == 0).sum())} events."
               if (maxima == 0).any() or (medians == 0).any() or (percentiles_75 == 0).any()
               or (event_probabilities == 0).any() else ""), fontsize=9)
        path = output_dir / f"{model_name}_ranking_{year}_{year + 1}.png"
        temporary = path.with_suffix(".partial.png")
        try:
            figure.savefig(temporary, dpi=160, format="png")
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
            figure.clear()
        outputs.append(path)
    LOGGER.info("Saved %s September-August ranking plots for %s under %s", len(outputs), model_name, output_dir)
    return outputs


def _legacy_decision_fields(names):
    """Identify obsolete decision fields when updating existing result files."""
    metrics = {"predicted_positive", "tn", "fp", "fn", "tp", "precision", "recall", "specificity", "f1", "accuracy"}
    return [name for name in names if name in metrics
            or any(word in name.lower() for word in ("flag", "cost", "threshold"))]


def refresh_evaluation(model_name, input_path=None, output_dir=None):
    """Reevaluate saved probabilities and replace obsolete decision metadata, without fitting."""
    if model_name not in {"baseline", "randomforest", "xgboost"}:
        raise ValueError(f"Unknown model: {model_name}")
    input_path = Path(input_path) if input_path is not None else config.INPUT_DATA_DIR / config.CLEAN_MERGED_FILENAME
    output_dir = Path(output_dir) if output_dir is not None else config.OUTPUTS_DIR / model_name
    if any(output_dir.resolve().is_relative_to(path.resolve()) for path in
           (config.RAW_DATA_DIR, config.PROCESSED_DATA_DIR, config.CLEAN_DATA_DIR, config.INPUT_DATA_DIR)):
        raise ValueError("Model outputs must be separate from source data directories")
    probability_path = output_dir / f"{model_name}_probabilities.nc"
    performance_path = output_dir / f"{model_name}_performance.csv"
    old_performance = pd.read_csv(performance_path, float_precision="round_trip")
    legacy = _legacy_decision_fields(old_performance)
    old_performance = old_performance.drop(columns=legacy).set_index("partition")
    if not old_performance.index.is_unique:
        raise ValueError("Saved performance must contain one row per partition")
    with xr.open_dataset(input_path) as source, xr.open_dataset(probability_path) as saved:
        for name in ("time", "cell", "lat", "lon", "partition"):
            if name not in source or name not in saved or not source[name].equals(saved[name]):
                raise ValueError(f"Saved probability coordinates differ from model inputs: {name}")
        if saved.large_fire_probability.dims != ("time", "cell"):
            raise ValueError("Saved probabilities must have dimensions (time, cell)")
        dates = pd.DatetimeIndex(source.time.values)
        labels = source.partition.values
        partitions = list(dict.fromkeys(labels))
        if set(partitions) != set(old_performance.index):
            raise ValueError("Saved performance partitions differ from model inputs")
        for partition in partitions:
            if not dates[labels == partition].equals(partition_dates()[partition]):
                raise ValueError(f"Model input dates differ from the configured {partition} partition")
        target = source[config.FIRE_OUTPUT_COLUMNS[-1]]
        if target.dims != ("time", "cell"):
            raise ValueError("Evaluation target must have dimensions (time, cell)")
        outcomes = target.values.copy()
        probabilities = saved.large_fire_probability.values.copy()
        legacy = _legacy_decision_fields(saved.attrs)
        metadata = {name: value for name, value in saved.attrs.items() if name not in legacy}
        title = metadata.pop("title", f"{model_name} fitted cell-day probabilities")
    metrics_rows, curves, partition_probabilities = [], {}, {}
    for partition in partitions:
        positions = labels == partition
        y, p = outcomes[positions].reshape(-1), probabilities[positions].reshape(-1)
        metrics, curves[partition] = partition_performance(y, p, partition)
        row = old_performance.loc[partition].to_dict()
        metrics_rows.append({"partition": partition, **row, **metrics})
        partition_probabilities[partition] = p
    performance = pd.DataFrame(metrics_rows)
    updates = [(performance, performance_path)]
    for path in output_dir.glob("*.csv"):
        if path == performance_path:
            continue
        table = pd.read_csv(path, float_precision="round_trip")
        legacy = _legacy_decision_fields(table)
        if legacy:
            table = table.drop(columns=legacy)
            updates.append((table, path))
    export_probabilities(input_path, partition_probabilities, probability_path, metadata, title=title, model_name=model_name)
    for table, path in updates:
        temporary = path.with_suffix(".partial.csv")
        try:
            table.to_csv(temporary, index=False, encoding="utf-8")
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    save_roc(performance, curves, f"{model_name}: predicted probabilities",
             output_dir / f"{model_name}_performance.png")
    LOGGER.info("Refreshed %s probability metrics and ROC curves", model_name)
    return performance


def run_classifier(input_path=None, binning_path=None, output_dir=None, source="cwfis", full_input_path=None):
    """Fit selected WoE predictors; export evaluation, probabilities, and SHAP importance."""
    defaults = preparation_paths(source)
    input_path = Path(input_path) if input_path is not None else defaults['inputs'] / config.CLEAN_MERGED_FILENAME
    binning_path = Path(binning_path) if binning_path is not None else defaults['binning']
    output_dir = Path(output_dir) if output_dir is not None else (
        config.CIFFC_BASELINE_OUTPUTS_DIR if source == 'ciffc' else config.BASELINE_OUTPUTS_DIR)
    if any(output_dir.resolve().is_relative_to(path.resolve()) for path in
           (config.RAW_DATA_DIR, config.PROCESSED_DATA_DIR, config.DATA_DIR / 'clean', config.DATA_DIR / 'inputs')):
        raise ValueError("Baseline outputs must be separate from source data directories")
    training, y_train, coverage = load_model_partition(input_path, "training", source=source)
    names = training.columns.tolist()
    bins = pd.read_csv(binning_path, float_precision="round_trip")
    fit_metadata = {"fit_partition": "training", **{f"training_{name}": value for name, value in coverage.items()}}
    required = {"variable", "bin_id", "bin_type", "woe", "count", "event", *fit_metadata}
    if not required.issubset(bins.columns):
        raise ValueError(f"Existing WoE report fields missing: {sorted(required - set(bins.columns))}")
    selected_bins = bins.loc[bins.variable.isin(names)]
    for name, value in fit_metadata.items():
        if name not in bins or not selected_bins[name].eq(value).all():
            raise ValueError(f"Existing WoE fit metadata differs from training inputs: {name}")
    target_name = config.FIRE_EVENT_COLUMNS[-1] if source == 'ciffc' else config.FIRE_OUTPUT_COLUMNS[-1]
    if 'target' in selected_bins and not selected_bins.target.eq(target_name).all():
        raise ValueError('Existing WoE target differs from model inputs')
    for name in names:
        table = selected_bins.loc[selected_bins.variable.eq(name)]
        if table["count"].sum() != len(y_train) or table.event.sum() != y_train.sum():
            raise ValueError(f"Existing bin counts differ from training inputs: {name}")
    bins = model_woe(selected_bins, config.BASELINE_WOE_SMOOTHING[source])
    x_train = transform_woe(training, bins)
    del training
    model, cv = fit_logistic_regression(x_train, y_train)
    coefficients, performance = evaluate_classifier(
        model, cv, names, input_path, bins, output_dir, training_data=(x_train, y_train, coverage),
        source=source, full_input_path=full_input_path)
    return model, coefficients, performance


def export_probabilities(input_path, partition_probabilities, output_path, metadata,
                         title="WoE L2 logistic regression fitted cell-day probabilities", model_name="baseline",
                         source_name="cwfis", ranking=True):
    """Save fitted probabilities on the grid without predictors or decisions."""
    output_path = Path(output_path)
    if any(output_path.resolve().is_relative_to(path.resolve()) for path in
           (config.RAW_DATA_DIR, config.PROCESSED_DATA_DIR, config.DATA_DIR / 'clean', config.DATA_DIR / 'inputs')):
        raise ValueError("Baseline outputs must be separate from source data directories")
    with xr.open_dataset(input_path) as source:
        labels = source.partition.values
        if set(labels) != set(partition_probabilities):
            raise ValueError("Probability partitions must match the input partitions")
        sparse = source.partition.dims == ('observation',)
        dimensions = ('observation',) if sparse else ('time', 'cell')
        values = np.empty(tuple(source.sizes[name] for name in dimensions), dtype=np.float64)
        for partition, probabilities in partition_probabilities.items():
            positions = np.flatnonzero(labels == partition)
            probabilities = np.asarray(probabilities, dtype=np.float64)
            if probabilities.shape != (len(positions) * (1 if sparse else source.sizes["cell"]),):
                raise ValueError(f"Probability count differs from input cell-days: {partition}")
            if not np.isfinite(probabilities).all() or ((probabilities < 0) | (probabilities > 1)).any():
                raise ValueError(f"Probabilities must be finite and between 0 and 1: {partition}")
            values[positions] = probabilities if sparse else probabilities.reshape(len(positions), source.sizes["cell"])
        coordinates = {name: source.coords[name].load().copy(deep=True)
                       for name in ("observation", "time", "cell", "lat", "lon") if name in source.coords}
        attributes = {name: source.attrs[name] for name in
                      ("crs", "latitude_resolution_degrees", "longitude_resolution_degrees", "time_sampling",
                       "event_date_definition")
                      if name in source.attrs}
        probability_name = 'became_large_probability' if source_name == 'ciffc' else 'large_fire_probability'
        definition = (source.attrs.get('target_definition', '') if source_name == 'ciffc' else
                      f"Probability of {config.FIRE_OUTPUT_COLUMNS[-1]}=1; large fire area >= {config.LARGE_FIRE_THRESHOLD_HA} ha")
        dataset = xr.Dataset(
            {probability_name: (dimensions, values),
             "partition": (source.partition.dims, labels, dict(source.partition.attrs))},
            coords=coordinates,
            attrs={**attributes, **metadata,
                   "title": title,
                   "training_predictions": "In-sample probabilities from the final full-training model; not out-of-fold",
                   "heldout_predictions": "Validation and test probabilities from the same training-fitted model",
                   "probability_definition": definition})
    dataset[probability_name].attrs = {
        "long_name": ('Probability of later large growth given a first-small fire cell-day' if source_name == 'ciffc'
                      else "Fitted probability of a large fire in this cell-day"),
        "units": "1", "valid_min": 0., "valid_max": 1.}
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_path.with_suffix(".partial.nc")
    try:
        dataset.to_netcdf(temporary, engine="netcdf4", encoding={
            probability_name: {"dtype": "float64", "zlib": True, "complevel": 4}})
        temporary.replace(output_path)
    finally:
        dataset.close()
        temporary.unlink(missing_ok=True)
    LOGGER.info("Saved fitted cell-day probabilities to %s", output_path)
    if ranking and source_name == 'cwfis':
        export_ranking_plots(input_path, output_path, model_name, output_path.parent)
    return output_path


def shap_training_positions(row_count):
    """Choose identical explained/background positions for all training models."""
    if row_count < 1 or min(config.SHAP_SAMPLE_ROWS, config.SHAP_BACKGROUND_ROWS, config.SHAP_CHUNK_ROWS) < 1:
        raise ValueError("SHAP training population, samples, background, and chunks must be positive")
    def positions(count):
        return np.sort(np.random.RandomState(config.RANDOM_SEED).choice(row_count, min(count, row_count), replace=False))
    return positions(config.SHAP_SAMPLE_ROWS), positions(config.SHAP_BACKGROUND_ROWS)


def export_shap(model, features, names, output_dir, metadata):
    """Explain positive-class probabilities by exact interventional enumeration.

    The logistic link is evaluated inside the explainer, so contributions are
    probability changes against the common sampled training background.
    """
    import shap
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    features = np.asarray(features, dtype=np.float64)
    coefficients = np.asarray(model.coef_[0], dtype=np.float64)
    if (features.ndim != 2 or not len(features) or features.shape[1] != len(names)
            or coefficients.shape != (len(names),) or not len(names) or len(set(names)) != len(names)
            or not np.isfinite(features).all() or not np.isfinite(coefficients).all()):
        raise ValueError("SHAP requires finite training WoE values and matching model predictors")
    mean = features.mean(axis=0)
    sample_positions, background_positions = shap_training_positions(len(features))
    sample, background = features[sample_positions], features[background_positions]
    def probability(values):
        return expit(float(model.intercept_[0]) + values @ coefficients)
    explainer = shap.ExactExplainer(probability, shap.maskers.Independent(background, max_samples=len(background)))
    expected_value = float(probability(background).mean())
    total_abs = np.zeros(len(names))
    total = np.zeros(len(names))
    total_squared = np.zeros(len(names))
    minimum, maximum = np.full(len(names), np.inf), np.full(len(names), -np.inf)
    max_error = 0.
    with threadpool_limits(limits=1):
        for start in range(0, len(sample), config.SHAP_CHUNK_ROWS):
            chunk = sample[start:start + config.SHAP_CHUNK_ROWS]
            explanation = explainer(chunk, max_evals=2 ** len(names), silent=True)
            values = np.asarray(explanation.values, dtype=np.float64)
            prediction = probability(chunk)
            reconstructed = expected_value + values.sum(axis=1)
            if (values.shape != chunk.shape or not np.isfinite(values).all()
                    or not np.allclose(explanation.base_values, expected_value, rtol=1e-10, atol=1e-10)
                    or not np.allclose(reconstructed, prediction, rtol=1e-10, atol=1e-10)):
                raise ValueError("Baseline SHAP values do not reconstruct model probabilities")
            max_error = max(max_error, float(np.max(np.abs(reconstructed - prediction))))
            total_abs += np.abs(values).sum(axis=0)
            total += values.sum(axis=0)
            total_squared += np.square(values).sum(axis=0)
            minimum = np.minimum(minimum, values.min(axis=0))
            maximum = np.maximum(maximum, values.max(axis=0))
            if start == 0 or (start + config.SHAP_CHUNK_ROWS) // 1000 != start // 1000:
                LOGGER.info("Baseline probability SHAP: %s/%s sampled training rows",
                            min(start + config.SHAP_CHUNK_ROWS, len(sample)), len(sample))
    mean_abs, mean_signed = total_abs / len(sample), total / len(sample)
    report = pd.DataFrame({
        "variable": names, "mean_abs_shap": mean_abs,
        "importance_share": mean_abs / mean_abs.sum() if mean_abs.sum() else np.zeros(len(names)),
        "mean_shap": mean_signed,
        "std_shap": np.sqrt(np.maximum(total_squared / len(sample) - mean_signed ** 2, 0)),
        "min_shap": minimum, "max_shap": maximum,
        "coefficient": coefficients, "mean_training_woe": mean,
    }).sort_values("mean_abs_shap", ascending=False, kind="stable").reset_index(drop=True)
    report.insert(0, "rank", np.arange(1, len(report) + 1))
    for name, value in {**metadata, "model": "baseline", "explainer": "ExactExplainer",
                        "shap_version": shap.__version__, "shap_units": "probability",
                        "explained_output": ('became_large_probability' if metadata.get('target') == config.FIRE_EVENT_COLUMNS[-1]
                                             else "large_fire_probability"), "feature_perturbation": "interventional",
                        "background_partition": "training", "explained_partition": "training",
                        "available_training_rows": len(features), "background_rows": len(background),
                        "explained_rows": len(sample), "sample_random_seed": config.RANDOM_SEED,
                        "background_random_seed": config.RANDOM_SEED,
                        "sampling": "Uniform without replacement from training only",
                        "base_value": expected_value,
                        "max_additivity_error": max_error}.items():
        report[name] = value
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / config.BASELINE_SHAP_PATH.name
    temporary = path.with_suffix(".partial.csv")
    try:
        report.to_csv(temporary, index=False, encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)

    figure = Figure(figsize=(9, 6.5), layout="constrained")
    FigureCanvasAgg(figure)
    axis = figure.subplots()
    positions = np.arange(len(report))
    axis.barh(positions, report.mean_abs_shap, color="#26758e")
    axis.set_yticks(positions, report.variable)
    axis.invert_yaxis()
    axis.set(xlabel="Mean absolute SHAP value (probability)",
             title=f"Baseline feature importance\n{len(sample):,} sampled training cell-days; {len(background):,} background rows")
    axis.grid(axis="x", alpha=.2)
    axis.set_axisbelow(True)
    path = output_dir / config.BASELINE_SHAP_PLOT_PATH.name
    temporary = path.with_suffix(".partial.png")
    try:
        figure.savefig(temporary, dpi=160, format="png")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
        figure.clear()
    LOGGER.info("Saved baseline probability SHAP; maximum reconstruction error %.3g", max_error)
    return report


def evaluate_classifier(model, cv, names, input_path, bins, output_dir, training_data=None,
                        source="cwfis", full_input_path=None):
    """Evaluate probabilities in all partitions and export model summaries."""
    output_dir = Path(output_dir)
    if any(output_dir.resolve().is_relative_to(path.resolve()) for path in
           (config.RAW_DATA_DIR, config.PROCESSED_DATA_DIR, config.DATA_DIR / 'clean', config.DATA_DIR / 'inputs')):
        raise ValueError("Baseline outputs must be separate from source data directories")
    if training_data is None:
        training, y_train, coverage = load_model_partition(input_path, "training", source=source)
        if training.columns.tolist() != names:
            raise ValueError("Predictor order differs from fitted coefficients")
        x_train = transform_woe(training, bins)
        del training
    else:
        x_train, y_train, coverage = training_data
    with threadpool_limits(limits=1):
        training_probabilities = model.predict_proba(x_train)[:, 1]
    fit_metadata = {"fit_partition": "training", **{f"training_{name}": value for name, value in coverage.items()}}
    best = cv.loc[cv.C.eq(model.C)].iloc[0]
    common = {"C": model.C, "inverse_C": 1 / model.C, "penalty": "l2",
              "encoding": 'smoothed_fixed_training_bins' if config.BASELINE_WOE_SMOOTHING[source] else "existing_training_woe",
              "source": source,
              "target": config.FIRE_EVENT_COLUMNS[-1] if source == 'ciffc' else config.FIRE_OUTPUT_COLUMNS[-1],
              "woe_smoothing_per_class": config.BASELINE_WOE_SMOOTHING[source],
              "cv_folds": config.BASELINE_CV_FOLDS, "random_seed": config.RANDOM_SEED,
              "cv_mean_roc_auc": best.mean_roc_auc, "cv_std_roc_auc": best.std_roc_auc,
              "cv_scope": "Shuffled stratified training rows; fixed full-training binning and variable selection",
              **fit_metadata}
    coefficients = pd.DataFrame({"variable": ["intercept", *names],
                                 "coefficient": np.r_[model.intercept_, model.coef_[0]]})
    coefficients["odds_ratio"] = np.exp(coefficients.coefficient)
    for name, value in common.items():
        coefficients[name] = value
    performance, curves, partition_probabilities = [], {}, {}
    for partition in partition_dates():
        if partition == "training":
            y, metadata, probabilities = y_train, coverage, training_probabilities
        else:
            frame, y, metadata = load_model_partition(input_path, partition, source=source)
            if frame.columns.tolist() != names:
                raise ValueError(f"Predictor order differs in {partition}")
            x = transform_woe(frame, bins)
            del frame
            with threadpool_limits(limits=1):
                probabilities = model.predict_proba(x)[:, 1]
        metrics, curve = partition_performance(y, probabilities, partition)
        metrics.update(common)
        metrics.update({"start": metadata["start"], "end": metadata["end"],
                        "evaluation": "in_sample" if partition == "training" else "held_out",
                        "cv_auc_by_C": cv.to_json(orient="records", double_precision=12)})
        performance.append(metrics)
        curves[partition] = curve
        partition_probabilities[partition] = probabilities
        LOGGER.info("%s: ROC-AUC=%.6f; log loss=%.6f; Brier score=%.6f", partition,
                    metrics["roc_auc"], metrics["log_loss"], metrics["brier_score"])
    performance = pd.DataFrame(performance)
    output_dir.mkdir(parents=True, exist_ok=True)
    export_probabilities(input_path, partition_probabilities,
                         output_dir / config.BASELINE_PROBABILITIES_PATH.name, common,
                         source_name=source, ranking=(source == 'cwfis'))
    if source == 'ciffc':
        from .baseline_ciffc import export_full_grid, export_ranking_plots as ciffc_ranking
        full_path = export_full_grid(model, names, bins, input_path, output_dir, common, full_input_path)
        ciffc_ranking(full_path, input_path, output_dir)
    for frame, filename in ((coefficients, config.BASELINE_COEFFICIENTS_PATH.name),
                            (performance, config.BASELINE_PERFORMANCE_PATH.name),
                            (bins, config.BASELINE_WOE_FILENAME)):
        path = output_dir / filename
        temporary = path.with_suffix(".partial.csv")
        try:
            frame.to_csv(temporary, index=False, encoding="utf-8")
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)

    save_roc(performance, curves,
             f"L2 logistic regression on selected WoE predictors\nC = {model.C:g}; {config.BASELINE_CV_FOLDS}-fold training CV AUC = {best.mean_roc_auc:.4f}",
             output_dir / config.BASELINE_ROC_PATH.name)
    export_shap(model, x_train, names, output_dir, common)
    LOGGER.info("Saved baseline coefficients, performance, ROC plot, probabilities, and SHAP importance under %s", output_dir)
    return coefficients, performance


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--fit", action="store_true", help="Fit the selected-input L2 logistic regression instead of generating bins")
    parser.add_argument("--source", choices=("cwfis", "ciffc"), default="cwfis", help="Dataset used for binning or fitting")
    parser.add_argument("--input", type=Path, help="Default: data/inputs/cwfis/merged.nc with --fit; data/clean/<source>/merged.nc for binning")
    parser.add_argument("--output", type=Path, help="Default: outputs/<source>/binning.csv")
    parser.add_argument("--binning", type=Path, help='Default: outputs/<source>/binning.csv')
    parser.add_argument("--output-dir", type=Path, help='Default: outputs/<source>/baseline')
    parser.add_argument('--full-input', type=Path, help='CIFFC full-grid predictors; defaults to data/clean/cwfis/merged.nc')
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    try:
        if args.fit:
            run_classifier(args.input, args.binning, args.output_dir, source=args.source, full_input_path=args.full_input)
        else:
            run_binning(args.input, args.output, source=args.source)
    except (FileNotFoundError, ValueError, OSError) as error:
        LOGGER.error("Baseline failed: %s", error)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
