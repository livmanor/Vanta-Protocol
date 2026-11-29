# Hazard ML training (heavy rain · heat wave · cyclone)

```bash
pip install -r requirements-ml.txt
python scripts/train_hazard_models.py --hazard all        # downloads ERA5 + IBTrACS once, caches in data/ml_cache/
```
Outputs per hazard in `models/heavy_rain/`, `models/heatwave/`, `models/cyclone/`:
`model.joblib · metrics.json · report.md · evaluation.png · threshold_table.csv · test_predictions.csv`, plus `models/SUMMARY.md`.

## What each model predicts
| Hazard | Event (label) | Data |
|---|---|---|
| Heavy rain | rain on day t+1 ≥ 15.6 mm (`--heavy-mm 64.5` for strict IMD "heavy") | Open-Meteo ERA5 daily + hourly-derived humidity, dew point, pressure, cloud, wet-bulb, soil moisture, 1995→today |
| Heat stress | day t+1 on the ERA5 cell: Tmax ≥ 35 °C **and** ≥ 3 °C above the training-year day-of-year normal (or Tmax ≥ 45 °C). **Not an IMD declaration.** The IMD plains rule has 18 days in 1995–2020 and none in 2021–2026 on this cell, so it cannot be tested. | same ERA5 table; normals from training years only, and those same normals are stored in the bundle for live scoring |
| Cyclone | NI-basin system currently < 34 kt reaches ≥ 34 kt (Cyclonic Storm) within 24 h | NOAA IBTrACS v04r01, IMD winds, seasons ≥ 1990 |

## Why the metrics are trustworthy
* Chronological train / validation / test (last 3 years = test; cyclone: last 5 seasons, split by storm season).
* Model choice, probability calibration and alert threshold use **validation only**. Test is scored once. The saved model is exactly the one tested.
* Compared with climatology and persistence baselines on the same test rows.
* Reported: accuracy, balanced accuracy, precision, recall/POD, specificity, F1, F2, MCC, FAR, CSI, Heidke, ROC-AUC, PR-AUC, Brier + skill score, log-loss, ECE, confusion matrix, threshold table, 95 % block-bootstrap CIs, rolling-origin CV.
* **Gate:** saved only if PR-AUC beats climatology *and* persistence, Brier skill > 0, ROC-AUC CI lower bound > 0.5, enough events. `--force-save` overrides (flagged in the bundle).

## Read the numbers correctly
Events are rare (≈1–3 % of days), so accuracy is ~97–99 % even for "never alert". Use PR-AUC, Brier skill and precision/recall. If a CI is wide, the test window has few events — extend `--start` back or lower `--test-years`.

## If a hazard stops with "only N events"
Heat: `--heat-definition imd` is the station rule and currently stops, because the test years have zero IMD days. The shipped definition is `--heat-definition era5-stress` (the default). Do not call its output an IMD heat wave. Its test PR-AUC interval overlaps persistence.
Rain: lower `--heavy-mm`. Cyclone: lower `--cyclone-test-seasons`.

Live heavy-rain and heat scoring use the training grid cell (17.385, 78.4867), not `settings.DEFAULT_LAT`. Missing soil moisture and wet-bulb stay missing so the median imputer can fill them.

Cyclone scoring requires `wind_kt`, `lat`, and `lon`. Distance to land is computed from a Natural Earth 50m mask unless the caller passes `dist2land_km`. Omitted pressure and motion fields are imputed and the response is `confidence=low`. They are not replaced with invented constants.

## Using a model
```python
from backend.ml.core import load_bundle
b = load_bundle("models/heatwave/model.joblib")     # refuses synthetic smoke-test models
p = b.predict_proba(features_df)                    # calibrated probability
alert = p >= b.threshold
```
`features_df` must come from `backend.ml.hazards.build_*_dataset` logic on the latest days (same code as training → no train/serve skew).

## Limits (also stated in each report)
ERA5 is a ~25 km reanalysis (smooths extreme rain/heat vs gauges); cyclone model is track-only (no SST/shear), not a landfall or Hyderabad-impact forecast; no model here predicts urban flooding.

## .gitignore additions
```
data/ml_cache/
models/_synthetic_smoke/
```
`--synthetic` exists only to smoke-test the code offline; its output is watermarked and cannot be loaded for real predictions.
