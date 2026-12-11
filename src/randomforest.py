"""Random forest on selected raw predictors; no binning or WoE.

Fit explicitly: .venv/Scripts/python.exe -m src.randomforest --fit
CIFFC fit: .venv/Scripts/python.exe -m src.randomforest --fit --source ciffc

The 9 configured combinations use five shuffled stratified training folds and
ROC-AUC scoring. Each tree draws 80% of the current fold's training rows with
replacement. Nominal land cover is one-hot encoded inside each fold; max_features
counts the resulting model input columns. No model runs on import or without --fit.
"""

import argparse
import logging
from pathlib import Path

from sklearn.ensemble import RandomForestClassifier

from . import config
from .tree_models import fit_tree_classifier, run_tree_classifier


LOGGER = logging.getLogger(__name__)


def build_estimator():
    return RandomForestClassifier(
        **config.RANDOM_FOREST_PARAMETERS, random_state=config.RANDOM_SEED,
        n_jobs=config.TREE_MODEL_N_JOBS,
    )


def fit_random_forest(features, target, source="cwfis"):
    """Choose depth/leaf size using training folds; max_features stays fixed."""
    if source not in ('cwfis', 'ciffc'):
        raise ValueError(f'Unknown Random Forest source: {source}')
    grid = config.CIFFC_RANDOM_FOREST_PARAM_GRID if source == 'ciffc' else config.RANDOM_FOREST_PARAM_GRID
    return fit_tree_classifier(features, target, build_estimator(), grid)


def run_classifier(input_path=None, output_dir=None, source="cwfis", full_input_path=None):
    if source not in ('cwfis', 'ciffc'):
        raise ValueError(f'Unknown Random Forest source: {source}')
    input_dir = config.CIFFC_INPUT_DATA_DIR if source == 'ciffc' else config.INPUT_DATA_DIR
    destination = config.CIFFC_RANDOM_FOREST_OUTPUTS_DIR if source == 'ciffc' else config.RANDOM_FOREST_OUTPUTS_DIR
    fit = (lambda features, target: fit_random_forest(features, target, source=source)) if source == 'ciffc' else fit_random_forest
    return run_tree_classifier(
        "randomforest", fit,
        input_path if input_path is not None else input_dir / config.CLEAN_MERGED_FILENAME,
        output_dir if output_dir is not None else destination,
        importance_type="mean_decrease_impurity; summed_across_one_hot_columns",
        source_name=source, full_input_path=full_input_path,
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--fit", action="store_true", help="Run training-only CV, refit, and export partition results")
    parser.add_argument('--source', choices=('cwfis', 'ciffc'), default='cwfis')
    parser.add_argument("--input", type=Path, help='Default: data/inputs/<source>/merged.nc')
    parser.add_argument("--output-dir", type=Path, help='Default: outputs/<source>/randomforest')
    parser.add_argument('--full-input', type=Path, help='CIFFC full-grid predictors; default: data/clean/cwfis/merged.nc')
    args = parser.parse_args(argv)
    if not args.fit:
        parser.print_help()
        return 0
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    try:
        run_classifier(args.input, args.output_dir, source=args.source, full_input_path=args.full_input)
    except (ValueError, OSError) as error:
        LOGGER.error("Random forest failed: %s", error)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
