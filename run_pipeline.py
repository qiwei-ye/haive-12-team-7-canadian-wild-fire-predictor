"""Prepare predictors, merge cohorts, fit models, and score frozen predictions.

Run with --help or <command> --help for options; see README.md for the workflow.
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
    predict = commands.add_parser("predict", help="Score future CIFFC inputs with frozen models")
    predict.add_argument("--model", choices=("all", "baseline", "randomforest", "xgboost"),
                         help="Default: highest validation recall in the CIFFC flagging report; all exports every model")
    predict.add_argument("--input", type=Path, default=config.PREDICTION_DATA_DIR / "ciffc.nc")
    predict.add_argument("--model-path", type=Path,
                         help="Override one model artifact: fitted tree pipeline or baseline coefficients CSV")
    predict.add_argument("--output-dir", type=Path, default=config.PREDICTION_OUTPUTS_DIR)
    flagging = commands.add_parser("flagging", help="Compare saved models under the daily quota by validation recall")
    flagging.add_argument("--source", choices=("cwfis", "ciffc"), default="ciffc")
    flagging.add_argument("--input", type=Path, help="Defaults to data/inputs/<source>/merged.nc")
    flagging.add_argument("--probability-dir", type=Path, help="Defaults to outputs/<source>")
    flagging.add_argument("--output-dir", type=Path, help="Defaults to outputs/<source>")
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
    if args.command == "flagging":
        from src.flagging import evaluate_models
        paths = config.source_paths(args.source)
        output_dir = args.output_dir or paths["outputs"]
        try:
            evaluate_models(args.input, args.probability_dir, output_dir / config.FLAGGING_PERFORMANCE_FILENAME,
                            source=args.source)
        except (FileNotFoundError, ValueError, OSError) as error:
            logger.error("%s flagging evaluation failed: %s", args.source.upper(), error)
            return 1
        return 0
    if args.command == "predict":
        from src.model_prediction import MODEL_LABELS, predict_model
        if args.model == "all" and args.model_path is not None:
            parser.error("--model-path overrides one model; select a single --model")
        names = tuple(MODEL_LABELS) if args.model == "all" else (args.model,)
        for name in names:
            try:
                predict_model(args.input, args.model_path, args.output_dir, model_name=name)
            except (FileNotFoundError, ValueError, OSError) as error:
                logger.error("Frozen %s prediction failed: %s", MODEL_LABELS.get(name, "selected model"), error)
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
        paths = config.source_paths(args.source)
        if args.input is None:
            args.input = paths["inputs"] / config.CLEAN_MERGED_FILENAME
        destinations = {name: paths[name] for name in ("baseline", "randomforest", "xgboost")}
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
