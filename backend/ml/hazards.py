"""Feature + label builders for the three hazards. All features at issue time t use data <= t only."""
from __future__ import annotations

import numpy as np
import pandas as pd

from backend.ml.core import Dataset

RAIN_MM_DEFAULT = 15.6      # IMD "moderate or heavier" daily rainfall; pass 64.5 for strictly IMD "heavy"
HEAT_TMAX, HEAT_DEPART, HEAT_ABS = 40.0, 4.5, 45.0   # IMD plains heat-wave criteria


def _col(d: pd.DataFrame, name: str) -> pd.Series:
    return d[name] if name in d else pd.Series(np.nan, index=d.index)


def _streak(flag: pd.Series) -> pd.Series:
    flag = flag.astype(float)
    return flag.groupby((flag == 0).cumsum()).cumsum()


def _days_since(flag: pd.Series, cap=365) -> np.ndarray:
    pos = pd.Series(np.where(flag.values, np.arange(len(flag)), np.nan)).ffill().values
    return np.clip(np.where(np.isnan(pos), cap, np.arange(len(flag)) - pos), 0, cap)


def _calendar(x: pd.DataFrame, idx: pd.DatetimeIndex):
    doy = idx.day_of_year
    x["doy_sin"] = np.sin(2 * np.pi * doy / 365.25); x["doy_cos"] = np.cos(2 * np.pi * doy / 365.25)


def _wind_dir(x, d):
    r = np.deg2rad(_col(d, "wind_dir")); x["wdir_sin"] = np.sin(r); x["wdir_cos"] = np.cos(r)


def _finish(x, valid, y_series, d, lead, name, label_def, source, persistence, aux, synthetic, block_months=True):
    idx = d.index
    keep = valid.values
    X = x[keep].reset_index(drop=True).replace([np.inf, -np.inf], np.nan)
    tgt = (idx + pd.Timedelta(days=lead))
    return Dataset(
        hazard=name, X=X, y=y_series[keep].astype(int).values, issue_dates=idx[keep],
        split_year=idx[keep].year.values, clim_key=tgt[keep].day_of_year.values.clip(1, 366), n_clim_keys=366, clim_window=7,
        persistence=np.asarray(persistence)[keep], purge=(tgt.year.values != idx.year.values)[keep],
        block=idx[keep].to_period("M").astype(str).values, label_definition=label_def, data_source=source,
        aux=aux, synthetic=synthetic)


# ----------------------------------------------------------------------------- heavy rain
def build_rain_dataset(daily: pd.DataFrame, lead=1, heavy_mm=RAIN_MM_DEFAULT, source="Open-Meteo ERA5", synthetic=False,
                       for_inference: bool = False) -> Dataset:
    d = daily.asfreq("D"); p = d["precip"]; x = pd.DataFrame(index=d.index)
    x["rain_0d"], x["rain_1d"], x["rain_2d"] = p, p.shift(1), p.shift(2)
    for k in (3, 7, 14, 30, 60):
        x[f"rain_{k}d"] = p.rolling(k, min_periods=k).sum()
    for c in ("rain_0d", "rain_7d", "rain_30d"):
        x[f"log_{c}"] = np.log1p(x[c].clip(lower=0))
    x["wet_streak"] = _streak(p >= 1.0).values
    x["days_since_heavy"] = _days_since(p >= heavy_mm)
    for c in ("rh_mean", "dew_mean", "cloud_mean", "wind_max", "gust_max", "tmax", "tmin", "swrad", "soil_moist", "et0", "precip_hours", "wetbulb_max"):
        x[c] = _col(d, c)
    x["temp_range"] = x["tmax"] - x["tmin"]
    x["dew_chg_1d"], x["dew_chg_3d"] = x["dew_mean"].diff(1), x["dew_mean"].diff(3)
    pm = _col(d, "pmsl_mean"); x["pmsl"] = pm; x["pmsl_chg_1d"], x["pmsl_chg_3d"] = pm.diff(1), pm.diff(3)
    x["pmsl_anom_30d"] = pm - pm.rolling(30, min_periods=20).mean()
    x["rh_chg_1d"] = x["rh_mean"].diff(1)
    _wind_dir(x, d); _calendar(x, d.index)
    fut = p.shift(-lead); y = (fut >= heavy_mm)
    # Training drops days whose next-day label is still unknown. Live scoring must
    # keep the latest feature-complete day: the label is not available yet.
    valid = x["rain_60d"].notna() if for_inference else (fut.notna() & x["rain_60d"].notna())
    ld = (f"Event = rainfall on day t+{lead} >= {heavy_mm} mm (24h, IST day). Forecast issued at end of day t using data up to t only. "
          f"{'IMD moderate-or-heavier' if heavy_mm < 64.5 else 'IMD heavy-rain'} threshold. Does NOT predict flooding.")
    return _finish(x, valid, y, d, lead, "heavy_rain", ld, source, x["rain_0d"].fillna(0).values, {"lead": lead, "heavy_mm": heavy_mm}, synthetic)


