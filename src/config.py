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
# Existing model defaults use CWFIS; CIFFC has a separate conditional-growth cohort.
CLEAN_DATA_DIR = DATA_DIR / "clean" / "cwfis"
CIFFC_CLEAN_DATA_DIR = DATA_DIR / "clean" / "ciffc"
INPUT_DATA_DIR = DATA_DIR / "inputs" / "cwfis"
CIFFC_INPUT_DATA_DIR = DATA_DIR / "inputs" / "ciffc"
PREDICTION_DATA_DIR = DATA_DIR / "prediction"
CLEAN_MERGED_FILENAME = "merged.nc"
OUTPUTS_DIR = PROJECT_ROOT / "outputs" / "cwfis"
CIFFC_OUTPUTS_DIR = PROJECT_ROOT / "outputs" / "ciffc"
PREDICTION_OUTPUTS_DIR = PROJECT_ROOT / "outputs" / "prediction"
BASELINE_OUTPUTS_DIR = OUTPUTS_DIR / "baseline"
CIFFC_BASELINE_OUTPUTS_DIR = CIFFC_OUTPUTS_DIR / "baseline"
RANDOM_FOREST_OUTPUTS_DIR = OUTPUTS_DIR / "randomforest"
CIFFC_RANDOM_FOREST_OUTPUTS_DIR = CIFFC_OUTPUTS_DIR / "randomforest"
XGBOOST_OUTPUTS_DIR = OUTPUTS_DIR / "xgboost"
CIFFC_XGBOOST_OUTPUTS_DIR = CIFFC_OUTPUTS_DIR / "xgboost"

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
# Process forecast predictors earlier to support rolling features on the first prediction day.
FORECAST_PROCESSING_START_DATE = "2026-08-01"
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

# Predictor source paths and field definitions are documented in the root README.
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
FORECAST_ONLY_SOURCES = ("CanESM5",)
CLIMATE_UNITS = {
    "hurs": "%", "pr": "mm day-1", "sfcWind": "m s-1", "tas": "degC",
}

# Bound memory use without changing the source or target data resolutions.
PROCESSING_TIME_CHUNK = 32

# CIFFC event preprocessing retains first-known and first-large observations.
LARGE_FIRE_THRESHOLD_HA = 1_000
FIRE_EVENT_COLUMNS = ("fire_id", "latitude", "longitude", "date", "is_large", "became_large")
FIRE_EVENT_SOURCE = {
    "relative_path": "CIFFC/ciffc_timeseries_2020_2026.csv",
    "output_filename": "ciffc.csv",
    "columns": {
        "id": "version_id",
        "national_fire_id": "fire_id", "latitude": "latitude", "longitude": "longitude",
        "record_start": "record_start", "status_date": "date", "fire_size": "size_ha",
    },
}
FIRE_EVENT_DATE_DEFINITION = (
    "Calendar date of status_date on the selected first-known-size or first-large source version; "
    "timestamps interpreted in UTC. Archive record_start orders versions and later growth; "
    "no report-date or archive-date fallback."
)

