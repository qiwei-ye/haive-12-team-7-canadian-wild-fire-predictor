"""Daily full-grid flagging and validation-recall selection for CIFFC models."""

import logging
from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr

from . import config
from .baseline_ciffc import PROBABILITY
from .data_merge import partition_dates


LOGGER = logging.getLogger(__name__)
MODELS = ("baseline", "randomforest", "xgboost")


def daily_flags(probabilities):
    """Round the seasonal quota up and include every score tied at its cutoff."""
    if probabilities.dims != ("time", "cell") or not all(probabilities.sizes.values()):
        raise ValueError("Flagging requires nonempty probabilities(time, cell)")
    values = probabilities.values
    if not np.isfinite(values).all() or ((values < 0) | (values > 1)).any():
        raise ValueError("Historical flagging requires finite probabilities in [0, 1]")
    dates = pd.DatetimeIndex(probabilities.time.values)
    if dates.hasnans or dates.has_duplicates or not dates.equals(dates.normalize()):
        raise ValueError("Flagging dates must be unique calendar dates")
    rule = config.CIFFC_FLAGGING_POLICY
    if (not np.isfinite(list(rule.values())).all() or not 0 < rule["peak_percent"] <= 100
            or not 1 <= rule["peak_day"] <= 366 or rule["width_days"] <= 0 or rule["decay_factor"] < 0):
        raise ValueError("Invalid seasonal flagging policy")
    fraction = rule["peak_percent"] / (100 * (1 + rule["decay_factor"] *
                ((dates.dayofyear.to_numpy() - rule["peak_day"]) / rule["width_days"]) ** 2))
    quota = np.ceil(values.shape[1] * fraction).astype(int)
    ordered = np.sort(values, axis=1)
    cutoff = ordered[np.arange(len(dates)), values.shape[1] - quota]
    return values >= cutoff[:, None], fraction, quota


def select_model(performance):
    """Select using validation recall alone; equal recalls use model-name order."""
    if not {"model", "partition", "recall"}.issubset(performance.columns):
        raise ValueError("Flagging report requires model, partition, and recall")
    validation = performance.loc[performance.partition.eq("validation"), ["model", "recall"]]
    if (set(validation.model) != set(MODELS) or validation.model.duplicated().any()
            or not np.isfinite(validation.recall).all() or not validation.recall.between(0, 1).all()):
        raise ValueError("Selection requires one finite validation recall per CIFFC model")
    return validation.sort_values(["recall", "model"], ascending=[False, True]).iloc[0].model


