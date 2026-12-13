"""Train and evaluate the Nexova monthly revenue forecast (ticket from Finance, nexova-BRIEFING sales forecasting).

    scripts/.venv-forecast/bin/python scripts/train_sales_forecast.py
    (environment: uv venv -p 3.11 scripts/.venv-forecast
                  uv pip install --python scripts/.venv-forecast/bin/python -r scripts/requirements-forecast.txt)

Steps
  1. Load data/raw/nexova_sales.csv, keep `consolidated`, fill empty values (data/process/sales_forecasting.py).
  2. Decompose the TRAINING years (trend / seasonality / residual) and check them against the BRIEFING pattern.
  3. Causal features: lags 1, 2, 12 · rolling mean/std on shift(1) · month sin/cos, quarter, August, Jan–Feb.
  4. Split: 2016–2023 (8 years) train, 2024–2025 (2 years) test. Nothing from the test years is used to fit,
     scale or choose anything; the target variant is chosen with TimeSeriesSplit on the training years only.
  5. Random Forest (scikit-learn), random_state=42, StandardScaler fitted on train inside the same Pipeline.
  6. Test metrics: MSE (USD² and RMSE as % of the mean month), PSI, Gini, K2 Score; plus R², MAPE and coverage.
  7. Chart: test actuals vs prediction with the variability band of the forest (P10–P90 of the 500 trees) and
     the empirical 90 % band from the cross-validation errors.

Why Random Forest and not XGBoost (criteria from the ticket):
  - Data size: 96 training months, 83 with full history. XGBoost's boosting needs tuning (learning rate, depth,
    rounds, regularisation) that 83 rows cannot validate reliably; a forest with sensible defaults is hard to
    overfit badly because it averages 500 independent trees.
  - Explainability: Finance must not see a black box. The forest gives feature importances and, for each month,
    the spread of its 500 trees, which is exactly the variability band the tech lead asked for.
  - Time for tuning: one deterministic model, no search grid, reproducible with random_state=42.
  Known limit: trees cannot extrapolate above the highest value seen in training, and Nexova grows every year.
  So the forest predicts the ratio revenue / revenue 12 months earlier (a scale-free seasonal growth factor) when
  the training-only cross-validation shows it beats predicting the raw level.

Run it from the repository root. Outputs go to data/eval/sales_forecast/.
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
from scipy import stats  # noqa: E402
from sklearn.ensemble import RandomForestRegressor  # noqa: E402
from sklearn.metrics import r2_score  # noqa: E402
from sklearn.model_selection import TimeSeriesSplit  # noqa: E402
from sklearn.pipeline import Pipeline  # noqa: E402
from sklearn.preprocessing import StandardScaler  # noqa: E402
from statsmodels.tsa.seasonal import seasonal_decompose  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
CSV = REPO / "data" / "raw" / "nexova_sales.csv"
OUT = REPO / "data" / "eval" / "sales_forecast"
SEED = 42
N_TREES = 500


def _load_module():
    spec = importlib.util.spec_from_file_location("nexova_sales_forecasting",
                                                  REPO / "data" / "process" / "sales_forecasting.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


sf = _load_module()


def make_model() -> Pipeline:
    # Trees do not need scaling, but the scaler is fitted on train only and keeps the features on one scale for
    # anyone who inspects or swaps the model (revenue in hundreds of thousands vs. sin/cos in [-1, 1]).
    return Pipeline([
        ("scale", StandardScaler()),
        ("forest", RandomForestRegressor(n_estimators=N_TREES, min_samples_leaf=2, random_state=SEED, n_jobs=1)),
    ])


def to_target(rows: pd.DataFrame, variant: str) -> pd.Series:
    return rows[sf.TARGET] / rows["lag_12"] if variant == "ratio_to_lag_12" else rows[sf.TARGET]


def from_target(values: np.ndarray, rows: pd.DataFrame, variant: str) -> np.ndarray:
    return values * rows["lag_12"].to_numpy() if variant == "ratio_to_lag_12" else values


def cross_validate(train_rows: pd.DataFrame, variant: str) -> dict:
    """Expanding-window CV inside the training years only. Returns MSE and relative errors (for the band)."""
    errors, rel = [], []
    for fit_idx, val_idx in TimeSeriesSplit(n_splits=5, test_size=12).split(train_rows):
        fit, val = train_rows.iloc[fit_idx], train_rows.iloc[val_idx]
        model = make_model().fit(fit[sf.FEATURES], to_target(fit, variant))
        pred = from_target(model.predict(val[sf.FEATURES]), val, variant)
        errors.append(sf.mse(val[sf.TARGET], pred))
        rel.extend((val[sf.TARGET].to_numpy() - pred) / pred)
    return {"variant": variant, "cv_mse": float(np.mean(errors)), "relative_errors": np.array(rel)}


def tree_predictions(model: Pipeline, rows: pd.DataFrame, variant: str) -> np.ndarray:
    scaled = model.named_steps["scale"].transform(rows[sf.FEATURES])
    per_tree = np.stack([tree.predict(scaled) for tree in model.named_steps["forest"].estimators_])
    return np.stack([from_target(p, rows, variant) for p in per_tree])  # trees × months


def recursive_forecast(model: Pipeline, history: pd.DataFrame, test_months: pd.Series, variant: str) -> np.ndarray:
    """24-month forecast made on 2023-12-31: each month's lags use the previous predictions, not the actuals."""
    series = history[["month", "revenue_usd", "active_contracts", "avg_contract_value_usd", "business_line"]].copy()
    preds = []
    for month in test_months:
        nxt = pd.DataFrame({"month": [month], "revenue_usd": [np.nan],
                            "active_contracts": [series["active_contracts"].iloc[-1]],
                            "avg_contract_value_usd": [series["avg_contract_value_usd"].iloc[-1]],
                            "business_line": ["consolidated"]})
        feats = sf.add_time_features(pd.concat([series, nxt], ignore_index=True)).iloc[[-1]]
        value = float(from_target(model.predict(feats[sf.FEATURES]), feats, variant)[0])
        preds.append(value)
        nxt["revenue_usd"] = value
        series = pd.concat([series, nxt], ignore_index=True)
    return np.array(preds)


