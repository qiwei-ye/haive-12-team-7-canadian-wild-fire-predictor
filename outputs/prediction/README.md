# Future CIFFC XGBoost predictions

Run `.venv/Scripts/python.exe -B run_pipeline.py predict` after preparing
`data/prediction/ciffc.nc`. `src/model_prediction.py` loads
`outputs/ciffc/xgboost/xgboost_model.joblib` and applies its fitted encoding and
688-tree classifier unchanged. There is no fitting, calibration, or threshold.

`xgboost_prediction.nc` stores `became_large_probability(time, cell)` for
2026-09-01 to 2027-08-31 on the common 2,168-cell Canadian EPSG:4326 grid, with
`partition(time)="forecasting"`. It contains no predictors or targets. The model
file's SHA-256 digest and source paths are recorded in attributes.

The probability describes later growth to at least 1,000 ha **conditional on a
first-small fire observation in that cell-day**. It does not predict whether a
fire occurs. This applies the historical CIFFC model to CanESM5-based predictors.

Only rows with all selected predictors available are scored. The 32 cells lacking
CanESM5 values retain missing probabilities on every day: 11,680 missing and
779,640 scored cell-days. No cells or dates are removed, and no values are filled.

`xgboost_prediction.png` plots each day's minimum, 25th percentile, median,
75th percentile, 90th percentile, and maximum across its 2,136 scored cells, on
a log probability axis. Shading shows the interquartile range. Missing cells are
excluded from these summaries; there are no observed future-event markers.
