"""Daily Canadian historical ORRC predictors and future CanESM5 projections."""

from contextlib import ExitStack
import logging
from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr

from . import config
from .preprocessing import (
    mean_weights, normalize_longitudes, processing_time_window, save_dataset, spatial_mean, spatial_sums,
)


LOGGER = logging.getLogger(__name__)


def source_splits(source):
    """Never allow model projections/forecasts into historical partitions."""
    return ("forecasting",) if source in config.FORECAST_ONLY_SOURCES else tuple(
        name for name in config.TIME_WINDOWS if name != "forecasting"
    )


def convert_units(array, variable):
    """Convert documented input units, rejecting unrecognised units."""
    units = str(array.attrs.get("units", "")).strip()
    attrs = dict(array.attrs)
    if variable == "tas":
        if units == "K":
            array = array - config.KELVIN_TO_CELSIUS_OFFSET
        elif units not in ("degC", "degree_Celsius", "degrees_Celsius"):
            raise ValueError(f"Unsupported {variable} units: {units!r}")
    elif variable == "pr":
        if units in ("kg m-2 s-1", "kg m**-2 s**-1"):
            array = array * config.SECONDS_PER_DAY
        elif units == "m":
            array = array * config.METRES_TO_MILLIMETRES
        elif units != config.CLIMATE_UNITS[variable]:
            raise ValueError(f"Unsupported precipitation units: {units!r}")
        attrs["standard_name"] = "lwe_precipitation_rate"
    elif variable == "sfcWind" and units in ("m s-1", "m s**-1"):
        pass
    elif units != config.CLIMATE_UNITS[variable]:
        raise ValueError(f"Unsupported {variable} units: {units!r}")
    attrs.pop("grid_mapping", None)
    attrs.pop("_FillValue", None)
    attrs["units"] = config.CLIMATE_UNITS[variable]
    array.attrs = attrs
    return array


def daily_partitions(array, source):
    """Normalise date labels, retain gaps as NaN, and apply inclusive windows."""
    # Conversion retains calendar dates, not day offsets. No interpolation of Feb 29.
    if isinstance(array.indexes["time"], xr.CFTimeIndex):
        array = array.convert_calendar("proleptic_gregorian", use_cftime=False)
    array = array.sortby("time")
    if array.indexes["time"].has_duplicates:
        raise ValueError(f"Duplicate observations in {source}; refusing to average duplicate records")
    for split in source_splits(source):
        start, end = processing_time_window(source, split)
        selected = array.sel(time=slice(start, end))
        if selected.sizes["time"]:
            daily = selected.resample(time=config.TARGET_FREQUENCY).mean(keep_attrs=True)
            yield split, daily


def tiled_spatial_mean(array, spatial_dims, weights, grid):
    """Read each ORRC native tile once, even when it contains years of times."""
    array = array.transpose("time", *spatial_dims)
    total = np.zeros((array.sizes["time"], grid.sizes["cell"]), dtype=np.float64)
    count = np.zeros_like(total)
    rows = np.cumsum((0,) + array.data.chunks[array.get_axis_num(spatial_dims[0])])
    columns = np.cumsum((0,) + array.data.chunks[array.get_axis_num(spatial_dims[1])])
    width = array.sizes[spatial_dims[1]]
    for row_start, row_end in zip(rows[:-1], rows[1:]):
        for column_start, column_end in zip(columns[:-1], columns[1:]):
            source_indices = (np.arange(row_start, row_end)[:, None] * width
                              + np.arange(column_start, column_end)).ravel()
            tile_weights = weights[:, source_indices]
            target_indices = np.flatnonzero(tile_weights.getnnz(axis=1))
            if not target_indices.size:
                continue
            tile = array.isel({spatial_dims[0]: slice(row_start, row_end),
                               spatial_dims[1]: slice(column_start, column_end)}).compute(scheduler="synchronous")
            values = tile.values.reshape(array.sizes["time"], -1)
            tile_total, tile_count = spatial_sums(values, tile_weights[target_indices])
            total[:, target_indices] += tile_total
            count[:, target_indices] += tile_count
    result = np.full(total.shape, np.nan, dtype=np.float32)
    np.divide(total, count, out=result, where=count > 0)
    return xr.DataArray(result, dims=("time", "cell"),
                        coords={"time": array.time, **grid.coords}, attrs=array.attrs, name=array.name)


