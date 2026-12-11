"""Full-grid scoring and incident ranking for conditional CIFFC models.

Models are fitted only to first-small cell-days by their training modules. Full-grid
probabilities apply that same frozen model to hypothetical first-small cell-days;
they are not unconditional probabilities of a fire occurring.
"""

import json
import logging
from pathlib import Path

import numpy as np
import pandas as pd
import shapely
import xarray as xr
from threadpoolctl import threadpool_limits

from . import config
from .data_merge import partition_dates
from .preprocessing import cell_ids, load_boundary


LOGGER = logging.getLogger(__name__)
PROBABILITY = 'became_large_probability'


def export_full_grid(model, names, bins, cohort_path, output_dir, metadata, full_input_path=None,
                     model_name='baseline'):
    """Score the full grid; use fixed WoE bins or a raw-input tree pipeline."""
    from .baseline import transform_woe

    predictor_path = (Path(full_input_path) if full_input_path is not None else
                      config.CLEAN_DATA_DIR / config.CLEAN_MERGED_FILENAME)
    output_dir = Path(output_dir)
    if any(output_dir.resolve().is_relative_to(path.resolve()) for path in
           (config.RAW_DATA_DIR, config.PROCESSED_DATA_DIR, config.DATA_DIR / 'clean', config.DATA_DIR / 'inputs')):
        raise ValueError('Full-grid model outputs must be separate from source data')
    with xr.open_dataset(predictor_path) as grid, xr.open_dataset(cohort_path) as cohort:
        partitions = partition_dates()
        expected_dates = pd.DatetimeIndex([day for days in partitions.values() for day in days])
        expected_labels = np.array([name for name, days in partitions.items() for _ in days])
        if (not grid.indexes['time'].equals(expected_dates)
                or not np.array_equal(grid.partition.values, expected_labels)):
            raise ValueError('Full-grid dates/partitions differ from configured historical coverage')
        if grid.attrs.get('crs') != config.TARGET_CRS or cohort.attrs.get('crs') != config.TARGET_CRS:
            raise ValueError('Full-grid and CIFFC CRS must match the configured CRS')
        if set(names) - set(grid.data_vars):
            raise ValueError('Full-grid data is missing selected CIFFC predictors')
        if not np.array_equal(grid.cell.values, cell_ids(grid.lat.values, grid.lon.values)):
            raise ValueError('Full-grid cell identifiers differ from their coordinates')
        time_indices = grid.indexes['time'].get_indexer(cohort.time.values)
        cell_indices = grid.indexes['cell'].get_indexer(cohort.cell.values)
        if (time_indices < 0).any() or (cell_indices < 0).any():
            raise ValueError('CIFFC cohort includes cell-days absent from the full grid')
        for name in ('lat', 'lon'):
            if not np.array_equal(grid[name].values[cell_indices], cohort[name].values):
                raise ValueError(f'CIFFC and full-grid coordinates differ: {name}')
        if not np.array_equal(grid.partition.values[time_indices], cohort.partition.values):
            raise ValueError('CIFFC and full-grid temporal partitions differ')
        cohort_values = {name: cohort[name].values for name in names}
        values = np.empty((grid.sizes['time'], grid.sizes['cell']), dtype=np.float64)
        for start in range(0, grid.sizes['time'], config.PROCESSING_TIME_CHUNK):
            stop = min(start + config.PROCESSING_TIME_CHUNK, grid.sizes['time'])
            subset = grid.isel(time=slice(start, stop))
            template = subset.partition.expand_dims(cell=grid.cell).transpose('time', 'cell')
            frame = pd.DataFrame({name: subset[name].broadcast_like(template).transpose('time', 'cell')
                                  .values.reshape(-1) for name in names})
            matching = (time_indices >= start) & (time_indices < stop)
            for name in names:
                actual = frame[name].to_numpy().reshape(stop - start, grid.sizes['cell'])[
                    time_indices[matching] - start, cell_indices[matching]]
                if not np.array_equal(actual, cohort_values[name][matching], equal_nan=True):
                    raise ValueError(f'Full-grid and cohort predictor values differ: {name}')
            encoded = transform_woe(frame, bins) if bins is not None else frame.astype(np.float32)
            with threadpool_limits(limits=1):
                values[start:stop] = model.predict_proba(encoded)[:, 1].reshape(stop - start, grid.sizes['cell'])
            if start == 0 or stop == grid.sizes['time'] or stop % (config.PROCESSING_TIME_CHUNK * 10) == 0:
                LOGGER.info('CIFFC %s full-grid scoring: %s/%s dates', model_name, stop, grid.sizes['time'])
        if not np.isfinite(values).all() or ((values < 0) | (values > 1)).any():
            raise ValueError('Full-grid probabilities must be finite and in [0, 1]')
        attributes = {name: grid.attrs[name] for name in
                      ('crs', 'latitude_resolution_degrees', 'longitude_resolution_degrees',
                       'time_sampling', 'excluded_historical_dates', 'excluded_cell_ids') if name in grid.attrs}
        dataset = xr.Dataset(
            {PROBABILITY: (('time', 'cell'), values, {'units': '1', 'valid_min': 0., 'valid_max': 1.,
                'long_name': 'Conditional probability of future large growth if a first-small fire is observed here today'}),
             'partition': ('time', grid.partition.values, dict(grid.partition.attrs))},
            coords={name: grid.coords[name].load().copy(deep=True) for name in ('time', 'cell', 'lat', 'lon')},
            attrs={**attributes, **metadata,
                   'title': f'CIFFC conditional-growth {model_name} applied to the full historical grid',
                   'probability_definition': 'P(became_large=1 | a first-small fire cell-day, selected predictors); '
                       'not the probability of a fire occurring or becoming large on this date',
                   'fitting_population': 'Eligible CIFFC first-small cell-days in the training partition only',
                   'full_grid_fitting': 'No additional fit; same training-fitted model and predictor encoding as the cohort export',
                   'predictor_source': str(predictor_path.resolve()),
                   'training_predictions': 'In-sample only for eligible training-cohort cell-days; other cells are extrapolations',
                   'heldout_predictions': 'Same training-fitted model; outcome metrics evaluated only on the first-small cohort'})
    filename = config.BASELINE_FULL_PROBABILITIES_FILENAME if model_name == 'baseline' else f'{model_name}_probabilities_full.nc'
    path = output_dir / filename
    output_dir.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.partial.nc')
    try:
        dataset.to_netcdf(temporary, engine='netcdf4', encoding={
            PROBABILITY: {'dtype': 'float64', 'zlib': True, 'complevel': 4}})
        temporary.replace(path)
    finally:
        dataset.close()
        temporary.unlink(missing_ok=True)
    LOGGER.info('Saved CIFFC full-grid probabilities to %s', path)
    return path