# Reviewed source-version identity/location repairs; see README.md, Construction.
# Each entry is (expected source fire ID, record_start, latitude, longitude,
# resolved fire ID). None excludes a reviewed version. Dates, sizes and points
# are never overwritten; affected identities are resolved before event selection.
FIRE_EVENT_VERSION_RESOLUTIONS = {
    215383: (
        "2021_MB_MB-WE029", "2021-07-10T14:29:00", 54.415, -101.907, None,
    ),
    244637: (
        "2022_NT_FS028-22", "2022-08-17T02:29:00", 62.444, -121.37, None,
    ),
    245079: (
        "2022_PC_2022BA33", "2022-08-21T23:29:00", 51.174, -115.495, "2022_PC_2022BA34",
    ),
    259293: (
        "2023_MB_MB-EA055", "2023-06-11T14:34:00", 55.2792, -96.9242, None,
    ),
    271142: (
        "2023_NT_ZF052-23", "2023-07-29T00:34:00", 60.9192, -116.942, None,
    ),
    275912: (
        "2023_QC_628", "2023-07-13T20:34:00", 57.95, -67.4797, None,
    ),
    280960: (
        "2023_PC_2023WAFU0", "2023-08-04T00:34:00", 64.9713, -121.584, "2023_PC_2023WAFU2",
    ),
    280961: (
        "2023_PC_2023WAFU0", "2023-08-04T14:34:00", 66.0041, -121.723, "2023_PC_2023WAFU1",
    ),
    280962: (
        "2023_PC_2023WAFU0", "2023-08-04T16:34:00", 64.9713, -121.584, "2023_PC_2023WAFU2",
    ),
    280963: (
        "2023_PC_2023WAFU0", "2023-08-04T22:34:00", 66.0041, -121.723, "2023_PC_2023WAFU1",
    ),
    280964: (
        "2023_PC_2023WAFU0", "2023-08-05T00:34:00", 64.9713, -121.584, "2023_PC_2023WAFU2",
    ),
    280965: (
        "2023_PC_2023WAFU0", "2023-08-06T10:34:00", 66.0041, -121.723, "2023_PC_2023WAFU1",
    ),
    280966: (
        "2023_PC_2023WAFU0", "2023-08-06T14:34:00", 64.9713, -121.584, "2023_PC_2023WAFU2",
    ),
    280967: (
        "2023_PC_2023WAFU0", "2023-08-06T18:34:00", 66.0041, -121.723, "2023_PC_2023WAFU1",
    ),
    280968: (
        "2023_PC_2023WAFU0", "2023-08-06T22:34:00", 64.9713, -121.584, "2023_PC_2023WAFU2",
    ),
    280969: (
        "2023_PC_2023WAFU0", "2023-08-08T20:34:00", 66.0041, -121.723, "2023_PC_2023WAFU1",
    ),
    280970: (
        "2023_PC_2023WAFU0", "2023-08-09T00:34:00", 64.9713, -121.584, "2023_PC_2023WAFU2",
    ),
    285728: (
        "2023_SK_23LA-BED", "2023-08-05T20:34:00", 50.19, -104.91, None,
    ),
    307618: (
        "2024_PC_2024WB12", "2024-03-25T12:34:00", 60.457, -113.851, None,
    ),
    307620: (
        "2024_PC_2024WB12", "2024-03-26T12:34:00", 60.457, -113.851, None,
    ),
    307624: (
        "2024_PC_2024WB3", "2024-03-25T12:34:00", 58.96, -113.29, None,
    ),
    307626: (
        "2024_PC_2024WB3", "2024-03-26T12:34:00", 58.96, -113.29, None,
    ),
    313936: (
        "2024_QC_173", "2024-06-06T10:34:00", 52.036, -68.966, None,
    ),
    313937: (
        "2024_QC_173", "2024-06-09T22:35:00", 52.036, -68.966, None,
    ),
    314055: (
        "2024_QC_196", "2024-06-10T23:29:00", 55.773, -74.13, "2024_QC_195",
    ),
    337534: (
        "2024_MB_MB-NO154", "2024-11-20T20:29:00", 58.324, -99.765, None,
    ),
    337535: (
        "2024_MB_MB-NO154", "2024-11-21T14:29:00", 58.324, -99.765, None,
    ),
    2955550: (
        "2025_MB_MB-NO002", "2025-05-08T13:45:00", 53.8, -57.5667, None,
    ),
    5153239: (
        "2025_ON_KEN_FIRE_032", "2025-05-24T02:45:00", 49.1762, -93.9267, None,
    ),
    5197113: (
        "2025_NT_SS036-25", "2025-09-25T00:45:00", 62.65, -113.5667, None,
    ),
    16599262: (
        "2026_NT_ZF012-26", "2026-06-26T22:45:00", 65.5455, -118.1373, None,
    ),
    16710393: (
        "2026_MB_MB-NO114", "2026-06-28T21:45:00", 58.6964, -93.6367, None,
    ),
    17257823: (
        "2026_SK_26LA-BUDD", "2026-07-06T21:45:00", 50.067, -104.6595, None,
    ),
    18371824: (
        "2026_NT_SS050-26", "2026-07-20T19:45:00", 61.032, -109.8518, None,
    ),
}

# Legacy CWFIS artifacts remain the input to the existing clean merge/models.
# Their schema and provenance are separate from the new CIFFC event output.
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
VARIABLE_SELECTION_CORRELATION_THRESHOLD = 0.7
VARIABLE_SELECTION_NOMINAL_PREDICTORS = MERGE_STATIC_PREDICTORS["landcover"]
VARIABLE_SELECTION_OUTPUT_PATH = OUTPUTS_DIR / "variable_selection.csv"

