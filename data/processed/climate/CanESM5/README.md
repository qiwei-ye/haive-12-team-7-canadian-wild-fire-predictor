# Processed CanESM5 predictors

**Processing:** Daily NetCDF inputs from `data/raw/climate/CanESM5_<variable>/`
are combined by variable and restricted to the configured forecast processing
window, 2026-08-01 to 2027-08-31.
Coordinates and calendars are standardized, Canadian source centres are averaged
onto the common grid, temperatures are converted from Kelvin to Celsius, and
precipitation flux is converted to mm day-1. Missing values remain NaN.

**Data:** [forecasting/](forecasting/README.md) contains `hurs.nc`, `pr.nc`,
`sfcWind.nc`, and `tas.nc`, each with 396 daily dates from 2026-08-01 to 2027-08-31
and 2,168 cells. These are SSP585 model projections for member `r1i1p1f1`;
scenario and member are recorded in file attributes.

CanESM5 is the only future climate source. August 2026 supplies lookback data for
rolling predictors; the prediction window remains 2026-09-01 to 2027-08-31 and is
recorded separately in file attributes. Unsupported source values and target cells
remain missing. Calendar conversion preserves date labels without interpolating
unavailable days.
