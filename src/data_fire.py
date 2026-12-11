"""Reduce CIFFC report versions to first-known and first-large fire observations.

Each fire contributes its first valid size observation and, if initially small,
its first later observation at or above the configured large-fire threshold.
Unknown sizes create no observation; published zeros and EX versions are eligible.
Selection uses complete record_start timestamps; exported dates use status_date
from those selected versions, without substituting report or archive dates.
The full archive supplies event selection and later growth outcomes; exported
observations cover the configured training/validation through testing windows.
became_large labels small observations with a strictly later large observation;
large observations always have zero for this retrospective outcome.
Reviewed source-version resolutions resolve aliases and exclude invalid versions
and incompatible earlier episodes before selection. Valid locations, sizes and timestamps
are preserved; no later coordinate is copied onto an earlier observation.
"""

import logging
from pathlib import Path

import numpy as np
import pandas as pd

from . import config


LOGGER = logging.getLogger(__name__)


def resolve_versions(records):
    """Apply reviewed identity fixes without inventing coordinates or observations."""
    rules = config.FIRE_EVENT_VERSION_RESOLUTIONS
    source_ids = {values[0] for values in rules.values()}
    if "version_id" not in records:
        if records.fire_id.isin(source_ids).any():
            raise ValueError("Source version IDs are required for reviewed CIFFC fire histories")
        return records
    result = records.copy()
    version_ids = pd.to_numeric(result.version_id, errors="coerce")
    if version_ids.isna().any() or version_ids.duplicated().any():
        raise ValueError("Missing, invalid or duplicate CIFFC source version IDs")
    excluded = pd.Series(False, index=result.index)
    reassigned = 0
    for version_id, (source_id, observed_at, latitude, longitude, target_id) in rules.items():
        match = version_ids.eq(version_id)
        if not match.any():
            continue
        row = result.loc[match].iloc[0]
        point = pd.to_numeric(row[["latitude", "longitude"]], errors="coerce").to_numpy(dtype=float)
        if (row.fire_id != source_id or row._observed_at != pd.Timestamp(observed_at, tz="UTC")
                or not np.allclose(point, [latitude, longitude], rtol=0, atol=1e-7)):
            raise ValueError(f"Reviewed CIFFC version {version_id} no longer matches its source signature")
        if target_id is None:
            excluded.loc[match] = True
        else:
            result.loc[match, "fire_id"] = target_id
            reassigned += 1
    if excluded.any() or reassigned:
        LOGGER.info("Resolved CIFFC source versions: %s excluded; %s reassigned; source points preserved",
                    int(excluded.sum()), reassigned)
    return result.loc[~excluded].copy()


