# Replay a past heavy-rain day

The rainfall, heavy-rain, and heat models can be scored for a past day. The run is historical and read-only: it does not write the live forecast log, and it does not change incidents, units, or approvals.

Leave the date empty for the live forecast. A date uses the Open-Meteo archive. Features are built only from days before that date. The archive row on the date is the actual, shown beside the prediction. The cyclone card stays on the live IBTrACS ACTIVE feed and is not replayed.

## Where

In AI Briefing, **Model location** defaults to the training cell (17.385°N, 78.4867°E). A mapped zone point within 40 km can be selected instead. Points farther away are refused. **Replay date** is a past Asia/Kolkata day.

Or call the API directly:

```bash
curl -s "http://127.0.0.1:8000/api/predict/rain?date=2025-08-07"
curl -s "http://127.0.0.1:8000/api/predict/hazards/rain?date=2025-08-07"
curl -s "http://127.0.0.1:8000/api/predict/hazards/heatwave?date=2025-08-07"
curl -s "http://127.0.0.1:8000/api/sources"
```

`2025-08-07` is a labelled Hyderabad waterlogging day (Madhapur, Gachibowli, Ameerpet, Punjagutta, Kukatpally–KPHB in `data/labels/hyderabad_events.csv`). At the training cell the ERA5 archive for that day is also a heavy day.

## Sample, fetched 2026-11-29

Training cell. Features through 2025-08-06. Archive source: Open-Meteo ERA5.

| Model | Prediction from data through 6 Aug | Archive actual on 7 Aug |
| --- | --- | --- |
| Next-day rainfall | 4.14 mm; probability of ≥ 15.6 mm = 0.0709 | 23.7 mm, a heavy day |
| Heavy rain | probability 0.0655; alert not crossed (threshold 0.0944) | 23.7 mm, a heavy day. The model missed it. |
| Heat stress | probability 0.0001; alert not crossed (threshold 0.06). ERA5 heat-stress score, not an IMD declaration. | daily max 30.1 °C; not an ERA5 heat-stress day; IMD 40 °C screen not crossed |

Both rain models under-called this day. That is the result of this replay, not a reason to replace the actual with the prediction. Other labelled 2025 days are wetter in the notes than in this cell's ERA5 total: 18 July is 12.5 mm here, and 4 August is 4.1 mm here while the Gajularamaram gauge note is 151.5 mm. The archive actual is not a rain-gauge measurement and it is not a flood label.

## Cyclone feed on the same day

Checked 2026-11-29 against NOAA NCEI IBTrACS v04r01 ACTIVE (`ibtracs.ACTIVE.list.v04r01.csv`, last-modified 26 Nov 2026). The download succeeded. It contained one North Indian Ocean system, AKVAN (`2026321N11087`), latest fix 2026-11-20 00:00 UTC at 18.4°N, 84.0°E. `WMO_WIND` and `NEWDELHI_WIND` were blank, so the intensification model was not scored and no wind was taken from `USA_WIND`. The map can draw that observed track. A failed download draws nothing.

`/api/sources` lists this feed as live, stale, or failed. An empty live file means no North Indian Ocean system in the last-7-days product, which NCEI refreshes about three times a week.
