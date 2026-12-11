# Selected CIFFC inputs

Created by:

```powershell
.venv/Scripts/python.exe -m src.variable_selection --source ciffc
```

This directory mirrors `data/clean/ciffc/`, retaining only predictors selected
from training IV and raw-training correlations. Selection decisions and the
correlation matrix are in `outputs/ciffc/variable_selection.csv`; training bins,
WoE and IV are documented in `outputs/ciffc/binning.csv`.

- `training/`, `validation/`, `test/`: the same daily CSV filenames and cell-day
  rows as the cleaned cohort, with selected raw predictor columns.
- `merged.nc`: the same `observation` dimension, time/cell/latitude/longitude
  coordinates, `partition(observation)` and binary `became_large` target.
- `merge_summary.json`: original coverage, units, target definitions, exclusions
  and partition counts, plus selected/dropped predictors and selection metadata.

The date/time coordinates use the first-known-small version's `status_date`,
matching processed events, cleaned rows and ranking markers.

All dates, target labels, categories, predictor values and missing values are
preserved. Days without eligible small-fire observations remain absent. No bins
or WoE replace the raw predictors. The target is a retrospective growth outcome
and is excluded from the predictors used for selection.

Existing model fitting interfaces still default to the separate CWFIS dataset.