# ----------------------------------------------------------------------------- heat wave
def doy_normals(tmax: pd.Series, years, smooth=15) -> pd.Series:
    t = tmax[tmax.index.year.isin(list(years))]
    m = t.groupby(t.index.day_of_year).mean().reindex(range(1, 367))
    m = m.fillna(m.mean()).interpolate(limit_direction="both")
    a = m.values; w = smooth // 2
    ext = np.concatenate([a[-w:], a, a[:w]])
    sm = np.convolve(ext, np.ones(2 * w + 1) / (2 * w + 1), "valid")
    return pd.Series(sm, index=range(1, 367))


def build_heat_dataset(daily: pd.DataFrame, normals: pd.Series, lead=1, tmax_thr=HEAT_TMAX, depart=HEAT_DEPART,
                       abs_thr=HEAT_ABS, source="Open-Meteo ERA5", synthetic=False, for_inference: bool = False) -> Dataset:
    d = daily.asfreq("D"); tmax = d["tmax"]; x = pd.DataFrame(index=d.index)
    nrm0 = pd.Series(normals.reindex(np.minimum(d.index.day_of_year.values, 366)).values, index=d.index)
    tgt = d.index + pd.Timedelta(days=lead)
    nrm_t = pd.Series(normals.reindex(np.minimum(tgt.day_of_year.values, 366)).values, index=d.index)
    anom = tmax - nrm0
    x["tmax_0"] = tmax
    for k in (1, 2, 3):
        x[f"tmax_{k}"] = tmax.shift(k)
    x["anom_0"], x["anom_mean3"], x["anom_max7"] = anom, anom.rolling(3, min_periods=3).mean(), anom.rolling(7, min_periods=7).max()
    x["tmax_trend3"] = tmax - tmax.shift(3)
    x["tmin_0"], x["tmin_mean3"] = d["tmin"], d["tmin"].rolling(3, min_periods=3).mean()
    x["hot_streak"] = _streak(tmax >= tmax_thr - 2).values
    for c in ("app_tmax", "rh_mean", "dew_mean", "wetbulb_max", "cloud_mean", "swrad", "wind_max", "et0", "soil_moist"):
        x[c] = _col(d, c)
    pm = _col(d, "pmsl_mean"); x["pmsl"], x["pmsl_chg_1d"], x["pmsl_chg_3d"] = pm, pm.diff(1), pm.diff(3)
    p = d["precip"]
    x["rain_7d"], x["rain_30d"] = p.rolling(7, min_periods=7).sum(), p.rolling(30, min_periods=30).sum()
    x["rain_60d"] = p.rolling(60, min_periods=60).sum()
    x["days_since_rain"] = _days_since(p >= 1.0, 120)
    thr_t = np.maximum(tmax_thr, nrm_t + depart)
    x["normal_target"], x["thr_target"], x["gap_0"] = nrm_t, thr_t, thr_t - tmax
    _wind_dir(x, d); _calendar(x, d.index)
    fut = tmax.shift(-lead)
    y = ((fut >= tmax_thr) & (fut - nrm_t >= depart)) | (fut >= abs_thr)
    features_ready = x["rain_60d"].notna()
    valid = features_ready if for_inference else (fut.notna() & features_ready)
    imd_plains = float(tmax_thr) == HEAT_TMAX and float(depart) == HEAT_DEPART and float(abs_thr) == HEAT_ABS
    if imd_plains:
        ld = (f"Event = heat-wave DAY on t+{lead}: Tmax >= {tmax_thr} C AND >= {depart} C above the day-of-year normal (normal computed from "
              f"training years only), or Tmax >= {abs_thr} C (IMD plains criteria, day-level; IMD additionally needs 2 consecutive days to declare). "
              "Tmax is the ERA5 grid-cell value, which can run cooler than a station thermometer.")
    else:
        ld = (f"Event = ERA5 heat-stress day on t+{lead}: grid-cell Tmax >= {tmax_thr:g} C AND >= {depart:g} C above the "
              f"day-of-year normal computed from training years only, or Tmax >= {abs_thr:g} C. "
              "This is NOT an IMD station heat-wave declaration. IMD plains criteria (Tmax >= 40 C and departure >= 4.5 C, "
              "or Tmax >= 45 C) do not occur often enough on this ERA5 cell to train or test a classifier "
              "(18 days in 1995-2020 and none in 2021-2026). The grid Tmax runs cooler than a city thermometer.")
    ds = _finish(x, valid, y, d, lead, "heatwave", ld, source, (-x["gap_0"]).fillna(-99).values,
                 {"lead": lead, "tmax_thr": tmax_thr, "depart": depart, "abs_thr": abs_thr,
                  "definition": "imd_plains" if imd_plains else "era5_heat_stress",
                  "normals": normals.to_dict()}, synthetic)
    return ds


