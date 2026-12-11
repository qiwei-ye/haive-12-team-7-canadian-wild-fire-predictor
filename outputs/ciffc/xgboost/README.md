# CIFFC XGBoost

Run from the project root:

```powershell
.venv/Scripts/python.exe run_pipeline.py train --source ciffc --model xgboost
```

The model fits `became_large` on 17,467 first-small training cell-days using
the eight selected raw predictors in `data/inputs/ciffc/merged.nc`. Numerical
features are unbinned; nominal land cover uses fold-fitted one-hot encoding.
No WoE, class weighting, imputation or calibration is applied. Validation (4,179
cell-days) and test (4,746) are excluded from fitting, tuning and early stopping.

Processed events, clean/input dates, model evaluation and ranking markers all
use `status_date` of the first-known-small source version. `record_start` still
orders source versions and determines retrospective growth. Status timestamps
can be revised or out of order; they do not independently establish physical
growth timing. No report/archive-date fallback supplies event dates.

The source-specific grid is `max_depth=[2,3,4]`, `min_child_weight=[5,10]` and
`reg_lambda=[10,50,100]`: 18 candidates, five shuffled stratified training folds,
seed 42. Fixed settings: `objective=binary:logistic`, `eval_metric=logloss`,
learning rate 0.03, subsample 0.8, column sampling 0.8, `tree_method=hist`,
3,000-round cap and early-stopping patience 100.

Each outer training fold reserves 20% of its rows for early stopping; encoding
learns only from the remaining fitting rows. The outer scoring fold and dated
held-out partitions are not used for stopping. Mean outer-fold log loss selects
the candidate; AUC is also recorded. The median of its five best round counts,
rounded up, supplies the final rounds. The final model and encoder refit all
training rows without early stopping. Full-training variable selection stays
fixed before CV; folds do not independently repeat selection or hold out seasons.

Selected parameters: `{"max_depth": 4, "min_child_weight": 5, "reg_lambda": 10}`; boosting rounds: 688.
Mean training-CV log loss: 0.208551; ROC-AUC: 0.820860.

| Partition | Cell-days | Growth-positive | ROC-AUC | Log loss | Brier score |
| --- | ---: | ---: | ---: | ---: | ---: |
| training | 17,467 | 1,240 | 0.898155 | 0.177546 | 0.051036 |
| validation | 4,179 | 280 | 0.836653 | 0.196469 | 0.055258 |
| test | 4,746 | 299 | 0.832183 | 0.188317 | 0.051961 |

| File | Contents |
| --- | --- |
| `xgboost_model.joblib` | Final raw-input model and training-fitted nominal encoder. |
| `xgboost_cv_results.csv` | All 18 candidates, fold log losses/AUCs/best rounds, means/stds, ranks and selected parameters. |
| `xgboost_feature_importances.csv` | Normalized gain, summing nominal dummy columns to original predictors. |
| `xgboost_performance.csv`, `xgboost_performance.png` | Partition ROC-AUC, log loss and Brier score plus ROC curves; training is in-sample. |
| `xgboost_probabilities.nc` | `became_large_probability(observation)` on 26,392 first-small cell-days, with matching status-date coordinates and partitions. |
| `xgboost_probabilities_full.nc` | Same training-fitted model applied to all 2,187 historical predictor dates and 2,168 cells, with no additional fit. |
| `xgboost_shap.csv`, `xgboost_shap.png` | Interventional positive-class probability TreeSHAP on 5,000 training observations and 100 background rows, with seed 42 and additivity checks. Nominal dummy contributions are summed before absolute importance. |
| `xgboost_ranking_YYYY_YYYY.png` | Six September-August log-scale plots: daily maximum (solid), median and 75th percentile (dashed), and first-small status-date growth markers. |

All 2,062 growth-incident markers use the same status-date cell-days as the
modelling cohort. Standalone large fires are excluded; overlapping markers are
possible. Forty-four markers have their selected large observation outside the
status-date export window. The four omitted predictor dates remain gaps.

Full-grid probabilities are conditional growth scores **if a first-small fire
were observed there**, not fire occurrence probabilities. No full-grid AUC is
reported. Cohort/full-grid predictions agree within floating-point precision.
Zero means no later large observation in the supplied archive, not verified
absence of future growth. Existing centered temperature filling remains in use.
