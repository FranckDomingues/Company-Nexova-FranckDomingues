"""Unit tests of the sales forecast preparation (data/process/sales_forecasting.py).

Two rules from the ticket are tested here, against the real data/raw/nexova_sales.csv:
  1. the split uses the first 8 calendar years for training and the last 2 for testing, with no shared month
     and no test value inside the training rows (no data leakage);
  2. every lag / rolling feature of month t comes from months before t (causal features).

Only Pandas and NumPy are needed, so these tests run in the pipeline environment or in the forecast one:
    python -m pytest tests/pipelines/test_sales_forecasting.py
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[2]
CSV = REPO / "data" / "raw" / "nexova_sales.csv"


def _load():
    spec = importlib.util.spec_from_file_location("nexova_sales_forecasting",
                                                  REPO / "data" / "process" / "sales_forecasting.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


sf = _load()


@pytest.fixture(scope="module")
def sales():
    clean, report = sf.clean_sales(pd.read_csv(CSV))
    return clean, report


@pytest.fixture(scope="module")
def featured(sales):
    return sf.add_time_features(sales[0])


# ------------------------------------------------------------------ dataset matches the BRIEFING

def test_dataset_is_the_briefing_one(sales):
    clean, report = sales
    assert list(pd.read_csv(CSV).columns) == sf.EXPECTED_COLUMNS
    assert report.rows_consolidated == 120 and report.months_missing == 0 and report.revenue_imputed == 0
    assert clean["month"].min() == pd.Timestamp("2016-01-01")
    assert clean["month"].max() == pd.Timestamp("2025-12-01")
    assert (clean["revenue_usd"] > 0).all()


# ------------------------------------------------------------------ rule 1: 8 / 2 years, no leakage

def test_split_is_first_8_years_train_last_2_years_test(featured):
    train, test = sf.split_train_test(featured)
    assert sorted(train["month"].dt.year.unique()) == list(range(2016, 2024))
    assert sorted(test["month"].dt.year.unique()) == [2024, 2025]
    assert len(train) == 96 and len(test) == 24
    assert len(train) + len(test) == len(featured)


def test_split_has_no_leakage_between_sets(featured):
    train, test = sf.split_train_test(featured)
    assert train["month"].max() < test["month"].min()  # strictly earlier: no month in both sets
    assert set(train["month"]).isdisjoint(test["month"])
    # no test target value appears anywhere in the training rows (target or features)
    train_values = set(np.round(train[[sf.TARGET, *sf.FEATURES]].to_numpy(dtype=float).ravel(), 2))
    assert not set(np.round(test[sf.TARGET].to_numpy(), 2)) & train_values
    # the model rows used for fitting are a subset of the training months
    assert set(sf.model_rows(train)["month"]) <= set(train["month"])


def test_split_rejects_a_series_that_is_not_10_years(featured):
    with pytest.raises(ValueError, match="expected 10 calendar years"):
        sf.split_train_test(featured[featured["month"].dt.year < 2025])


# ------------------------------------------------------------------ rule 2: causal lag / rolling features

def test_lag_of_row_t_is_the_raw_value_of_t_minus_k(featured):
    rev = featured["revenue_usd"].to_numpy()
    for t in range(13, len(featured)):
        assert featured.loc[t, "lag_1"] == rev[t - 1]
        assert featured.loc[t, "lag_2"] == rev[t - 2]
        assert featured.loc[t, "lag_12"] == rev[t - 12]
        assert featured.loc[t, "lag_1"] != rev[t]  # never the current month


def test_rolling_windows_end_at_t_minus_1(featured):
    rev = featured["revenue_usd"].to_numpy()
    for t in range(13, len(featured)):
        assert featured.loc[t, "rolling_mean_3"] == pytest.approx(rev[t - 3:t].mean())
        assert featured.loc[t, "rolling_std_3"] == pytest.approx(rev[t - 3:t].std(ddof=1))
        assert featured.loc[t, "rolling_mean_12"] == pytest.approx(rev[t - 12:t].mean())


def test_changing_the_future_does_not_change_past_features(sales):
    clean = sales[0]
    base = sf.add_time_features(clean)
    t = 60
    altered = clean.copy()
    altered.loc[t:, ["revenue_usd", "active_contracts"]] *= 10  # rewrite month t and everything after
    changed = sf.add_time_features(altered)
    numeric = [f for f in sf.FEATURES if f not in sf.CALENDAR_FEATURES]
    # features of month t itself (and earlier) only use months < t, so they must be identical
    pd.testing.assert_frame_equal(base.loc[:t, numeric], changed.loc[:t, numeric])
    assert not np.allclose(base.loc[t + 1:, "lag_1"], changed.loc[t + 1:, "lag_1"])


def test_first_months_without_history_are_not_used_for_training(featured):
    rows = sf.model_rows(featured)
    assert rows["month"].min() == pd.Timestamp("2017-02-01")  # lag_12 + yoy_growth_1 need 13 previous months
    assert not rows[sf.FEATURES].isna().any().any()


# ------------------------------------------------------------------ cleaning of empty values

def test_empty_values_and_missing_months_are_filled():
    raw = pd.read_csv(CSV)
    raw.loc[5, "revenue_usd"] = None
    raw.loc[7, "active_contracts"] = None
    raw = raw.drop(index=10)  # a month missing from the range
    clean, report = sf.clean_sales(raw)
    assert len(clean) == 120 and report.months_missing == 1
    assert report.revenue_imputed == 2 and report.contracts_imputed == 2
    assert not clean[["revenue_usd", "active_contracts", "avg_contract_value_usd"]].isna().any().any()
    original = pd.read_csv(CSV)["revenue_usd"]
    assert min(original[4], original[6]) <= clean.loc[5, "revenue_usd"] <= max(original[4], original[6])


def test_non_positive_revenue_is_rejected():
    raw = pd.read_csv(CSV)
    raw.loc[3, "revenue_usd"] = -1
    with pytest.raises(ValueError, match="positive"):
        sf.clean_sales(raw)


def test_missing_briefing_column_is_rejected():
    with pytest.raises(ValueError, match="missing columns"):
        sf.clean_sales(pd.read_csv(CSV).drop(columns=["business_line"]))


# ------------------------------------------------------------------ metric helpers

def test_metrics_behave_as_documented():
    a = np.array([100.0, 200.0, 300.0, 400.0, 500.0])
    assert sf.mse(a, a) == 0
    assert sf.gini(a, a) == pytest.approx(1.0)
    assert sf.gini(a, a[::-1]) < 0  # reversed ranking
    assert sf.psi(np.arange(100.0), np.arange(100.0)) == pytest.approx(0.0, abs=1e-9)
    assert sf.psi(np.arange(100.0), np.arange(100.0) + 80) > 0.25


# ------------------------------------------------------------------ task 19: temporal cross-validation

def test_cv_folds_preserve_chronological_order(featured):
    train, _ = sf.split_train_test(featured)
    rows = sf.model_rows(train).reset_index(drop=True)
    folds = sf.time_series_folds(len(rows), n_splits=5, test_size=12)
    assert len(folds) == 5
    months = rows["month"].to_numpy()
    previous_val_end = -1
    for tr, va in folds:
        assert np.all(np.diff(tr) == 1) and np.all(np.diff(va) == 1)  # never shuffled: consecutive indices
        assert tr[0] == 0 and tr[-1] + 1 == va[0]  # the training window ends right before validation
        assert months[tr].max() < months[va].min()  # every training month is before every validation month
        assert va[0] > previous_val_end  # no index of a later fold appears before one of an earlier fold
        previous_val_end = va[-1]
    # each validation block is one calendar year: 2019 … 2023
    assert [pd.Timestamp(months[va][0]).year for _, va in folds] == [2019, 2020, 2021, 2022, 2023]
    assert all(pd.Series(months[va]).dt.year.nunique() == 1 for _, va in folds)


def test_cv_folds_match_sklearn_timeseriessplit():
    sklearn = pytest.importorskip("sklearn.model_selection")  # only in the forecast environment
    ours = sf.time_series_folds(83, n_splits=5, test_size=12)
    theirs = list(sklearn.TimeSeriesSplit(n_splits=5, test_size=12).split(np.zeros(83)))
    for (a, b), (c, d) in zip(ours, theirs, strict=True):
        assert np.array_equal(a, c) and np.array_equal(b, d)


def test_fold_features_do_not_leak_across_the_fold_boundary(sales):
    clean = sales[0]
    featured = sf.add_time_features(clean)
    train, _ = sf.split_train_test(featured)
    rows = sf.model_rows(train).reset_index(drop=True)
    for tr, va in sf.time_series_folds(len(rows), 5, 12):
        fold_months = rows["month"].iloc[np.r_[tr, va]]
        cut = clean[clean["month"] <= fold_months.max()]  # the world as it was at the end of the fold
        recomputed = sf.add_time_features(cut).set_index("month").loc[fold_months, sf.FEATURES]
        pd.testing.assert_frame_equal(recomputed, rows.set_index("month").loc[fold_months, sf.FEATURES])


def test_time_series_folds_reject_too_few_rows():
    with pytest.raises(ValueError, match="cannot make"):
        sf.time_series_folds(60, n_splits=5, test_size=12)