def regrid_netcdf(array, grid, boundary):
    """Mean of source grid centres in each target cell, using actual lat/lon."""
    if array.lat.ndim == array.lon.ndim == 1:
        array = array.assign_coords(lon=normalize_longitudes(array.lon.values)).sortby("lon").sortby("lat")
        dx = config.TARGET_LONGITUDE_RESOLUTION_DEGREES / 2
        dy = config.TARGET_LATITUDE_RESOLUTION_DEGREES / 2
        array = array.sel(
            lon=slice(float(grid.lon.min()) - dx, float(grid.lon.max()) + dx),
            lat=slice(float(grid.lat.min()) - dy, float(grid.lat.max()) + dy),
        )
        longitude, latitude = np.meshgrid(array.lon.values, array.lat.values)
        spatial_dims = (array.lat.dims[0], array.lon.dims[0])
    else:
        latitude, longitude = array.lat.values, array.lon.values
        spatial_dims = array.lat.dims
        if array.lon.dims != spatial_dims or len(spatial_dims) != 2:
            raise ValueError("Expected matching two-dimensional geographic coordinates")
    weights = mean_weights(latitude, longitude, grid, boundary)
    if weights.shape[1] == 0:
        raise ValueError("No source coordinates overlap the target grid extent")
    # Geographic coordinates have served their purpose; do not reread them per tile.
    array = array.reset_coords(drop=True)

    def aggregate(values):
        return spatial_mean(values.reshape(values.shape[:-2] + (-1,)), weights)

    if array.chunks is not None and max(array.data.chunks[array.get_axis_num("time")]) > config.PROCESSING_TIME_CHUNK:
        result = tiled_spatial_mean(array, spatial_dims, weights, grid)
    else:
        array = array.chunk({"time": config.PROCESSING_TIME_CHUNK, **{dimension: -1 for dimension in spatial_dims}})
        result = xr.apply_ufunc(
            aggregate, array, input_core_dims=[list(spatial_dims)], output_core_dims=[["cell"]],
            exclude_dims=set(spatial_dims), dask="parallelized", output_dtypes=[np.float32],
            dask_gufunc_kwargs={"output_sizes": {"cell": grid.sizes["cell"]}}, keep_attrs=True,
        )
    result = result.assign_coords(grid.coords)
    result.attrs["spatial_aggregation"] = "mean of valid Canadian source grid centres within each cell"
    return result


def fill_missing_tas(array):
    """Fill from original same-cell observations in a centered calendar window."""
    window = config.TAS_FILL_WINDOW_DAYS
    if window <= 0 or window % 2 != 1:
        raise ValueError("The centered tas fill window must be a positive odd number of days")
    array = array.sortby("time")
    times = pd.DatetimeIndex(array.time.values)
    if times.empty or times.has_duplicates or not times.equals(times.normalize()):
        raise ValueError("The tas fill requires nonempty, unique daily calendar dates")
    daily = array.reindex(time=pd.date_range(times[0], times[-1], freq=config.TARGET_FREQUENCY))
    means = daily.astype("float64").rolling(time=window, center=True, min_periods=1).mean()
    # Compute all replacements from the original array, never from new fills.
    result = daily.fillna(means).astype(array.dtype)
    result.attrs = {**array.attrs, "missing_value_fill": config.TAS_FILL_DEFINITION}
    return result


