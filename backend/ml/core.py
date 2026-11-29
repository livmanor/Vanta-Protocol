"""Shared training + evaluation engine for Vanta hazard classifiers.

Design rules (why the numbers it prints can be trusted)
-------------------------------------------------------
* Strict chronological split by year / season: train | validation | test.
  Model selection, probability calibration and the alert threshold are all
  decided on VALIDATION only. The TEST set is scored exactly once.
* What is evaluated is what is shipped (no silent refit on test data).
* Every model is compared against climatology and persistence baselines.
* Rare events => accuracy is reported but never used for selection. We select on
  PR-AUC, calibrate, then report ROC-AUC, PR-AUC, Brier skill, precision, recall,
  F1/F2, MCC, POD/FAR/CSI/HSS, confusion matrix, month/storm-block bootstrap CIs
  and rolling-origin CV.
* A model is only saved as deployable if it passes an explicit gate.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.inspection import permutation_importance
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    log_loss,
    precision_recall_curve,
    roc_auc_score,
    roc_curve,
)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

MIN_POSITIVES = {"train": 30, "val": 5, "test": 10}
FIXED_THRESHOLDS = [0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8]


class InsufficientEvents(RuntimeError):
    """Raised when a split has too few positive events to evaluate honestly."""


# --------------------------------------------------------------------------- data container
@dataclass
class Dataset:
    hazard: str
    X: pd.DataFrame                 # features, RangeIndex
    y: np.ndarray                   # 0/1
    issue_dates: pd.DatetimeIndex   # when the forecast is issued
    split_year: np.ndarray          # year / season used for the chronological split
    clim_key: np.ndarray            # int key for climatology (day-of-year or month)
    n_clim_keys: int
    clim_window: int
    persistence: np.ndarray         # baseline score (higher = more likely event)
    purge: np.ndarray               # True => label window crosses a split boundary
    block: np.ndarray               # bootstrap block id (month or storm id)
    label_definition: str
    data_source: str
    aux: dict = field(default_factory=dict)
    synthetic: bool = False


def split_year_sets(years, val_years: int, test_years: int):
    ys = sorted({int(y) for y in years})
    if len(ys) < val_years + test_years + 3:
        raise ValueError(f"Need >= {val_years + test_years + 3} distinct years, have {len(ys)}.")
    return ys[: -(val_years + test_years)], ys[-(val_years + test_years): -test_years], ys[-test_years:]


def chronological_masks(ds: Dataset, val_years: int, test_years: int):
    tr_y, va_y, te_y = split_year_sets(ds.split_year, val_years, test_years)
    keep = ~ds.purge
    tr = np.isin(ds.split_year, tr_y) & keep
    va = np.isin(ds.split_year, va_y) & keep
    te = np.isin(ds.split_year, te_y)
    return tr, va, te, (tr_y, va_y, te_y)


# --------------------------------------------------------------------------- metrics
def _f(v):
    if v is None:
        return None
    v = float(v)
    return None if (math.isnan(v) or math.isinf(v)) else round(v, 4)


def threshold_metrics(y, p, thr) -> dict:
    y = np.asarray(y).astype(int)
    pred = np.asarray(p) >= thr
    tp = int((pred & (y == 1)).sum()); fp = int((pred & (y == 0)).sum())
    tn = int((~pred & (y == 0)).sum()); fn = int((~pred & (y == 1)).sum())
    n = tp + fp + tn + fn
    rec = tp / (tp + fn) if tp + fn else None
    spec = tn / (tn + fp) if tn + fp else None
    prec = tp / (tp + fp) if tp + fp else None
    f1 = (2 * prec * rec / (prec + rec)) if prec and rec else (0.0 if prec is not None and rec is not None else None)
    f2 = (5 * prec * rec / (4 * prec + rec)) if prec and rec else (0.0 if prec is not None and rec is not None else None)
    den = math.sqrt(float(tp + fp) * (tp + fn) * (tn + fp) * (tn + fn))
    mcc = (tp * tn - fp * fn) / den if den else None
    hss_den = (tp + fn) * (fn + tn) + (tp + fp) * (fp + tn)
    return {
        "threshold": _f(thr), "tp": tp, "fp": fp, "tn": tn, "fn": fn,
        "accuracy": _f((tp + tn) / n) if n else None,
        "balanced_accuracy": _f((rec + spec) / 2) if rec is not None and spec is not None else None,
        "precision": _f(prec), "recall_POD": _f(rec), "specificity": _f(spec),
        "f1": _f(f1), "f2": _f(f2), "mcc": _f(mcc),
        "false_alarm_ratio_FAR": _f(1 - prec) if prec is not None else None,
        "csi": _f(tp / (tp + fp + fn)) if tp + fp + fn else None,
        "heidke_skill_HSS": _f(2 * (tp * tn - fp * fn) / hss_den) if hss_den else None,
        "alerts_issued": int(pred.sum()),
    }


def expected_calibration_error(y, p, n_bins=10) -> float | None:
    y = np.asarray(y, float); p = np.asarray(p, float)
    edges = np.unique(np.quantile(p, np.linspace(0, 1, n_bins + 1)))
    if len(edges) < 3:
        return None
    ids = np.clip(np.searchsorted(edges, p, side="right") - 1, 0, len(edges) - 2)
    return float(sum((ids == b).mean() * abs(y[ids == b].mean() - p[ids == b].mean())
                     for b in range(len(edges) - 1) if (ids == b).any()))


def probabilistic_metrics(y, p, p_clim=None) -> dict:
    y = np.asarray(y).astype(int); p = np.asarray(p, float)
    two = len(np.unique(y)) == 2
    out = {
        "n": int(len(y)), "positives": int(y.sum()), "base_rate": _f(y.mean()),
        "majority_class_accuracy": _f(1 - y.mean()),
        "roc_auc": _f(roc_auc_score(y, p)) if two else None,
        "pr_auc": _f(average_precision_score(y, p)) if two else None,
        "brier": _f(brier_score_loss(y, p)),
        "log_loss": _f(log_loss(y, np.clip(p, 1e-6, 1 - 1e-6), labels=[0, 1])),
        "ece": _f(expected_calibration_error(y, p)),
    }
    if p_clim is not None:
        bc = brier_score_loss(y, p_clim)
        out["brier_climatology"] = _f(bc)
        out["brier_skill_score_vs_climatology"] = _f(1 - brier_score_loss(y, p) / bc) if bc > 0 else None
    return out


def choose_threshold(y, score, beta: float = 2.0) -> float:
    """Pick the score cut-off that maximises F-beta (beta=2 favours recall: a missed disaster
    is worse than a false alarm). Called on VALIDATION data only."""
    y = np.asarray(y).astype(int); score = np.asarray(score, float)
    cands = np.quantile(score, np.linspace(0.5, 0.9995, 300))
    if score.min() >= 0 and score.max() <= 1:
        cands = np.concatenate([cands, np.linspace(0.02, 0.9, 45)])
    best_t, best_f = float(np.median(score)), -1.0
    b2 = beta * beta
    for t in np.unique(cands):
        pred = score >= t
        tp = (pred & (y == 1)).sum(); fp = (pred & (y == 0)).sum(); fn = ((~pred) & (y == 1)).sum()
        prec = tp / (tp + fp) if tp + fp else 0.0
        rec = tp / (tp + fn) if tp + fn else 0.0
        f = (1 + b2) * prec * rec / (b2 * prec + rec) if (b2 * prec + rec) else 0.0
        if f >= best_f:
            best_t, best_f = float(t), f
    return best_t


def climatology_prob(key_tr, y_tr, key_te, n_keys, window) -> np.ndarray:
    key_tr = np.asarray(key_tr, int); key_te = np.asarray(key_te, int)
    base = float(np.mean(y_tr))
    cnt = np.bincount(key_tr, minlength=n_keys + 1).astype(float)[1:]
    pos = np.bincount(key_tr, weights=np.asarray(y_tr, float), minlength=n_keys + 1)[1:]
    if window > 0:
        k = np.ones(2 * window + 1)
        ext = lambda a: np.concatenate([a[-window:], a, a[:window]])
        cnt = np.convolve(ext(cnt), k, "valid"); pos = np.convolve(ext(pos), k, "valid")
    prob = (pos + 2 * base) / (cnt + 2)
    return prob[np.clip(key_te - 1, 0, n_keys - 1)]


def block_bootstrap_ci(block, y, p, thr, n_boot=1000, seed=42) -> dict:
    y = np.asarray(y).astype(int); p = np.asarray(p, float)
    codes, uniq = pd.factorize(pd.Series(block).astype(str))
    groups = [np.where(codes == i)[0] for i in range(len(uniq))]
    rng = np.random.default_rng(seed)
    acc: dict[str, list] = {k: [] for k in ["roc_auc", "pr_auc", "precision", "recall", "f1", "accuracy", "brier"]}
    for _ in range(n_boot):
        idx = np.concatenate([groups[i] for i in rng.integers(0, len(groups), len(groups))])
        yb, pb = y[idx], p[idx]
        if yb.sum() == 0 or yb.sum() == len(yb):
            continue
        pred = pb >= thr
        tp = (pred & (yb == 1)).sum(); fp = (pred & (yb == 0)).sum(); fn = (~pred & (yb == 1)).sum()
        acc["roc_auc"].append(roc_auc_score(yb, pb)); acc["pr_auc"].append(average_precision_score(yb, pb))
        acc["accuracy"].append((pred == (yb == 1)).mean()); acc["brier"].append(np.mean((pb - yb) ** 2))
        if tp + fp:
            acc["precision"].append(tp / (tp + fp))
        acc["recall"].append(tp / (tp + fn))
        if tp:
            pr_, rc_ = tp / (tp + fp), tp / (tp + fn)
            acc["f1"].append(2 * pr_ * rc_ / (pr_ + rc_))
        else:
            acc["f1"].append(0.0)
    out = {"n_resamples": n_boot, "block_unit": "month" if len(uniq) < 5000 else "row", "n_blocks": len(uniq)}
    for k, v in acc.items():
        out[k] = [_f(np.percentile(v, 2.5)), _f(np.percentile(v, 97.5))] if len(v) >= 30 else None
    return out


# --------------------------------------------------------------------------- calibration + bundle
class ProbCalibrator:
    """Platt (sigmoid) for small validation sets, isotonic when >=100 positives."""

    def __init__(self, method: str = "auto"):
        self.method = method

    def fit(self, p, y):
        y = np.asarray(y).astype(int); p = np.clip(np.asarray(p, float), 1e-6, 1 - 1e-6)
        m = self.method
        if m == "auto":
            m = "isotonic" if y.sum() >= 100 else "sigmoid"
        self.method_ = m
        if m == "isotonic":
            self.iso_ = IsotonicRegression(out_of_bounds="clip", y_min=0.0, y_max=1.0).fit(p, y)
        else:
            self.lr_ = LogisticRegression(C=1e6, max_iter=1000).fit(np.log(p / (1 - p)).reshape(-1, 1), y)
        return self

    def transform(self, p):
        p = np.clip(np.asarray(p, float), 1e-6, 1 - 1e-6)
        if self.method_ == "isotonic":
            return np.clip(self.iso_.predict(p), 0, 1)
        return self.lr_.predict_proba(np.log(p / (1 - p)).reshape(-1, 1))[:, 1]


@dataclass
class HazardBundle:
    hazard: str
    estimator: Any
    calibrator: ProbCalibrator
    features: list
    threshold: float
    meta: dict
    aux: dict

    def predict_proba(self, X: pd.DataFrame) -> np.ndarray:
        raw = self.estimator.predict_proba(X.reindex(columns=self.features))[:, 1]
        return self.calibrator.transform(raw)

    def predict(self, X: pd.DataFrame) -> np.ndarray:
        return (self.predict_proba(X) >= self.threshold).astype(int)


def load_bundle(path, allow_synthetic: bool = False) -> HazardBundle:
    b = joblib.load(path)
    if b.meta.get("synthetic") and not allow_synthetic:
        raise ValueError("Refusing to load a SYNTHETIC smoke-test model for real predictions.")
    return b


def candidate_models(seed: int = 42, n_jobs: int = -1) -> dict:
    imp = lambda: SimpleImputer(strategy="median", keep_empty_features=True)
    lr = lambda C: Pipeline([("imp", imp()), ("sc", StandardScaler()),
                             ("m", LogisticRegression(C=C, class_weight="balanced", max_iter=3000))])
    rf = lambda leaf: Pipeline([("imp", imp()), ("m", RandomForestClassifier(
        n_estimators=300, min_samples_leaf=leaf, max_features="sqrt",
        class_weight="balanced_subsample", n_jobs=n_jobs, random_state=seed))])
    return {
        "logreg_C0.1": lr(0.1), "logreg_C1": lr(1.0),
        "hgb_depth3": HistGradientBoostingClassifier(max_depth=3, learning_rate=0.05, max_iter=250,
                                                     l2_regularization=1.0, min_samples_leaf=20,
                                                     class_weight="balanced", random_state=seed),
        "hgb_depth5": HistGradientBoostingClassifier(max_depth=5, learning_rate=0.03, max_iter=300,
                                                     l2_regularization=2.0, min_samples_leaf=30,
                                                     class_weight="balanced", random_state=seed),
        "rf_leaf5": rf(5), "rf_leaf15": rf(15),
    }


def _fresh(model):
    from sklearn.base import clone
    return clone(model)


# --------------------------------------------------------------------------- rolling-origin CV
def rolling_origin_cv(ds: Dataset, model, mask_pool, n_folds=5, min_train_years=3) -> dict:
    years = sorted(set(ds.split_year[mask_pool]))
    folds = []
    for yr in years[-n_folds:]:
        tr = mask_pool & (ds.split_year < yr) & ~ds.purge
        te = mask_pool & (ds.split_year == yr)
        n_tr_years = len(set(ds.split_year[tr]))
        row = {"test_year": int(yr), "train_years": n_tr_years, "n_test": int(te.sum()),
               "test_positives": int(ds.y[te].sum()), "roc_auc": None, "pr_auc": None}
        if n_tr_years >= min_train_years and ds.y[tr].sum() >= 5 and 0 < ds.y[te].sum() < te.sum():
            m = _fresh(model).fit(ds.X[tr], ds.y[tr])
            p = m.predict_proba(ds.X[te])[:, 1]
            row["roc_auc"] = _f(roc_auc_score(ds.y[te], p)); row["pr_auc"] = _f(average_precision_score(ds.y[te], p))
        folds.append(row)
    def agg(k):
        v = [f[k] for f in folds if f[k] is not None]
        return (_f(np.mean(v)), _f(np.std(v))) if v else (None, None)
    (rm, rs), (pm, ps) = agg("roc_auc"), agg("pr_auc")
    return {"folds": folds, "roc_auc_mean": rm, "roc_auc_std": rs, "pr_auc_mean": pm, "pr_auc_std": ps}


# --------------------------------------------------------------------------- plots + report
def make_dashboard(path: Path, title: str, y, p, p_clim, persist, thr, importance, metrics: dict) -> bool:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception:
        return False
    y = np.asarray(y).astype(int)
    fig, ax = plt.subplots(2, 3, figsize=(17, 9.5))
    fig.suptitle(f"{title} — held-out TEST evaluation" + ("   [SYNTHETIC DATA — NOT REAL PERFORMANCE]" if metrics.get("synthetic") else ""),
                 fontsize=13, fontweight="bold", color="crimson" if metrics.get("synthetic") else "black")
    a = ax[0, 0]
    for lbl, s, st in [("Model", p, "-"), ("Climatology", p_clim, "--"), ("Persistence", persist, ":")]:
        fpr, tpr, _ = roc_curve(y, s); a.plot(fpr, tpr, st, label=f"{lbl} (AUC {roc_auc_score(y, s):.3f})")
    a.plot([0, 1], [0, 1], color="grey", lw=.7); a.set(title="ROC curve", xlabel="False positive rate", ylabel="True positive rate"); a.legend(loc="lower right")
    a = ax[0, 1]
    for lbl, s, st in [("Model", p, "-"), ("Climatology", p_clim, "--"), ("Persistence", persist, ":")]:
        pr_, rc_, _ = precision_recall_curve(y, s); a.plot(rc_, pr_, st, label=f"{lbl} (AP {average_precision_score(y, s):.3f})")
    a.axhline(y.mean(), color="grey", lw=.7, label=f"No skill ({y.mean():.3f})"); a.set(title="Precision–Recall curve", xlabel="Recall", ylabel="Precision", ylim=(0, 1.02)); a.legend()
    a = ax[0, 2]
    edges = np.unique(np.quantile(p, np.linspace(0, 1, 9)))
    if len(edges) > 2:
        ids = np.clip(np.searchsorted(edges, p, side="right") - 1, 0, len(edges) - 2)
        xs = [p[ids == b].mean() for b in range(len(edges) - 1) if (ids == b).any()]
        ys = [y[ids == b].mean() for b in range(len(edges) - 1) if (ids == b).any()]
        a.plot(xs, ys, "o-", label="Model"); m = max(max(xs), max(ys)) * 1.1
        a.plot([0, m], [0, m], color="grey", lw=.7, label="Perfect"); a.legend()
    a.set(title=f"Reliability (ECE {metrics['test']['probabilistic']['ece']})", xlabel="Predicted probability", ylabel="Observed frequency")
    a = ax[1, 0]; t = metrics["test"]["at_threshold"]
    cm = np.array([[t["tn"], t["fp"]], [t["fn"], t["tp"]]]); a.imshow(cm, cmap="Blues")
    for i in range(2):
        for j in range(2):
            a.text(j, i, f"{cm[i, j]}", ha="center", va="center", fontsize=15, color="white" if cm[i, j] > cm.max() / 2 else "black")
    a.set(xticks=[0, 1], yticks=[0, 1], xticklabels=["No alert", "Alert"], yticklabels=["No event", "Event"],
          title=f"Confusion matrix @ threshold {t['threshold']}")
    a = ax[1, 1]
    bins = np.linspace(0, max(p.max(), 1e-3), 30)
    a.hist(p[y == 0], bins, alpha=.6, label="No event", log=True); a.hist(p[y == 1], bins, alpha=.7, label="Event", log=True)
    a.axvline(thr, color="k", ls="--", lw=1, label="Alert threshold"); a.set(title="Score separation", xlabel="Predicted probability", ylabel="Days / fixes (log)"); a.legend()
    a = ax[1, 2]
    top = importance[:12][::-1]
    a.barh([f["feature"] for f in top], [f["importance"] for f in top]); a.set(title="Permutation importance (validation, ΔPR-AUC)")
    fig.tight_layout(rect=[0, 0, 1, .95]); fig.savefig(path, dpi=130); plt.close(fig)
    return True


def _md_row(*c): return "| " + " | ".join("—" if v is None else str(v) for v in c) + " |"


def write_report(path: Path, m: dict) -> None:
    t, pm, ci, th = m["test"], m["test"]["probabilistic"], m["test"]["ci95"], m["test"]["at_threshold"]
    L = [f"# {m['title']} — model report", ""]
    if m["synthetic"]:
        L += ["> **SYNTHETIC DATA. These numbers only prove the pipeline runs. They say NOTHING about real-world skill.**", ""]
    L += [f"*Trained {m['trained_at']} · data: {m['data_source']}*", "", "## What is predicted", m["label_definition"], "",
          "## Data split (chronological — no shuffling)", _md_row("Split", "Years", "Rows", "Events"), _md_row("---", "---", "---", "---")]
    for s in ("train", "val", "test"):
        v = m["splits"][s]; L.append(_md_row(s, f"{v['years'][0]}–{v['years'][-1]}", v["rows"], v["positives"]))
    L += ["", "## Model selection (validation set only)", _md_row("Candidate", "Val ROC-AUC", "Val PR-AUC"), _md_row("---", "---", "---")]
    for c in m["candidates"]:
        L.append(_md_row(("**" + c["name"] + "** ✔") if c["name"] == m["selected_model"] else c["name"], c["val_roc_auc"], c["val_pr_auc"]))
    L += ["", f"Calibration: **{m['calibration_method']}**, fitted on validation. Alert threshold **{m['threshold']}** (maximises F{m['threshold_beta']:g} on validation).", "",
          "## Test-set results (scored once)", _md_row("Metric", "Value", "95% CI"), _md_row("---", "---", "---"),
          _md_row("ROC-AUC", pm["roc_auc"], ci["roc_auc"]), _md_row("PR-AUC (avg precision)", pm["pr_auc"], ci["pr_auc"]),
          _md_row("Brier score", pm["brier"], ci["brier"]), _md_row("Brier skill vs climatology", pm["brier_skill_score_vs_climatology"], None),
          _md_row("Log loss", pm["log_loss"], None), _md_row("Calibration error (ECE)", pm["ece"], None),
          _md_row("Accuracy", th["accuracy"], ci["accuracy"]), _md_row("Balanced accuracy", th["balanced_accuracy"], None),
          _md_row("Precision", th["precision"], ci["precision"]), _md_row("Recall / POD", th["recall_POD"], ci["recall"]),
          _md_row("Specificity", th["specificity"], None), _md_row("F1", th["f1"], ci["f1"]), _md_row("F2", th["f2"], None),
          _md_row("MCC", th["mcc"], None), _md_row("False-alarm ratio", th["false_alarm_ratio_FAR"], None),
          _md_row("CSI", th["csi"], None), _md_row("Heidke skill score", th["heidke_skill_HSS"], None), "",
          f"Event base rate in test: **{pm['base_rate']}** → a model that always says “no event” already scores **{pm['majority_class_accuracy']} accuracy**. "
          "Accuracy alone is therefore not evidence of skill; judge PR-AUC, Brier skill and recall/precision.", "",
          f"Confusion matrix @ {th['threshold']}: TP {th['tp']} · FP {th['fp']} · FN {th['fn']} · TN {th['tn']}", "",
          "## Baselines on the same test set", _md_row("", "ROC-AUC", "PR-AUC", "Brier", "Precision@val-thr", "Recall@val-thr"), _md_row("---", "---", "---", "---", "---", "---"),
          _md_row("**Model**", pm["roc_auc"], pm["pr_auc"], pm["brier"], th["precision"], th["recall_POD"])]
    for k, nm in (("climatology", "Climatology"), ("persistence", "Persistence")):
        b = m["baselines"][k]; L.append(_md_row(nm, b["roc_auc"], b["pr_auc"], b.get("brier"), b["precision"], b["recall_POD"]))
    L += ["", "## Threshold table (test)", _md_row("Thr", "Precision", "Recall", "F1", "Alerts", "TP", "FP", "FN"), _md_row(*["---"] * 8)]
    for r in m["threshold_table"]:
        L.append(_md_row(r["threshold"], r["precision"], r["recall_POD"], r["f1"], r["alerts_issued"], r["tp"], r["fp"], r["fn"]))
    cv = m["rolling_cv"]
    L += ["", "## Rolling-origin CV (train on all prior years, test on next year)", _md_row("Test year", "Events", "ROC-AUC", "PR-AUC"), _md_row("---", "---", "---", "---")]
    for f in cv["folds"]:
        L.append(_md_row(f["test_year"], f["test_positives"], f["roc_auc"], f["pr_auc"]))
    L += ["", f"Mean ± std — ROC-AUC {cv['roc_auc_mean']} ± {cv['roc_auc_std']}, PR-AUC {cv['pr_auc_mean']} ± {cv['pr_auc_std']}", "",
          "## Quality gate", f"**{'PASSED' if m['gate']['passed'] else 'FAILED — model not deployable'}**"]
    for k, v in m["gate"]["checks"].items():
        L.append(f"- {'✅' if v else '❌'} {k}")
    L += ["", "## Top features (permutation importance, validation)"] + [f"- {f['feature']}: {f['importance']}" for f in m["feature_importance"][:10]]
    path.write_text("\n".join(L), encoding="utf-8")


# --------------------------------------------------------------------------- orchestrator
def run_hazard(ds: Dataset, title: str, out_dir: Path, *, val_years=3, test_years=3, beta=2.0,
               seed=42, n_boot=1000, n_cv_folds=5, save=True, force_save=False, cv_all_candidates=False) -> dict:
    out_dir = Path(out_dir); out_dir.mkdir(parents=True, exist_ok=True)
    tr, va, te, (tr_y, va_y, te_y) = chronological_masks(ds, val_years, test_years)
    y = ds.y
    counts = {"train": int(y[tr].sum()), "val": int(y[va].sum()), "test": int(y[te].sum())}
    print(f"[{ds.hazard}] rows train/val/test = {tr.sum()}/{va.sum()}/{te.sum()}   events = {counts}")
    for k, need in MIN_POSITIVES.items():
        if counts[k] < need:
            raise InsufficientEvents(f"{ds.hazard}: only {counts[k]} events in {k} split (need >= {need}). "
                                     "Use a longer history, a looser event definition, or fewer val/test years.")
    X = ds.X.reset_index(drop=True)
    feats = list(X.columns)

    # 1) fit candidates on TRAIN, rank on VALIDATION
    cands, fitted = [], {}
    for name, mdl in candidate_models(seed).items():
        mdl.fit(X[tr], y[tr]); pv = mdl.predict_proba(X[va])[:, 1]; fitted[name] = (mdl, pv)
        cands.append({"name": name, "val_roc_auc": _f(roc_auc_score(y[va], pv)), "val_pr_auc": _f(average_precision_score(y[va], pv))})
        print(f"   candidate {name:12s} val PR-AUC {cands[-1]['val_pr_auc']}  ROC-AUC {cands[-1]['val_roc_auc']}")
    best = max(cands, key=lambda c: (c["val_pr_auc"] or 0, c["val_roc_auc"] or 0))["name"]
    est, pv_raw = fitted[best]

    # 2) calibrate + choose threshold on VALIDATION
    cal = ProbCalibrator("auto").fit(pv_raw, y[va])
    pv = cal.transform(pv_raw)
    thr = choose_threshold(y[va], pv, beta)
    thr_persist = choose_threshold(y[va], ds.persistence[va], beta)

    # 3) single pass over TEST
    p_raw = est.predict_proba(X[te])[:, 1]; p = cal.transform(p_raw); yt = y[te]
    p_clim = climatology_prob(ds.clim_key[tr], y[tr], ds.clim_key[te], ds.n_clim_keys, ds.clim_window)
    pers = ds.persistence[te].astype(float)
    pers_n = np.nan_to_num(pers, nan=np.nanmin(pers))
    prob = probabilistic_metrics(yt, p, p_clim)
    at_thr = threshold_metrics(yt, p, thr)
    ci = block_bootstrap_ci(ds.block[te], yt, p, thr, n_boot, seed)
    base = {
        "climatology": {**probabilistic_metrics(yt, p_clim), **{k: v for k, v in threshold_metrics(yt, p_clim, choose_threshold(y[va], climatology_prob(ds.clim_key[tr], y[tr], ds.clim_key[va], ds.n_clim_keys, ds.clim_window), beta)).items() if k in ("precision", "recall_POD")}},
        "persistence": {**probabilistic_metrics(yt, np.clip(pers_n, 0, None) / (np.nanmax(pers_n) or 1)),
                        **{k: v for k, v in threshold_metrics(yt, pers_n, thr_persist).items() if k in ("precision", "recall_POD")}},
    }
    base["persistence"].pop("brier", None); base["persistence"]["brier"] = None   # a raw score is not a probability
    table = [threshold_metrics(yt, p, t) for t in sorted(set(FIXED_THRESHOLDS + [round(thr, 4)]))]

    # 4) stability + explanation
    pool = tr | va
    cv = rolling_origin_cv(ds, candidate_models(seed)[best], pool, n_folds=n_cv_folds)
    imp = permutation_importance(est, X[va], y[va], scoring="average_precision", n_repeats=5, random_state=seed)
    importance = sorted([{"feature": f, "importance": _f(v)} for f, v in zip(feats, imp.importances_mean)], key=lambda d: -(d["importance"] or 0))

    # 5) gate
    roc_lo = (ci.get("roc_auc") or [None])[0]
    checks = {
        f"test PR-AUC beats climatology ({prob['pr_auc']} > {base['climatology']['pr_auc']})": bool(prob["pr_auc"] and prob["pr_auc"] > base["climatology"]["pr_auc"]),
        f"test PR-AUC beats persistence ({prob['pr_auc']} > {base['persistence']['pr_auc']})": bool(prob["pr_auc"] and prob["pr_auc"] > base["persistence"]["pr_auc"]),
        f"Brier skill vs climatology > 0 ({prob['brier_skill_score_vs_climatology']})": bool((prob["brier_skill_score_vs_climatology"] or -1) > 0),
        f"ROC-AUC 95% CI lower bound > 0.5 ({roc_lo})": bool(roc_lo is not None and roc_lo > 0.5),
        f"enough events (train>={MIN_POSITIVES['train']}, val>={MIN_POSITIVES['val']}, test>={MIN_POSITIVES['test']})": True,
    }
    passed = all(checks.values())
    span = lambda ys: [int(min(ys)), int(max(ys))]
    metrics = {
        "hazard": ds.hazard, "title": title, "label_definition": ds.label_definition, "data_source": ds.data_source,
        "synthetic": ds.synthetic, "trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "splits": {"train": {"years": span(tr_y), "rows": int(tr.sum()), "positives": counts["train"]},
                   "val": {"years": span(va_y), "rows": int(va.sum()), "positives": counts["val"]},
                   "test": {"years": span(te_y), "rows": int(te.sum()), "positives": counts["test"]}},
        "candidates": cands, "selected_model": best, "calibration_method": cal.method_,
        "threshold": _f(thr), "threshold_beta": beta,
        "test": {"probabilistic": prob, "at_threshold": at_thr, "ci95": ci},
        "baselines": base, "threshold_table": table, "rolling_cv": cv,
        "feature_importance": importance, "gate": {"passed": passed, "checks": checks},
    }
    (out_dir / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    pd.DataFrame(table).to_csv(out_dir / "threshold_table.csv", index=False)
    pd.DataFrame({"issue_time": ds.issue_dates[te], "y_true": yt, "p_calibrated": np.round(p, 5),
                  "p_climatology": np.round(p_clim, 5), "alert": (p >= thr).astype(int)}).to_csv(out_dir / "test_predictions.csv", index=False)
    make_dashboard(out_dir / "evaluation.png", title, yt, p, p_clim, pers_n, thr, importance, metrics)
    write_report(out_dir / "report.md", metrics)

    if save and (passed or force_save):
        bundle = HazardBundle(ds.hazard, est, cal, feats, float(thr),
                              {"title": title, "trained_at": metrics["trained_at"], "synthetic": ds.synthetic,
                               "data_source": ds.data_source, "selected_model": best, "gate_passed": passed,
                               "test_metrics": prob, "label_definition": ds.label_definition,
                               "train_years": span(tr_y), "val_years": span(va_y), "test_years": span(te_y)}, ds.aux)
        joblib.dump(bundle, out_dir / "model.joblib")
        metrics["saved"] = True
        print(f"[{ds.hazard}] saved {out_dir / 'model.joblib'}" + ("" if passed else "  (FORCED — gate failed)"))
    else:
        metrics["saved"] = False
        print(f"[{ds.hazard}] gate FAILED — model NOT saved (see {out_dir / 'report.md'})" if not passed else f"[{ds.hazard}] not saved (--no-save)")
    (out_dir / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    return metrics
