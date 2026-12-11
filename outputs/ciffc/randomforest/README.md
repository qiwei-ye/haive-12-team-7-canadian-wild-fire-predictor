# CIFFC Random Forest

Run from the project root:

```powershell
.venv/Scripts/python.exe run_pipeline.py train --source ciffc --model randomforest
```

The model fits `became_large` on 17,467 first-small training cell-days using
the eight selected raw predictors in `data/inputs/ciffc/merged.nc`. Numerical
features are unbinned; nominal land cover uses training-fitted one-hot encoding.
No WoE, class weighting, imputation or calibration is applied. Validation (4,179
cell-days) and test (4,746) remain excluded from fitting and tuning.

Processed events, clean/input dates, evaluation and ranking markers all use
`status_date` of the first-known-small source version. `record_start` still orders
source versions and determines retrospective growth; status timestamps can be
revised or out of order. No report/archive-date fallback supplies event dates.

The grid is `max_depth=[3,5,8]`, `min_samples_leaf=[50,100,250]`, with five shuffled
stratified training folds and seed 42. Mean CV ROC-AUC selects one of nine
candidates. Fixed settings: 300 trees, bootstrap fraction 0.8, `max_features=3`
encoded columns, and criterion `log_loss`. Full-training selection is fixed
before CV; folds do not repeat selection or hold out complete seasons.

Selected parameters: `{"max_depth": 8, "min_samples_leaf": 50}`. Mean training-CV ROC-AUC: 0.797091.

| Partition | Cell-days | Growth-positive | ROC-AUC | Log loss | Brier score |
| --- | ---: | ---: | ---: | ---: | ---: |
| training | 17,467 | 1,240 | 0.834812 | 0.218582 | 0.060400 |
| validation | 4,179 | 280 | 0.814055 | 0.213786 | 0.058023 |
| test | 4,746 | 299 | 0.817308 | 0.201961 | 0.054298 |

| File | Contents |
| --- | --- |
| `randomforest_model.joblib` | Final raw-input model with training-fitted nominal encoder. |
| `randomforest_cv_results.csv` | All nine candidates, fold AUCs, means/stds, ranks and selected parameters. |
| `randomforest_feature_importances.csv` | Impurity importance, summing nominal dummy columns to original predictors. |
| `randomforest_performance.csv`, `randomforest_performance.png` | Partition ROC-AUC, log loss and Brier score; ROC curves. Training predictions are in-sample. |
| `randomforest_probabilities.nc` | `became_large_probability(observation)` on 26,392 first-small cell-days, matching status-date coordinates and partitions. |
| `randomforest_probabilities_full.nc` | Same training-fitted model on all 2,187 historical predictor dates and 2,168 cells; no additional fit. |
| `randomforest_shap.csv`, `randomforest_shap.png` | Interventional positive-class probability TreeSHAP on 5,000 training observations and 100 background rows, with seed 42 and additivity checks. Dummy contributions are summed before absolute importance. |
| `randomforest_ranking_YYYY_YYYY.png` | Six September-August log-scale plots: daily maximum (solid), median and 75th percentile (dashed), and first-small status-date growth markers. |

Ranking markers use the same status-date cell-days as the model cohort. There
are 2,062 incident markers; overlapping fires are possible. Standalone large fires
are excluded. Forty-four markers have a selected large observation outside the
status-date export window. The four omitted predictor dates remain gaps.

Full-grid scores are conditional growth probabilities **if a first-small fire
were observed there**, not fire occurrence probabilities. No full-grid AUC is
reported. Cohort/full-grid probabilities agree within floating-point precision.
Zero means no later large observation was recorded in the archive, not verified
absence of future growth. Existing centered temperature filling remains in use.

SHAP uses the probability scale shared by the baseline and XGBoost. The explainer's
copied thresholds preserve sklearn's float32 input split decisions; the fitted
forest, inputs and probabilities are unchanged by this precision adjustment.
