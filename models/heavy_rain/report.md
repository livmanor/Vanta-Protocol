# Heavy-rain (next-day) — model report

*Trained 2026-11-28T19:51:25+00:00 · data: Open-Meteo ERA5 archive*

## What is predicted
Event = rainfall on day t+1 >= 15.6 mm (24h, IST day). Forecast issued at end of day t using data up to t only. IMD moderate-or-heavier threshold. Does NOT predict flooding.

## Data split (chronological — no shuffling)
| Split | Years | Rows | Events |
| --- | --- | --- | --- |
| train | 1995–2020 | 9412 | 295 |
| val | 2021–2023 | 1092 | 48 |
| test | 2024–2026 | 1056 | 38 |

## Model selection (validation set only)
| Candidate | Val ROC-AUC | Val PR-AUC |
| --- | --- | --- |
| logreg_C0.1 | 0.8903 | 0.3213 |
| logreg_C1 | 0.8876 | 0.3087 |
| hgb_depth3 | 0.9068 | 0.3831 |
| hgb_depth5 | 0.9124 | 0.4099 |
| **rf_leaf5** ✔ | 0.9093 | 0.4151 |
| rf_leaf15 | 0.9071 | 0.4069 |

Calibration: **sigmoid**, fitted on validation. Alert threshold **0.0944** (maximises F2 on validation).

## Test-set results (scored once)
| Metric | Value | 95% CI |
| --- | --- | --- |
| ROC-AUC | 0.8768 | [0.8284, 0.9271] |
| PR-AUC (avg precision) | 0.2262 | [0.1308, 0.3661] |
| Brier score | 0.032 | [0.015, 0.0505] |
| Brier skill vs climatology | 0.0338 | — |
| Log loss | 0.1194 | — |
| Calibration error (ECE) | 0.0141 | — |
| Accuracy | 0.8646 | [0.8065, 0.9215] |
| Balanced accuracy | 0.7651 | — |
| Precision | 0.1613 | [0.093, 0.2194] |
| Recall / POD | 0.6579 | [0.5385, 0.8057] |
| Specificity | 0.8723 | — |
| F1 | 0.2591 | [0.16, 0.3363] |
| F2 | 0.4072 | — |
| MCC | 0.279 | — |
| False-alarm ratio | 0.8387 | — |
| CSI | 0.1488 | — |
| Heidke skill score | 0.2136 | — |

Event base rate in test: **0.036** → a model that always says “no event” already scores **0.964 accuracy**. Accuracy alone is therefore not evidence of skill; judge PR-AUC, Brier skill and recall/precision.

Confusion matrix @ 0.0944: TP 25 · FP 130 · FN 13 · TN 888

## Baselines on the same test set
|  | ROC-AUC | PR-AUC | Brier | Precision@val-thr | Recall@val-thr |
| --- | --- | --- | --- | --- | --- |
| **Model** | 0.8768 | 0.2262 | 0.032 | 0.1613 | 0.6579 |
| Climatology | 0.8009 | 0.1025 | 0.0332 | 0.105 | 0.6053 |
| Persistence | 0.8632 | 0.2199 | — | 0.1459 | 0.7105 |

## Threshold table (test)
| Thr | Precision | Recall | F1 | Alerts | TP | FP | FN |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 0.05 | 0.1202 | 0.8158 | 0.2095 | 258 | 31 | 227 | 7 |
| 0.0944 | 0.1613 | 0.6579 | 0.2591 | 155 | 25 | 130 | 13 |
| 0.1 | 0.1554 | 0.6053 | 0.2473 | 148 | 23 | 125 | 15 |
| 0.2 | 0.2097 | 0.3421 | 0.26 | 62 | 13 | 49 | 25 |
| 0.3 | 0.2941 | 0.2632 | 0.2778 | 34 | 10 | 24 | 28 |
| 0.4 | 0.3684 | 0.1842 | 0.2456 | 19 | 7 | 12 | 31 |
| 0.5 | 0.4286 | 0.0789 | 0.1333 | 7 | 3 | 4 | 35 |
| 0.6 | 0.25 | 0.0263 | 0.0476 | 4 | 1 | 3 | 37 |
| 0.7 | 0.0 | 0.0 | 0.0 | 2 | 0 | 2 | 38 |
| 0.8 | — | 0.0 | — | 0 | 0 | 0 | 38 |

## Rolling-origin CV (train on all prior years, test on next year)
| Test year | Events | ROC-AUC | PR-AUC |
| --- | --- | --- | --- |
| 2019 | 8 | 0.8739 | 0.1858 |
| 2020 | 21 | 0.9176 | 0.4742 |
| 2021 | 9 | 0.8839 | 0.2228 |
| 2022 | 17 | 0.9474 | 0.467 |
| 2023 | 22 | 0.8809 | 0.5419 |

Mean ± std — ROC-AUC 0.9007 ± 0.0278, PR-AUC 0.3783 ± 0.145

## Quality gate
**PASSED**
- ✅ test PR-AUC beats climatology (0.2262 > 0.1025)
- ✅ test PR-AUC beats persistence (0.2262 > 0.2199)
- ✅ Brier skill vs climatology > 0 (0.0338)
- ✅ ROC-AUC 95% CI lower bound > 0.5 (0.8284)
- ✅ enough events (train>=30, val>=5, test>=10)

## Top features (permutation importance, validation)
- cloud_mean: 0.0362
- wdir_cos: 0.0329
- rh_chg_1d: 0.0245
- precip_hours: 0.0173
- pmsl: 0.0109
- dew_chg_1d: 0.0097
- wdir_sin: 0.0093
- pmsl_chg_1d: 0.0086
- rain_0d: 0.0063
- doy_sin: 0.0055