def decomposition_check(train: pd.DataFrame) -> dict:
    series = train.set_index("month")[sf.TARGET].asfreq("MS")
    dec = seasonal_decompose(series, model="multiplicative", period=12)
    factors = dec.seasonal.groupby(dec.seasonal.index.month).first()
    fig = dec.plot()
    fig.set_size_inches(10, 7)
    fig.suptitle("Nexova revenue_usd (consolidated), 2016–2023 · multiplicative decomposition", y=1.0)
    fig.tight_layout()
    fig.savefig(OUT / "decomposition.png", dpi=120)
    plt.close(fig)
    yearly = train.groupby(train["month"].dt.year)[sf.TARGET].sum()
    return {
        "seasonal_factor_by_month": {int(m): round(float(v), 4) for m, v in factors.items()},
        "august_vs_average_pct": round((float(factors[8]) - 1) * 100, 1),
        "jan_feb_vs_average_pct": round((float(factors[[1, 2]].mean()) - 1) * 100, 1),
        "other_months_range_pct": [round((float(factors.drop([1, 2, 8]).min()) - 1) * 100, 1),
                                   round((float(factors.drop([1, 2, 8]).max()) - 1) * 100, 1)],
        "annual_growth_pct_train": {int(y): round(float(g) * 100, 2) for y, g in yearly.pct_change().dropna().items()},
    }


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    raw = pd.read_csv(CSV)
    clean, cleaning = sf.clean_sales(raw)
    featured = sf.add_time_features(clean)
    train, test = sf.split_train_test(featured)
    train_rows = sf.model_rows(train)
    assert not test[sf.FEATURES].isna().any().any(), "test rows must have full history from the training years"

    decomposition = decomposition_check(train)

    cv = {v: cross_validate(train_rows, v) for v in ("level", "ratio_to_lag_12")}
    variant = min(cv, key=lambda v: cv[v]["cv_mse"])

    model = make_model().fit(train_rows[sf.FEATURES], to_target(train_rows, variant))
    pred = from_target(model.predict(test[sf.FEATURES]), test, variant)
    trees = tree_predictions(model, test, variant)
    p10, p90 = np.percentile(trees, [10, 90], axis=0)
    q = float(np.quantile(np.abs(cv[variant]["relative_errors"]), 0.90))
    lo90, hi90 = pred * (1 - q), pred * (1 + q)
    recursive = recursive_forecast(model, train, test["month"], variant)
    seasonal_naive = test["lag_12"].to_numpy()

    actual = test[sf.TARGET].to_numpy()
    residuals = actual - pred
    mean_month = float(actual.mean())
    k2, k2_p = stats.normaltest(residuals)
    mse_value = sf.mse(actual, pred)
    importances = pd.Series(model.named_steps["forest"].feature_importances_, index=sf.FEATURES)

    metrics = {
        "dataset": {"file": "data/raw/nexova_sales.csv", "rows": int(len(raw)),
                    "consolidated_months": int(len(clean)), "months_missing": cleaning.months_missing,
                    "revenue_imputed": cleaning.revenue_imputed, "contracts_imputed": cleaning.contracts_imputed,
                    "range": [str(clean["month"].min().date()), str(clean["month"].max().date())]},
        "split": {"train": [str(train["month"].min().date()), str(train["month"].max().date()), int(len(train))],
                  "train_rows_with_full_history": int(len(train_rows)),
                  "test": [str(test["month"].min().date()), str(test["month"].max().date()), int(len(test))]},
        "model": {"algorithm": "RandomForestRegressor", "n_estimators": N_TREES, "min_samples_leaf": 2,
                  "random_state": SEED, "scaler": "StandardScaler (fit on train)", "target_variant": variant,
                  "features": sf.FEATURES,
                  "cv_mse_by_variant_train_only": {v: round(c["cv_mse"], 2) for v, c in cv.items()}},
        "test_metrics": {
            "mse_usd2": round(mse_value, 2),
            "rmse_usd": round(mse_value ** 0.5, 2),
            "rmse_pct_of_mean_month": round(mse_value ** 0.5 / mean_month * 100, 2),
            "mse_pct_of_mean_month_squared": round(mse_value / mean_month ** 2 * 100, 4),
            "mean_month_usd": round(mean_month, 2),
            "psi_train_vs_test_revenue": round(sf.psi(train[sf.TARGET], actual), 4),
            "psi_train_vs_test_seasonal_ratio": round(sf.psi(train_rows[sf.TARGET] / train_rows["lag_12"],
                                                             actual / test["lag_12"].to_numpy()), 4),
            "psi_actual_vs_predicted_test": round(sf.psi(actual, pred), 4),
            "gini": round(sf.gini(actual, pred), 4),
            "k2_score_dagostino": round(float(k2), 4),
            "k2_p_value": round(float(k2_p), 4),
            "r2": round(float(r2_score(actual, pred)), 4),
            "mape_pct": round(float(np.mean(np.abs(residuals) / actual) * 100), 2),
            "mean_error_usd": round(float(residuals.mean()), 2),
            "coverage_tree_p10_p90_pct": round(float(np.mean((actual >= p10) & (actual <= p90)) * 100), 1),
            "coverage_cv_band_90_pct": round(float(np.mean((actual >= lo90) & (actual <= hi90)) * 100), 1),
            "cv_band_half_width_pct": round(q * 100, 2),
        },
        "baselines_on_test": {
            "seasonal_naive_lag_12": {"mse_usd2": round(sf.mse(actual, seasonal_naive), 2),
                                      "rmse_pct_of_mean_month": round(sf.mse(actual, seasonal_naive) ** 0.5
                                                                      / mean_month * 100, 2),
                                      "gini": round(sf.gini(actual, seasonal_naive), 4)},
            "recursive_24_months": {"mse_usd2": round(sf.mse(actual, recursive), 2),
                                    "rmse_pct_of_mean_month": round(sf.mse(actual, recursive) ** 0.5
                                                                    / mean_month * 100, 2),
                                    "gini": round(sf.gini(actual, recursive), 4)},
        },
        "decomposition_train": decomposition,
        "feature_importance": {k: round(float(v), 4) for k, v in importances.sort_values(ascending=False).items()},
    }
    (OUT / "metrics.json").write_text(json.dumps(metrics, indent=2) + "\n")

    pd.DataFrame({
        "month": test["month"].dt.strftime("%Y-%m-%d"), "revenue_usd": actual.round(2),
        "predicted_usd": pred.round(2), "tree_p10_usd": p10.round(2), "tree_p90_usd": p90.round(2),
        "cv_band_low_usd": lo90.round(2), "cv_band_high_usd": hi90.round(2),
        "recursive_usd": recursive.round(2), "seasonal_naive_usd": seasonal_naive.round(2),
    }).to_csv(OUT / "predictions.csv", index=False)

    fig, ax = plt.subplots(figsize=(11, 5.5))
    hist = train[train["month"] >= "2022-01-01"]
    ax.plot(hist["month"], hist[sf.TARGET] / 1e3, color="#9aa0a6", lw=1.5, label="Real (entrenamiento, 2022–2023)")
    ax.fill_between(test["month"], lo90 / 1e3, hi90 / 1e3, color="#4c78a8", alpha=0.15,
                    label=f"Banda 90 % (errores de validación, ±{q * 100:.1f} %)")
    ax.fill_between(test["month"], p10 / 1e3, p90 / 1e3, color="#4c78a8", alpha=0.35,
                    label="Variabilidad del bosque (P10–P90 de 500 árboles)")
    ax.plot(test["month"], pred / 1e3, color="#1f4e79", lw=2, marker="o", ms=3, label="Predicción (1 mes vista)")
    ax.plot(test["month"], recursive / 1e3, color="#e45756", lw=1.2, ls="--", label="Predicción a 24 meses (recursiva)")
    ax.plot(test["month"], actual / 1e3, color="black", lw=1.8, marker="s", ms=3, label="Real (prueba, 2024–2025)")
    ax.axvline(pd.Timestamp("2024-01-01"), color="#666", lw=0.8, ls=":")
    ax.set_title("Nexova · ingresos mensuales consolidados: predicción vs real (años de prueba 2024–2025)")
    ax.set_ylabel("revenue_usd (miles de USD)")
    ax.grid(alpha=0.3)
    ax.legend(loc="upper left", fontsize=8)
    fig.tight_layout()
    fig.savefig(OUT / "forecast.png", dpi=130)
    plt.close(fig)

    print(json.dumps({k: metrics[k] for k in ("split", "test_metrics", "baselines_on_test")}, indent=2))
    print("variant:", variant, "· cv:", metrics["model"]["cv_mse_by_variant_train_only"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
