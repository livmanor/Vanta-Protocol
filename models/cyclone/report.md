# Cyclone intensification (24 h) — model report

*Trained 2026-11-28T19:51:48+00:00 · data: NOAA IBTrACS v04r01 (NI)*

## What is predicted
Event = a North-Indian-Ocean tropical system currently BELOW 34 kt (IMD 3-min wind) reaches >= 34 kt (Cyclonic Storm) within the next 24 h. Fixes already at cyclone strength are excluded (trivial persistence). Track-only features (no SST/shear), so skill is limited to a SHIFOR-style statistical baseline; it does NOT forecast landfall or Hyderabad impact.

## Data split (chronological — no shuffling)
| Split | Years | Rows | Events |
| --- | --- | --- | --- |
| train | 1990–2015 | 1588 | 341 |
| val | 2016–2020 | 392 | 89 |
| test | 2021–2025 | 448 | 64 |

## Model selection (validation set only)
| Candidate | Val ROC-AUC | Val PR-AUC |
| --- | --- | --- |
| logreg_C0.1 | 0.8704 | 0.6283 |
| logreg_C1 | 0.8747 | 0.6415 |
| hgb_depth3 | 0.885 | 0.6679 |
| hgb_depth5 | 0.8787 | 0.6553 |
| **rf_leaf5** ✔ | 0.8867 | 0.7019 |
| rf_leaf15 | 0.8908 | 0.6973 |

Calibration: **sigmoid**, fitted on validation. Alert threshold **0.1841** (maximises F2 on validation).

## Test-set results (scored once)
| Metric | Value | 95% CI |
| --- | --- | --- |
| ROC-AUC | 0.8679 | [0.7904, 0.9399] |
| PR-AUC (avg precision) | 0.5436 | [0.3262, 0.7687] |
| Brier score | 0.094 | [0.0621, 0.1275] |
| Brier skill vs climatology | 0.2495 | — |
| Log loss | 0.3079 | — |
| Calibration error (ECE) | 0.0644 | — |
| Accuracy | 0.7188 | [0.5913, 0.8358] |
| Balanced accuracy | 0.7904 | — |
| Precision | 0.3239 | [0.1833, 0.5212] |
| Recall / POD | 0.8906 | [0.7347, 1.0] |
| Specificity | 0.6901 | — |
| F1 | 0.475 | [0.3033, 0.6569] |
| F2 | 0.6597 | — |
| MCC | 0.4161 | — |
| False-alarm ratio | 0.6761 | — |
| CSI | 0.3115 | — |
| Heidke skill score | 0.3358 | — |

Event base rate in test: **0.1429** → a model that always says “no event” already scores **0.8571 accuracy**. Accuracy alone is therefore not evidence of skill; judge PR-AUC, Brier skill and recall/precision.

Confusion matrix @ 0.1841: TP 57 · FP 119 · FN 7 · TN 265

## Baselines on the same test set
|  | ROC-AUC | PR-AUC | Brier | Precision@val-thr | Recall@val-thr |
| --- | --- | --- | --- | --- | --- |
| **Model** | 0.8679 | 0.5436 | 0.094 | 0.3239 | 0.8906 |
| Climatology | 0.6508 | 0.2062 | 0.1253 | 0.1765 | 0.9375 |
| Persistence | 0.7185 | 0.2458 | — | 0.1632 | 0.9844 |

## Threshold table (test)
| Thr | Precision | Recall | F1 | Alerts | TP | FP | FN |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 0.05 | 0.2397 | 0.9062 | 0.3791 | 242 | 58 | 184 | 6 |
| 0.1 | 0.2723 | 0.9062 | 0.4188 | 213 | 58 | 155 | 6 |
| 0.1841 | 0.3239 | 0.8906 | 0.475 | 176 | 57 | 119 | 7 |
| 0.2 | 0.3373 | 0.875 | 0.487 | 166 | 56 | 110 | 8 |
| 0.3 | 0.3902 | 0.75 | 0.5134 | 123 | 48 | 75 | 16 |
| 0.4 | 0.5195 | 0.625 | 0.5674 | 77 | 40 | 37 | 24 |
| 0.5 | 0.6207 | 0.5625 | 0.5902 | 58 | 36 | 22 | 28 |
| 0.6 | 0.6136 | 0.4219 | 0.5 | 44 | 27 | 17 | 37 |
| 0.7 | 0.6129 | 0.2969 | 0.4 | 31 | 19 | 12 | 45 |
| 0.8 | 0.6471 | 0.1719 | 0.2716 | 17 | 11 | 6 | 53 |

## Rolling-origin CV (train on all prior years, test on next year)
| Test year | Events | ROC-AUC | PR-AUC |
| --- | --- | --- | --- |
| 2016 | 15 | 0.9442 | 0.8021 |
| 2017 | 10 | 0.7758 | 0.6356 |
| 2018 | 26 | 0.884 | 0.6747 |
| 2019 | 22 | 0.8752 | 0.6974 |
| 2020 | 16 | 0.917 | 0.8137 |

Mean ± std — ROC-AUC 0.8792 ± 0.0572, PR-AUC 0.7247 ± 0.0708

## Quality gate
**PASSED**
- ✅ test PR-AUC beats climatology (0.5436 > 0.2062)
- ✅ test PR-AUC beats persistence (0.5436 > 0.2458)
- ✅ Brier skill vs climatology > 0 (0.2495)
- ✅ ROC-AUC 95% CI lower bound > 0.5 (0.7904)
- ✅ enough events (train>=30, val>=5, test>=10)

## Top features (permutation importance, validation)
- dist2land_km: 0.1498
- wind: 0.0898
- month_cos: 0.0715
- d_pres_24h: 0.0662
- lon: 0.0539
- lat: 0.0456
- d_wind_12h: 0.0354
- age_h: 0.0352
- d_wind_24h: 0.029
- month_sin: 0.0192