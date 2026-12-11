"""Join first-small CIFFC cell-days to existing climate, terrain and land-cover predictors."""

import json
import logging
from pathlib import Path

import numpy as np
import pandas as pd
import shapely
import xarray as xr

from . import config
from .data_merge import partition_dates
from .preprocessing import cell_ids, load_boundary, validate_grid


LOGGER = logging.getLogger(__name__)


def small_fire_cells(records, grid, boundary):
    """Keep first-small observations on retained predictor dates/cells; never relocate."""
    missing = set(config.FIRE_EVENT_COLUMNS) - set(records.columns)
    if missing:
        raise ValueError(f"Processed CIFFC fields are missing: {sorted(missing)}")
    records = records.copy().reset_index(drop=True)
    for name in ("is_large", "became_large"):
        records[name] = pd.to_numeric(records[name], errors="coerce")
        if not records[name].isin([0, 1]).all():
            raise ValueError(f"Processed CIFFC {name} must be complete and binary")
    if (records.is_large.eq(1) & records.became_large.eq(1)).any():
        raise ValueError("Large CIFFC observations cannot have became_large=1")
    records = records.loc[records.is_large.eq(0)].copy().reset_index(drop=True)
    if (records.fire_id.isna() | records.fire_id.astype(str).str.strip().eq("")).any() or records.fire_id.duplicated().any():
        raise ValueError("Each CIFFC fire must have one first-small observation with a unique nonmissing ID")
    dates = pd.to_datetime(records.date, format="%Y-%m-%d", errors="coerce")
    latitude = pd.to_numeric(records.latitude, errors="coerce").to_numpy(dtype=float)
    longitude = pd.to_numeric(records.longitude, errors="coerce").to_numpy(dtype=float)
    valid = np.isfinite(latitude) & np.isfinite(longitude) & (np.abs(latitude) <= 90) & (np.abs(longitude) <= 180)
    inside = np.zeros(len(records), dtype=bool)
    inside[valid] = shapely.intersects_xy(boundary, longitude[valid], latitude[valid])
    cells = np.full(len(records), -1, dtype=np.int64)
    cells[valid] = cell_ids(latitude[valid], longitude[valid])
    partitions = partition_dates()
    membership = {day: name for name, days in partitions.items() for day in days}
    reasons = np.select(
        [dates.isna(), ~dates.between(config.TIME_WINDOWS["training_validation"][0], config.TIME_WINDOWS["testing"][1]),
         ~dates.isin(membership), ~valid, ~inside, ~np.isin(cells, grid.cell.values)],
        ["invalid_observation_date", "outside_historical_windows", "date_not_in_predictor_partitions",
         "missing_or_invalid_coordinates", "outside_canadian_boundary", "containing_cell_not_in_retained_grid"],
        default="")
    excluded = records.loc[reasons != ""].copy()
    excluded["exclusion_reason"] = reasons[reasons != ""]
    retained = records.loc[reasons == ""].copy()
    retained["date"] = dates[reasons == ""]
    retained["cell"] = cells[reasons == ""]
    retained["partition"] = retained.date.map(membership)
    return retained, excluded


