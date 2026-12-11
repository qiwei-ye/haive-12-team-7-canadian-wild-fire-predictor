# Prediction inputs

Build with `.venv/Scripts/python.exe -B run_pipeline.py prediction`.
`src/data_prediction.py` reuses the selected predictors and variable types from
`data/inputs/ciffc/merged.nc`, configured dates/units, and the existing rolling
weather calculations. No binning, selection, model fitting, or scoring is run.

`ciffc.nc` contains all 2,168 retained Canadian 1° latitude by 1° longitude cells
for every day from 2026-09-01 to 2027-08-31: 791,320 observations. It follows the
CIFFC input NetCDF layout: `observation`, `time(observation)`, `cell(observation)`,
`lat(observation)`, `lon(observation)`, predictors per observation, and
`partition(observation)="forecasting"`. There is no target. Coordinates use
EPSG:4326 and -180 to 180 longitudes; rows are ordered by date then cell.

| Predictor | Source | Unit |
| --- | --- | --- |
| `MIN_ELEV`, `MAX_ELEV` | Processed National Ecological Framework elevation attributes | m |
| `landcover` | Processed 2020 Land Cover of Canada category | category code |
| `hurs` | CanESM5 SSP585, member `r1i1p1f1` | % |
| `pr` | Same CanESM5 projection | mm day-1 |
| `sfcWind` | Same CanESM5 projection | m s-1 |
| `tas` | Same CanESM5 projection | degC |
| `30_day_pr` | Sum of projected `pr` for the current day and preceding 29 days | mm |

Rolling features use processed August 2026 lookback values before restricting
output dates. Original predictor values and categorical codes are preserved;
no WoE transform or imputation is applied. The 32 cells without CanESM5 values
remain present, with missing climate predictors, including `30_day_pr`.
Full-grid CIFFC inputs describe conditional growth if a small fire were first
observed in that cell-day; they do not identify future fire occurrences.

Score these inputs with `.venv/Scripts/python.exe -B run_pipeline.py predict`.
The frozen CIFFC XGBoost model produces probability NetCDF and daily distribution
PNG files under [outputs/prediction/](../../outputs/prediction/README.md).
