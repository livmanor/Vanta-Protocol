# ERA5 heat-stress (next-day) — model report

*Trained 2026-11-29T01:31:27+00:00 · data: Open-Meteo ERA5 archive*

## What is predicted
Event = ERA5 heat-stress day on t+1: grid-cell Tmax >= 35 C AND >= 3 C above the day-of-year normal computed from training years only, or Tmax >= 45 C. This is NOT an IMD station heat-wave declaration. IMD plains criteria (Tmax >= 40 C and departure >= 4.5 C, or Tmax >= 45 C) do not occur often enough on this ERA5 cell to train or test a classifier (18 days in 1995-2020 and none in 2021-2026). The grid Tmax runs cooler than a city thermometer.

## Data split (chronological — no shuffling)
| Split | Years | Rows | Events |
| --- | --- | --- | --- |
| train | 1995–2020 | 9412 | 222 |
| val | 2021–2023 | 1092 | 15 |
| test | 2024–2026 | 1056 | 11 |

## Model selection (validation set only)
| Candidate | Val ROC-AUC | Val PR-AUC |
| --- | --- | --- |
| logreg_C0.1 | 0.9943 | 0.7797 |
| logreg_C1 | 0.9941 | 0.7829 |
| hgb_depth3 | 0.9964 | 0.7956 |
| **hgb_depth5** ✔ | 0.9975 | 0.8708 |
| rf_leaf5 | 0.9966 | 0.6909 |
| rf_leaf15 | 0.9973 | 0.8342 |

Calibration: **sigmoid**, fitted on validation. Alert threshold **0.06** (maximises F2 on validation).

## Test-set results (scored once)
| Metric | Value | 95% CI |
| --- | --- | --- |
| ROC-AUC | 0.963 | [0.9188, 0.9923] |
| PR-AUC (avg precision) | 0.36 | [0.0646, 0.5809] |
| Brier score | 0.0097 | [0.0024, 0.0185] |
| Brier skill vs climatology | 0.1586 | — |
| Log loss | 0.0431 | — |
| Calibration error (ECE) | 0.0038 | — |
| Accuracy | 0.9688 | [0.9431, 0.9896] |
| Balanced accuracy | 0.7593 | — |
| Precision | 0.1765 | [0.0, 0.3673] |
| Recall / POD | 0.5455 | [0.0, 0.8685] |
| Specificity | 0.9732 | — |
| F1 | 0.2667 | [0.0, 0.5112] |
| F2 | 0.3846 | — |
| MCC | 0.2983 | — |
| False-alarm ratio | 0.8235 | — |
| CSI | 0.1538 | — |
| Heidke skill score | 0.2549 | — |

Event base rate in test: **0.0104** → a model that always says “no event” already scores **0.9896 accuracy**. Accuracy alone is therefore not evidence of skill; judge PR-AUC, Brier skill and recall/precision.

Confusion matrix @ 0.06: TP 6 · FP 28 · FN 5 · TN 1017

## Baselines on the same test set
|  | ROC-AUC | PR-AUC | Brier | Precision@val-thr | Recall@val-thr |
| --- | --- | --- | --- | --- | --- |
| **Model** | 0.963 | 0.36 | 0.0097 | 0.1765 | 0.5455 |
| Climatology | 0.8271 | 0.036 | 0.0115 | 0.0513 | 0.3636 |
| Persistence | 0.6337 | 0.1374 | — | 0.2083 | 0.4545 |

## Threshold table (test)
| Thr | Precision | Recall | F1 | Alerts | TP | FP | FN |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 0.05 | 0.1892 | 0.6364 | 0.2917 | 37 | 7 | 30 | 4 |
| 0.06 | 0.1765 | 0.5455 | 0.2667 | 34 | 6 | 28 | 5 |
| 0.1 | 0.1875 | 0.5455 | 0.2791 | 32 | 6 | 26 | 5 |
| 0.2 | 0.2105 | 0.3636 | 0.2667 | 19 | 4 | 15 | 7 |
| 0.3 | 0.2 | 0.2727 | 0.2308 | 15 | 3 | 12 | 8 |
| 0.4 | 0.2727 | 0.2727 | 0.2727 | 11 | 3 | 8 | 8 |
| 0.5 | 0.4286 | 0.2727 | 0.3333 | 7 | 3 | 4 | 8 |
| 0.6 | 1.0 | 0.0909 | 0.1667 | 1 | 1 | 0 | 10 |
| 0.7 | 1.0 | 0.0909 | 0.1667 | 1 | 1 | 0 | 10 |
| 0.8 | — | 0.0 | — | 0 | 0 | 0 | 11 |

## Rolling-origin CV (train on all prior years, test on next year)
| Test year | Events | ROC-AUC | PR-AUC |
| --- | --- | --- | --- |
| 2019 | 12 | 0.9799 | 0.7758 |
| 2020 | 0 | — | — |
| 2021 | 0 | — | — |
| 2022 | 3 | 0.9843 | 0.3922 |
| 2023 | 12 | 0.9983 | 0.9546 |

Mean ± std — ROC-AUC 0.9875 ± 0.0078, PR-AUC 0.7075 ± 0.2346

## Quality gate
**PASSED**
- ✅ test PR-AUC beats climatology (0.36 > 0.036)
- ✅ test PR-AUC beats persistence (0.36 > 0.1374)
- ✅ Brier skill vs climatology > 0 (0.1586)
- ✅ ROC-AUC 95% CI lower bound > 0.5 (0.9188)
- ✅ enough events (train>=30, val>=5, test>=10)

## Top features (permutation importance, validation)
- gap_0: 0.739
- rh_mean: 0.1152
- days_since_rain: 0.0694
- pmsl_chg_3d: 0.019
- tmax_2: 0.0127
- pmsl: 0.0123
- tmax_trend3: 0.0118
- doy_cos: 0.0082
- doy_sin: 0.0077
- tmax_0: 0.0059

## How to say this out loud
This passed the project's pre-registered gate (PR-AUC above both baselines, Brier skill above 0, ROC-AUC interval above 0.5, enough events). The test window still has only 11 events. The PR-AUC 95% interval is [0.065, 0.581], and persistence on the same rows is 0.137, so that interval overlaps persistence. Precision at the validation-chosen threshold is 0.18 (about 6 true alerts in 34), and its interval includes 0. Do not call this an IMD heat-wave warning or a settled improvement over "tomorrow resembles today".