def first_small_status_dates(records, raw_path=None):
    """Read status_date from each reviewed first-known-small source version.

    The processed archive date and source point must match that exact version.
    Report dates and record_start are never substituted for a missing status date.
    """
    from .data_fire import resolve_versions

    settings = config.FIRE_EVENT_SOURCE
    raw_path = Path(raw_path) if raw_path is not None else config.FIRE_DATA_DIR / settings['relative_path']
    status_column = settings['status_date_column']
    raw = pd.read_csv(raw_path, usecols=[*settings['columns'], status_column], dtype='string')
    raw = raw.rename(columns=settings['columns'])
    raw['_observed_at'] = pd.to_datetime(raw.date, format='mixed', errors='raise', utc=True)
    raw = resolve_versions(raw)
    areas = pd.to_numeric(raw.size_ha, errors='coerce').to_numpy(dtype=float, na_value=np.nan)
    initial = raw.loc[np.isfinite(areas) & (areas >= 0)].sort_values(['fire_id', '_observed_at'])
    initial = initial.drop_duplicates('fire_id').set_index('fire_id').reindex(records.fire_id)
    if (initial._observed_at.isna().any()
            or not pd.to_numeric(initial.size_ha, errors='coerce').lt(config.LARGE_FIRE_THRESHOLD_HA).all()):
        raise ValueError('Growth markers must match first-known-small source versions')
    if not np.array_equal(initial._observed_at.dt.strftime('%Y-%m-%d'), records.date.dt.strftime('%Y-%m-%d')):
        raise ValueError('Processed growth dates differ from the first-known-small source versions')
    for name in ('latitude', 'longitude'):
        if not np.allclose(pd.to_numeric(initial[name]), records[name].to_numpy(dtype=float), rtol=0, atol=1e-7):
            raise ValueError(f'Processed growth points differ from their source versions: {name}')
    status = pd.to_datetime(initial[status_column], format='mixed', errors='coerce', utc=True)
    if status.isna().any():
        raise ValueError('First-small status dates must be available; no date fallback is allowed')
    return status.dt.tz_localize(None).dt.normalize().to_numpy()


