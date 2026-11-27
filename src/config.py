"""Single source of project constants; TIME_WINDOWS date bounds are inclusive.

Keep configuration in this module and use ``config.CONSTANT_NAME`` in each
source module. Paths are anchored to the project, regardless of the working
directory used to launch Python.
"""

from datetime import date, timedelta
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = PROJECT_ROOT / "data"
RAW_DATA_DIR = DATA_DIR / "raw"
CLIMATE_DATA_DIR = RAW_DATA_DIR / "climate"
FIRE_DATA_DIR = RAW_DATA_DIR / "fire"
GEOLOGICAL_DATA_DIR = RAW_DATA_DIR / "geological"
PROCESSED_DATA_DIR = DATA_DIR / "processed"
CLEAN_DATA_DIR = DATA_DIR / "clean"
INPUT_DATA_DIR = DATA_DIR / "inputs"
CLEAN_MERGED_FILENAME = "merged.nc"
OUTPUTS_DIR = PROJECT_ROOT / "outputs"
BASELINE_OUTPUTS_DIR = OUTPUTS_DIR / "baseline"
RANDOM_FOREST_OUTPUTS_DIR = OUTPUTS_DIR / "randomforest"
XGBOOST_OUTPUTS_DIR = OUTPUTS_DIR / "xgboost"

RANDOM_SEED = 42
TRAIN_FRACTION = 0.8
VALIDATION_FRACTION = 0.2

# Geographic grid spacing in degrees; pandas/xarray daily frequency alias.
TARGET_LATITUDE_RESOLUTION_DEGREES = 1.0
TARGET_LONGITUDE_RESOLUTION_DEGREES = 1.0
TARGET_FREQUENCY = "D"

# Fixed user-requested exclusions: the 109 cells missing land cover in the
# original grid. IDs use the configured globally anchored one-degree grid.
EXCLUDED_CELL_IDS = (
    50159, 52653, 52654, 52655, 52656, 52657, 52658, 53011, 53012, 53013,
    53014, 53015, 53016, 53017, 53018, 53368, 53369, 53370, 53371, 53372,
    53373, 53374, 53375, 53376, 53377, 53726, 53727, 53728, 53729, 53730,
    53731, 53732, 53733, 53734, 53735, 53736, 53737, 53752, 54087, 54088,
    54089, 54090, 54091, 54092, 54093, 54094, 54095, 54096, 54097, 54098,
    54113, 54448, 54449, 54450, 54451, 54452, 54453, 54454, 54455, 54456,
    54457, 54458, 54471, 54472, 54810, 54811, 54812, 54813, 54814, 55185,
    55540, 55898, 55899, 55900, 56259, 56260, 56261, 56262, 56263, 56264,
    56620, 57653, 57656, 57658, 57659, 57660, 57661, 57681, 58013, 58036,
    58037, 58048, 58396, 58747, 58750, 58756, 59103, 59117, 59118, 59454,
    59455, 59456, 59828, 60191, 60192, 60193, 60551, 60552, 60553,
)
# Omit these daily historical CSVs; retain source time coordinates and fire reports.
EXCLUDED_HISTORICAL_DATES = ("2025-05-26", "2026-03-17", "2026-04-13", "2026-04-14")

TRAIN_VALIDATION_START_DATE = "2020-09-01"
TRAIN_VALIDATION_END_DATE = "2025-08-31"
TEST_START_DATE = "2025-09-01"
TEST_END_DATE = "2026-08-31"
FORECAST_START_DATE = "2026-09-01"
FORECAST_END_DATE = "2027-08-31"
FIRE_START_DATE = "2017-09-01"
PREDICTOR_HISTORY_START_DATE = "2020-08-01"

# ISO dates also support inclusive, whole-day slicing in xarray.
TIME_WINDOWS = {
    "history": (PREDICTOR_HISTORY_START_DATE,
                (date.fromisoformat(TRAIN_VALIDATION_START_DATE) - timedelta(days=1)).isoformat()),
    "training_validation": (TRAIN_VALIDATION_START_DATE, TRAIN_VALIDATION_END_DATE),
    "testing": (TEST_START_DATE, TEST_END_DATE),
    "forecasting": (FORECAST_START_DATE, FORECAST_END_DATE),
}

CLIMATE_VARIABLES = ("hurs", "pr", "sfcWind", "tas")
SECONDS_PER_DAY = 86_400
KELVIN_TO_CELSIUS_OFFSET = 273.15
METRES_TO_MILLIMETRES = 1_000

