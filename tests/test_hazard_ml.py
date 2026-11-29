"""Hazard-ML tests: no future leakage, correct metrics, chronological split, end-to-end synthetic run."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from backend.ml import data as D
from backend.ml import hazards as H
from backend.ml.core import (chronological_masks, climatology_prob, load_bundle, run_hazard,
                             split_year_sets, threshold_metrics)


@pytest.fixture(scope="module")
def daily():
    return D.synthetic_weather("2000-01-01", "2013-12-31", seed=3).asfreq("D")


def test_threshold_metrics_known_values():
    y = np.array([1, 1, 1, 0, 0, 0, 0, 0, 0, 0]); p = np.array([.9, .8, .1, .7, .2, .1, .1, .1, .1, .1])
    m = threshold_metrics(y, p, 0.5)
    assert (m["tp"], m["fp"], m["fn"], m["tn"]) == (2, 1, 1, 6)
    assert m["accuracy"] == 0.8 and m["precision"] == 0.6667 and m["recall_POD"] == 0.6667
    assert m["csi"] == 0.5


def test_rain_features_do_not_see_the_future(daily):
    base = H.build_rain_dataset(daily, lead=1)
    t = pd.Timestamp("2008-07-15"); i = int(np.where(base.issue_dates == t)[0][0])
    mutated = daily.copy()
    mutated.loc[t + pd.Timedelta(days=1):, "precip"] = 500.0          # rewrite everything after day t
    mutated.loc[t + pd.Timedelta(days=1):, "pmsl_mean"] = 900.0
    alt = H.build_rain_dataset(mutated, lead=1)
    j = int(np.where(alt.issue_dates == t)[0][0])
    pd.testing.assert_series_equal(base.X.iloc[i], alt.X.iloc[j], check_names=False)
    assert base.y[i] == int(daily["precip"].loc[t + pd.Timedelta(days=1)] >= H.RAIN_MM_DEFAULT)


def test_heat_features_do_not_see_the_future(daily):
    tr, _, _ = split_year_sets(daily.index.year, 2, 2)
    nrm = H.doy_normals(daily["tmax"], tr)
    base = H.build_heat_dataset(daily, nrm, lead=1)
    t = pd.Timestamp("2005-05-10"); i = int(np.where(base.issue_dates == t)[0][0])
    mutated = daily.copy(); mutated.loc[t + pd.Timedelta(days=1):, ["tmax", "tmin", "precip"]] = 60.0
    alt = H.build_heat_dataset(mutated, nrm, lead=1)
    j = int(np.where(alt.issue_dates == t)[0][0])
    pd.testing.assert_series_equal(base.X.iloc[i], alt.X.iloc[j], check_names=False)


def test_chronological_split_is_disjoint_and_ordered(daily):
    ds = H.build_rain_dataset(daily)
    tr, va, te, (ty, vy, ey) = chronological_masks(ds, 2, 2)
    assert not (tr & va).any() and not (tr & te).any() and not (va & te).any()
    assert max(ty) < min(vy) and max(vy) < min(ey)
    assert ds.issue_dates[tr].max() < ds.issue_dates[va].min() < ds.issue_dates[te].min()


def test_cyclone_never_uses_cyclone_strength_fixes_and_splits_by_season():
    ds = H.build_cyclone_dataset(D.synthetic_ibtracs(1990, 2010), synthetic=True)
    assert (ds.X["wind"] < 34).all()
    tr, va, te, _ = chronological_masks(ds, 3, 3)
    assert set(ds.block[tr]).isdisjoint(ds.block[te]) and set(ds.block[tr]).isdisjoint(ds.block[va])


def test_climatology_is_probability(daily):
    ds = H.build_rain_dataset(daily)
    p = climatology_prob(ds.clim_key, ds.y, ds.clim_key, ds.n_clim_keys, ds.clim_window)
    assert p.min() > 0 and p.max() < 1


def test_end_to_end_synthetic_run_and_bundle_guard(daily, tmp_path):
    ds = H.build_rain_dataset(daily, synthetic=True)
    m = run_hazard(ds, "Test rain", tmp_path, val_years=2, test_years=2, n_boot=60, n_cv_folds=3, force_save=True)
    for f in ("metrics.json", "report.md", "model.joblib", "threshold_table.csv", "test_predictions.csv"):
        assert (tmp_path / f).exists()
    assert 0 <= m["test"]["probabilistic"]["roc_auc"] <= 1 and m["synthetic"] is True
    with pytest.raises(ValueError):
        load_bundle(tmp_path / "model.joblib")                       # synthetic models must never serve live traffic
    b = load_bundle(tmp_path / "model.joblib", allow_synthetic=True)
    assert b.predict_proba(ds.X.head(5)).shape == (5,)