def ranking_events(full_probability_path, cohort_path, fire_path=None, boundary_path=None, raw_path=None):
    """Score eligible small-to-large incidents strictly on first-small status dates."""
    fire_path = (Path(fire_path) if fire_path is not None else
                 config.PROCESSED_DATA_DIR / 'fire' / config.FIRE_EVENT_SOURCE['output_filename'])
    records = pd.read_csv(fire_path, dtype={'fire_id': 'string'})
    if set(config.FIRE_EVENT_COLUMNS) - set(records.columns):
        raise ValueError('Ranking events require the processed CIFFC event fields')
    if (records.fire_id.isna().any() or records.duplicated(['fire_id', 'is_large']).any()
            or not records[['is_large', 'became_large']].isin([0, 1]).all().all()):
        raise ValueError('CIFFC ranking records require unique incident stages and complete binary labels')
    records['date'] = pd.to_datetime(records.date, format='%Y-%m-%d', errors='raise')
    known_large_ids = set(records.loc[records.is_large.eq(1), 'fire_id'])
    records = records.loc[records.is_large.eq(0) & records.became_large.eq(1)].copy()
    records['observation_date'] = records.date
    records['date'] = first_small_status_dates(records, raw_path)
    with xr.open_dataset(full_probability_path) as grid, xr.open_dataset(cohort_path) as cohort:
        dates = grid.indexes['time']
        cells = grid.indexes['cell']
        latitude = records.latitude.to_numpy(dtype=float)
        longitude = records.longitude.to_numpy(dtype=float)
        valid = (np.isfinite(latitude) & np.isfinite(longitude)
                 & (np.abs(latitude) <= 90) & (np.abs(longitude) <= 180))
        containing_cells = np.full(len(records), -1, dtype=np.int64)
        containing_cells[valid] = cell_ids(latitude[valid], longitude[valid])
        boundary = load_boundary(boundary_path)
        inside = np.zeros(len(records), dtype=bool)
        inside[valid] = shapely.intersects_xy(boundary, longitude[valid], latitude[valid])
        records['cell'] = containing_cells
        cohort_keys = pd.MultiIndex.from_arrays([cohort.time.values, cohort.cell.values])
        growth_keys = pd.MultiIndex.from_arrays([records.observation_date, records.cell])
        positions = cohort_keys.get_indexer(growth_keys)
        cohort_eligible = inside & np.isin(containing_cells, cells) & (positions >= 0)
        if not (cohort[config.FIRE_EVENT_COLUMNS[-1]].values[positions[cohort_eligible]] == 1).all():
            raise ValueError('Growth markers must correspond to positive first-small cohort observations')
        eligible = cohort_eligible & records.date.isin(dates)
        events = records.loc[eligible].copy().sort_values(['date', 'fire_id'])
        events['event_type'] = 'small_grew_large'
        if events.fire_id.duplicated().any():
            raise ValueError('Ranking plot must not count an incident twice')
        values = grid[PROBABILITY].values
        events['probability'] = values[dates.get_indexer(events.date), cells.get_indexer(events.cell)]
        summary = {'processed_growth_incidents': len(records), 'eligible_first_small_cohort_incidents': int(cohort_eligible.sum()),
                   'growth_markers': len(events), 'unique_incident_markers': len(events),
                   'status_date_differs_from_observation_date': int(events.date.ne(events.observation_date).sum()),
                   'excluded_unavailable_status_date': int((cohort_eligible & ~records.date.isin(dates)).sum()),
                   'growth_without_in_window_large_row': int((~events.fire_id.isin(known_large_ids)).sum())}
    LOGGER.info('CIFFC ranking events: %s', json.dumps(summary))
    return events.reset_index(drop=True), summary