def standardize_records(records):
    """Return at most two dated observations per fire from normalized versions."""
    required = {"fire_id", "latitude", "longitude", "date", "record_start", "size_ha"}
    missing = required - set(records.columns)
    if missing:
        raise ValueError(f"CIFFC fire fields are missing: {sorted(missing)}")
    result = records.copy().reset_index(drop=True)
    result["fire_id"] = result.fire_id.astype("string").str.strip()
    if (result.fire_id.isna() | result.fire_id.eq("")).any():
        raise ValueError("Missing national fire identifiers in CIFFC versions")
    result["_observed_at"] = pd.to_datetime(result.record_start, format="mixed", errors="coerce", utc=True)
    if result._observed_at.isna().any():
        raise ValueError("Missing or invalid CIFFC record_start timestamps")
    result = resolve_versions(result)
    result["_status_at"] = pd.to_datetime(result.date, format="mixed", errors="coerce", utc=True)
    if result._status_at.isna().any():
        raise ValueError("Missing or invalid CIFFC status_date timestamps; no date fallback is allowed")
    if result.duplicated(["fire_id", "_observed_at"]).any():
        raise ValueError("Duplicate CIFFC versions for the same fire and record_start timestamp")

    input_fire_ids = set(result.fire_id)
    areas = pd.to_numeric(result.size_ha, errors="coerce").astype("Float64")
    known = (np.isfinite(areas) & areas.ge(0)).fillna(False)
    if (~known).any():
        LOGGER.info("Skipped %s unknown-size CIFFC versions; no sizes were invented", int((~known).sum()))
    result["size_ha"] = areas
    result = result.loc[known].sort_values(["fire_id", "_observed_at"], kind="stable")
    unknown_only = len(input_fire_ids - set(result.fire_id))
    if unknown_only:
        LOGGER.warning("%s fires have no known size observation and cannot be classified", unknown_only)

    # Skipping unknown sizes is equivalent to carrying the last known size for
    # comparison and suppressing unchanged values. A leading unknown stays unknown.
    initial = result.drop_duplicates("fire_id", keep="first")
    first_large = result.loc[result.size_ha.ge(config.LARGE_FIRE_THRESHOLD_HA)].drop_duplicates(
        "fire_id", keep="first")
    # An initially large fire appears in both selections; retain that version once.
    result = pd.concat([initial, first_large]).drop_duplicates(["fire_id", "_observed_at"])
    result = result.sort_values(["_observed_at", "fire_id"], kind="stable").reset_index(drop=True)

    for name, bounds in (("latitude", (-90, 90)), ("longitude", (-180, 180))):
        values = pd.to_numeric(result[name], errors="coerce").astype("Float64")
        result[name] = values.where(np.isfinite(values) & values.between(*bounds))
        if result[name].isna().any():
            LOGGER.warning("%s observations have missing or invalid %s", int(result[name].isna().sum()), name)
    result["date"] = result._status_at.dt.strftime("%Y-%m-%d").astype("string")
    result["is_large"] = result.size_ha.ge(config.LARGE_FIRE_THRESHOLD_HA).astype("int8")
    first_large_at = first_large.set_index("fire_id")["_observed_at"]
    later_large_at = first_large_at.reindex(result.fire_id).set_axis(result.index)
    result["became_large"] = (
        result.is_large.eq(0) & later_large_at.gt(result._observed_at)
    ).astype("int8")
    start = config.TIME_WINDOWS["training_validation"][0]
    end = config.TIME_WINDOWS["testing"][1]
    return result.loc[result.date.between(start, end)].sort_values(
        ["_status_at", "fire_id", "_observed_at"], kind="stable"
    ).loc[:, config.FIRE_EVENT_COLUMNS].reset_index(drop=True)


def preprocess(output_dir=None):
    """Write CIFFC events and growth outcomes without changing raw/model data."""
    root = Path(output_dir) if output_dir is not None else config.PROCESSED_DATA_DIR
    destination = root / "fire"
    if destination.resolve().is_relative_to(config.RAW_DATA_DIR.resolve()):
        raise ValueError("Fire outputs must not be written inside the raw input directory")
    settings = config.FIRE_EVENT_SOURCE
    path = config.FIRE_DATA_DIR / settings["relative_path"]
    if not path.is_file():
        LOGGER.warning("Missing CIFFC fire input: %s", path)
        return []
    records = pd.read_csv(path, usecols=list(settings["columns"]), dtype="string", keep_default_na=False)
    records = records.rename(columns=settings["columns"])
    LOGGER.info("Read %s: %s report versions", path.name, len(records))
    result = standardize_records(records)
    destination.mkdir(parents=True, exist_ok=True)
    output = destination / settings["output_filename"]
    temporary = output.with_suffix(".partial.csv")
    try:
        result.to_csv(temporary, index=False, na_rep="", encoding="utf-8")
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)
    LOGGER.info("Saved %s: %s observations for %s fires; %s first-large observations; "
                "%s small observations became large", output, len(result), result.fire_id.nunique(),
                int(result.is_large.sum()), int(result.became_large.sum()))
    return [output]