# Predictor source paths and field names follow each raw-data folder's README.md.
TARGET_CRS = "EPSG:4326"
ECODISTRICTS_PATH = GEOLOGICAL_DATA_DIR / "National Ecological Framework" / "ecodistricts.shp"
ELEVATION_PATH = ECODISTRICTS_PATH.with_name("dt_elevation.dbf")
ELEVATION_FIELDS = ("MIN_ELEV", "MAX_ELEV", "MEAN_ELEV", "ELEVDIFF")
GEOLOGICAL_RASTERS = {
    "landcover": GEOLOGICAL_DATA_DIR / "2020 Land Cover of Canada" / "landcover-2020-classification.tif",
    "fuel_type": GEOLOGICAL_DATA_DIR / "FBPfueltypes" / "FBP_fueltypes_Canada_100m_EPSG3978_20240527.tif",
}
NETCDF_SOURCE_PATTERNS = {
    "ORRC": "ORRC v1.0_{variable}/{variable}_day_NAM_Ouranos_ORRC_v10_*.nc",
    "CanESM5": "CanESM5_{variable}/{variable}_day_CanESM5_ssp585_r1i1p1f1_gn_*_v2.0.nc",
}
FORECAST_ONLY_SOURCES = ("CanESM5", "CanSIPSv3")
CLIMATE_UNITS = {
    "hurs": "%", "pr": "mm day-1", "sfcWind": "m s-1", "tas": "degC",
    "tdps": "degC", "uas": "m s-1", "vas": "m s-1",
}
CANSIPS_PARAMETERS = {167: "tas", 168: "tdps", 165: "uas", 166: "vas", 228: "pr"}
CANSIPS_MODELS = {4: "CanESM5.1p1bc", 5: "GEM5.2-NEMO"}
CANSIPS_FILE_KINDS = ("6hourly", "total_precipitation")
CANSIPS_SAMPLE_HOURS = 6
CANSIPS_PRECIPITATION_HOURS = 24

# Bound memory use without changing the source or target data resolutions.
PROCESSING_TIME_CHUNK = 32

# CWFIS supplies fire records; matched NWT records supply dates and missing areas.
LARGE_FIRE_THRESHOLD_HA = 1_000
FIRE_OUTPUT_COLUMNS = (
    "fire_id", "latitude", "longitude", "report_date", "size_ha", "is_large_fire",
)
FIRE_SOURCES = {
    "CWFIS": {
        "pattern": "CWFIS/reported_fires_*.csv",
        "header": 0,
        "output_filename": "cwfis.csv",
        "columns": {
            "national_fire_id": "fire_id", "latitude": "latitude", "longitude": "longitude",
            "situation_report_date": "report_date", "fire_size": "size_ha",
        },
    },
}

FIRE_DATE_REFERENCE = {
    "relative_path": "NWT/fire_incidents_2026.json",
    "year": 2026,
    "agency": "NT",
    "id_column": "title",
    "date_column": "estimatedstart",
    "discovery_column": "discoverydate",
    "area_column": "currentsize",
    "latitude_column": "latitude",
    "longitude_column": "longitude",
    "coordinate_decimal_places": 4,  # Precision of the CWFIS coordinates.
}
FIRE_DATE_DEFINITION = (
    "CWFIS situation report dates, except exact-ID-matched January 1 NWT 2026 "
    "placeholders use NWT estimated start dates; unmatched January 1 dates remain unchanged"
)
FIRE_AREA_DEFINITION = (
    "Valid CWFIS fire sizes are retained; missing or invalid 2026 NT sizes use "
    "NWT currentsize, including published zeros, only for exact fire ID matches "
    "with coordinates agreeing at CWFIS precision; unmatched areas remain missing"
)

# Daily historical modelling tables: chronological splitting and eight neighbours.
HISTORICAL_CLIMATE_SOURCE = "ORRC"
MERGE_STATIC_PREDICTORS = {
    "ecodistrict_elevation": ELEVATION_FIELDS,
    "landcover": ("landcover",),
}
FIRE_NEIGHBOUR_OFFSETS = tuple(
    (row, column)
    for row in (-1, 0, 1)
    for column in (-1, 0, 1)
    if (row, column) != (0, 0)
)
FIRE_RECENT_WINDOW_DAYS = 14
ROLLING_FIRE_FEATURES = {
    "14_day_fire_size": {"lookback": {"days": FIRE_RECENT_WINDOW_DAYS}, "lag_days": 0, "units": "ha"},
    "2_year_14_day_fire_size": {"lookback": {"years": 2}, "lag_days": FIRE_RECENT_WINDOW_DAYS, "units": "ha"},
}
ROLLING_WEATHER_FEATURES = {
    "30_day_pr": {"variable": "pr", "days": 30, "aggregation": "sum", "units": "mm"},
    "7_day_min_avg_tas": {"variable": "tas", "days": 7, "aggregation": "min", "units": CLIMATE_UNITS["tas"]},
}
TAS_FILL_WINDOW_DAYS = 7
TAS_FILL_DEFINITION = (
    f"Missing historical daily tas uses the same-cell mean of originally available "
    f"observations in [t-{TAS_FILL_WINDOW_DAYS // 2}, t+{TAS_FILL_WINDOW_DAYS // 2}] "
    "calendar days; observed values are unchanged; no iterative filling; windows "
    "without observations remain missing. The centered window uses future days "
    "and can cross temporal partition boundaries."
)

