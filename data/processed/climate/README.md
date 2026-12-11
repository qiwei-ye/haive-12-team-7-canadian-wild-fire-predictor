# Processed climate predictors

**Processing:** `src/data_climate.py` normalizes coordinates and longitudes,
averages valid Canadian source centres within each common grid cell, converts
units, and aggregates to daily values. Missing values remain NaN except for the
historical `tas` fill described below. Source definitions and windows come from
[configuration](../../../src/config.py) and the raw source READMEs.

**Data:** All files share the [common 2,168-cell grid](../README.md). ORRC and
CanESM5 store one variable per NetCDF with dimensions `(time, cell)`.

| Source | Folder | Inclusive time coverage | Days |
| --- | --- | --- | --- |
| [CanESM5](CanESM5/README.md) | `forecasting/` | 2026-08-01 to 2027-08-31 | 396 |
| [ORRC](ORRC/README.md) | `history/` | 2020-08-01 to 2020-08-31 | 31 |
| [ORRC](ORRC/README.md) | `training_validation/` | 2020-09-01 to 2025-08-31 | 1,826 |
| [ORRC](ORRC/README.md) | `testing/` | 2025-09-01 to 2026-08-31 | 365 |

| Variable | Definition | Unit |
| --- | --- | --- |
| `hurs` | Near-surface relative humidity. | % |
| `pr` | Daily precipitation amount. | mm day-1 |
| `sfcWind` | Near-surface wind speed. | m s-1 |
| `tas` | Near-surface air temperature. | degC |

Historical and forecast sources remain separate. No random training/validation
split is performed here. Processed time coordinates
retain dates excluded later from clean tables. Historical ORRC `tas` uses a
same-cell centered `[t-3, t+3]` mean to fill missing values before saving splits.
Other missing climate values remain NaN; observed temperatures are unchanged.
The August 2020 history supplies lookback windows for the first clean dates.
CanESM5 is the only future climate source; its August 2026 data support rolling
features for the prediction window, 2026-09-01 to 2027-08-31. These lookback dates
do not add modelling rows or change partition boundaries.