def heat_label_prevalence(daily: pd.DataFrame, normals: pd.Series) -> pd.DataFrame:
    """Event-day counts under alternative heat definitions — helps pick a workable definition."""
    t = daily["tmax"].dropna(); n = pd.Series(normals.reindex(np.minimum(t.index.day_of_year.values, 366)).values, index=t.index)
    rows = [{"tmax_thr": a, "departure": b, "event_days": int(((t >= a) & (t - n >= b)).sum() + (t >= 45).sum() - ((t >= a) & (t - n >= b) & (t >= 45)).sum())}
            for a, b in [(40, 4.5), (40, 3.0), (38, 3.0), (38, 4.5)]]
    return pd.DataFrame(rows)


# ----------------------------------------------------------------------------- cyclone
def _haversine(lat1, lon1, lat2, lon2):
    r = 6371.0; p1, p2 = np.radians(lat1), np.radians(lat2)
    a = np.sin((p2 - p1) / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(np.radians(lon2 - lon1) / 2) ** 2
    return 2 * r * np.arcsin(np.sqrt(np.clip(a, 0, 1)))


def build_cyclone_dataset(ib: pd.DataFrame, wind_thr=34.0, horizon_h=24, min_season=1990, source="NOAA IBTrACS v04r01 (NI, IMD winds)",
                          synthetic=False) -> Dataset:
    df = ib[ib["SEASON"] >= min_season].copy()
    if "TRACK_TYPE" in df:
        df = df[df["TRACK_TYPE"].astype(str).str.contains("main", case=False, na=True)]
    df = df[df["ISO_TIME"].dt.hour % 6 == 0]
    steps = horizon_h // 6; out = []
    for sid, g in df.groupby("SID", sort=False):
        g = g.sort_values("ISO_TIME").drop_duplicates("ISO_TIME").set_index("ISO_TIME")
        if len(g) < 6:
            continue
        g = g.reindex(pd.date_range(g.index.min(), g.index.max(), freq="6h"))
        for c in ("LAT", "LON", "WMO_WIND", "WMO_PRES", "DIST2LAND"):
            g[c] = pd.to_numeric(g[c], errors="coerce").interpolate(limit=2)
        w, pr, lat, lon = g["WMO_WIND"], g["WMO_PRES"], g["LAT"], g["LON"]
        fut = w[::-1].rolling(steps, min_periods=1).max()[::-1].shift(-1)
        f = pd.DataFrame({"sid": sid, "season": int(g["SEASON"].dropna().iloc[0]) if g["SEASON"].notna().any() else np.nan,
                          "lat": lat, "lon": lon, "wind": w, "pres": pr, "pres_deficit": 1010 - pr,
                          "d_wind_6h": w.diff(1), "d_wind_12h": w.diff(2), "d_wind_24h": w.diff(4), "d_pres_24h": pr.diff(4),
                          "dist2land_km": g["DIST2LAND"], "age_h": np.arange(len(g)) * 6.0, "fut": fut})
        dist = _haversine(lat.shift(2), lon.shift(2), lat, lon); f["speed_kmh"] = dist / 12.0
        brg = np.arctan2(lon - lon.shift(2), lat - lat.shift(2)); f["heading_sin"], f["heading_cos"] = np.sin(brg), np.cos(brg)
        f["month_sin"] = np.sin(2 * np.pi * g.index.month / 12); f["month_cos"] = np.cos(2 * np.pi * g.index.month / 12)
        f["month"] = g.index.month; f["issue"] = g.index
        out.append(f[(w < wind_thr) & w.notna() & fut.notna()])
    if not out:
        raise RuntimeError("No usable cyclone fixes after filtering.")
    a = pd.concat(out, ignore_index=True).dropna(subset=["season", "lat", "lon"])
    y = (a["fut"] >= wind_thr).astype(int).values
    feats = ["lat", "lon", "wind", "pres", "pres_deficit", "d_wind_6h", "d_wind_12h", "d_wind_24h", "d_pres_24h", "dist2land_km",
             "age_h", "speed_kmh", "heading_sin", "heading_cos", "month_sin", "month_cos"]
    ld = (f"Event = a North-Indian-Ocean tropical system currently BELOW {wind_thr:.0f} kt (IMD 3-min wind) reaches >= {wind_thr:.0f} kt "
          f"(Cyclonic Storm) within the next {horizon_h} h. Fixes already at cyclone strength are excluded (trivial persistence). "
          "Track-only features (no SST/shear), so skill is limited to a SHIFOR-style statistical baseline; it does NOT forecast landfall or Hyderabad impact.")
    return Dataset(hazard="cyclone", X=a[feats].reset_index(drop=True), y=y, issue_dates=pd.DatetimeIndex(a["issue"]),
                   split_year=a["season"].astype(int).values, clim_key=a["month"].astype(int).values, n_clim_keys=12, clim_window=0,
                   persistence=a["wind"].values, purge=np.zeros(len(a), bool), block=a["sid"].values, label_definition=ld,
                   data_source=source, aux={"wind_thr_kt": wind_thr, "horizon_h": horizon_h}, synthetic=synthetic)
