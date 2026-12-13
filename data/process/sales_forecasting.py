"""Data preparation, causal features, 8/2-year split and metrics for the Nexova sales forecast.

Source: data/raw/nexova_sales.csv, copied unchanged from the course repository
(content/contexts/sales-forecasting/nexova/). Columns and rules come from nexova-BRIEFING (sales forecasting):
  month (YYYY-MM-01) · revenue_usd (float, target) · active_contracts (int) · avg_contract_value_usd (float)
  business_line ("consolidated" is the row the model uses). 120 months, 2016-01 .. 2025-12, revenue always > 0.

Only Pandas and NumPy are used here, so tests/pipelines/ can import this module from the pipeline environment.
scripts/train_sales_forecast.py adds scikit-learn, statsmodels and matplotlib on top.

Causality rule: every lag or rolling feature for month t is computed from months < t only. Rolling windows
are always built on `shift(1)`, never on the raw column.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

EXPECTED_COLUMNS = ["month", "revenue_usd", "active_contracts", "avg_contract_value_usd", "business_line"]
TARGET = "revenue_usd"
MAIN_LINE = "consolidated"
TRAIN_YEARS = 8
TEST_YEARS = 2

LAG_FEATURES = ["lag_1", "lag_2", "lag_12"]
ROLLING_FEATURES = ["rolling_mean_3", "rolling_std_3", "rolling_mean_12"]
CALENDAR_FEATURES = ["month_sin", "month_cos", "quarter", "is_august", "is_jan_feb"]
OTHER_FEATURES = ["yoy_growth_1", "contracts_lag_1"]
FEATURES = [*LAG_FEATURES, *ROLLING_FEATURES, *CALENDAR_FEATURES, *OTHER_FEATURES]


@dataclass(frozen=True)
class CleaningReport:
    rows_in: int
    rows_consolidated: int
    months_missing: int
    revenue_imputed: int
    contracts_imputed: int


def clean_sales(raw: pd.DataFrame) -> tuple[pd.DataFrame, CleaningReport]:
    """Validate the BRIEFING columns, keep the consolidated row and treat empty values.

    - Missing columns → ValueError (the BRIEFING defines them exactly).
    - Months missing from the range are added as empty rows, so the series stays monthly and the lags stay aligned.
    - Empty revenue / contracts / contract value → linear interpolation in time (the neighbouring months are the
      best estimate of a gap in a smooth monthly series). Edges use the nearest available month.
    - revenue_usd <= 0 after cleaning → ValueError (BRIEFING §5: always positive).
    """
    missing = [c for c in EXPECTED_COLUMNS if c not in raw.columns]
    if missing:
        raise ValueError(f"missing columns: {missing}")
    df = raw[EXPECTED_COLUMNS].copy()
    df["business_line"] = df["business_line"].astype("string").str.strip().str.lower()
    df = df[df["business_line"] == MAIN_LINE]
    rows_consolidated = len(df)
    df["month"] = pd.to_datetime(df["month"], errors="coerce").dt.to_period("M").dt.to_timestamp()
    df = df.dropna(subset=["month"]).drop_duplicates("month", keep="last").set_index("month").sort_index()
    if df.empty:
        raise ValueError("no consolidated rows")
    full = pd.date_range(df.index.min(), df.index.max(), freq="MS", name="month")
    months_missing = len(full) - len(df)
    df = df.reindex(full)
    df["business_line"] = MAIN_LINE
    for col in ["revenue_usd", "active_contracts", "avg_contract_value_usd"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    revenue_na = int(df["revenue_usd"].isna().sum())
    contracts_na = int(df["active_contracts"].isna().sum())
    numeric = ["revenue_usd", "active_contracts", "avg_contract_value_usd"]
    df[numeric] = df[numeric].interpolate(method="time", limit_direction="both")
    df["active_contracts"] = df["active_contracts"].round().astype(int)
    if (df["revenue_usd"] <= 0).any() or df["revenue_usd"].isna().any():
        raise ValueError("revenue_usd must be positive for every month")
    report = CleaningReport(len(raw), rows_consolidated, months_missing, revenue_na, contracts_na)
    return df.reset_index(), report


def add_time_features(sales: pd.DataFrame) -> pd.DataFrame:
    """Add causal lag / rolling / calendar features. Row t only sees months < t (or its own calendar month)."""
    df = sales.sort_values("month").reset_index(drop=True).copy()
    revenue = df[TARGET]
    past = revenue.shift(1)  # every rolling statistic starts here: the current month is never inside the window
    df["lag_1"] = past
    df["lag_2"] = revenue.shift(2)
    df["lag_12"] = revenue.shift(12)  # same month last year: carries the August dip and the Jan–Feb peak
    df["rolling_mean_3"] = past.rolling(3).mean()
    df["rolling_std_3"] = past.rolling(3).std()
    df["rolling_mean_12"] = past.rolling(12).mean()  # level of the last year, i.e. the growth trend
    df["yoy_growth_1"] = revenue.shift(1) / revenue.shift(13) - 1  # last known year-on-year growth
    df["contracts_lag_1"] = df["active_contracts"].shift(1)  # this month's contracts are only known at month end
    month = df["month"].dt.month
    df["month_sin"] = np.sin(2 * np.pi * month / 12)
    df["month_cos"] = np.cos(2 * np.pi * month / 12)
    df["quarter"] = df["month"].dt.quarter
    df["is_august"] = (month == 8).astype(int)
    df["is_jan_feb"] = month.isin([1, 2]).astype(int)
    return df


def split_train_test(df: pd.DataFrame, train_years: int = TRAIN_YEARS,
                     test_years: int = TEST_YEARS) -> tuple[pd.DataFrame, pd.DataFrame]:
    """First `train_years` calendar years → train, last `test_years` → test. Requires exactly train+test years."""
    years = sorted(df["month"].dt.year.unique())
    if len(years) != train_years + test_years:
        raise ValueError(f"expected {train_years + test_years} calendar years, got {len(years)}: {years}")
    cutoff = years[train_years]  # first test year
    train = df[df["month"].dt.year < cutoff].copy()
    test = df[df["month"].dt.year >= cutoff].copy()
    return train, test


def model_rows(df: pd.DataFrame) -> pd.DataFrame:
    """Rows with every feature available (the first 13 months have no lag_12 / yoy history)."""
    return df.dropna(subset=FEATURES)


# ---------------------------------------------------------------- metrics (all computed on the test set)

def mse(actual, predicted) -> float:
    a, p = np.asarray(actual, float), np.asarray(predicted, float)
    return float(np.mean((a - p) ** 2))


def psi(expected, actual, bins: int = 5) -> float:
    """Population Stability Index of `actual` against `expected`, with quantile bins of `expected`.

    PSI = Σ (a% − e%) · ln(a% / e%). < 0.1 stable · 0.1–0.25 moderate shift · > 0.25 significant shift.
    Empty bins get a 1e-4 floor so the log is defined.
    """
    e, a = np.asarray(expected, float), np.asarray(actual, float)
    edges = np.unique(np.quantile(e, np.linspace(0, 1, bins + 1)))
    edges[0], edges[-1] = -np.inf, np.inf
    e_pct = np.histogram(e, edges)[0] / len(e)
    a_pct = np.histogram(a, edges)[0] / len(a)
    e_pct, a_pct = np.clip(e_pct, 1e-4, None), np.clip(a_pct, 1e-4, None)
    return float(np.sum((a_pct - e_pct) * np.log(a_pct / e_pct)))


def gini(actual, predicted) -> float:
    """Normalized Gini: how well the predictions rank the real months (1 = perfect order, 0 = random).

    Sort the months by predicted revenue (highest first) and measure how much of the real revenue accumulates
    early, relative to the best possible order (sorting by the real values).
    """
    a, p = np.asarray(actual, float), np.asarray(predicted, float)

    def _gini(order_by):
        order = np.lexsort((np.arange(len(a)), -order_by))
        cum = np.cumsum(a[order]) / a.sum()
        return float(np.sum(cum - np.arange(1, len(a) + 1) / len(a)))

    return _gini(p) / _gini(a)


# ---------------------------------------------------------------- temporal cross-validation (task 19)

def time_series_folds(n_rows: int, n_splits: int = 5, test_size: int = 12) -> list[tuple[np.ndarray, np.ndarray]]:
    """Expanding-window folds over rows already sorted by month (same indices as sklearn's TimeSeriesSplit).

    Fold k validates on the k-th block of `test_size` consecutive months at the end of the series and trains on
    every month before that block. Nothing is shuffled: train indices are always < validation indices, and each
    fold's validation block starts where the previous one ended.
    """
    if n_splits < 2 or n_rows - n_splits * test_size < 1:
        raise ValueError(f"cannot make {n_splits} folds of {test_size} rows from {n_rows} rows")
    first_val = n_rows - n_splits * test_size
    folds = []
    for k in range(n_splits):
        start = first_val + k * test_size
        folds.append((np.arange(0, start), np.arange(start, start + test_size)))
    return folds
