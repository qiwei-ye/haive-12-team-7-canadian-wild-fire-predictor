# Canadian wildfire predictor

## Introduction

This project constructs daily Canadian wildfire datasets and fits a weight-of-evidence logistic baseline, Random Forest, and XGBoost. It retains the original CWFIS large-fire occurrence models as retrospective comparisons and uses CIFFC conditional small-fire growth models for prediction without requiring future fire-history inputs or assumptions about future small-fire incidents. Outputs include probabilities, evaluation tables, SHAP summaries, ranking graphs, and frozen CIFFC Random Forest scores for September 2026 through August 2027. Random Forest is selected by validation recall under the seasonal daily flagging rule.

## Data and attribution

Raw inputs remain local under `data/raw/` and are ignored by Git. Restore the exact source snapshots before rebuilding preprocessing; the pipeline reports missing inputs and never downloads them. Processed data, clean tables, selected inputs, and model outputs are versioned. The consolidated clean/input NetCDF files use Git LFS.

| Source and access | Local series/files | Native frequency, coverage, and role |
| --- | --- | --- |
| Ouranos, [ORRC v1.0 reconstruction](https://doi.org/10.5281/zenodo.21381480), [THREDDS catalog](https://pavics.ouranos.ca/twitcher/ows/proxy/thredds/catalog/birdhouse/ouranos/ORRC/catalog.html) | `climate/ORRC v1.0_<variable>/*2019-2022.nc` and `*20230101-20260926.nc`, for `hurs`, `pr`, `sfcWind`, `tas` | Daily reconstructed weather, 2019-01-01 to 2026-09-26; 0.09° rotated grid. Historical climate predictors. |
| NASA, [NEX-GDDP-CMIP6 v2.0 CanESM5](https://ds.nccs.nasa.gov/thredds/catalog/AMES/NEX/GDDP-CMIP6/CanESM5/ssp585/r1i1p1f1/catalog.html) | `climate/CanESM5_<variable>/<variable>_day_CanESM5_ssp585_r1i1p1f1_gn_<year>_v2.0.nc`, 2026–2028 | Daily bias-corrected, downscaled projections at 0.25°; SSP5-8.5, member `r1i1p1f1`. Simulated future predictors; CanESM5 is the only future climate source. |
| CIFFC and Natural Resources Canada, [national fire Data Integration Project](https://cwfis.cfs.nrcan.gc.ca/downloads/activefires/activefires_metadata_NAP_ISO_19115_2003_EN.pdf), [GeoServer WFS](https://geoserver.cwfif.nrcan.gc.ca/geoserver/wfs), layer `public:cwfif_national_reportedfires` | `fire/CIFFC/ciffc_timeseries_2020_2026.csv` | 188,045 report versions for 41,511 source fire IDs; `record_start` coverage 2020-04-09 to 2026-12-03. Irregular operational reports, with separate report, status, and version-validity timestamps. |
| NRCan Canadian Forest Service, [CWFIS reported fires](https://cwfis.cfs.nrcan.gc.ca/downloads/reportedfires/), same WFS layer | `fire/CWFIS/reported_fires_2017_year_end.csv` through `reported_fires_2025_year_end.csv`, plus `reported_fires_2026_latest.csv` | Annual operational snapshots and the 2026-10-16 snapshot, retaining report dates and reported areas. Source of the retained CWFIS processed artifact and occurrence cohort. |
| Government of the Northwest Territories, Environment and Climate Change, [incident feed](https://www.gov.nt.ca/ecc/services/wildfire-update/sites/default/files/firedata/fires.json), [fire map](https://www.gov.nt.ca/ecc/services/wildfire-update/en/firemap) | `fire/NWT/fire_incidents_2026.json` | Snapshot downloaded 2026-10-17; 290 incidents, estimated-start/discovery dates 2026-05-09 to 2026-09-26. Date corrections and missing-area reference for CWFIS only. |
| NRCan, [2020 Land Cover of Canada](https://open.canada.ca/data/en/dataset/ee1580ab-a23d-4f86-a09b-79763677eb47), [class index](https://datacube-prod-data-public.s3.ca-central-1.amazonaws.com/store/land/landcover/ClassIndex_v2.pdf) | `geological/2020 Land Cover of Canada/landcover-2020-classification.tif` | Static 2020 categorical raster, 30 m. Reused across all model dates. |
| Agriculture and Agri-Food Canada/CanSIS, [National Ecological Framework GIS](https://sis.agr.gc.ca/cansis/nsdb/ecostrat/gis_data.html), [1999 elevation attributes](https://sis.agr.gc.ca/cansis/nsdb/ecostrat/1999report/elevation.html) | `geological/National Ecological Framework/ecodistricts.*`, `dt_elevation.dbf` | Static polygons and district elevation summaries. Geographic boundary, grid support, and elevation predictors. |
| NRCan/CWFIS and CIFFC Geospatial Working Group, [FBP fuel types](https://cwfis.cfs.nrcan.gc.ca/downloads/fuels/current/) | `geological/FBPfueltypes/FBP_fueltypes_Canada_100m_EPSG3978_20240527.tif`, `CIFFC_standard_colours_for_FBPfueltypes.pdf` | Static 100 m categorical raster. Processed for reference but excluded from both models; the PDF is documentation, not a predictor. |

The fire inputs contain reported observations, weather is a reconstruction, and CanESM5 supplies a simulated climate trajectory. Grid averages, lagged features, target labels, WoE values, and model probabilities are constructed quantities. No official Fire Weather Index is included.

## Construction

### Common spatial and temporal support

All gridded predictors use EPSG:4326, signed longitudes in [-180, 180], and globally anchored 1° latitude by 1° longitude cells. `cell` identifies the cell; `lat` and `lon` give its centre. Cell centres must intersect the dissolved local Canadian ecodistrict polygons. The 109 configured cells formerly missing land cover are excluded, leaving 2,168 cells. `grid.nc` stores centres; `canada_cells.gpkg` stores cell portions clipped to those polygons.

Historical climate is processed from 2020-08-01 to 2026-08-31. Training/validation covers 2020-09-01 to 2025-08-31 and testing covers 2025-09-01 to 2026-08-31. The earlier window is split chronologically into 80% training and 20% validation by whole dates, rounding the training count down. All cells on a date share its partition. There is no random split at this stage.

| Partition | Inclusive date window | CWFIS dates | CWFIS rows / positives | CIFFC observed dates | CIFFC rows / positives |
| --- | --- | ---: | ---: | ---: | ---: |
| Training | 2020-09-01 to 2024-08-30 | 1,460 | 3,165,280 / 1,334 | 900 | 17,467 / 1,240 |
| Validation | 2024-08-31 to 2025-08-31 | 365 | 791,320 / 267 | 282 | 4,179 / 280 |
| Test | 2025-09-01 to 2026-08-31 | 362 | 784,816 / 313 | 277 | 4,746 / 299 |

The four excluded dates are 2025-05-26, 2026-03-17, 2026-04-13, and 2026-04-14. Excluding them does not move partition boundaries. Historical processed files retain these dates so rolling windows can be evaluated before the clean export. CIFFC training starts on 2020-09-02 in the observed sample because no eligible row occurs on the configured first date.

### Climate and static predictors

Climate preprocessing handles source calendars, projected/rotated coordinates, and longitude conventions, then averages valid Canadian source centres within each cell and aggregates daily. It retains unsupported values and unavailable dates as missing. Historical missing `tas` receives one same-cell mean fill from originally available observations in [t−3, t+3]; filled values are not reused to fill other gaps. Other missing predictors are not imputed.

Categorical rasters are reprojected using mode of valid native classes, preserving category codes. Elevation joins polygon `ECODISTRIC` to table `DISTRICT` and takes geodesic overlap-area-weighted means of district attributes within each retained cell. These are district summaries, not terrain measurements resolved within each cell. Static fields have no time dimension until joined into row-based inputs.

| Variable | Definition and transformation | Processed unit |
| --- | --- | --- |
| `hurs` | Near-surface relative humidity | % |
| `pr` | Daily precipitation amount; source flux in kg m⁻² s⁻¹ multiplied by 86,400 | mm day⁻¹ |
| `sfcWind` | Near-surface wind speed | m s⁻¹ |
| `tas` | Daily average near-surface temperature; Kelvin minus 273.15 | °C |
| `MIN_ELEV`, `MAX_ELEV`, `MEAN_ELEV`, `ELEVDIFF` | Weighted district minimum, maximum, mean, and elevation range | m |
| `landcover` | Modal 2020 class; native nodata code 0 excluded | Original category code |
| `30_day_pr` | Sum of `pr` from t−29 through t, inclusive | mm |
| `7_day_min_avg_tas` | Minimum daily average `tas` from t−6 through t, inclusive | °C |

Rolling weather features require every day in their window. August lookback data are processed before slicing output dates or excluding clean dates. Land-cover meanings follow the NRCan class index: codes 1/2/5/6 identify forest classes; 8/10/11/12/13 identify shrub, grass, and lichen/moss classes; 14 wetland; 15 cropland; 16 barren land; 17 built-up; 18 water; and 19 snow/ice. Codes are nominal, not ordered measurements.

### Fire observations and targets

**CWFIS occurrence.** The retained `cwfis.csv` combines annual snapshots, keeping the earliest snapshot's complete record for repeated national fire IDs. Dates use `situation_report_date`; exact-ID, coordinate-checked NWT matches replace January 1, 2026 placeholders with NWT `estimatedstart`. Missing or invalid matched NWT 2026 areas use published `currentsize`, including zeros. Unmatched values are not invented. The artifact covers history beginning 2017-09-01 and is retained as a versioned input; the current fire-preprocessing command generates CIFFC, not this legacy artifact.

`is_large_fire(c,t)=1` when at least one CWFIS event assigned to cell c on its processed report date t has reported area ≥1,000 ha. Otherwise it is 0, including missing indicators. Every retained cell-day is an example. This label uses reported snapshot area, which may reflect a later or final size; it is not a point-in-time size history.

**CIFFC conditional growth.** `FIRE_EVENT_VERSION_RESOLUTIONS` checks the expected source ID, full `record_start`, and coordinates before excluding 21 reviewed versions or reassigning 13 alias/copied-ID versions. These rules include four incompatible earlier recording episodes. Raw rows remain unchanged; valid point-in-time coordinates are preserved. Versions are ordered by resolved fire ID and full `record_start`, skipping missing, negative, or non-finite sizes and retaining published zero sizes. Extinguished (`EX`) versions remain eligible size observations.

Each fire contributes its first known-size observation and, if initially small, its first later observation ≥1,000 ha: at most two rows. The exported fields are `fire_id`, `latitude`, `longitude`, `date`, `is_large`, and `became_large`. `date` uses **`status_date` of the selected version**, interpreted in UTC and reduced to a calendar date. Neither situation report dates nor archive start dates replace status dates. `record_start` orders versions and determines strictly later growth.

`became_large=1` on a first-small row when that resolved fire later reaches the threshold in the available archive; large rows always have 0. Selection and outcome construction use the complete archive before retaining dates 2020-09-01 to 2026-08-31. CIFFC modelling keeps only first-small cell-days and takes the maximum growth label when several small fires share a cell-day. Unobserved cell-days are not added as negatives. No NWT snapshot sizes or dates enter this cohort.

### Historical fire-area features and future inputs

CWFIS alone includes two neighbourhood-area features. Let N(c) contain c and its eight retained surrounding cells. Each fire contributes its stored `size_ha` once:

$$
\texttt{14_day_fire_size}_{c,t}=\sum_{j:\,c_j\in N(c),\ t-14\le d_j<t} a_j,
$$

$$
\texttt{2_year_14_day_fire_size}_{c,t}=\sum_{j:\,c_j\in N(c),\ t-2\text{ calendar years}\le d_j<t-14} a_j.
$$

Both are in ha, exclude today, and use disjoint intervals. Unknown contributing areas make the corresponding total missing; no qualifying report gives 0. Calendar-year offsets handle leap days. These are snapshot-area sums, not daily burned-area increments. CIFFC omits both features.

Selected inputs keep original cleaned values. CWFIS stores a full `(time, cell)` grid; CIFFC uses an `observation` dimension with `time`, `cell`, `lat`, `lon`, and `partition` per row. The selected CIFFC predictors are `MIN_ELEV`, `MAX_ELEV`, `landcover`, `hurs`, `pr`, `sfcWind`, `tas`, and `30_day_pr`. CWFIS additionally retains the two fire-area features. Both cohorts drop `7_day_min_avg_tas`, `MEAN_ELEV`, and `ELEVDIFF` after selection.

Future processed CanESM5 files cover **2026-08-01 to 2027-08-31**, including lookback. `data/prediction/ciffc.nc` restricts output to **2026-09-01 to 2027-08-31** and follows the CIFFC observation layout, with all 791,320 cell-days, `partition="forecasting"`, and no target. Its frozen-model scores describe conditional growth **if a small fire were first observed there that day**, not the chance of a fire occurring. All 2,168 cells are retained; 32 cells lack CanESM5 values throughout the year and remain unscored.

## Statistical and mathematical models

### Conditional prediction objective

The original CWFIS models have strong retrospective scores, but their fire-history construction limits prediction at the intended horizon. `14_day_fire_size` requires recent fire activity that has not yet occurred for later dates in the forecast window; future portions of the longer fire-history feature are also unavailable when issuing the forecast. In addition, associating early report dates with fire sizes measured later leaks future area information into historical fire-area predictors. High retrospective accuracy therefore does not establish usable forecast performance.

The CIFFC formulation instead estimates

$$
q(c,t)=P\!\left(\texttt{became_large}=1\mid\text{a first-small fire observation in }(c,t),\,X_{c,t}\right),
$$

where X contains the selected weather and static predictors defined under Construction. Both fire-area history features are excluded. Later size observations define the growth outcome, rather than a predictor available on the first-small observation date.

This conditional objective asks whether an observed small fire will later become large. It can also produce an advance growth-risk surface for every cell-day without predicting or assuming where and when small fires will occur. A grid score means **if a small fire is first observed here on this date**, not that such an incident is expected. Unconditional fire probabilities or expected incident counts would require a separate occurrence model, which is outside this prediction task.

### Binning, WoE, and selection

Only training data fit the bins and selection. OptBinning constructs exactly five intervals per numerical predictor with no monotonic constraint; categorical predictors use one observed category per bin. Missing observations, when present, receive an additional bin. With B bins and class-specific training proportions p₀b and p₁b:

$$
\operatorname{WoE}_b=\log(p_{0b}/p_{1b}),\qquad
\operatorname{IV}=\sum_b(p_{0b}-p_{1b})\operatorname{WoE}_b.
$$

Empirical reports retain infinite WoE/IV for populated pure-class bins. CIFFC land cover has infinite empirical IV because some observed categories contain only one target class. Logistic encoding adds 0.5 to each class count in each populated CIFFC bin and renormalizes class totals; it does not change bins, empirical IV, or selection. CWFIS uses no such smoothing.

Selection ranks predictors by descending IV, then greedily rejects a numerical predictor whose absolute raw-training Pearson correlation with an earlier retained predictor exceeds 0.7. Nominal land cover bypasses correlation filtering. Bins and selection are fixed before model CV; neither uses validation or test rows.

### Logistic baseline

For selected WoE inputs z, the baseline estimates p=σ(β₀+zᵀβ), where σ(u)=1/(1+e⁻ᵘ). Its L2 objective is the summed binary log loss plus ‖β‖²/(2C); the intercept is unpenalized. Five shuffled stratified training folds choose C by mean ROC-AUC, with smaller C winning ties, then the model refits all training rows. WoE and variable selection remain fitted to the complete training partition during CV. Coefficients describe changes per unit WoE, not per original predictor unit.

### Random Forest

The forest averages positive-class probabilities over 300 bootstrap trees. Splits use binary log loss; each tree draws 80% of the current fitting rows with replacement. Depth and minimum leaf size are chosen by five-fold training ROC-AUC. Numerical predictors remain raw and nominal land cover is one-hot encoded inside each fitting fold. `max_features=3` counts encoded columns. There is no WoE transform or calibration layer.

### XGBoost

XGBoost adds histogram-based trees to a logistic margin, p=σ(Σₘfₘ(x)). It minimizes binary log loss with L2-penalized leaf weights. Each outer training fold reserves a stratified 20% of its training rows for early stopping, with encoding fitted only on the remaining rows. Candidates are ranked by outer-fold log loss. Early stopping uses at most 3,000 trees and 100-round patience. The final training-only fit uses the selected candidate and the ceiling of the median best fold tree count, without further early stopping. Validation and test partitions never select parameters or rounds.

### Evaluation and explanations

All models export ROC-AUC, binary log loss, and Brier score, N⁻¹Σᵢ(pᵢ−yᵢ)², by partition. Training metrics are in-sample; validation and test metrics use the same final training-fitted model. Both cohorts are additionally compared under the same daily geographic flag quota, without a cost-optimized probability threshold.

Let x be the calendar day of year, with January 1 = 1 and leap days retained. The percentage of grid cells to flag is

$$
y(x)=\frac{40}{1+0.5((x-180)/25)^2}.
$$

Each day, rank all 2,168 retained cells by the model's predicted probability, take the top k=⌈2,168y(x)/100⌉ cells, and include every cell tied at the cutoff. Actual coverage can therefore exceed the rounded quota. `FLAGGING_POLICY` in `src/config.py` holds these shared parameters.

Capture rate is **recall**: flagged positive cell-days divided by all positive cell-days in the partition. CWFIS evaluates every retained cell-day against `is_large_fire`: a flag without a recorded large-fire event is a false positive. Its `rows` equals `full_grid_cell_days`, and `cohort_days` equals `full_grid_days`, including dates without fires.

CIFFC evaluates `became_large` only on observed first-small cell-days. Flags without an eligible small-fire observation are excluded from its confusion counts, precision, recall, F1, accuracy, and false-positive rate. Thus CIFFC precision describes growth outcomes among flagged small-fire cell-days; it does not measure efficiency across all geographic flags. Both reports include full-grid flag counts and coverage separately. Metrics aggregate cell-days across each partition rather than averaging daily recalls.

Training CV continues to tune each model's hyperparameters using the criteria described above. The **final prediction model is selected by the highest validation recall under this flagging rule**. `outputs/ciffc/flagging_performance.csv` compares all three models and records the selection; the current winner is **Random Forest**. The default prediction command reads this report. Test recall is reported after selection and is not a model-selection criterion. The selected training-fitted model remains frozen; validation rows are not added to its fit.

`outputs/cwfis/flagging_performance.csv` ranks the occurrence models by validation recall for retrospective comparison. Its `selected_for_prediction` is false throughout; future model selection uses the CIFFC report alone.

SHAP values explain **positive-class probability** for every model: p(x)=E[p(X)]+Σⱼφⱼ(x). The baseline uses exact interventional enumeration and trees use interventional TreeSHAP. Encoded land-cover contributions are summed back to the original variable. Each cohort uses the same seed-42 sample of up to 5,000 training rows and background of up to 100 training rows across models. CSVs report mean absolute and signed contributions; 0.01 corresponds to one probability percentage point. Explanations describe model associations, not causal effects.

## Configurations

`src/config.py` is the authority for paths, dates, units, features, grids, and random seed. Estimators, shuffled CV, early-stopping splits, and SHAP sampling use seed 42; folds are not assigned independently drawn seeds. Sampling and tree libraries generate their internal draws from that seed.

| Setting | CWFIS | CIFFC |
| --- | --- | --- |
| Logistic C search | 10⁻⁵, 10⁻⁴, …, 10⁵ | Same |
| Selected C | 0.1 | 10,000 |
| Forest depth search | 5, 8, 10 | 3, 5, 8 |
| Forest minimum leaf search | 250, 500, 1,000 | 50, 100, 250 |
| Selected forest | Depth 10; minimum leaf 500 | Depth 8; minimum leaf 50 |
| XGBoost depth search | 2, 3, 4 | Same |
| XGBoost minimum child weight search | 5, 10 | Same |
| XGBoost L2 λ search | 10, 50, 100 | Same |
| Selected XGBoost | Depth 4; child weight 5; λ=10; 629 trees | Depth 4; child weight 5; λ=10; 688 trees |

Forest settings common to both cohorts are 300 trees, bootstrap fraction 0.8, `max_features=3`, and `criterion="log_loss"`. XGBoost uses learning rate 0.03, row subsampling 0.8, column subsampling 0.8, `objective="binary:logistic"`, `eval_metric="logloss"`, and `tree_method="hist"`. The numerical fire-area pre-binning exception uses `min_prebin_size=0.01` to permit five intervals for the predominantly-zero recent-area feature. Other incidental library defaults are not search parameters.

## Results

The tables below summarize the saved fits. Compare models within a cohort: their targets and sampling populations differ. CIFFC test prevalence is 299/4,746=6.30%; CWFIS test prevalence is 313/784,816=0.0399%.

| Cohort | Model | Training ROC-AUC | Validation ROC-AUC | Test ROC-AUC | Test log loss | Test Brier score |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| CWFIS | Logistic baseline | 0.9755 | 0.9742 | 0.9800 | 0.002305 | 0.000392 |
| CWFIS | Random Forest | 0.9866 | 0.9798 | 0.9831 | 0.002317 | 0.000393 |
| CWFIS | XGBoost | 0.9874 | 0.9809 | 0.9843 | 0.002229 | 0.000392 |
| CIFFC | Logistic baseline | 0.8044 | 0.8107 | 0.8000 | 0.199045 | 0.054124 |
| CIFFC | Random Forest | 0.8348 | 0.8141 | 0.8173 | 0.201961 | 0.054298 |
| CIFFC | XGBoost | 0.8982 | 0.8367 | 0.8322 | 0.188317 | 0.051961 |

The flagging comparison uses the seasonal quota defined above:

| Cohort | Model | Training recall | Validation recall | Test recall |
| --- | --- | ---: | ---: | ---: |
| CWFIS | Logistic baseline | 93.10% (1,242/1,334) | 94.76% (253/267) | 96.81% (303/313) |
| CWFIS | Random Forest | 99.03% (1,321/1,334) | **95.88% (256/267)** | **98.72% (309/313)** |
| CWFIS | XGBoost | 98.43% (1,313/1,334) | 95.13% (254/267) | 98.40% (308/313) |
| CIFFC | Logistic baseline | 80.16% (994/1,240) | 77.86% (218/280) | 76.92% (230/299) |
| CIFFC | Random Forest | 89.52% (1,110/1,240) | **86.79% (243/280)** | **82.94% (248/299)** |
| CIFFC | XGBoost | 91.37% (1,133/1,240) | 85.71% (240/280) | 77.59% (232/299) |

The final CIFFC prediction model is **Random Forest**, selected by validation recall. Its margin over XGBoost is three validation-positive cell-days. Average full-grid coverage is 10.66–10.86% across models and partitions, including cutoff ties. The CSV supplies the corresponding confusion counts, precision, F1, false-positive rate, and coverage accounting.

Random Forest also leads the CWFIS validation comparison, capturing two more positive cell-days than XGBoost. Its 84,337 validation flags include 256 true positives and 84,081 false positives: precision is 0.304% despite 95.88% recall. CWFIS flag coverage averages 10.66–10.77% across models and partitions. These results use the retrospective occurrence label and are not directly comparable to CIFFC conditional-growth capture rates.

XGBoost retains the highest CIFFC validation ROC-AUC and lowest test log loss; those metrics do not select the model under the capture objective. CWFIS scores remain retrospective comparisons, subject to the fire-history timing issues described under Conditional prediction objective. The CIFFC forest improves ranking over the logistic baseline while worsening log loss and Brier score. Training-to-test gaps alone do not separate overfitting from changes between fire seasons.

![CIFFC Random Forest ROC curves by partition](outputs/ciffc/randomforest/randomforest_performance.png)

Temperature has the largest mean absolute probability-scale SHAP contribution in all six fits. The next prominent CWFIS factors are recent neighbourhood fire area and humidity; CIFFC Random Forest next emphasizes land cover and humidity. Importance depends on the cohort, correlated predictors, and sampled training background.

![CIFFC Random Forest training-sample SHAP importance](outputs/ciffc/randomforest/randomforest_shap.png)

Historical ranking graphs cover September–August, with daily maximum, median, and 75th-percentile scores on a log scale. CIFFC event markers refer only to small fires that later grew large, located on the first-small status date; standalone first-large fires are not plotted.

![Frozen CIFFC Random Forest future daily probability distribution](outputs/prediction/randomforest_prediction.png)

The selected Random Forest future export contains 779,640 scored cell-days and 11,680 missing scores across 365 dates. Its mean across scored cell-days is 3.79%. Daily minimum, 25th percentile, median, 75th percentile, 90th percentile, and maximum summarize the 2,136 supported cells; shading shows the interquartile range. Baseline and XGBoost comparison exports use the same dates, cells, missing-value handling, and graph summaries. These conditional scores have no observed future target for evaluation and do not imply an expected count of fire occurrences.

## Setup and reproduction

The tested environment is Windows with Python 3.11.3, NumPy 2.4.6, pandas 3.0.6, xarray 2026.9.0, scikit-learn 1.9.1, XGBoost 3.2.0, OptBinning 1.0.0, SHAP 0.51.0, and Matplotlib 3.11.2. Direct dependency versions are pinned in `requirements.txt`. No API keys or secret environment variables are required. `MPLCONFIGDIR` may point to a writable cache location; `PYTHONDONTWRITEBYTECODE=1` optionally prevents Python cache files.

From the repository root in PowerShell:

```powershell
git lfs install --local
git lfs pull
py -3.11 -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
$env:MPLCONFIGDIR = Join-Path $env:TEMP 'haive-wildfire-matplotlib'
$env:PYTHONDONTWRITEBYTECODE = '1'
```

Restore the raw files identified under Data and attribution. The retained `data/processed/fire/cwfis.csv` supplies the CWFIS legacy event history. Rebuild preprocessing and the two clean cohorts in this order:

```powershell
.venv/Scripts/python.exe -B run_pipeline.py preprocess
.venv/Scripts/python.exe -B run_pipeline.py preprocess --only fire
.venv/Scripts/python.exe -B run_pipeline.py merge
.venv/Scripts/python.exe -B run_pipeline.py merge --source ciffc
```

Fit training bins, select variables, and fit the models for each cohort:

```powershell
foreach ($cohort in @('cwfis', 'ciffc')) {
    .venv/Scripts/python.exe -B -m src.baseline --source $cohort
    .venv/Scripts/python.exe -B -m src.variable_selection --source $cohort
    .venv/Scripts/python.exe -B run_pipeline.py train --source $cohort
}
```

`train --model baseline`, `--model randomforest`, or `--model xgboost` fits one model; `--model challengers` fits both ensembles. Full searches on the CWFIS grid can take hours. The validation partition selects the final CIFFC model by recall under the daily flagging rule and is not the XGBoost inner early-stopping subset. Model outputs are written under `outputs/<cohort>/<model>/`.

Build both comparisons from the saved full-grid probabilities; `flagging` defaults to CIFFC:

```powershell
.venv/Scripts/python.exe -B run_pipeline.py flagging --source cwfis
.venv/Scripts/python.exe -B run_pipeline.py flagging --source ciffc
```

Prepare and score future inputs with the selected frozen CIFFC pipeline:

```powershell
.venv/Scripts/python.exe -B run_pipeline.py prediction
.venv/Scripts/python.exe -B run_pipeline.py predict
```

The second command reads validation recall from `flagging_performance.csv` and currently selects Random Forest. Use `predict --model baseline`, `predict --model xgboost`, or `predict --model all` to export comparison models as well. Tree models load their saved CIFFC pipelines; the baseline uses `baseline_coefficients.csv` and the saved, already-smoothed `baseline_woe.csv` directly, preserving raw predictor precision at bin boundaries. No model, encoder, bins, or calibration layer is fitted. Each prediction NetCDF records model-artifact SHA-256 digests; incomplete predictor rows remain unscored. Future NetCDFs contain probabilities; the flagging CSV evaluates the policy on historical observations.

Run the synthetic checks without national-data processing or full model searches:

```powershell
.venv/Scripts/python.exe -B -m unittest discover -s test -p 'test*.py'
```

The tests exercise spatial alignment/boundaries, inclusive and non-overlapping windows, fire identity/date handling, rolling features, training-only preparation/CV, probability reconstruction, SHAP additivity, selected-input exports, frozen inference, and daily percentile accounting. Console messages report progress; the pipeline does not require project log files.

## Repository and outputs

Paths below link to folders. Clean and selected-input folders contain daily CSVs under `training/`, `validation/`, and `test/`, plus `merged.nc` and `merge_summary.json`. The summaries, CSV headers, and NetCDF attributes document units, coverage, provenance, selection, and exclusions.

| Location | Contents |
| --- | --- |
| [Project root](./) | This README, dependency versions, pipeline CLI, ignore rules, and Git LFS settings. |
| [src/](src/) | Configuration, preprocessing, cohort construction, binning, selection, model fitting, evaluation, and frozen prediction. |
| [test/](test/) | Synthetic checks for data construction, training boundaries, model exports, and numerical identities. |
| [data/raw/climate/](data/raw/climate/) | Local ORRC observations/reconstruction and CanESM5 projections; datasets are ignored. |
| [data/raw/fire/](data/raw/fire/) | Local CIFFC report versions, CWFIS snapshots, and NWT incident reference; datasets are ignored. |
| [data/raw/geological/](data/raw/geological/) | Local land cover, ecological polygons/elevation, and fuel types; datasets are ignored. |
| [data/processed/](data/processed/) | Common Canadian grid and clipped cell polygons. |
| [data/processed/climate/ORRC/](data/processed/climate/ORRC/) | Daily historical predictors in `history/`, `training_validation/`, and `testing/`. |
| [data/processed/climate/CanESM5/](data/processed/climate/CanESM5/) | Daily projected predictors in `forecasting/`, including August 2026 lookback. |
| [data/processed/fire/](data/processed/fire/) | Retained CWFIS events and CIFFC first-known/first-large status-date observations. |
| [data/processed/static/](data/processed/static/) | Cell-level ecodistrict elevation, land-cover classes, and reference fuel types. |
| [data/clean/cwfis/](data/clean/cwfis/) | Full-grid historical predictors, fire-area features, and `is_large_fire` targets. |
| [data/clean/ciffc/](data/clean/ciffc/) | Eligible first-small cell-days, predictors, and `became_large` targets. |
| [data/inputs/cwfis/](data/inputs/cwfis/) | Selected raw predictors and occurrence targets, preserving clean partitions. |
| [data/inputs/ciffc/](data/inputs/ciffc/) | Selected raw predictors and growth targets, preserving the sparse cohort. |
| [data/prediction/](data/prediction/) | Future selected CIFFC inputs on every retained cell-day, without targets. |
| [outputs/cwfis/](outputs/cwfis/) | Binning, selection, and full-grid `flagging_performance.csv` reports; `baseline/`, `randomforest/`, and `xgboost/` contain model results. |
| [outputs/ciffc/](outputs/ciffc/) | Binning and variable-selection reports, `flagging_performance.csv`, and model subfolders with full historical-grid conditional scores. |
| [outputs/prediction/](outputs/prediction/) | Frozen baseline, Random Forest, and XGBoost future probability NetCDFs and daily distribution PNGs. |

Model subfolders contain performance CSVs and ROC figures, probability NetCDFs, SHAP tables/figures, and September-August ranking plots. The baseline adds coefficients and model WoE; tree ensembles add fitted pipelines, CV results, and feature importances. Probability exports contain no predictors. Dense grids use `(time, cell)`; the CIFFC observation cohort uses `observation` with per-row dates, cell IDs, and coordinates.

## Assumptions and limitations

- The Canadian mask comes from local ecological polygons, and 1° cells have latitude-dependent physical area. Coastal support, finite native grids, and the fixed 109-cell exclusion limit geographic coverage.
- District elevation summaries and a fixed 2020 land-cover map omit sub-cell terrain and subsequent land-cover change. Fuel type and official FWI are not model predictors.
- Historical temperature filling uses future observations within three days and can cross partition boundaries. It is retrospective treatment, not an operational as-of-time weather feed. Other unavailable information remains missing.
- Zero CWFIS occurrence labels mean no qualifying reported event, not verified fire absence.
- CIFFC versions start after some fires' true onset, locations may be refined, and `status_date` may lag report dates. Growth labels use later versions from the available archive. An apparently non-growing small fire can be right-censored; zero does not establish that it never becomes large.
- CIFFC is trained on observed first-small cell-days. Scoring an entire grid can extrapolate beyond the geographic and predictor support represented by that cohort. Geographic flagging recall also depends on where first-small observations occur.
- Target-aware binning and IV selection precede CV and use the complete training partition. CV is therefore conditional on those choices. Shuffled row folds also share seasons and nearby locations; the dated validation/test partitions are the temporal checks.
- Very high CWFIS IV reflects the sparse, seasonal target and may also reflect retrospective fire-area information. Infinite categorical IV is a pure-bin accounting result; CIFFC logistic smoothing prevents infinite model inputs without making the empirical IV finite.
- The tree ensembles have no probability calibration layer. Higher recall under the daily flagging quota does not establish better probability accuracy; log loss and Brier score remain separate checks.
- The flagging curve was explored using historical partition results. The model comparison selects by validation recall, while test capture remains a retrospective policy comparison requiring confirmation on a fresh period.
- CanESM5 supplies one SSP5-8.5 climate-projection member, not an initialized daily weather forecast. Its reconstructed-to-simulated predictor shift and unsupported 32 cells limit interpretation of future scores. Scenario, timing, and model uncertainty are not represented by that single member.
- Exact numerical reproduction depends on the same source snapshots, software versions, and execution environment. Parallel floating-point reductions can vary in their last bits despite a fixed seed. Mutable operational feeds cannot reconstruct a removed snapshot from a latest-data URL alone. Raw data remain ignored because the GitHub LFS allowance is insufficient for the local archive.
