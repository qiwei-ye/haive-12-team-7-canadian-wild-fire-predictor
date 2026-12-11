"""Training-only OptBinning, singleton categories, empirical WoE and IV."""

import logging
from pathlib import Path

import numpy as np
from optbinning import OptimalBinning
import pandas as pd
import xarray as xr

from . import config
from .data_merge import partition_dates


LOGGER = logging.getLogger(__name__)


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
    path = Path(input_path) if input_path is not None else config.source_paths(source)["clean"] / config.CLEAN_MERGED_FILENAME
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
    defaults = config.source_paths(source)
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