# L2 logistic regression on the selected predictors' existing training WoE.
BASELINE_CV_FOLDS = 5
BASELINE_C_GRID = tuple(10.0 ** exponent for exponent in range(-5, 6))
BASELINE_SOLVER = "newton-cholesky"
BASELINE_MAX_ITER = 1_000
BASELINE_TOLERANCE = 1e-8
# Model encoding only; empirical binning/IV reports remain unsmoothed.
# Add this count to each class in each populated training bin.
BASELINE_WOE_SMOOTHING = {"cwfis": 0.0, "ciffc": 0.5}
BASELINE_COEFFICIENTS_PATH = BASELINE_OUTPUTS_DIR / "baseline_coefficients.csv"
BASELINE_PERFORMANCE_PATH = BASELINE_OUTPUTS_DIR / "baseline_performance.csv"
BASELINE_ROC_PATH = BASELINE_OUTPUTS_DIR / "baseline_performance.png"
BASELINE_PROBABILITIES_PATH = BASELINE_OUTPUTS_DIR / "baseline_probabilities.nc"
BASELINE_FULL_PROBABILITIES_FILENAME = "baseline_probabilities_full.nc"
BASELINE_WOE_FILENAME = "baseline_woe.csv"
BASELINE_SHAP_PATH = BASELINE_OUTPUTS_DIR / "baseline_shap.csv"
BASELINE_SHAP_PLOT_PATH = BASELINE_OUTPUTS_DIR / "baseline_shap.png"

# Common training-only SHAP population and probability scale for all models.
SHAP_SAMPLE_ROWS = 5_000
SHAP_BACKGROUND_ROWS = 100
SHAP_CHUNK_ROWS = 128

# Raw selected-feature tree models share the baseline CV folds.
# Parallelise trees within a fit; grid-search candidates/folds run sequentially.
TREE_MODEL_N_JOBS = -1
RANDOM_FOREST_PARAMETERS = {
    "n_estimators": 300,
    "bootstrap": True,
    "max_samples": 0.8,
    "criterion": "log_loss",
    "max_features": 3,
}
RANDOM_FOREST_PARAM_GRID = {
    "max_depth": (5, 8, 10),
    "min_samples_leaf": (250, 500, 1000),
}
CIFFC_RANDOM_FOREST_PARAM_GRID = {
    "max_depth": (3, 5, 8),
    "min_samples_leaf": (50, 100, 250),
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
    "learning_rate": 0.03,
    "colsample_bytree": 0.8,
}
XGBOOST_PARAM_GRID = {
    "max_depth": (2, 3, 4),
    "min_child_weight": (5, 10),
    "reg_lambda": (10, 50, 100),
}
CIFFC_XGBOOST_PARAM_GRID = XGBOOST_PARAM_GRID.copy()

# Daily full-grid flag quota; x is the calendar day of year, with January 1 = 1.
FLAGGING_POLICY = {"peak_percent": 40.0, "peak_day": 180, "width_days": 25.0, "decay_factor": 0.5}
FLAGGING_PERFORMANCE_FILENAME = "flagging_performance.csv"
CIFFC_FLAGGING_PERFORMANCE_PATH = CIFFC_OUTPUTS_DIR / FLAGGING_PERFORMANCE_FILENAME


def source_paths(source="cwfis"):
    """Resolve cohort-specific paths from the constants, including caller overrides."""
    if source == "cwfis":
        return {"clean": CLEAN_DATA_DIR, "inputs": INPUT_DATA_DIR, "outputs": OUTPUTS_DIR,
                "binning": BINNING_OUTPUT_PATH, "selection": VARIABLE_SELECTION_OUTPUT_PATH,
                "baseline": BASELINE_OUTPUTS_DIR, "randomforest": RANDOM_FOREST_OUTPUTS_DIR,
                "xgboost": XGBOOST_OUTPUTS_DIR}
    if source == "ciffc":
        return {"clean": CIFFC_CLEAN_DATA_DIR, "inputs": CIFFC_INPUT_DATA_DIR, "outputs": CIFFC_OUTPUTS_DIR,
                "binning": CIFFC_OUTPUTS_DIR / BINNING_OUTPUT_PATH.name,
                "selection": CIFFC_OUTPUTS_DIR / VARIABLE_SELECTION_OUTPUT_PATH.name,
                "baseline": CIFFC_BASELINE_OUTPUTS_DIR, "randomforest": CIFFC_RANDOM_FOREST_OUTPUTS_DIR,
                "xgboost": CIFFC_XGBOOST_OUTPUTS_DIR}
    raise ValueError(f"Unknown data source: {source}")
