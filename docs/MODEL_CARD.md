# Vanta Protocol — model card

What a judge can quote, and what they should not. Every number is from the committed artifact's own test split. Nothing here was refit on the years it was scored on.

## Next-day rainfall (Hyderabad)

| | |
| --- | --- |
| Method | Gradient boosting regression on log1p(mm), plus a gradient boosting classifier. 22 features. |
| Endpoint | `GET /api/predict/rain` |
| Data | Open-Meteo ERA5 archive, 17.385°N, 78.4867°E, 2015-01-01 to 2026-11-24. |
| Label | Tomorrow's precipitation, and whether it is ≥ 15.6 mm. Not flooding. |
| Split | Fit on 3,257 days before 2024-01-01. Tested once on 1,058 days from 2024-01-01 (38 heavy days). **That fit is the file in `models/rainfall/`.** |
| vs baselines | MAE **1.905 mm** vs persistence (today's rain) **2.323** and day-of-year climatology **2.589**. Heavy-day MAE **18.56** vs climatology **18.91**. PR-AUC **0.203** (95% CI 0.086–0.390) vs climatology **0.059**. ROC-AUC **0.845**. Brier **0.0342** vs **0.0367**. |
| Say this | It beats simple baselines on average rain and on the heavy-day ranking. At probability 0.20 it catches 10 of 38 heavy days and raises 27 false alarms. |
| Do not say | That it predicts waterlogging, or that heavy-day amounts are accurate. The heavy-day error is still about 19 mm. Live inputs come from the forecast API; training used the archive. |

## Heavy rain, next day

| | |
| --- | --- |
| Method | Random forest (`rf_leaf5`) with median imputation, sigmoid calibration, threshold chosen on validation to favour recall. |
| Endpoint | `GET /api/predict/hazards/rain` |
| Data | Same ERA5 cell, 1995-01-01 to 2026-11-22, including humidity, pressure, wet-bulb and soil moisture. |
| Label | Rain on day t+1 ≥ 15.6 mm. Not flooding. |
| Split | Train 1995–2020 (295 events), validation 2021–2023 (48), test 2024–2026 (38 of 1,056 days). |
| vs baselines | Test ROC-AUC **0.877**, PR-AUC **0.226** vs climatology **0.103** and persistence **0.220**, Brier skill **0.034**. At the validation threshold: precision **0.16**, recall **0.66** (25 hits, 130 false alarms). |
| Say this | It ranks heavy days better than climatology, and only slightly better than persistence. Most alerts are false alarms. |
| Do not say | That a high score means a flood. Live scoring uses this same grid cell. If soil moisture or wet-bulb is missing, the training median is used; it is not filled with zero. |

## Cyclone intensification, 24 h

| | |
| --- | --- |
| Method | Random forest (`rf_leaf5`), sigmoid calibration. Track-only features from IBTrACS. No sea-surface temperature and no wind shear. |
| Endpoint | `GET /api/predict/hazards/cyclone` |
| Data | NOAA IBTrACS v04r01, North Indian Ocean, IMD 3-minute wind, seasons 1990–2025. |
| Label | A system currently below 34 kt reaches ≥ 34 kt within 24 h. Fixes already at cyclone strength are excluded. |
| Split | Train 1990–2015 (341 events), validation 2016–2020 (89), test 2021–2025 (64 of 448 fixes). |
| vs baselines | Test ROC-AUC **0.868**, PR-AUC **0.544** vs climatology **0.206** and persistence **0.246**, Brier skill **0.250**. Precision **0.32**, recall **0.89** (57 hits, 119 false alarms). |
| Live feed | NOAA NCEI IBTrACS v04r01 **ACTIVE** CSV, not `data/ibtracs_active.json`. Wind is `WMO_WIND`, then `NEWDELHI_WIND`, in knots. `USA_WIND` is not used. The file lists storms from the last 7 days and is refreshed about three times a week. |
| Say this | Useful as a statistical intensification baseline. Pass `wind_kt`, `lat` and `lon`, or let the endpoint read the ACTIVE file. Distance to land is computed from a Natural Earth 50 m coastline (about 25 km vertex spacing) unless the fix or the caller supplies `dist2land_km`. That distance is not always the IBTrACS field and can be off by tens of kilometres. |
| Do not say | That it forecasts landfall or a Hyderabad impact. If pressure, motion, age or heading are omitted, the median imputer fills them and the response is `confidence: low`. A blank WMO and IMD wind is not filled from `USA_WIND`. The API does not invent a position, a pressure, or a wind speed. |

## Heat stress, next day

| | |
| --- | --- |
| Method | Hist gradient boosting (`hgb_depth5`), sigmoid calibration. `method=ml` on the endpoint, with a separate IMD screen beside it. |
| Endpoint | `GET /api/predict/hazards/heatwave` returns 200. |
| Data | The same ERA5 cell, 1995–2026. Normals are computed from training years only and stored in the bundle. Live scoring uses those normals, not a 65-day stand-in. |
| Label | **ERA5 heat-stress day:** grid Tmax ≥ 35 °C and ≥ 3 °C above the training day-of-year normal (or Tmax ≥ 45 °C). |
| Why not IMD | The IMD plains rule (station Tmax ≥ 40 °C and departure ≥ 4.5 °C, or Tmax ≥ 45 °C) occurs on 18 days in 1995–2020 and on **zero** days in 2021–2026 in this grid cell. A classifier with that label cannot be tested. The cell's hottest day in the record is 42.3 °C. |
| Split | Train 1995–2020 (222 events), validation 2021–2023 (15), test 2024–2026 (11 of 1,056 days). |
| vs baselines | Test ROC-AUC **0.963** (95% CI 0.919–0.992). PR-AUC **0.360** (95% CI **0.065–0.581**) vs climatology **0.036** and persistence **0.137**. Brier skill **0.159**. Precision **0.18**, recall **0.55** (6 true alerts out of 34). |
| Say this | The point estimate beats both baselines and the pre-registered gate passed. The PR-AUC interval **overlaps persistence**, and the precision interval includes 0, because there are only 11 test events. |
| Do not say | That this is an IMD heat-wave warning. The response also includes `imd_plains_screen`, which is only "forecast daily max ≥ 40 °C or feels-like ≥ 45 °C". That screen does not check the station-normal departure or the two-day rule. |

## Flood / waterlogging

| | |
| --- | --- |
| Method | **No classifier.** The served product is the rule-based flood screen in `backend/services/risk_engine.py`. |
| Labels | `data/labels/hyderabad_events.csv`: 32 verified positives, 5 events, **0 verified negatives**. |
| What we refused | Fitting logistic regression, a forest, or any other binary model. Unlabelled days are not negatives. Absence of a news report is not a dry-day label. |
| Commands | `python scripts/train_model.py --data data/labels/hyderabad_events.csv` and `loeo` exit 2 and write nothing. `event_day_eval` ranks rainfall rules without reporting precision. |
| Event-day result | On the 2025 monsoon, a 25 mm daily ERA5 rule catches **0 of 5** labelled events (alert rate 1.5%). Gauge notes on those days were much wetter than the reanalysis. See `docs/model_report.md`. |
| Say this | Flood levels in the app are a transparent heuristic. The rainfall record under-detects urban cloudbursts, and there is no verified "it did not flood" set. |
| Do not say | That a flood model was trained, cross-validated, or gated. |

## How the briefing agents use these models

Predict calls the same service functions as the HTTP endpoints before it calls Groq:

- `predict_live` — next-day rainfall
- `predict_heavy_rain` — heavy-rain hazard
- `predict_heatwave` — ERA5 heat-stress hazard
- `predict_cyclone` — only when the IBTrACS ACTIVE feed has a North Indian Ocean fix with a real latitude, longitude, and WMO or IMD wind still below 34 kt

The service output is copied into `trained_model_forecasts` and sent to Groq as evidence. The prompt tells the model to cite those numbers, to call a replay historical and read-only, and to say when a card is unavailable or low confidence. The numbers on the API response (`model_forecasts`) are that server snapshot. They are not fields the language model is asked to fill in.

Prepare and Respond stay on Gemini. Each request includes the same snapshot, either the one Predict just used or a fresh call to the same services. A missing model or a failed fetch leaves `available: false`, an `unavailable_reason`, and empty `values`. No stand-in millimetre amount or probability is written.

`data/ibtracs_active.json` is a historical extract. Live scoring and the map cyclone layer do not read it. A successful ACTIVE download with no North Indian Ocean system is a live empty source, not a fabricated storm. A failed download with no earlier parse is `failed`, the cyclone card is unavailable, and the map draws nothing. A system already at or above 34 kt, or a fix with no WMO or IMD wind, is reported as an observed fix and not scored.

## Officer location and replay

`GET /api/predict/rain`, `/api/predict/hazards/rain`, `/api/predict/hazards/heatwave`, and `/api/predict/hazards` accept `lat`, `lng`, and `date`. The AI Briefing form sends the same choice as `lat`, `lng`, and `replay_date`. Predict, Prepare, and Respond share that snapshot. Approval gates are unchanged.

The rainfall, heavy-rain, and heat models were fit at 17.385°N, 78.4867°E.

| Distance from that cell | What the API does |
| --- | --- |
| Omitted, or within 15 km | `location_scope: training_cell`. Rainfall confidence stays `reported`. |
| 15 km to 40 km | Scored with weather at the chosen point. `location_scope: extrapolated` and `confidence: low`. 40 km covers the Greater Hyderabad box. |
| Beyond 40 km | `available: false`, no millimetres and no probability. Example: Delhi is refused. |

A `date` must be a past day in Asia/Kolkata, on or after 2015-03-01. Features are built only from archive rows before that day. The row on the date is the actual, when the archive has it. The response is `mode: replay` and `read_only: true`, and it is not written to the live forecast log. The cyclone card stays on the live ACTIVE feed and is not replayed. A worked example is `docs/REPLAY_DEMO.md`.

## Shared rules

- Chronological splits only. Validation chooses the model, the calibrator and the threshold. The test split is scored once.
- Synthetic weather exists for the offline smoke test. Those files are marked synthetic and are not loaded for live predictions.
- Pickles were written with scikit-learn 1.5.2, which is the pinned dependency.
- Full metric tables: `models/rainfall/report.md`, `models/heavy_rain/report.md`, `models/cyclone/report.md`, `models/heatwave/report.md`.
