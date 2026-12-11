"""Future CIFFC model inputs on the complete retained Canadian cell-day grid."""

import json
import logging
from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr

from . import config
from .data_merge import rolling_weather_features
from .preprocessing import load_boundary, processing_time_window, validate_grid, validate_output


LOGGER = logging.getLogger(__name__)


def build_ciffc(processed_dir=None, input_path=None, output_path=None):
    """Reuse selected input fields and rolling definitions; export no future target."""
    root = Path(processed_dir) if processed_dir is not None else config.PROCESSED_DATA_DIR
    input_path = Path(input_path) if input_path is not None else config.CIFFC_INPUT_DATA_DIR / config.CLEAN_MERGED_FILENAME
    output_path = Path(output_path) if output_path is not None else config.PREDICTION_DATA_DIR / "ciffc.nc"
    if any(output_path.resolve().is_relative_to(path.resolve()) for path in
           (config.RAW_DATA_DIR, root, config.DATA_DIR / "clean", config.DATA_DIR / "inputs")):
        raise ValueError("Prediction outputs must be separate from raw, processed, clean and input data")
    if len(config.FORECAST_ONLY_SOURCES) != 1:
        raise ValueError("Prediction inputs require one configured future climate source")
    source = config.FORECAST_ONLY_SOURCES[0]
    with xr.open_dataset(input_path) as schema:
        selected = json.loads(schema.attrs["selected_predictors"])
        names = [name for name in schema.data_vars if name in selected]
        if set(names) != set(selected) or not names:
            raise ValueError("Selected CIFFC predictors do not match the input schema")
        metadata = {name: (schema[name].dtype, dict(schema[name].attrs)) for name in names}
        selection_attrs = {name: value for name, value in schema.attrs.items()
                           if name.startswith("variable_selection_") or name in ("selected_predictors", "dropped_predictors")}
    with xr.open_dataset(root / "grid.nc") as opened:
        grid = opened.load()
    validate_grid(grid, load_boundary())
    dates = pd.date_range(*config.TIME_WINDOWS["forecasting"], freq=config.TARGET_FREQUENCY)
    processing_dates = pd.date_range(*processing_time_window(source, "forecasting"), freq=config.TARGET_FREQUENCY)
    paths = {"input_schema": input_path, "grid": root / "grid.nc"}
    fields = []
    for name in config.CLIMATE_VARIABLES:
        path = root / "climate" / source / "forecasting" / f"{name}.nc"
        with xr.open_dataset(path) as opened:
            validate_output(opened, grid, source, "forecasting")
            if opened.attrs.get("source") != source or opened.attrs.get("crs") != config.TARGET_CRS:
                raise ValueError(f"Unexpected climate source or CRS: {path}")
            if name not in opened or opened[name].dims != ("time", "cell"):
                raise ValueError(f"Expected {name}(time, cell): {path}")
            if opened[name].attrs.get("units") != config.CLIMATE_UNITS[name]:
                raise ValueError(f"Unexpected climate units: {path}")
            if not pd.DatetimeIndex(opened.time.values).equals(processing_dates):
                raise ValueError(f"Incomplete forecast processing dates, including lookback: {path}")
            fields.append(opened[[name]].load())
        paths[name] = path
    climate = xr.merge(fields, compat="no_conflicts", join="exact")
    # Calculate before dropping August: September 1 needs the preceding 29 days.
    fields.append(rolling_weather_features(climate))
    for folder, variables in config.MERGE_STATIC_PREDICTORS.items():
        keep = [name for name in names if name in variables]
        if not keep:
            continue
        path = root / "static" / folder / "predictors.nc"
        with xr.open_dataset(path) as opened:
            validate_output(opened, grid, static=True)
            fields.append(opened[keep].load())
        paths[folder] = path
    predictors = xr.merge(fields, compat="no_conflicts", join="exact").sel(time=dates)
    missing = set(names) - set(predictors.data_vars)
    if missing:
        raise ValueError(f"No future source for selected predictors: {sorted(missing)}")
    template = predictors[config.CLIMATE_VARIABLES[0]]
    count = len(dates) * grid.sizes["cell"]
    variables = {}
    for name in names:
        field = predictors[name].broadcast_like(template).transpose("time", "cell")
        dtype, schema_attrs = metadata[name]
        if field.attrs.get("units") != schema_attrs.get("units"):
            raise ValueError(f"Prediction units differ from selected inputs: {name}")
        attrs = dict(field.attrs)
        # Raw ancillary grids are not included in the selected-input schema.
        attrs.pop("cell_measures", None)
        if "variable_type" in schema_attrs:
            attrs["variable_type"] = schema_attrs["variable_type"]
        variables[name] = ("observation", field.values.reshape(-1).astype(dtype), attrs)
    dataset = xr.Dataset(
        {**variables, "partition": ("observation", np.repeat("forecasting", count), {"labels": "forecasting"})},
        coords={"observation": np.arange(count),
                "time": ("observation", np.repeat(dates.values, grid.sizes["cell"])),
                "cell": ("observation", np.tile(grid.cell.values, len(dates))),
                "lat": ("observation", np.tile(grid.lat.values, len(dates)), dict(grid.lat.attrs)),
                "lon": ("observation", np.tile(grid.lon.values, len(dates)), dict(grid.lon.attrs))},
        attrs={**grid.attrs, **selection_attrs, "climate_source": source,
               "source_files": json.dumps({name: str(path) for name, path in paths.items()}),
               "source_columns": json.dumps(["date", "cell", "lat", "lon", *names]),
               "prediction_start_date": config.TIME_WINDOWS["forecasting"][0],
               "prediction_end_date": config.TIME_WINDOWS["forecasting"][1],
               "processing_start_date": config.FORECAST_PROCESSING_START_DATE,
               "time_sampling": "Daily; every retained Canadian cell on every forecast date",
               "row_definition": "One cell-day per observation, ordered by date then grid cell",
               "prediction_interpretation": "CIFFC conditional growth inputs for a hypothetical first-small fire observation; no future fire observations or targets",
               "missing_value_handling": "Missing source predictors remain missing; no imputation or cell removal"},
    )
    dataset.time.attrs = {"standard_name": "time", "long_name": "Forecast calendar date"}
    encoding = {name: {"zlib": True, "complevel": 4} for name in dataset.variables}
    encoding["partition"]["dtype"] = "S1"
    encoding["time"].update(dtype="int32", units=f"days since {config.FORECAST_START_DATE}", calendar="proleptic_gregorian")
    for name in config.BINNING_CATEGORICAL_PREDICTORS:
        if name in dataset:
            encoding[name].update(dtype="int16", _FillValue=np.int16(-32768))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_path.with_suffix(".partial.nc")
    try:
        dataset.to_netcdf(temporary, engine="netcdf4", encoding=encoding)
        temporary.replace(output_path)
    finally:
        dataset.close()
        temporary.unlink(missing_ok=True)
    LOGGER.info("Saved %s: %s dates, %s cells, %s observations, %s predictors, no target",
                output_path, len(dates), grid.sizes["cell"], count, len(names))
    return output_path