def _write_csv(frame, path):
    temporary = path.with_suffix(".partial.csv")
    try:
        frame.to_csv(temporary, index=False, na_rep="", encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def merge(processed_dir=None, predictor_dir=None, output_dir=None, boundary_path=None):
    """Write sparse daily CIFFC CSVs, observation-based NetCDF, and merge metadata."""
    root = Path(processed_dir) if processed_dir is not None else config.PROCESSED_DATA_DIR
    predictor_dir = Path(predictor_dir) if predictor_dir is not None else config.CLEAN_DATA_DIR
    destination = Path(output_dir) if output_dir is not None else config.CIFFC_CLEAN_DATA_DIR
    resolved = destination.resolve()
    if (any(resolved.is_relative_to(path.resolve()) for path in (config.RAW_DATA_DIR, root))
            or resolved.is_relative_to(predictor_dir.resolve()) or predictor_dir.resolve().is_relative_to(resolved)):
        raise ValueError("CIFFC clean outputs must be separate from raw, processed and predictor input directories")
    fire_path = root / "fire" / config.FIRE_EVENT_SOURCE["output_filename"]
    predictor_path = predictor_dir / config.CLEAN_MERGED_FILENAME
    for path in (fire_path, predictor_path):
        if not path.is_file():
            raise FileNotFoundError(f"Required CIFFC merge input is missing: {path}")
    partitions = partition_dates()
    expected_dates = pd.DatetimeIndex([day for days in partitions.values() for day in days])
    target = config.FIRE_EVENT_COLUMNS[-1]
    target_definition = (
        f"1 if any fire first observed small in this cell on this date is later recorded at "
        f">= {config.LARGE_FIRE_THRESHOLD_HA} ha in the available archive; otherwise 0. "
        "Uses archive-ordered retrospective growth and first-small status dates; "
        "zero does not verify absence of future growth.")
    records = pd.read_csv(fire_path, dtype={"fire_id": "string"}, keep_default_na=False)
    with xr.open_dataset(predictor_path) as source:
        if not pd.DatetimeIndex(source.time.values).equals(expected_dates):
            raise ValueError("Predictor dates must match the configured chronological partitions and exclusions")
        expected_labels = np.array([name for name, days in partitions.items() for _ in days])
        if not np.array_equal(source.partition.values, expected_labels):
            raise ValueError("Predictor partition labels differ from configured chronological partitions")
        if source.attrs.get("crs") != config.TARGET_CRS:
            raise ValueError("Predictor CRS differs from the configured geographic grid")
        grid = xr.Dataset(coords={name: source.coords[name].load() for name in ("cell", "lat", "lon")})
        boundary = load_boundary(boundary_path)
        validate_grid(grid, boundary)
        retained, excluded = small_fire_cells(records, grid, boundary)
        if retained.empty:
            raise ValueError("No first-small CIFFC observations remain on the retained predictor grid/dates")
        cohort = retained.groupby(["date", "cell"], as_index=False, sort=True).agg(
            **{target: (target, "max"), "partition": ("partition", "first")})
        cohort[target] = cohort[target].astype(np.int8)
        names = [name for variables in config.MERGE_STATIC_PREDICTORS.values() for name in variables]
        names += list(config.CLIMATE_VARIABLES) + list(config.ROLLING_WEATHER_FEATURES)
        missing = set(names) - set(source.data_vars)
        if missing:
            raise ValueError(f"Configured predictors are missing: {sorted(missing)}")
        time_indices = source.indexes["time"].get_indexer(cohort.date)
        cell_indices = source.indexes["cell"].get_indexer(cohort.cell)
        if (time_indices < 0).any() or (cell_indices < 0).any():
            raise ValueError("An eligible CIFFC cell-day has no matching predictor coordinates")
        frame = cohort[["date", "cell"]].copy()
        frame["lat"] = source.lat.values[cell_indices]
        frame["lon"] = source.lon.values[cell_indices]
        attributes, units = {}, {"lat": "degrees_north", "lon": "degrees_east", target: "1"}
        for name in names:
            variable = source[name]
            # Read each array once, avoiding repeated decompression for scattered cell-days.
            if variable.dims == ("cell",):
                values = variable.values[cell_indices]
            elif variable.dims == ("time", "cell"):
                values = variable.values[time_indices, cell_indices]
            else:
                raise ValueError(f"Unexpected predictor dimensions: {name}{variable.dims}")
            frame[name] = values
            attributes[name] = dict(variable.attrs)
            units[name] = variable.attrs.get("units", "1")
        frame[target] = cohort[target].to_numpy()
        if "landcover" in frame:
            values = frame.landcover.dropna().to_numpy()
            if not np.equal(values, np.rint(values)).all():
                raise ValueError("CIFFC land cover must retain integer category codes")
            frame["landcover"] = pd.array(frame.landcover, dtype="Int64")
    LOGGER.info("CIFFC cohort: %s small-fire records -> %s cell-days; %s growth-positive targets",
                len(retained), len(frame), int(frame[target].sum()))
    if len(excluded):
        LOGGER.warning("Excluded %s small-fire observations: %s", len(excluded), excluded.exclusion_reason.value_counts().to_dict())
    destination.mkdir(parents=True, exist_ok=True)
    outputs = []
    labels = cohort.partition.to_numpy(dtype=str)
    for partition in partitions:
        directory = destination / partition
        if not directory.resolve().is_relative_to(resolved):
            raise ValueError("CIFFC partition directory must stay inside its output directory")
        directory.mkdir(parents=True, exist_ok=True)
        subset = frame.loc[labels == partition]
        expected = {f"{day.date().isoformat()}.csv" for day in subset.date.unique()}
        for path in directory.glob("*.csv"):
            is_daily = len(path.stem) == 10 and pd.notna(pd.to_datetime(path.stem, format="%Y-%m-%d", errors="coerce"))
            if is_daily and path.name not in expected:
                path.unlink()
        for day, daily in subset.groupby("date", sort=True):
            path = directory / f"{day.date().isoformat()}.csv"
            daily = daily.copy()
            daily["date"] = daily.date.dt.strftime("%Y-%m-%d")
            _write_csv(daily, path)
            outputs.append(path)
    descriptions = {name: attrs["description"] for name, attrs in attributes.items() if "description" in attrs}
    sources = {"fire_events": fire_path, "predictors": predictor_path}
    sources = {name: path.relative_to(config.PROJECT_ROOT).as_posix() if path.is_relative_to(config.PROJECT_ROOT)
               else str(path) for name, path in sources.items()}
    dataset = xr.Dataset(
        {**{name: ("observation", frame[name].to_numpy(dtype=float, na_value=np.nan), attributes[name]) for name in names},
         target: ("observation", frame[target].to_numpy(), {"units": "1", "description": target_definition}),
         "partition": ("observation", labels, {"labels": ",".join(partitions)})},
        coords={"observation": np.arange(len(frame)), "time": ("observation", pd.DatetimeIndex(frame.date)),
                "cell": ("observation", frame.cell.to_numpy()), "lat": ("observation", frame.lat.to_numpy()),
                "lon": ("observation", frame.lon.to_numpy())},
        attrs={"crs": config.TARGET_CRS, "target": target, "target_definition": target_definition,
               "source_files": json.dumps(sources), "source_csv_layout": "<partition>/YYYY-MM-DD.csv",
               "source_csv_count": len(outputs), "latitude_resolution_degrees": config.TARGET_LATITUDE_RESOLUTION_DEGREES,
               "longitude_resolution_degrees": config.TARGET_LONGITUDE_RESOLUTION_DEGREES,
               "time_sampling": "Daily dates, only cell-days with first-small CIFFC observations",
               "row_definition": "One eligible cell-day per observation; absent cell-days are not negative examples",
               "tas_fill_definition": config.TAS_FILL_DEFINITION,
               "event_date_definition": config.FIRE_EVENT_DATE_DEFINITION})
    dataset.time.attrs = {"standard_name": "time", "long_name": "First-known-small status calendar date"}
    dataset.lat.attrs = {"standard_name": "latitude", "units": units["lat"]}
    dataset.lon.attrs = {"standard_name": "longitude", "units": units["lon"]}
    encoding = {name: {"zlib": True, "complevel": 4} for name in [*names, target]}
    encoding[target].update(dtype="int8", _FillValue=None)
    if "landcover" in names:
        encoding["landcover"].update(dtype="int16", _FillValue=np.int16(-32768))
    path = destination / config.CLEAN_MERGED_FILENAME
    temporary = path.with_suffix(".partial.nc")
    try:
        dataset.to_netcdf(temporary, engine="netcdf4", encoding=encoding)
        temporary.replace(path)
    finally:
        dataset.close()
        temporary.unlink(missing_ok=True)
    summary = {
        "target": target, "columns": list(frame), "units": units, "definitions": {**descriptions, target: target_definition},
        "event_date_definition": config.FIRE_EVENT_DATE_DEFINITION,
        "source_files": sources, "fire_sources": ["CIFFC"], "climate_source": config.HISTORICAL_CLIMATE_SOURCE,
        "split_method": "Existing chronological whole-date partitions; no additional split",
        "retained_grid_cells": grid.sizes["cell"], "observed_cells": int(frame.cell.nunique()),
        "spatial_resolution_degrees": [config.TARGET_LATITUDE_RESOLUTION_DEGREES, config.TARGET_LONGITUDE_RESOLUTION_DEGREES],
        "crs": config.TARGET_CRS, "frequency": config.TARGET_FREQUENCY,
        "excluded_cell_ids": list(config.EXCLUDED_CELL_IDS), "excluded_historical_dates": list(config.EXCLUDED_HISTORICAL_DATES),
        "input_small_fire_records": int(records.is_large.eq(0).sum()), "retained_small_fire_records": len(retained),
        "excluded_fire_records": json.loads(excluded.to_json(orient="records")),
        "aggregation": "Maximum became_large across first-small fires sharing the same date and containing grid cell",
        "omitted_predictors": list(config.ROLLING_FIRE_FEATURES),
        "missing_predictors": {name: int(frame[name].isna().sum()) for name in names},
        "partitions": {name: {"window_start": days[0].date().isoformat(), "window_end": days[-1].date().isoformat(),
                              "start": frame.loc[labels == name, "date"].min().date().isoformat() if (labels == name).any() else None,
                              "end": frame.loc[labels == name, "date"].max().date().isoformat() if (labels == name).any() else None,
                              "days": int(frame.loc[labels == name, "date"].nunique()), "rows": int((labels == name).sum()),
                              "positive_targets": int(frame.loc[labels == name, target].sum()), "missing_targets": 0}
                       for name, days in partitions.items()},
        "merged_netcdf": {"file": path.name, "dimensions": {"observation": len(frame)},
                          "partition_variable": "partition(observation)", "csv_date_coordinate": "time(observation)"},
    }
    summary_path = destination / "merge_summary.json"
    temporary = summary_path.with_suffix(".partial.json")
    try:
        temporary.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        temporary.replace(summary_path)
    finally:
        temporary.unlink(missing_ok=True)
    LOGGER.info("Saved %s CIFFC daily CSVs and %s (%s observations)", len(outputs), path, len(frame))
    return outputs
