# CIFFC small-fire growth cohort

Build from the project root:

```powershell
.venv/Scripts/python.exe run_pipeline.py merge --source ciffc
```

`src/data_merge_ciffc.py` reads `data/processed/fire/ciffc.csv`, retains only
`is_large=0` first-known-small observations, and assigns each point to its actual
containing 1-degree grid cell. Points outside Canada or the retained grid are
excluded, without relocation. The existing chronological training, validation
and test dates and four omitted predictor dates are preserved.

Each row represents one date and cell containing at least one eligible small
fire. `became_large=1` if any of those fires is later recorded at or above the
configured large-fire threshold; otherwise it is 0. The target is copied from
the processed retrospective outcomes and aggregated by maximum. An unrelated
already-large fire in the same cell-day does not create a growth-positive label.
Zero means no later large observation in the available archive, rather than a
verified lifetime outcome. No additional censoring or size assumptions are applied.

Dates are the first-known-small version's `status_date`, reduced to YYYY-MM-DD.
Predictor joins and chronological partition membership use that same date,
without report-date or archive-date substitution.

Predictors are joined by exact date and cell from `data/clean/cwfis/merged.nc`:
elevation (`MIN_ELEV`, `MAX_ELEV`, `MEAN_ELEV`, `ELEVDIFF`), categorical 2020
`landcover`, historical climate (`hurs`, `pr`, `sfcWind`, `tas`), `30_day_pr`,
and `7_day_min_avg_tas`. Names, units, categories and missing values are preserved.
The two fire-area history features and `is_large_fire` are excluded. Coordinates
`lat` and `lon` are common grid centres, rather than incident point coordinates.
Existing centered temperature filling and weather-window definitions are reused;
they are not recalculated or changed here.

- `training/`, `validation/`, `test/`: `YYYY-MM-DD.csv` files for dates with
  eligible rows, sorted by cell. Dates with no eligible small fires have no CSV.
- `merged.nc`: all CSV rows, sorted by date and cell, on the single `observation`
  dimension. Coordinates are `time(observation)`, `cell(observation)`, `lat` and
  `lon`; `partition(observation)` identifies each row's chronological split.
  Absent cell-days are omitted, without filling a time-by-cell Cartesian grid.
- `merge_summary.json`: source paths, columns, units, definitions, exclusions,
  aggregation, missing-value counts and partition counts.

This is a conditional growth dataset, separate from the full-grid CWFIS cohort.
To fit training-only binning and variable selection and export raw selected
predictors under `data/inputs/ciffc/`, run:

```powershell
.venv/Scripts/python.exe -m src.baseline --source ciffc
.venv/Scripts/python.exe -m src.variable_selection --source ciffc
```

The merge command prepares cleaned data only; these separate preparation stages
do not alter it. Model fitting still defaults to CWFIS. Counts and exact date
coverage are documented in `merge_summary.json`.
