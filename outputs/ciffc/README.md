# CIFFC predictor preparation and models

Run from the project root:

```powershell
.venv/Scripts/python.exe -m src.baseline --source ciffc
.venv/Scripts/python.exe -m src.variable_selection --source ciffc
```

Both commands use the eligible CIFFC small-fire cohort and `became_large` target
from `data/clean/ciffc/merged.nc`. Only training observations determine bins,
category discovery, WoE, IV, correlations and selection. Validation and test
values are copied to selected inputs without participating in fitting.
Definitions, numerical bin count, categorical predictors, seed and correlation
cutoff come from `src/config.py`; the CWFIS preparation rules are reused.

Processed events, cleaned rows, selected inputs, model evaluation and ranking
markers all use `status_date` from the first-known-small source version.
Archive `record_start` still determines source-version order and retrospective
growth. Predictor joins and chronological partitions follow the status date.
Rebuild the cohort before the two preparation commands with:

```powershell
.venv/Scripts/python.exe run_pipeline.py preprocess --only fire
.venv/Scripts/python.exe run_pipeline.py merge --source ciffc
```

| File | Contents |
| --- | --- |
| `binning.csv` | Five OptBinning intervals for each numerical predictor, one bin per observed training land-cover category, counts, growth rates, empirical WoE, IV, units and training metadata. Missing values, if present, receive a separate bin. |
| `variable_selection.csv` | Descending training IV, retained/dropped decision, blocking retained predictor and correlation, full raw-training numerical Pearson correlation matrix, and fitting metadata. |

WoE is `ln(non-event distribution / event distribution)`, where an event means
the small-fire cell-day has `became_large=1`. No smoothing or artificial counts
are added. A populated category with zero events or zero non-events has infinite
WoE and IV; `woe_status` documents these cases. Categories are never merged.

Greedy selection rejects a numerical predictor when its absolute correlation
with an earlier retained numerical predictor exceeds the configured cutoff.
Nominal land cover is exempt from Pearson filtering, and its correlation entries
are blank. IV ties preserve the binning report's predictor order. Dropped
predictors cannot exclude later candidates.

Selected raw predictors are exported under `data/inputs/ciffc/`, keeping the
cleaned sparse CSV and observation-based NetCDF layout. No WoE transformation,
additional imputation, target modification or row filtering is performed here.
`--source` defaults to CWFIS when omitted; these two commands prepare predictors.

Fit the conditional-growth baseline or raw-input tree ensembles with:

```powershell
.venv/Scripts/python.exe run_pipeline.py train --source ciffc --model baseline
.venv/Scripts/python.exe run_pipeline.py train --source ciffc --model randomforest
.venv/Scripts/python.exe run_pipeline.py train --source ciffc --model xgboost
```

The equivalent model command is `python -m src.baseline --fit --source ciffc`.
Model outputs and their definitions are documented in [baseline/README.md](baseline/README.md).
Random Forest outputs are documented in [randomforest/README.md](randomforest/README.md).
XGBoost outputs are documented in [xgboost/README.md](xgboost/README.md).
Both ensembles use selected raw predictors with training-fitted one-hot land cover,
without reading the binning/WoE reports. Their source-specific search settings
are in config. `train --source ciffc` fits all three models; `--model challengers`
fits just the two ensembles.
The CIFFC baseline fit uses configured 0.5 smoothing counts per class within each fixed
training bin to obtain finite model WoE. The empirical WoE and IV in this folder
remain unchanged; exact model encoding is saved separately in `baseline/baseline_woe.csv`.
