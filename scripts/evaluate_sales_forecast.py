"""Formal evaluation of the Nexova revenue forecast (task 19): temporal CV, learning curve, MAE vs RMSE, diagnosis.

    scripts/.venv-forecast/bin/python scripts/evaluate_sales_forecast.py

Everything here uses ONLY the training years (2016–2023). The 2024–2025 test years stay untouched, as in the
ticket: they were used once, in task 18, to report the final metrics.

1. Temporal CV: 5 expanding-window folds of 12 months (validation = calendar years 2019 … 2023), built by
   data/process/sales_forecasting.time_series_folds and checked against sklearn's TimeSeriesSplit. For every
   fold the script checks that train indices precede validation indices, and that the features of the fold's
   rows are identical when recomputed from the raw series cut at the end of the fold (no lag/rolling leakage
   across the fold boundary). Scaler and forest are fitted on the fold's training rows only (one Pipeline).
2. Learning curve: for each training size n, train on the n most recent months before the validation year and
   measure the in-sample (train) and validation error. Folds 3–5 (validation 2021, 2022, 2023) have ≥ 47
   training months, so every point of the curve averages the same three folds.
3. MAE and RMSE in USD (and as % of the mean month) for train and validation, mean ± std across folds.
4. Candidate corrective actions, compared with the same CV (never with the test years).

Outputs: data/eval/learning_curve.png and data/eval/sales_forecast/evaluation_metrics.json.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from sklearn.model_selection import TimeSeriesSplit  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "data" / "eval"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


train_script = _load("nexova_train_sales_forecast", REPO / "scripts" / "train_sales_forecast.py")
sf = train_script.sf  # the same data/process/sales_forecasting module the model was trained with
VARIANT = "ratio_to_lag_12"  # chosen in task 18 by CV on the training years (metrics.json → model)
N_SPLITS, FOLD_SIZE = 5, 12
CURVE_SIZES = [12, 18, 24, 30, 36, 42, 47]
CURVE_FOLDS = [2, 3, 4]  # validation years 2021, 2022, 2023


def make_model(**forest_params):
    model = train_script.make_model()
    if forest_params:
        model.set_params(**{f"forest__{k}": v for k, v in forest_params.items()})
    return model


def errors(actual: np.ndarray, pred: np.ndarray) -> dict:
    err = actual - pred
    return {"mae": float(np.mean(np.abs(err))), "rmse": float(np.sqrt(np.mean(err ** 2))),
            "mean_month": float(actual.mean()), "mean_error": float(err.mean()),
            "over_share": float(np.mean(pred > actual)),
            "bias_share": float(err.mean() ** 2 / np.mean(err ** 2))}  # part of the MSE that is a constant offset


def fit_predict(model, fit: pd.DataFrame, rows: pd.DataFrame, features=None) -> np.ndarray:
    return train_script.from_target(model.predict(rows[features or sf.FEATURES]), rows, VARIANT)


def check_fold(clean: pd.DataFrame, rows: pd.DataFrame, tr: np.ndarray, va: np.ndarray) -> dict:
    """Order + leakage checks for one fold. Raises AssertionError on any violation."""
    assert tr.max() < va.min(), "a training index is not before the validation block"
    assert np.all(np.diff(tr) == 1) and np.all(np.diff(va) == 1), "indices are not consecutive (shuffled)"
    months = rows["month"].to_numpy()
    assert (months[tr].max() < months[va].min()), "a training month is not before the validation months"
    # recompute the features from the raw series cut at the last validation month: nothing after the fold exists
    cut = clean[clean["month"] <= months[va].max()]
    recomputed = sf.add_time_features(cut).set_index("month").loc[months[np.r_[tr, va]], sf.FEATURES]
    original = rows.set_index("month").loc[months[np.r_[tr, va]], sf.FEATURES]
    pd.testing.assert_frame_equal(recomputed, original)
    # and the training rows do not change if the validation months are rewritten (they never look forward)
    altered = cut.copy()
    altered.loc[altered["month"] >= months[va].min(), ["revenue_usd", "active_contracts"]] *= 3
    redone = sf.add_time_features(altered).set_index("month").loc[months[tr], sf.FEATURES]
    pd.testing.assert_frame_equal(redone, original.loc[months[tr]])
    return {"train": [str(pd.Timestamp(months[tr].min()).date()), str(pd.Timestamp(months[tr].max()).date()),
                      int(len(tr))],
            "validation": [str(pd.Timestamp(months[va].min()).date()), str(pd.Timestamp(months[va].max()).date()),
                           int(len(va))],
            "order_ok": True, "features_recomputed_identical": True, "train_features_independent_of_validation": True}


def cross_validate(rows: pd.DataFrame, folds, features=None, **forest_params) -> list[dict]:
    features = features or sf.FEATURES
    per_fold = []
    for tr, va in folds:
        fit, val = rows.iloc[tr], rows.iloc[va]
        model = make_model(**forest_params).fit(fit[features], train_script.to_target(fit, VARIANT))
        per_fold.append({"train": errors(fit[sf.TARGET].to_numpy(), fit_predict(model, fit, fit, features)),
                         "validation": errors(val[sf.TARGET].to_numpy(), fit_predict(model, fit, val, features))})
    return per_fold


def summarize(per_fold: list[dict]) -> dict:
    out = {}
    for part in ("train", "validation"):
        for metric in ("mae", "rmse"):
            values = np.array([f[part][metric] for f in per_fold])
            pct = np.array([f[part][metric] / f[part]["mean_month"] * 100 for f in per_fold])
            out[f"{part}_{metric}_usd"] = {"mean": round(float(values.mean()), 2), "std": round(float(values.std(ddof=1)), 2)}
            out[f"{part}_{metric}_pct_of_mean_month"] = {"mean": round(float(pct.mean()), 2),
                                                         "std": round(float(pct.std(ddof=1)), 2)}
    val_mean_error = np.array([f["validation"]["mean_error"] for f in per_fold])
    out["validation_mean_error_usd"] = {"mean": round(float(val_mean_error.mean()), 2),
                                        "std": round(float(val_mean_error.std(ddof=1)), 2)}
    out["validation_bias_share_of_mse"] = round(float(np.mean([f["validation"]["bias_share"] for f in per_fold])), 3)
    out["validation_over_prediction_share"] = round(float(np.mean([f["validation"]["over_share"] for f in per_fold])), 3)
    out["rmse_gap_ratio_validation_over_train"] = round(
        out["validation_rmse_usd"]["mean"] / out["train_rmse_usd"]["mean"], 2)
    return out


def learning_curve(rows: pd.DataFrame, folds, **forest_params) -> list[dict]:
    points = []
    for n in CURVE_SIZES:
        tr_rmse, va_rmse, tr_mae, va_mae = [], [], [], []
        for k in CURVE_FOLDS:
            tr, va = folds[k]
            fit, val = rows.iloc[tr[-n:]], rows.iloc[va]  # the n most recent months before the validation year
            model = make_model(**forest_params).fit(fit[sf.FEATURES], train_script.to_target(fit, VARIANT))
            t = errors(fit[sf.TARGET].to_numpy(), fit_predict(model, fit, fit))
            v = errors(val[sf.TARGET].to_numpy(), fit_predict(model, fit, val))
            tr_rmse.append(t["rmse"]); va_rmse.append(v["rmse"]); tr_mae.append(t["mae"]); va_mae.append(v["mae"])
        points.append({"train_size": n,
                       "train_rmse": [round(float(np.mean(tr_rmse)), 2), round(float(np.std(tr_rmse, ddof=1)), 2)],
                       "validation_rmse": [round(float(np.mean(va_rmse)), 2), round(float(np.std(va_rmse, ddof=1)), 2)],
                       "train_mae": round(float(np.mean(tr_mae)), 2),
                       "validation_mae": round(float(np.mean(va_mae)), 2)})
    return points


def plot_curve(points: list[dict], regularized: list[dict], mean_month: float) -> None:
    n = [p["train_size"] for p in points]
    tr = np.array([p["train_rmse"] for p in points]) / mean_month * 100
    va = np.array([p["validation_rmse"] for p in points]) / mean_month * 100
    tr_r = np.array([p["train_rmse"] for p in regularized]) / mean_month * 100
    va_r = np.array([p["validation_rmse"] for p in regularized]) / mean_month * 100
    fig, ax = plt.subplots(figsize=(9, 6))
    ax.plot(n, tr[:, 0], marker="o", color="#4c78a8", label="Entrenamiento: modelo actual (min_samples_leaf=2)")
    ax.fill_between(n, tr[:, 0] - tr[:, 1], tr[:, 0] + tr[:, 1], color="#4c78a8", alpha=0.15)
    ax.plot(n, va[:, 0], marker="s", color="#e45756", label="Validación: modelo actual (min_samples_leaf=2)")
    ax.fill_between(n, va[:, 0] - va[:, 1], va[:, 0] + va[:, 1], color="#e45756", alpha=0.15)
    ax.plot(n, tr_r[:, 0], ls="--", marker="o", ms=3, color="#4c78a8", alpha=0.7,
            label="Entrenamiento: acción correctiva (min_samples_leaf=16)")
    ax.plot(n, va_r[:, 0], ls="--", marker="s", ms=3, color="#e45756", alpha=0.7,
            label="Validación: acción correctiva (min_samples_leaf=16)")
    ax.set_xlabel("Meses de entrenamiento (los más recientes antes del año validado)")
    ax.set_ylabel("RMSE como % del ingreso mensual medio")
    ax.set_title("Nexova · curva de aprendizaje del Random Forest\n(media ± desv. de 3 folds temporales: validación 2021, 2022, 2023)")
    ax.set_ylim(bottom=0)
    ax.grid(alpha=0.3)
    ax.legend(fontsize=8, loc="upper center", bbox_to_anchor=(0.5, -0.14), ncol=2)
    fig.tight_layout()
    fig.savefig(OUT / "learning_curve.png", dpi=130)
    plt.close(fig)


def main() -> int:
    clean, _ = sf.clean_sales(pd.read_csv(train_script.CSV))
    featured = sf.add_time_features(clean)
    train, _test = sf.split_train_test(featured)  # the test years are not used below
    rows = sf.model_rows(train).reset_index(drop=True)

    folds = sf.time_series_folds(len(rows), N_SPLITS, FOLD_SIZE)
    sk = list(TimeSeriesSplit(n_splits=N_SPLITS, test_size=FOLD_SIZE).split(rows))
    assert all(np.array_equal(a, c) and np.array_equal(b, d) for (a, b), (c, d) in zip(folds, sk)), \
        "folds differ from sklearn's TimeSeriesSplit"
    fold_checks = [check_fold(clean, rows, tr, va) for tr, va in folds]

    base = cross_validate(rows, folds)
    summary = summarize(base)
    curve = learning_curve(rows, folds)
    curve_regularized = learning_curve(rows, folds, min_samples_leaf=16)
    mean_month = float(rows[sf.TARGET].mean())
    plot_curve(curve, curve_regularized, float(np.mean([rows.iloc[folds[k][1]][sf.TARGET].mean() for k in CURVE_FOLDS])))

    candidates = {
        "current (min_samples_leaf=2, max_features=1.0)": {},
        "min_samples_leaf=5": {"min_samples_leaf": 5},
        "min_samples_leaf=8": {"min_samples_leaf": 8},
        "min_samples_leaf=12": {"min_samples_leaf": 12},
        "min_samples_leaf=16": {"min_samples_leaf": 16},
        "min_samples_leaf=24": {"min_samples_leaf": 24},
        "max_features=0.5": {"max_features": 0.5},
        "max_depth=4": {"max_depth": 4},
        "min_samples_leaf=5 + max_features=0.5": {"min_samples_leaf": 5, "max_features": 0.5},
    }
    actions = {}
    for name, params in candidates.items():
        s = summarize(cross_validate(rows, folds, **params))
        actions[name] = {"validation_rmse_pct": s["validation_rmse_pct_of_mean_month"],
                         "train_rmse_pct": s["train_rmse_pct_of_mean_month"],
                         "validation_mae_pct": s["validation_mae_pct_of_mean_month"],
                         "gap_ratio": s["rmse_gap_ratio_validation_over_train"],
                         "validation_bias_share_of_mse": s["validation_bias_share_of_mse"]}

    # Follow-up: the yearly bias. BRIEFING: annual growth alternates between X+Y and X-Y (≈7 % / ≈1 %). The
    # growth of the previous complete calendar year is known on 1 January, so it is causal. It needs two
    # complete previous years, so this comparison uses rows from 2018 on for both feature sets.
    totals = clean.groupby(clean["month"].dt.year)[sf.TARGET].sum()
    regime = rows.copy()
    regime["prior_year_growth"] = regime["month"].dt.year.map(lambda y: totals.get(y - 1, np.nan) / totals.get(y - 2, np.nan) - 1)
    regime = regime[regime["month"] >= "2018-01-01"].reset_index(drop=True)
    regime_folds = sf.time_series_folds(len(regime), N_SPLITS, FOLD_SIZE)
    regime_runs = {}
    for name, feats in (("features of task 18", sf.FEATURES),
                        ("+ prior_year_growth", [*sf.FEATURES, "prior_year_growth"])):
        for leaf in (2, 16):
            per = cross_validate(regime, regime_folds, feats, min_samples_leaf=leaf)
            s = summarize(per)
            regime_runs[f"{name} · min_samples_leaf={leaf}"] = {
                "validation_rmse_pct": s["validation_rmse_pct_of_mean_month"],
                "validation_mean_error_usd_by_fold": [round(f["validation"]["mean_error"]) for f in per],
                "validation_bias_share_of_mse": s["validation_bias_share_of_mse"]}

    result = {
        "scope": "training years only (2016-2023); rows with full history: 2017-02..2023-12",
        "rows": int(len(rows)), "target_variant": VARIANT, "mean_month_usd_train_rows": round(mean_month, 2),
        "folds": fold_checks, "folds_equal_sklearn_timeseriessplit": True,
        "per_fold": [{"validation_year": c["validation"][0][:4],
                      "train_rmse_usd": round(f["train"]["rmse"], 2), "validation_rmse_usd": round(f["validation"]["rmse"], 2),
                      "train_mae_usd": round(f["train"]["mae"], 2), "validation_mae_usd": round(f["validation"]["mae"], 2),
                      "validation_mean_error_usd": round(f["validation"]["mean_error"], 2)}
                     for c, f in zip(fold_checks, base)],
        "cv_summary": summary,
        "learning_curve": curve,
        "learning_curve_min_samples_leaf_16": curve_regularized,
        "learning_curve_pct_denominator_usd": round(float(np.mean([rows.iloc[folds[k][1]][sf.TARGET].mean()
                                                                   for k in CURVE_FOLDS])), 2),
        "corrective_action_candidates_cv": actions,
        "yearly_bias_follow_up_rows_2018_on": regime_runs,
    }
    (OUT / "sales_forecast" / "evaluation_metrics.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({k: result[k] for k in ("per_fold", "cv_summary", "learning_curve",
                                             "corrective_action_candidates_cv", "yearly_bias_follow_up_rows_2018_on")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
