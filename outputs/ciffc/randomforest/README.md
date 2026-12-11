# CIFFC Random Forest

Run from the project root:

```powershell
.venv/Scripts/python.exe run_pipeline.py train --source ciffc --model randomforest
```

The equivalent module command is `python -m src.randomforest --fit --source ciffc`.
Paths, seed and model settings use `src/config.py`. The CWFIS grid and fitted
outputs remain separate.

The model fits `became_large` on the 17,437 first-small training cell-days using
eight selected raw predictors from `data/inputs/ciffc/merged.nc`. Numerical values
remain unbinned; nominal land cover uses one-hot encoding fitted within each CV
fold. No WoE, imputation, class weighting or calibration is applied. The 4,207
validation and 4,663 test observations do not enter tuning or fitting.

The configured search is `max_depth=[3,5,8]` and
`min_samples_leaf=[50,100,250]`: nine candidates, five shuffled stratified folds,
and seed 42. Mean training-CV ROC-AUC selects the candidate, then all training
observations refit the forest. Fixed settings are 300 trees, bootstrap sampling
with replacement at fraction 0.8, `max_features=3` encoded columns, and split
criterion `log_loss`. Full-training variable selection is fixed before CV;
the folds do not independently repeat selection or hold out fire seasons.

The selected fit has `max_depth=8` and `min_samples_leaf=50`, with mean
training-CV ROC-AUC 0.795508. Final ROC-AUC is 0.835977 / 0.819168 / 0.838255
for training / validation / test. Corresponding log losses are
0.219050 / 0.218233 / 0.199172; Brier scores are 0.060502 / 0.059703 / 0.053870.

| File | Contents |
| --- | --- |
| `randomforest_model.joblib` | Fitted raw-input pipeline, including training-fitted nominal encoding. |
| `randomforest_cv_results.csv` | All nine candidates, five fold ROC-AUCs, mean/std, ranks and selected configuration. |
| `randomforest_feature_importances.csv` | Impurity-based importance, with nominal dummy columns summed to each original predictor. |
| `randomforest_performance.csv`, `randomforest_performance.png` | ROC-AUC, log loss and Brier score plus ROC curves by partition; training predictions are in-sample. |
| `randomforest_probabilities.nc` | `became_large_probability(observation)` on the 26,307 first-small cohort cell-days, with matching coordinates and partition. |
| `randomforest_probabilities_full.nc` | The same fitted forest applied to 2,187 historical dates and 2,168 retained cells, using predictors from `data/clean/cwfis/merged.nc`. No additional rows are used to fit the model. |
| `randomforest_shap.csv`, `randomforest_shap.png` | Interventional probability TreeSHAP on the same 5,000 sampled training observations and 100 background observations as the CIFFC baseline. Nominal dummy contributions are summed before absolute importance is calculated. |
| `randomforest_ranking_YYYY_YYYY.png` | Six September-August log-probability plots: solid daily maximum, dashed daily median and 75th percentile over the full grid, with small-to-large incident markers strictly on first-small status dates. |

Full-grid values remain conditional growth scores if a first-small fire were
observed in that cell-day; they do not estimate the probability of fire
occurrence. Cohort/full-grid scores agree at matching cell-days. Performance is
evaluated only on the first-small cohort. The existing processed/clean/input
dates and fitting population remain anchored to `record_start`; ranking markers
use `status_date` from the first-known-small version and look up that day's
full-grid score. No report/archive-date fallback is used for plotting.
Standalone large fires are excluded. The same 2,061 incident markers and
predictor date/grid exclusions apply as in the CIFFC baseline plots.

The [SHAP 0.51 independent-tree implementation](https://github.com/shap/shap/blob/v0.51.0/shap/cext/tree_shap.h#L665)
stores split thresholds as float32.
The export floors only SHAP's threshold copy to the greatest representable
float32 value not exceeding each original threshold. This preserves the
forest's float32-input branching decisions without altering the saved model or
probabilities. The export checks both background probability and reconstructed
predictions; reconstruction error is documented in the SHAP CSV.

Growth targets use the retrospective archive outcome. Zero means no later large
observation is recorded in the available archive, rather than a verified lifetime
outcome. Existing centered temperature filling and other data limitations remain.
