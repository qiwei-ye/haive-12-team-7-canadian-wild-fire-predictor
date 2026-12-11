# CIFFC conditional-growth baseline

Run `.venv/Scripts/python.exe run_pipeline.py train --source ciffc --model baseline`
or `.venv/Scripts/python.exe -m src.baseline --fit --source ciffc` from the project root.
The source implementation is `src/baseline.py`; `src/baseline_ciffc.py` handles
full-grid scoring and incident ranking. Paths and model settings use `src/config.py`.

The target is `became_large`: at least one fire first observed small in this
cell-day is later recorded at or above 1,000 ha in the available archive. Each
eligible small-fire cell-day contributes once; multiple fires are aggregated by
maximum. Only the 17,437 training cell-days fit coefficients and choose C through
seeded five-fold stratified CV. The 4,207 validation and 4,663 test cell-days are
held out. Eight selected predictors are transformed using the existing training
bins; no fire-history features are included. CV retains the established fixed
full-training binning/selection, so it does not independently refit those stages
inside folds. Observations from one season or nearby cells can enter different CV folds.

The model encoding adds the configured 0.5 count to each class in every populated
bin, then computes `WoE = ln(smoothed non-event share / smoothed event share)`.
Denominators include the added counts across that predictor's bins. This keeps
rare pure land-cover categories finite without merging categories or changing
the empirical binning/IV reports. No validation/test counts enter this encoding.
Unseen categories or unavailable predictor WoE raise an error rather than receiving
invented values. `baseline_woe.csv` records exact model WoE, original empirical
WoE, empirical IV, training counts and smoothing; `woe_status` describes the model
encoding and `empirical_woe_status` preserves the original status.

| File | Contents |
| --- | --- |
| `baseline_coefficients.csv` | Intercept, eight WoE coefficients, odds ratios, chosen C and training/CV metadata. |
| `baseline_woe.csv` | Fixed bin boundaries/categories and the finite training-only model encoding. |
| `baseline_performance.csv` | Training, validation and test ROC-AUC, log loss and Brier score; selected C and complete CV grid scores. Evaluation uses only eligible first-small cell-days. |
| `baseline_performance.png` | ROC curves by partition, with training identified as in-sample. |
| `baseline_probabilities.nc` | `became_large_probability(observation)` for the 26,307 small-fire cell-days only, preserving the sparse input coordinates `time`, `cell`, `lat`, `lon` and `partition(observation)`. Dates/cells without eligible first-small observations are absent. |
| `baseline_probabilities_full.nc` | The same model applied to all 2,187 available dates and 2,168 retained cells: `became_large_probability(time, cell)` and `partition(time)`, with EPSG:4326 grid-centre coordinates. Predictors come from `data/clean/cwfis/merged.nc`; CWFIS fire targets are not read or used. |
| `baseline_shap.csv`, `baseline_shap.png` | Exact interventional SHAP importance on the probability scale, explaining 5,000 seeded training-cohort rows against 100 training background rows. |
| `baseline_ranking_YYYY_YYYY.png` | Six September-August log-probability plots; solid daily full-grid maximum, dashed daily full-grid median and 75th percentile, and small-to-large incident markers on first-small status dates. |

Both probability files use the same coefficients and encoding; matching cell-days
have identical scores. Full-grid scoring performs no extra fit and adds no
synthetic negative training examples. Its values are conditional growth scores
**if a first-small fire were observed there**, rather than the probability of a
fire occurring or reaching large size on that date. No full-grid AUC is
reported because outcomes are defined only for the first-small cohort.

Ranking dots represent individual small-to-large incidents with `became_large=1`,
not aggregated positive cell-days. Standalone large fires are excluded. Each
incident is plotted once, strictly on `status_date` from its first-known-small
source version. Reviewed source identity/version rules are applied before
identifying that version; its processed archive date and coordinates must match.
The first status date here means the status timestamp attached to that first
known small size, not the minimum of all later versions' potentially revised
status timestamps. Report dates and `record_start` never supply a plot-date fallback.

The full-grid probability is looked up at that status-date cell-day, using the
first-small observation's point-in-time containing cell. No existing probability
is simply moved to a different day. Of 2,062 growth incidents in the eligible
small-fire cohort, 2,061 have an available status-date score; 314 plotted dates
differ from their processed archive dates. Missing/invalid source status dates
stop plotting; unavailable predictor dates are excluded and reported, without
relocation or interpolation. `2025_AB_SWF-083-2025` is omitted because its first-small
status date is the excluded predictor day 2025-05-26. Five plotted incidents have their large-size
crossing after 2026-08-31. Coincident incident markers can overlap.

Growth may be recorded in a later season than its first-small status date.
These plots do not establish the physical threshold-crossing date. This plotting
change leaves processed/clean/input dates and model fitting on their existing
`record_start` cohort; the saved performance metrics retain that evaluation
population. The solid maximum, dashed median (green), and dashed 75th percentile
(purple) use all retained cells each day. Percentiles use linear interpolation.
All lines retain gaps for the four configured omitted predictor dates.
All six plots share logarithmic limits derived from their displayed scores.

Selected C is 10; mean training-CV ROC-AUC is 0.802239. Final ROC-AUC is
0.803469 / 0.812649 / 0.818491 for training / validation / test. Zero growth
labels mean no later large observation in the available archive; they do not
establish a verified lifetime outcome. Existing centered temperature filling
and retrospective outcome definitions remain as documented in the cleaned data.
