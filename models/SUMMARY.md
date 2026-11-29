# Vanta hazard model summary


| Hazard | Model | Test events | ROC-AUC | PR-AUC | Brier skill | Precision | Recall | F1 | Accuracy | Gate |
|---|---|---|---|---|---|---|---|---|---|---|
| rain | rf_leaf5 | 38/1056 | 0.8768 | 0.2262 | 0.0338 | 0.1613 | 0.6579 | 0.2591 | 0.8646 | PASS |
| heat | hgb_depth5 | 11/1056 | 0.963 | 0.36 | 0.1586 | 0.1765 | 0.5455 | 0.2667 | 0.9688 | PASS |
| cyclone | rf_leaf5 | 64/448 | 0.8679 | 0.5436 | 0.2495 | 0.3239 | 0.8906 | 0.475 | 0.7188 | PASS |

Heat is an ERA5 heat-stress day (grid Tmax ≥ 35 °C and ≥ 3 °C above the training normal), not an IMD station heat wave. Its PR-AUC interval overlaps persistence; see `models/heatwave/report.md`.