# Supervised baseline binning; identifiers/coordinates are not predictors.
BINNING_NUMERICAL_BINS = 5
BINNING_CATEGORICAL_PREDICTORS = ("landcover",)
BINNING_OUTPUT_PATH = OUTPUTS_DIR / "binning.csv"
# The recent fourteen-day area is mostly zero; smaller pre-bins permit five intervals.
# Other predictors retain OptBinning's existing default pre-binning settings.
BINNING_PREDICTOR_PARAMETERS = {"14_day_fire_size": {"min_prebin_size": 0.01}}

# Greedy IV-ranked selection on raw training predictors; nominal land cover is exempt.
VARIABLE_SELECTION_CORRELATION_THRESHOLD = 0.6
VARIABLE_SELECTION_NOMINAL_PREDICTORS = MERGE_STATIC_PREDICTORS["landcover"]
VARIABLE_SELECTION_OUTPUT_PATH = OUTPUTS_DIR / "variable_selection.csv"

# L2 logistic regression on the selected predictors' existing training WoE.
BASELINE_CV_FOLDS = 5
BASELINE_C_GRID = tuple(10.0 ** exponent for exponent in range(-5, 6))
BASELINE_SOLVER = "newton-cholesky"
BASELINE_MAX_ITER = 1_000
BASELINE_TOLERANCE = 1e-8
# Cost per cell-day: rows are actual non-fire/fire, columns unflagged/flagged.
# TN=unflagged/non-fire, FP=flagged/non-fire, FN=unflagged/fire, TP=flagged/fire.
BASELINE_CONFUSION_COSTS = {"tn": 0, "fp": 1, "fn": 750, "tp": 50}
BASELINE_COEFFICIENTS_PATH = BASELINE_OUTPUTS_DIR / "baseline_coefficients.csv"
BASELINE_PERFORMANCE_PATH = BASELINE_OUTPUTS_DIR / "baseline_performance.csv"
BASELINE_ROC_PATH = BASELINE_OUTPUTS_DIR / "baseline_performance.png"
BASELINE_PROBABILITIES_PATH = BASELINE_OUTPUTS_DIR / "baseline_probabilities.nc"
BASELINE_SHAP_PATH = BASELINE_OUTPUTS_DIR / "baseline_shap.csv"
BASELINE_SHAP_PLOT_PATH = BASELINE_OUTPUTS_DIR / "baseline_shap.png"

# Common training-only SHAP population and probability scale for all models.
SHAP_SAMPLE_ROWS = 5_000
SHAP_BACKGROUND_ROWS = 100
SHAP_CHUNK_ROWS = 128

# Raw selected-feature tree models share the baseline CV folds and decision costs.
# Parallelise trees within a fit; grid-search candidates/folds run sequentially.
TREE_MODEL_N_JOBS = -1
RANDOM_FOREST_PARAMETERS = {
    "n_estimators": 300,
    "bootstrap": True,
    "max_samples": 0.8,
    "criterion": "log_loss",
}
RANDOM_FOREST_PARAM_GRID = {
    "max_depth": (5, 10),
    "max_features": (2, 3, 4),
    "min_samples_leaf": (100, 250, 500),
}
# Boosting rounds are capped at 3,000, with training-only early stopping on log
# loss. Each fold reserves VALIDATION_FRACTION of its training rows for stopping.
XGBOOST_PARAMETERS = {
    "objective": "binary:logistic",
    "eval_metric": "logloss",
    "n_estimators": 3_000,
    "early_stopping_rounds": 100,
    "subsample": 0.8,
    "tree_method": "hist",
}
XGBOOST_PARAM_GRID = {
    "learning_rate": (0.03, 0.05, 0.10),
    "max_depth": (2, 4, 6),
    "min_child_weight": (1, 5, 10),
    "colsample_bytree": (0.6, 0.8, 1.0),
    "reg_lambda": (1, 10, 50),
}