def process_netcdf_source(source, grid, boundary, output_dir=None, splits=None):
    output_dir = Path(output_dir) if output_dir is not None else config.PROCESSED_DATA_DIR
    outputs = []
    splits = source_splits(source) if splits is None else tuple(splits)
    if not splits or not set(splits).issubset(source_splits(source)):
        raise ValueError(f"Invalid {source} processing splits: {splits}")
    windows = [processing_time_window(source, name) for name in splits]
    first, last = min(window[0] for window in windows), max(window[1] for window in windows)
    for variable in config.CLIMATE_VARIABLES:
        read_first, read_last = first, last
        if source == config.HISTORICAL_CLIMATE_SOURCE and variable == "tas":
            # A selectively rebuilt split needs observations on both sides too.
            available = [config.TIME_WINDOWS[name] for name in source_splits(source)]
            half_window = pd.Timedelta(days=config.TAS_FILL_WINDOW_DAYS // 2)
            read_first = max(min(window[0] for window in available),
                             (pd.Timestamp(first) - half_window).date().isoformat())
            read_last = min(max(window[1] for window in available),
                            (pd.Timestamp(last) + half_window).date().isoformat())
        pattern = config.NETCDF_SOURCE_PATTERNS[source].format(variable=variable)
        paths = sorted(config.CLIMATE_DATA_DIR.glob(pattern))
        if not paths:
            LOGGER.warning("Missing %s %s inputs: %s", source, variable, config.CLIMATE_DATA_DIR / pattern)
            continue
        with ExitStack() as stack:
            pieces = []
            for path in paths:
                LOGGER.info("Reading %s", path.name)
                dataset = stack.enter_context(xr.open_dataset(path, engine="netcdf4", chunks={}))
                if variable not in dataset:
                    LOGGER.warning("Variable %s missing in %s", variable, path)
                    continue
                field = dataset[variable]
                # Some CF files expose 2-D latitude/longitude as data variables.
                field = field.assign_coords(lat=dataset.lat, lon=dataset.lon)
                field = field.sel(time=slice(read_first, read_last))
                if field.sizes["time"]:
                    pieces.append(regrid_netcdf(convert_units(field, variable), grid, boundary))
            if not pieces:
                LOGGER.warning("No %s %s observations in configured windows", source, variable)
                continue
            combined = xr.concat(pieces, dim="time", coords="minimal", compat="equals")
            daily_fields = dict(daily_partitions(combined, source))
            if source == config.HISTORICAL_CLIMATE_SOURCE and variable == "tas" and daily_fields:
                timeline = xr.concat(list(daily_fields.values()), dim="time", join="exact")
                filled = fill_missing_tas(timeline)
                daily_fields = {split: filled.sel(time=field.time) for split, field in daily_fields.items()}
            for split, daily in daily_fields.items():
                if split not in splits:
                    continue
                daily.attrs["source_cell_methods"] = daily.attrs.get("cell_methods", "")
                daily.attrs["cell_methods"] = "area: mean time: mean"
                dataset = daily.to_dataset(name=variable)
                dataset.attrs["input_files"] = "; ".join(path.name for path in paths)
                if source == "CanESM5":
                    dataset.attrs.update(model="CanESM5", ensemble_member="r1i1p1f1", scenario="ssp585")
                    dataset.attrs.update(
                        processing_start_date=config.FORECAST_PROCESSING_START_DATE,
                        prediction_start_date=config.TIME_WINDOWS["forecasting"][0],
                        prediction_end_date=config.TIME_WINDOWS["forecasting"][1],
                        lookback_role="Dates before prediction_start_date support rolling predictors only",
                    )
                path = output_dir / "climate" / source / split / f"{variable}.nc"
                outputs.append(save_dataset(dataset, path, grid, source, split))
    return outputs


def preprocess(grid, boundary, output_dir=None):
    outputs = []
    for source in config.NETCDF_SOURCE_PATTERNS:
        outputs.extend(process_netcdf_source(source, grid, boundary, output_dir))
    return outputs
