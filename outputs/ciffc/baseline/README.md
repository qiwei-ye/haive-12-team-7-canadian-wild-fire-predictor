# CIFFC conditional-growth baseline

Run from the project root:

```powershell
.venv/Scripts/python.exe run_pipeline.py train --source ciffc --model baseline
```

The model uses `became_large` on first-known-small cell-days. Dates in processed
events, cleaned CSV/NetCDF, selected inputs, model evaluation and ranking markers
all use `status_date` from that selected source version, formatted YYYY-MM-DD.
Archive `record_start` still orders versions and determines retrospective growth.
Status timestamps can be revised or out of order; they do not independently
establish when physical growth occurred. No report/archive-date fallback is used.

Selected predictors: `landcover`, `tas`, `MIN_ELEV`, `hurs`, `MAX_ELEV`, `30_day_pr`, `sfcWind`, `pr`.

Only training observations fit bins, model WoE, selection and coefficients.
L2 logistic regression uses five shuffled stratified folds with configured seed 42
and C values 10^-5 through 10^5, selected by mean CV ROC-AUC. Full-training
binning/selection are fixed before CV; those stages are not refitted in each fold.
The configured 0.5 pseudo-count per class per populated bin provides finite model
WoE without merging rare categories. Empirical binning WoE and IV remain unsmoothed;
land cover can therefore retain infinite empirical IV. `baseline_woe.csv` records
both empirical and model WoE. Unseen categories or undefined WoE raise an error.

Selected C: 10000; mean training-CV ROC-AUC: 0.802785.

| Partition | Cell-days | Growth-positive | ROC-AUC | Log loss | Brier score |
| --- | ---: | ---: | ---: | ---: | ---: |
| training | 17,467 | 1,240 | 0.804384 | 0.214402 | 0.059742 |
| validation | 4,179 | 280 | 0.810679 | 0.204810 | 0.056661 |
| test | 4,746 | 299 | 0.800012 | 0.199045 | 0.054124 |

| File | Contents |
| --- | --- |
| `baseline_coefficients.csv` | Intercept, selected WoE coefficients, odds ratios, chosen C and CV metadata. |
| `baseline_woe.csv` | Fixed training bins, empirical/model WoE, counts and smoothing. |
| `baseline_performance.csv`, `baseline_performance.png` | Partition ROC-AUC, log loss and Brier score; ROC curves and CV scores. Training is in-sample; validation/test are held out. |
| `baseline_probabilities.nc` | `became_large_probability(observation)` for all 26,392 eligible first-small cell-days; matching status-date coordinates and partitions. |
| `baseline_probabilities_full.nc` | Same training-fitted model applied to all 2,187 predictor dates and 2,168 cells, without another fit. |
| `baseline_shap.csv`, `baseline_shap.png` | Interventional probability-scale SHAP with 5,000 training observations, 100 training background rows, seed 42, and additivity checks. |
| `baseline_ranking_YYYY_YYYY.png` | Six September-August log-scale plots with daily maximum (solid), median and 75th percentile (dashed), and first-small status-date markers for growth-positive incidents. |

Ranking markers use the same date, containing cell and score as the modelling
cohort. There are 2,062 incident markers (multiple fires in a cell-day can overlap);
standalone large fires are excluded. Forty-four markers have their selected large
observation outside the status-date export window. The four omitted predictor
dates remain gaps. Missing status timestamps or disagreement with processed dates
raise an error; no points or probabilities are moved to substitute dates.

Full-grid probabilities are conditional growth scores **if a first-small fire
were observed in that cell-day**, not fire occurrence probabilities. Outcomes
and evaluation are defined only for the eligible first-small cohort; no full-grid
AUC is reported. Zero means no later large observation in the supplied archive,
not verified absence of future growth. Existing centered temperature filling
uses surrounding days and can cross partition boundaries.
