# Next-day rainfall forecaster

Shipped model: **pre_2024_evaluated_model** fit on 3257 days before 2024-01-01.
It was not refit on the test years. The numbers below are that model's test-set scores.

- Source: archive (2015-01-01 → 2026-11-24)
- Location: Hyderabad 17.385, 78.4867
- Features: 22 (includes rain_0d; precipitation_probability_max is not a feature)
- Heavy-rain label: next-day precipitation ≥ 15.6 mm
- Train / test rows: 3257 / 1058
- Test heavy days: 38

| Metric | Model | Baseline |
| --- | --- | --- |
| MAE (mm) | 1.9054 | persistence 2.3229; climatology 2.5886 |
| Heavy-day MAE (mm) | 18.5633 | climatology 18.914 |
| PR-AUC | 0.2033 (95% CI [0.0864, 0.3898]) | climatology 0.0594 |
| ROC-AUC | 0.845 (95% CI [0.7817, 0.9075]) | — |
| Brier | 0.0342 | climatology 0.0367 |

Heavy-day MAE is reported separately because all-day MAE hides the error on the wettest days. The regressor still misses cloudburst amounts.
Live inference uses the Open-Meteo forecast API for recent days; training used the archive. `precipitation_probability_max` is returned beside the forecast for comparison and is not fed to the model.