def evaluate_ciffc(input_path=None, probability_dir=None, output_path=None):
    """Compare frozen scores; confusion counts apply only to first-small cell-days."""
    input_path = Path(input_path) if input_path is not None else config.CIFFC_INPUT_DATA_DIR / config.CLEAN_MERGED_FILENAME
    probability_dir = Path(probability_dir) if probability_dir is not None else config.CIFFC_OUTPUTS_DIR
    output_path = Path(output_path) if output_path is not None else config.CIFFC_FLAGGING_PERFORMANCE_PATH
    if output_path.resolve().is_relative_to(config.DATA_DIR.resolve()):
        raise ValueError("Flagging reports must be separate from source data")
    partitions = partition_dates()
    dates = pd.DatetimeIndex(np.concatenate([days.values for days in partitions.values()]))
    labels = np.concatenate([np.repeat(name, len(days)) for name, days in partitions.items()])
    with xr.open_dataset(config.PROCESSED_DATA_DIR / "grid.nc") as opened:
        grid = opened.load()
    with xr.open_dataset(input_path) as source:
        target_name = config.FIRE_EVENT_COLUMNS[-1]
        required = {target_name, "partition", "time", "cell", "lat", "lon"}
        if not required.issubset(source.variables) or any(source[name].dims != ("observation",) for name in required):
            raise ValueError("CIFFC flagging requires observation-based targets, partitions, and coordinates")
        if (source.attrs.get("crs") != config.TARGET_CRS or source.partition.dims != ("observation",)
                or source[target_name].dims != ("observation",)):
            raise ValueError("Expected CIFFC observation-based targets/partitions in the configured CRS")
        target = source[target_name].values
        cohort_dates = pd.DatetimeIndex(source.time.values)
        cohort_cells = source.cell.values
        cohort_labels = source.partition.values
        time_index = dates.get_indexer(cohort_dates)
        cell_index = grid.cell.to_index().get_indexer(cohort_cells)
        if ((time_index < 0).any() or (cell_index < 0).any()
                or not np.array_equal(labels[time_index], cohort_labels)
                or pd.MultiIndex.from_arrays([cohort_dates, cohort_cells]).has_duplicates
                or not np.isin(target, [0, 1]).all()):
            raise ValueError("CIFFC cell-days must be unique, binary, and aligned with historical partitions/grid")
        for coordinate in ("lat", "lon"):
            if not np.array_equal(source[coordinate].values, grid[coordinate].values[cell_index]):
                raise ValueError(f"CIFFC {coordinate} differs from the common grid")
    if any(not (cohort_labels == partition).any() for partition in partitions):
        raise ValueError("Each historical partition must contain CIFFC observations")

    def ratio(numerator, denominator):
        return numerator / denominator if denominator else np.nan

    rows = []
    for model in MODELS:
        path = probability_dir / model / f"{model}_probabilities_full.nc"
        with xr.open_dataset(path) as source:
            required = {PROBABILITY, "partition", "time", "cell", "lat", "lon"}
            if not required.issubset(source.variables):
                raise ValueError(f"Historical probability fields missing: {path}")
            if (source.attrs.get("crs") != config.TARGET_CRS
                    or not np.array_equal(source.time.values, dates.values)
                    or not np.array_equal(source.partition.values, labels)):
                raise ValueError(f"Historical probability dates, partitions, or CRS differ: {path}")
            for coordinate in ("cell", "lat", "lon"):
                if not np.array_equal(source[coordinate].values, grid[coordinate].values):
                    raise ValueError(f"Historical probability {coordinate} differs from the common grid: {path}")
            flags, fraction, quota = daily_flags(source[PROBABILITY])
        captured = flags[time_index, cell_index]
        for partition, days in partitions.items():
            eligible = cohort_labels == partition
            daily = labels == partition
            positive = target[eligible] == 1
            flagged = captured[eligible]
            tp, fp = int((flagged & positive).sum()), int((flagged & ~positive).sum())
            fn, tn = int((~flagged & positive).sum()), int((~flagged & ~positive).sum())
            count = int(eligible.sum())
            rows.append({"model": model, "partition": partition,
                         "start": days[0].date().isoformat(), "end": days[-1].date().isoformat(),
                         "full_grid_days": len(days), "cohort_days": cohort_dates[eligible].nunique(),
                         "rows": count, "actual_positive": tp + fn,
                         "true_positive": tp, "false_positive": fp, "true_negative": tn, "false_negative": fn,
                         "precision": ratio(tp, tp + fp), "recall": ratio(tp, tp + fn),
                         "f1": ratio(2 * tp, 2 * tp + fp + fn), "accuracy": ratio(tp + tn, count),
                         "false_positive_rate": ratio(fp, fp + tn),
                         "flagged_cohort_rows": tp + fp, "flagged_cohort_fraction": ratio(tp + fp, count),
                         "full_grid_cell_days": int(daily.sum() * grid.sizes["cell"]),
                         "flagged_full_grid_cell_days": int(flags[daily].sum()),
                         "flagged_full_grid_fraction": float(flags[daily].mean()),
                         "mean_nominal_flagged_fraction": float(fraction[daily].mean()),
                         "cutoff_tie_extra_cell_days": int(flags[daily].sum() - quota[daily].sum())})
    result = pd.DataFrame(rows)
    winner = select_model(result)
    validation = result.loc[result.partition.eq("validation")].set_index("model")
    ranks = validation.recall.rank(method="min", ascending=False).astype(int)
    result["validation_recall_rank"] = result.model.map(ranks)
    result["selected_for_prediction"] = result.model.eq(winner)
    result["target"] = target_name
    result["selection_partition"], result["selection_metric"] = "validation", "recall"
    for name, value in config.CIFFC_FLAGGING_POLICY.items():
        result[name] = value
    result["quota_rounding"], result["cutoff_ties"] = "ceil", "include_all"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_path.with_suffix(".partial.csv")
    try:
        result.to_csv(temporary, index=False, encoding="utf-8")
        temporary.replace(output_path)
    finally:
        temporary.unlink(missing_ok=True)
    LOGGER.info("Saved %s; selected %s by validation recall %.6f", output_path, winner, validation.loc[winner, "recall"])
    return result
