<div align="center">

# VANTA PROTOCOL

### A live decision room for Hyderabad’s multi-hazard response

**See the signal. Understand the situation. Let a watch officer decide.**

*CipherCop 2026 · AI Disaster Response track*

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/API-FastAPI-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![React](https://img.shields.io/badge/UI-React-61DAFB?logo=react&logoColor=20232A)](https://react.dev/)
[![Vite](https://img.shields.io/badge/Frontend-Vite-646CFF?logo=vite&logoColor=white)](https://vite.dev/)
[![City](https://img.shields.io/badge/Pilot-Greater%20Hyderabad-4F46E5)](#hyderabad-first)
[![Decisions](https://img.shields.io/badge/Dispatch-Human%20approved-00875A)](#built-for-human-decisions)

[Explore the product](#the-control-room) · [Run it locally](#run-vanta-locally) · [Architecture](#how-the-pieces-fit)

</div>

---

> **Vanta is a decision-support system, not an automatic dispatcher.** It brings live hazard signals, citizen reports, and operational context into one control room. Recommendations remain explainable and an officer approves actions that matter.

## At a glance

| **One city, multiple signals** | **One clear decision loop** | **One human in control** |
|:--|:--|:--|
| Urban waterlogging screening, official alerts, earthquake observations, cyclone tracks, and wildfire detections. | Monitor → assess → prepare → review. Evidence and freshness stay visible. | No automatic dispatch, SMS, or calendar action. Hazards are never collapsed into a misleading total-risk number. |

## The control room

Vanta brings the operations view and citizen reporting flow together. Select a screen to see it larger.

<details open>
<summary><strong>01 · Official alert feed</strong> — CAP messages, district matching, and feed health</summary>

![Vanta CAP alert feed for Greater Hyderabad](docs/screenshots/cap-feed.png)

</details>

<details>
<summary><strong>02 · Tactical map</strong> — independent hazard layers, hotspots, and incident context</summary>

![Vanta tactical map with hazard layers and incident detail](docs/screenshots/tactical-map.png)

</details>

<details>
<summary><strong>03 · Atmospheric radar</strong> — radar and weather overlays for Hyderabad and the region</summary>

![Vanta radar with rain and thunder overlay](docs/screenshots/radar.png)

</details>

<details>
<summary><strong>04 · AI briefing</strong> — run Predict, Prepare, and Respond when an officer asks</summary>

![Vanta AI briefing incident command form](docs/screenshots/ai-briefing.png)

</details>

<details>
<summary><strong>05 · Citizen reporting</strong> — submit a field photo and area for officer review</summary>

![Vanta citizen report submission form](docs/screenshots/citizen-submit.png)

</details>

<details>
<summary><strong>06 · Officer review</strong> — inspect a report, then accept it as an incident or reject it</summary>

![Vanta watch officer reviewing a citizen flood photo](docs/screenshots/officer-review.png)

</details>

<details>
<summary><strong>07 · Report status</strong> — citizens can see whether a report is pending or accepted</summary>

![Vanta citizen reports and review status](docs/screenshots/citizen-reports.png)

</details>

## The response loop

```mermaid
flowchart LR
    A[Live feeds and citizen reports] --> B[Screen and match evidence]
    B --> C[Map, alerts, and briefing]
    C --> D[Officer reviews recommendation]
    D -->|Approve| E[Operational action]
    D -->|Reject or defer| F[No action is dispatched]
```

### Built for human decisions

- **Independent hazard scales.** Flood, earthquake, cyclone, and wildfire observations remain separate. `total_risk_score` is always `null`.
- **Evidence before action.** Suggestions include context and source status; AI agents run only on explicit request and provider configuration.
- **No fabricated activity.** Incidents and units come from real input. Missing or stale feeds stay visibly missing or stale.
- **Officer approval gates actions.** No automatic dispatch, SMS, evacuation calendar write, or hazard-action approval.
- **Replay is read-only.** Historical replay is labelled and does not write to live operations.

## Hyderabad first

The pilot focuses on Greater Hyderabad and GHMC. It combines roughly 64 HTP waterlogging points, a 120-cell city grid, district-matched CAP alerts, and independent regional hazard feeds. Counts and coverage depend on source availability; the UI reports source health and does not treat a missing feed as a clear area.

| Signal | Source | What Vanta shows |
|:--|:--|:--|
| Rain and forecast | [Open-Meteo](https://open-meteo.com/) | Current and forecast precipitation, batched by unique grid cells |
| River context | Open-Meteo Flood / GloFAS | Basin discharge context |
| Official alerts | SACHET + IMD CAP | Messages matched to Greater Hyderabad districts |
| Waterlogging | HTP | GHMC points and a SQLite snapshot |
| Earthquakes | [USGS ComCat](https://earthquake.usgs.gov/fdsnws/event/1/) | Observed seismic events; no prediction |
| Cyclones | NOAA IBTrACS | North Indian Ocean track context |
| Wildfire | NASA FIRMS | Active fire detections; requires a map key |
| Terrain and routing | Open-Elevation, Overpass, OSRM | Elevation context, mapped locations, and routes |
| AI briefing | Groq + Gemini | Consented Predict, Prepare, and Respond assistance |
| SMS | Twilio or MSG91 | Officer-approved; test mode logs only |

> **Hazard coverage is deliberately honest.** Tier A modules use public observations or live sources. Tier B modules without suitable sensors report `not_implemented` or missing data instead of inventing a reading. See [known limitations](docs/KNOWN_LIMITATIONS.md).

## Run Vanta locally

<details open>
<summary><strong>Prerequisites and first-time setup</strong></summary>

- Python 3.10 or later
- Node.js 18 or later (includes npm)
- Two terminal windows

### 1. Create the Python environment

**Windows PowerShell**

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

**macOS / Linux**

```bash
python3 -m venv venv
source venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### 2. Configure the environment

```powershell
copy .env.example .env
```

On macOS or Linux, use `cp .env.example .env`. Officer sign-in is on by default. Set both bootstrap values in `.env` and choose a private password, then restart the API. If either value is missing, officer login is refused and the sign-in page explains how to set them:

```env
AUTH_REQUIRED=true
AUTH_DEV_BYPASS=false
BOOTSTRAP_OFFICER_USERNAME=watch.officer
BOOTSTRAP_OFFICER_PASSWORD=choose-a-private-password
BOOTSTRAP_OFFICER_DISPLAY_NAME=Watch Officer
```

`AUTH_DEV_BYPASS=true` is the only way to open officer APIs without a session. Leave it `false`. When it is on, the API logs a warning and every unsigned request shares one local-dev officer id.

Optional integrations:

```env
GROQ_API_KEY=       # Predict agent
GEMINI_API_KEY=     # Prepare and Respond agents
MAP_KEY=            # NASA FIRMS wildfire layer
```

Secrets belong in `.env`, which is ignored by Git. Weather, elevation, OSM, OSRM, USGS, and packaged IBTrACS samples can run without paid keys. FIRMS stays `missing_credentials` until a key is set.

### 3. Install frontend packages

```powershell
cd frontend
npm install
cd ..
```

### 4. Start the API

From the project root, in terminal one:

```powershell
.\venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

### 5. Start the web app

In terminal two:

```powershell
cd frontend
npm run dev
```

Open **[http://127.0.0.1:5173](http://127.0.0.1:5173)**. The landing page, Docs, and Citizen field report are public. **Enter Control Room** asks for the bootstrap username and password, then returns to the control room. Sign out from the control room header.

| Local endpoint | Purpose |
|:--|:--|
| [127.0.0.1:5173](http://127.0.0.1:5173) | Control room |
| [127.0.0.1:8000/api/health](http://127.0.0.1:8000/api/health) | API health |
| [127.0.0.1:8000/docs](http://127.0.0.1:8000/docs) | Interactive API docs |

</details>

<details>
<summary><strong>Optional: refresh packaged hazard datasets</strong></summary>

```powershell
.\venv\Scripts\python.exe scripts/fetch_hazard_data.py --hazard all
```

Packaged samples under `data/` are sufficient to boot the application. Refreshing connects to public feeds.

</details>

<details>
<summary><strong>Optional: enable live SMS</strong></summary>

SMS test mode is enabled by default and logs messages only. To send real messages, configure Twilio or MSG91, set `SMS_TEST_MODE=false`, and restart the backend. India deployments also need an approved DLT template. Treat provider setup and live sending as an operational decision.

</details>

### Common setup fixes

| Symptom | Check |
|:--|:--|
| `python` is not found | Install Python 3.10+ and add it to PATH. |
| `npm` is not found | Install Node.js 18+ and reopen the terminal. |
| Port 8000 is busy | Stop the other process or choose another Uvicorn port. |
| API says unauthorized | Sign in again. If the sign-in page names `BOOTSTRAP_OFFICER_USERNAME` or `BOOTSTRAP_OFFICER_PASSWORD`, set both in `.env` and restart the API. |
| AI agents need setup | Configure the relevant Groq or Gemini key, then restart the API. |
| Wildfire data is unavailable | Configure `MAP_KEY` or `NASA_FIRMS_MAP_KEY`; otherwise `missing_credentials` is expected. |
| A feed is stale or failed | Check connectivity and the source status shown in the app. No data is substituted. |

## Sign-in and local data

Control-room accounts are stored locally in SQLite. Passwords use bcrypt and sessions use an opaque token in an HttpOnly cookie or `Authorization: Bearer` header. Officer routes require that session. Health, auth config, officer login, citizen signup/login, and the SOS delivery callback stay public. The bootstrap officer is created once when `BOOTSTRAP_OFFICER_USERNAME` and `BOOTSTRAP_OFFICER_PASSWORD` are both set. `AUTH_REQUIRED=false` does not turn authentication off. `AUTH_DEV_BYPASS=true` is the explicit local opt-in, and it logs a warning.

The live weather path batches unique roughly 0.1° cells, so the HTP points share upstream requests where possible. CAP XML fetches run concurrently (semaphore 6) before results are written to SQLite. Source status and alerts start before heavier dashboard requests.

## Offline data tools

| Path / command | Purpose |
|:--|:--|
| `data/labels/hyderabad_events.csv` | Human-verified labels only |
| `docs/LABELING_GUIDE.md` | Labeling process |
| `docs/MODEL_TRAINING_GUIDE.md` | Training and evaluation gates |
| `python scripts/validate_labels.py` | Validate label data |
| `python scripts/train_model.py` | Event-day evaluation; LOEO requires both classes |
| `python scripts/backtest_thresholds.py` | Backtest trigger frequency; writes `docs/backtest_report.md` |
## How the pieces fit

```mermaid
flowchart TB
    Officer[Watch officer] --> UI[React + Vite control room]
    Citizen[Citizen reporter] --> UI
    UI --> API[FastAPI API and local auth]
    API --> Ops[Alerts, incidents, units, routes]
    API --> Flood[Flood screening and city grid]
    API --> Hazards[Independent hazard modules]
    API --> Briefing[On-demand AI briefing]
    Ops --> DB[(SQLite officer data)]
    Flood --> Weather[Open-Meteo and HTP]
    Hazards --> Public[USGS, IBTrACS, FIRMS]
    Ops --> MapData[OSM, Overpass, OSRM]
    Briefing --> Models[Groq and Gemini]
```

**Typical live startup:** authenticate → load source status and CAP early → fetch risk zones, batched weather, grid, units and incidents, hazard modules, and operations context → present evidence and explainable options → wait for an officer decision.

**Replay mode:** choose an IST date to view historical rainfall context and a draft plan. Replay is marked historical and does not write to incidents, units, SMS, or the calendar.

## Control-room guide

| Area | What it is for |
|:--|:--|
| **Alerts** | CAP / SACHET messages matched to Greater Hyderabad |
| **Tactical Map** | HTP hotspots, city grid, incidents, units, corridors, and independent hazard layers |
| **Radar** | Radar, rain, wind, cloud, temperature, and pressure overlays |
| **AI Briefing** | On-demand Predict (Groq), Prepare, and Respond (Gemini) workflow |
| **Predict chat** | Multi-turn Predict questions on the same live snapshot. Advisory only |
| **Citizen reports** | Photo and area intake, followed by watch-officer review |

### Predict chat

On the Action screen, select **Predict**. The chat thread sits on that card. Each send calls `POST /api/agents/predict/chat`. The server stores the thread in SQLite for the signed-in officer and sends Groq the new question, a capped window of earlier turns, and the same live snapshot a one-shot Predict run uses: focus-zone observations, the recent rainfall window, and `trained_model_forecasts` (rainfall, heavy rain, heat, and cyclone only when a real active fix is supplied). Groq is told to cite that snapshot and to say when a feed or model is missing. It is not asked to invent the numbers. The bubble shows the reply plus the snapshot that was actually attached.

- Confirm Groq processing on the incident form before Send. If `GROQ_API_KEY` is unset, the chat returns an error and does not fill in a forecast.
- **New conversation** calls `POST /api/agents/predict/conversations` and clears the thread. `GET /api/agents/predict/conversations/{id}` returns that officer's turns only.
- **Use this conversation for Run all 3 agents** copies a short transcript into the incident instruction. The officer still confirms both providers and chooses Run. The copy does not dispatch anything.
- Chat does not run Prepare or Respond and does not write incidents, units, SMS, or the operations calendar.
- Groq sees at most the last 8 turns and about 6,000 characters of prior text. Older turns stay stored until the thread reaches 40 turns. A trimmed call says so on the reply.
- A relative period such as "yesterday" or "last 7 days" selects that rainfall window. A named month is interpreted the same way as one-shot Predict. Anything else uses the default recent seven-day window, and the reply says which window it used.

## API quick links

With the backend running, these local endpoints expose the main feeds:

- [`/api/health`](http://127.0.0.1:8000/api/health) · [`/api/sources`](http://127.0.0.1:8000/api/sources)
- [`/api/alerts`](http://127.0.0.1:8000/api/alerts) · [`/api/hazards`](http://127.0.0.1:8000/api/hazards)
- [`/api/hazards/modules`](http://127.0.0.1:8000/api/hazards/modules) · [`/api/risk-zones`](http://127.0.0.1:8000/api/risk-zones)
- [`/api/risk-grid`](http://127.0.0.1:8000/api/risk-grid) · [`/api/weather`](http://127.0.0.1:8000/api/weather)
- Replay example: `http://127.0.0.1:8000/api/replay?date=2024-09-01`

Control-room endpoints require a session. Health, citizen signup, and the SOS delivery callback are public. `AUTH_DEV_BYPASS=true` is the only unsigned opt-in.

## Data and model boundaries

- Flood levels 1–5 are heuristic screening outputs from the `risk_engine`; they are not a calibrated production ML model.
- Earthquake observations are not earthquake predictions.
- Text-only CAP area matches without an LGD district code remain unverified and do not raise the operations floor.
- Estimates, risk levels, and triage rankings are model outputs, not confirmed facts. Review their source and explanation.
- Current label status: **32 sourced positives / 5 events / 0 verified negatives**. There is no fitted binary flood classifier; evaluation is event-day only.
- **Next-day rainfall forecaster (separate from flood classification):** `scripts/train_rainfall_forecaster.py` trains a `GradientBoostingRegressor` (log1p mm) and `GradientBoostingClassifier` (heavy rain ≥ 15.6 mm) on Open-Meteo ERA5 archive data for Hyderabad (lat 17.385, lon 78.4867), covering 2015-01-01 to 2026-11-24 (4,315 feature rows; the saved model is fit on the 3,257 days before 2024-01-01 and tested on 1,058 days with 38 heavy-rain days). It predicts **next-day rainfall and heavy-rain probability only — not urban flooding.** The model is saved to `models/rainfall/model.joblib` only when it beats *both* persistence and day-of-year climatology MAE **and** climatology PR-AUC on the held-out test set.

  **Test metrics vs. baselines (pre-2024 model evaluated on 2024+ test set):**

  | Metric | Model | Persistence | Climatology |
  |:--|:--|:--|:--|
  | MAE (all days) | **1.905 mm** | 2.323 mm | 2.589 mm |
  | MAE (heavy days only, ≥15.6 mm) | **18.563 mm** | — | 18.914 mm |
  | PR-AUC (heavy rain) | **0.203** (95% CI: 0.086–0.390) | — | 0.059 |
  | Brier score | **0.0342** | — | 0.0367 |
  | ROC-AUC | **0.845** (95% CI: 0.782–0.908) | — | — |

  **5-fold expanding-window CV (diagnostic only; not the shipped fit):** MAE 1.988 ± 0.401 mm, PR-AUC 0.221 ± 0.067, ROC-AUC 0.860 ± 0.019.

  **Threshold table (test set, classifier):**

  | Threshold | Precision | Recall | F1 | Warnings | TP | FP | Missed |
  |:--|:--|:--|:--|:--|:--|:--|:--|
  | 0.05 | 0.158 | 0.553 | 0.246 | 133 | 21 | 112 | 17 |
  | 0.10 | 0.182 | 0.368 | 0.243 | 77 | 14 | 63 | 24 |
  | 0.20 | 0.270 | 0.263 | 0.267 | 37 | 10 | 27 | 28 |
  | 0.30 | 0.259 | 0.184 | 0.215 | 27 | 7 | 20 | 31 |
  | 0.50 | 0.333 | 0.132 | 0.189 | 15 | 5 | 10 | 33 |

  **Known limitations:**
  - Trained on ERA5 reanalysis (`archive-api.open-meteo.com`); live inference fetches recent days from `api.open-meteo.com/v1/forecast` — minor train/serve source differences apply.
  - `precipitation_probability_max` is not a model feature. The API still returns Open-Meteo's own probability beside the forecast.
  - Heavy-day MAE on this split is 18.56 mm versus climatology 18.91 mm. The margin is small, and peak cloudbursts are still underestimated. See `models/rainfall/report.md`.
  - Daily grid totals cannot resolve sub-daily urban cloudbursts.
  - The saved file is the pre-2024 model that was evaluated. It is not refit on the test years (`refit_on_all_data: false`).

- **Briefing agents and the trained models.** Before Predict calls Groq, it calls the same functions as `GET /api/predict/rain`, `/api/predict/hazards/rain`, `/api/predict/hazards/heatwave`, and the live cyclone scorer. Those endpoints accept `lat`, `lng`, and `date`. Omitting the point uses the Hyderabad training cell. A point 15–40 km away is scored and marked extrapolated; beyond 40 km the score is withheld. A past `date` is a read-only archive replay: features stop the day before, and the archive value for that day is shown beside the prediction. The cyclone card uses the NOAA IBTrACS v04r01 ACTIVE list (North Indian Ocean, WMO then IMD wind). It is not taken from `data/ibtracs_active.json` and it is not replayed. If that feed is down, or the latest fix has no WMO or IMD wind, the card stays unavailable and no position or wind is invented. The same snapshot is `model_forecasts` on Predict, Prepare, and Respond. Groq and Gemini are instructed to cite those figures. They are not asked to produce the numbers. The AI Briefing panel has the location and date controls and a Model forecast panel. See `docs/MODEL_CARD.md` and `docs/REPLAY_DEMO.md`.

  **Commands:**
  ```bash
  # Retrain
  python scripts/train_rainfall_forecaster.py
  # Evaluate without touching the saved model
  python -m scripts.evaluate_rainfall
  # Fill actuals and compute held-out MAE
  python scripts/fill_actuals.py
  ```
  **API endpoints:** `GET /api/predict/rain?lat=&lng=&date=` · `GET /api/predict/rain/scorecard` (requires ≥ 30 logged days). A replay date does not write the scorecard.
- Missing rainfall does not become zero rainfall or nominal risk. Empty units and incidents stay empty until entered from real inputs.

See the [data policy](agent_rules.md), [known limitations](docs/KNOWN_LIMITATIONS.md), and [model report](docs/model_report.md).

## Project map

```text
backend/          FastAPI app, auth, data clients, services, hazard modules, routers
frontend/         React + Vite application and control-room components
data/             Packaged public extracts, HTP seeds, and labels
scripts/           Dataset refresh, validation, training, and backtest utilities
tests/             Automated test suite
 docs/             API, pipeline, implementation, limitations, and model notes
```

## Further reading

- [Implementation report](docs/VANTA_IMPLEMENTATION_REPORT.md)
- [API documentation](docs/API_DOCUMENTATION.md)
- [Dataset catalog](docs/DATASET_CATALOG.md) · [Data pipeline](docs/DATA_PIPELINE.md)
- [Known limitations](docs/KNOWN_LIMITATIONS.md)
- [Model training guide](docs/MODEL_TRAINING_GUIDE.md) · [Latest model report](docs/model_report.md)
- [Labeling guide](docs/LABELING_GUIDE.md) · [Backtest report](docs/backtest_report.md)
- [Progress notes](docs/PROGRESS.md)

---

<div align="center">

**Vanta Protocol · Hyderabad multi-hazard response**<br>
*Evidence-led. Human-approved. Honest about uncertainty.*

</div>