def export_ranking_plots(full_probability_path, cohort_path, output_dir, fire_path=None, boundary_path=None, raw_path=None,
                         model_name='baseline'):
    """Plot full-grid daily maximum, median, 75th percentile and first-status growth markers."""
    from matplotlib import dates as mdates
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.ticker import FuncFormatter, LogLocator, NullFormatter

    output_dir = Path(output_dir)
    if not model_name or Path(model_name).name != model_name:
        raise ValueError('Ranking model names must be single filename components')
    if any(output_dir.resolve().is_relative_to(path.resolve()) for path in
           (config.RAW_DATA_DIR, config.PROCESSED_DATA_DIR, config.DATA_DIR / 'clean', config.DATA_DIR / 'inputs')):
        raise ValueError('Ranking plots must be separate from source data')
    events, summary = ranking_events(full_probability_path, cohort_path, fire_path, boundary_path, raw_path)
    with xr.open_dataset(full_probability_path) as grid:
        dates = pd.DatetimeIndex(grid.time.values)
        probabilities = grid[PROBABILITY].values
        daily_max = probabilities.max(axis=1)
        daily_median = np.median(probabilities, axis=1)
        daily_percentile_75 = np.percentile(probabilities, 75, axis=1)
    if not np.isfinite(daily_max).all() or ((daily_max < 0) | (daily_max > 1)).any():
        raise ValueError('Ranking plots require finite probabilities in [0, 1]')
    positive = np.r_[daily_max[daily_max > 0], daily_median[daily_median > 0],
                     daily_percentile_75[daily_percentile_75 > 0],
                     events.loc[events.probability > 0, 'probability']]
    # Share limits across CIFFC seasons while showing the conditional-score range.
    lower = float(10 ** np.floor(np.log10(positive.min()))) if len(positive) else 1e-7
    output_dir.mkdir(parents=True, exist_ok=True)
    outputs = []
    season_year = dates.year - (dates.month < 9)
    for year in np.unique(season_year):
        start = pd.Timestamp(year=int(year), month=9, day=1)
        end = start + pd.DateOffset(years=1) - pd.Timedelta(days=1)
        calendar = pd.date_range(start, end, freq=config.TARGET_FREQUENCY)
        mask = season_year == year
        maxima = pd.Series(daily_max[mask], index=dates[mask]).reindex(calendar)
        medians = pd.Series(daily_median[mask], index=dates[mask]).reindex(calendar)
        percentiles_75 = pd.Series(daily_percentile_75[mask], index=dates[mask]).reindex(calendar)
        current = events.loc[events.date.between(start, end)]
        figure = Figure(figsize=(14, 5.5), layout='constrained')
        FigureCanvasAgg(figure)
        axis = figure.subplots()
        axis.plot(calendar, maxima, linewidth=1.5, color='tab:blue',
                  label='Daily maximum conditional probability (all cells)')
        axis.plot(calendar, medians, linestyle='--', linewidth=1.5, color='tab:green',
                  label='Daily median conditional probability (all cells)')
        axis.plot(calendar, percentiles_75, linestyle='--', linewidth=1.5, color='tab:purple',
                  label='Daily 75th-percentile conditional probability (all cells)')
        axis.scatter(current.date, current.probability, s=22, alpha=.7, color='tab:red', marker='o',
                     edgecolors='none', zorder=3,
                     label=f'Small fires that grew large (first status date); n={len(current):,}')
        axis.set(xlim=(start, end), xlabel='First-small status date',
                 ylabel='Conditional growth probability (log scale)',
                 title=f'CIFFC {model_name}: {start:%Y-%m-%d} to {end:%Y-%m-%d}')
        axis.set_yscale('log', nonpositive='mask')
        axis.set_ylim(lower, 1.)
        axis.yaxis.set_major_locator(LogLocator(base=10, numticks=12))
        axis.yaxis.set_major_formatter(FuncFormatter(
            lambda value, _: np.format_float_positional(value * 100, precision=6, fractional=False, trim='-') + '%'))
        axis.yaxis.set_minor_formatter(NullFormatter())
        axis.xaxis.set_major_locator(mdates.MonthLocator())
        axis.xaxis.set_major_formatter(mdates.DateFormatter('%b'))
        axis.grid(alpha=.2)
        axis.legend(loc='best', fontsize=8)
        figure.supxlabel(
            f'{int(mask.sum()):,}/{len(calendar):,} predictor dates; gaps preserved. Each marker is one incident; overlaps possible.\n'
            'Dots use status_date of the first-known-small version and that day/cell score; no report/archive-date fallback.\n'
            'Growth can be recorded in a later season or beyond the export cutoff; model fitting retains its original archive-date cohort.',
            fontsize=8)
        path = output_dir / f'{model_name}_ranking_{year}_{year + 1}.png'
        temporary = path.with_suffix('.partial.png')
        try:
            figure.savefig(temporary, dpi=160, format='png')
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
            figure.clear()
        outputs.append(path)
    LOGGER.info('Saved %s CIFFC %s ranking plots; %s unique incident markers', len(outputs), model_name, summary['unique_incident_markers'])
    return outputs
