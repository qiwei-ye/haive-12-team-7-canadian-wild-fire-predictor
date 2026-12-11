"""Run data preprocessing, historical merging, and baseline/challenger training.

Usage: .venv/Scripts/python.exe run_pipeline.py preprocess [--only climate|geological]
       .venv/Scripts/python.exe run_pipeline.py preprocess --only fire
       .venv/Scripts/python.exe run_pipeline.py merge
       .venv/Scripts/python.exe run_pipeline.py merge --netcdf-only
       .venv/Scripts/python.exe run_pipeline.py merge --source ciffc
       .venv/Scripts/python.exe run_pipeline.py prediction
       .venv/Scripts/python.exe run_pipeline.py predict
       .venv/Scripts/python.exe run_pipeline.py train
       .venv/Scripts/python.exe run_pipeline.py train --model challengers
       .venv/Scripts/python.exe run_pipeline.py train --model baseline
       .venv/Scripts/python.exe run_pipeline.py train --source ciffc --model baseline
       .venv/Scripts/python.exe run_pipeline.py train --source ciffc --model randomforest
       .venv/Scripts/python.exe run_pipeline.py train --source ciffc --model xgboost
       .venv/Scripts/python.exe run_pipeline.py train --model randomforest
       .venv/Scripts/python.exe run_pipeline.py train --model xgboost
       .venv/Scripts/python.exe run_pipeline.py evaluate [--model baseline|randomforest|xgboost]

Outputs are NetCDF files under data/processed/climate/<source>/<split>/ and
data/processed/static/<source>/. grid.nc stores the common Canadian cell centres;
canada_cells.gpkg stores their polygon support clipped to the Canadian boundary.
The default boundary comes from the local ecodistrict polygons; --boundary can
select another local Canadian polygon file. No inputs are downloaded.

Only cell centres inside Canada are retained. Climate means use valid Canadian
source centres; categorical rasters use mode. Historical tas gaps use original
same-cell observations over [t-3, t+3]; other unavailable values remain NaN.
CanESM5 is the only future climate source. Its processed files begin on 2026-08-01
to support rolling features; the prediction window remains 2026-09-01 to
2027-08-31. Forecast coverage is limited to the supplied files. Static elevation
remains district-level information.

Fire preprocessing reduces CIFFC report versions into data/processed/fire/ciffc.csv.
Reviewed source-version rules resolve aliases and exclude invalid versions and
incompatible earlier recording episodes; valid observation points are preserved.
Each resolved history retains its first usable known-size observation and, if initially small, its
first later observation at or above LARGE_FIRE_THRESHOLD_HA. Dates use status_date
from the selected version; record_start still orders versions and growth;
unknown sizes are skipped and EX versions remain eligible. The six output fields
are fire_id, latitude, longitude, date, is_large, and became_large. became_large
labels a small observation with a strictly later large observation; large rows
always have zero. It is a retrospective outcome, not a prediction-time input.
Event selection and growth labels use the complete source history, then exported
rows are restricted to TIME_WINDOWS training/validation start through testing end,
inclusive. Grid filtering remains a separate merge-stage operation.
It runs separately with --only fire;
the default 'all' selection continues to process climate/geological predictors.

The default merge/model stages consume the retained legacy cwfis.csv and its
six-column schema. Merge --source ciffc joins first-small CIFFC cell-days to the
existing clean climate, elevation and land-cover predictors, omitting fire-area
history. It writes variable-row daily CSVs and an observation-based merged.nc
under data/clean/ciffc, with retrospective became_large targets aggregated by
maximum across small fires in the same cell-day. No empty cell-days are added.
Existing temporal partitions, grid exclusions and omitted dates are retained.
Model training and selected-input defaults remain CWFIS. Train --source ciffc
fits the baseline and both challengers to became_large only on eligible first-small training cell-days,
scores both the sparse cohort and full historical grid with each training-fitted model,
and writes outputs/ciffc/<model>. Full-grid scores remain conditional on a
hypothetical first-small observation. CIFFC rankings show only small-to-large
incidents, scored on status_date of their first-known-small source version.
All ranking plots include solid daily maxima and dashed daily medians and 75th percentiles over cells.

Prediction prepares future selected CIFFC inputs in data/prediction/ciffc.nc.
Predict applies the saved CIFFC XGBoost pipeline without fitting and writes
outputs/prediction/xgboost_prediction.nc and .png. Incomplete rows retain missing
probabilities. The graph shows daily cell minima, 25th percentiles, medians,
75th percentiles, 90th percentiles and maxima on a log probability axis.

The default merge writes CSVs under data/clean/cwfis/{training,validation,test}.
It also combines those CSVs in data/clean/cwfis/merged.nc, with partition(time).
Use merge --netcdf-only to combine existing CSVs without regenerating them.
Training/validation dates are split chronologically using the configured fractions.
Fire processing begins in September 2017; August 2020 climate is stored as history
before the clean modelling window. The two numerical fire-size predictors sum
stored areas across the centre cell and eight retained neighbours over
[t-14 days, t) and [t-2 calendar years, t-14 days). Today is excluded from both;
unknown areas produce missing totals. Future features require observations
covering the relevant windows.
Weather features are inclusive 30-day precipitation sums and 7-day minima of daily
average temperature; incomplete windows remain missing across split boundaries.
Only ORRC climate, elevation, land cover, earlier fire history, and CWFIS targets
are included. Missing predictors remain blank; missing target indicators use 0.
Zero targets mean no reported
large fire, not verified absence; merge_summary.json documents coverage/exclusions.

Train reads existing selected predictors from data/inputs/cwfis/merged.nc. By default
it runs the WoE logistic baseline, Random Forest, and XGBoost.
Validation/test remain held out. Evaluation uses probabilities directly:
ROC-AUC, log loss and Brier score, without a binary decision rule.
--model challengers selects both ensembles; each model can also run individually.
Default outputs use outputs/cwfis model directories in src/config.py; --output-dir selects
a parent directory containing baseline/, randomforest/, and xgboost/. Prepare
selected inputs with python -m src.variable_selection before training.
Evaluate refreshes probability metrics, ROC plots and September-August ranking
plots from saved probabilities
without refitting models. Its default input and output paths use CWFIS.
"""

import argparse
import importlib
import logging
from pathlib import Path

from src import config


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command")
    preprocess = commands.add_parser("preprocess", help="Prepare predictors or standardise fire records")
    preprocess.add_argument("--only", choices=("all", "climate", "geological", "fire"), default="all",
                            help="Default 'all' processes predictors; select 'fire' for fire records")
    preprocess.add_argument("--boundary", type=Path, default=config.ECODISTRICTS_PATH,
                            help="Local Canadian polygon boundary (defaults to ecodistricts)")
    preprocess.add_argument("--output-dir", type=Path, default=config.PROCESSED_DATA_DIR)
    merge = commands.add_parser("merge", help="Create daily historical training, validation, and test CSVs")
    merge.add_argument("--processed-dir", type=Path, default=config.PROCESSED_DATA_DIR)
    merge.add_argument("--source", choices=("cwfis", "ciffc"), default="cwfis",
                       help="Fire cohort: full CWFIS grid or first-small CIFFC cell-days")
    merge.add_argument("--output-dir", type=Path, help="Defaults to data/clean/<source>")
    merge.add_argument("--predictor-dir", type=Path, default=config.CLEAN_DATA_DIR,
                       help="Existing CWFIS clean predictor directory used by the CIFFC merge")
    merge.add_argument("--boundary", type=Path, default=config.ECODISTRICTS_PATH)
    merge.add_argument("--netcdf-only", action="store_true", help="Combine existing CWFIS daily CSVs into merged.nc only")
    prediction = commands.add_parser("prediction", help="Create future CIFFC selected inputs without targets")
    prediction.add_argument("--processed-dir", type=Path, default=config.PROCESSED_DATA_DIR)
    prediction.add_argument("--input", type=Path, default=config.CIFFC_INPUT_DATA_DIR / config.CLEAN_MERGED_FILENAME,
                            help="Existing selected CIFFC input schema")
    prediction.add_argument("--output-dir", type=Path, default=config.PREDICTION_DATA_DIR)
    predict = commands.add_parser("predict", help="Score future CIFFC inputs with the frozen XGBoost pipeline")
    predict.add_argument("--input", type=Path, default=config.PREDICTION_DATA_DIR / "ciffc.nc")
    predict.add_argument("--model-path", type=Path, default=config.CIFFC_XGBOOST_OUTPUTS_DIR / "xgboost_model.joblib")
    predict.add_argument("--output-dir", type=Path, default=config.PREDICTION_OUTPUTS_DIR)
    train = commands.add_parser("train", help="Fit the baseline and tree challengers on selected inputs")
    train.add_argument("--model", choices=("all", "baseline", "challengers", "randomforest", "xgboost"), default="all",
                       help="Default 'all': baseline, Random Forest, XGBoost; 'challengers': both ensembles")
    train.add_argument('--source', choices=('cwfis', 'ciffc'), default='cwfis',
                       help='Fire cohort: full-grid CWFIS occurrence or CIFFC conditional small-fire growth')
    train.add_argument('--full-input', type=Path, help='CIFFC full-grid predictors; defaults to data/clean/cwfis/merged.nc')
    train.add_argument("--input", type=Path,
                       help="Selected predictor NetCDF, including targets and temporal partitions")
    train.add_argument("--output-dir", type=Path,
                       help="Parent output directory; each model gets its own subdirectory (defaults to config paths)")
    evaluate = commands.add_parser("evaluate", help="Refresh probability metrics and ROC plots from saved probabilities")
    evaluate.add_argument("--model", choices=("all", "baseline", "randomforest", "xgboost"), default="all")
    evaluate.add_argument("--input", type=Path, default=config.INPUT_DATA_DIR / config.CLEAN_MERGED_FILENAME)
    evaluate.add_argument("--output-dir", type=Path, default=config.OUTPUTS_DIR,
                          help="Parent directory containing existing model output folders")
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        print("\nConfigured time windows (inclusive):")
        for name, (start_date, end_date) in config.TIME_WINDOWS.items():
            print(f"{name}: {start_date} to {end_date}")
        return 0
    if args.output_dir is not None and args.output_dir.resolve().is_relative_to(config.RAW_DATA_DIR.resolve()):
        parser.error("--output-dir must not be inside the raw input directory")

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    logger = logging.getLogger(__name__)
    if args.command == "predict":
        from src.model_prediction import predict_xgboost
        try:
            predict_xgboost(args.input, args.model_path, args.output_dir)
        except (FileNotFoundError, ValueError, OSError) as error:
            logger.error("Frozen XGBoost prediction failed: %s", error)
            return 1
        return 0
    if args.command == "prediction":
        from src.data_prediction import build_ciffc
        try:
            build_ciffc(args.processed_dir, args.input, args.output_dir / "ciffc.nc")
        except (FileNotFoundError, ValueError, OSError) as error:
            logger.error("Prediction input preparation failed: %s", error)
            return 1
        return 0
    if args.command == "evaluate":
        from src.baseline import refresh_evaluation
        names = ("baseline", "randomforest", "xgboost") if args.model == "all" else (args.model,)
        for name in names:
            try:
                refresh_evaluation(name, args.input, args.output_dir / name)
            except (ValueError, OSError) as error:
                logger.error("%s evaluation failed: %s", name, error)
                return 1
        return 0
    if args.command == "train":
        if args.input is None:
            args.input = (config.CIFFC_INPUT_DATA_DIR if args.source == 'ciffc' else config.INPUT_DATA_DIR) / config.CLEAN_MERGED_FILENAME
        destinations = {"baseline": config.BASELINE_OUTPUTS_DIR,
                        "randomforest": config.RANDOM_FOREST_OUTPUTS_DIR,
                        "xgboost": config.XGBOOST_OUTPUTS_DIR}
        if args.source == 'ciffc':
            destinations['baseline'] = config.CIFFC_BASELINE_OUTPUTS_DIR
            destinations['randomforest'] = config.CIFFC_RANDOM_FOREST_OUTPUTS_DIR
            destinations['xgboost'] = config.CIFFC_XGBOOST_OUTPUTS_DIR
        names = (list(destinations) if args.model == "all" else
                 ["randomforest", "xgboost"] if args.model == "challengers" else [args.model])
        if args.output_dir is not None:
            destinations = {name: args.output_dir / name for name in names}
        for name in names:
            output = destinations[name]
            if any(output.resolve().is_relative_to(path.resolve()) for path in
                   (config.RAW_DATA_DIR, config.PROCESSED_DATA_DIR, config.DATA_DIR / 'clean', config.DATA_DIR / 'inputs')):
                parser.error("Model outputs must be separate from raw, processed, clean, and input data")
        if not args.input.is_file():
            logger.error("Selected model input missing: %s; prepare inputs with python -m src.variable_selection", args.input)
            return 1
        for name in names:
            try:
                module = importlib.import_module(f"src.{name}")
                logger.info("Starting %s: selected inputs %s; outputs %s", name, args.input, destinations[name])
                extra = {'source': 'ciffc', 'full_input_path': args.full_input} if args.source == 'ciffc' else {}
                module.run_classifier(input_path=args.input, output_dir=destinations[name], **extra)
            except (ImportError, ValueError, OSError) as error:
                logger.error("%s training failed: %s", name, error)
                return 1
        logger.info("Finished training: %s", ", ".join(names))
        return 0
    if args.command == "merge":
        from src import data_merge
        output_dir = args.output_dir or (config.CIFFC_CLEAN_DATA_DIR if args.source == "ciffc" else config.CLEAN_DATA_DIR)
        if args.source == "ciffc" and args.netcdf_only:
            parser.error("--netcdf-only applies to CWFIS; rerun merge --source ciffc to refresh its small cohort")
        try:
            if args.source == "ciffc":
                from src import data_merge_ciffc
                data_merge_ciffc.merge(args.processed_dir, args.predictor_dir, output_dir, args.boundary)
            elif args.netcdf_only:
                data_merge.merge_csvs_to_netcdf(output_dir)
            else:
                data_merge.merge(args.processed_dir, output_dir, args.boundary)
        except (FileNotFoundError, ValueError, OSError) as error:
            logger.error("Historical merging failed: %s", error)
            return 1
        return 0
    if args.only == "fire":
        from src import data_fire
        try:
            outputs = data_fire.preprocess(args.output_dir)
        except (ValueError, OSError) as error:
            logger.error("Fire preprocessing failed: %s", error)
            return 1
        logger.info("Finished: %s fire outputs under %s", len(outputs), args.output_dir / "fire")
        return 0

    # Import data stages only when requested, keeping CLI help inexpensive.
    from src import data_climate, data_geological
    from src.preprocessing import create_grid, grid_cells, load_boundary, save_dataset
    from pyogrio.errors import DataSourceError

    try:
        boundary = load_boundary(args.boundary)
        grid = create_grid(boundary)
        grid.attrs["boundary_source"] = str(args.boundary.resolve())
        save_dataset(grid, args.output_dir / "grid.nc", grid, static=True)
        grid_cells(grid, boundary).to_file(args.output_dir / "canada_cells.gpkg", driver="GPKG", layer="cells")
    except (FileNotFoundError, ValueError) as error:
        logger.error("Cannot construct the Canadian grid: %s", error)
        return 1
    logger.info("Common grid: %s Canadian centres at %s by %s degrees", grid.sizes["cell"],
                config.TARGET_LATITUDE_RESOLUTION_DEGREES, config.TARGET_LONGITUDE_RESOLUTION_DEGREES)
    stages = {"climate": data_climate.preprocess, "geological": data_geological.preprocess}
    outputs, errors = [], []
    for name, stage in stages.items():
        if args.only in ("all", name):
            try:
                outputs.extend(stage(grid, boundary, args.output_dir))
            except (FileNotFoundError, ValueError, OSError, DataSourceError) as error:
                logger.error("%s preprocessing failed: %s", name, error)
                errors.append(name)
    logger.info("Finished: %s predictor outputs under %s", len(outputs), args.output_dir)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
