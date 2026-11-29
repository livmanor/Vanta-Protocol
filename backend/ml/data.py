"""Real-data loaders (Open-Meteo ERA5 archive, NOAA IBTrACS) + a clearly-labelled synthetic generator.

The synthetic generator exists ONLY to smoke-test the pipeline offline. Anything trained on it is
flagged ``synthetic=True`` and the loader refuses to serve it.
"""
from __future__ import annotations

import time
from datetime import date
from pathlib import Path

import httpx
import numpy as np
import pandas as pd

# Grid cell used to train the heavy-rain and heat models. Live scoring must use this
# cell, not settings.DEFAULT_LAT (a different Open-Meteo point).
HYDERABAD_LAT = 17.385
HYDERABAD_LON = 78.4867

OM_ARCHIVE = "https://archive-api.open-meteo.com/v1/archive"
IBTRACS_NI_URL = ("https://www.ncei.noaa.gov/data/international-best-track-archive-for-climate-stewardship-ibtracs/"
                  "v04r01/access/csv/ibtracs.NI.list.v04r01.csv")

DAILY = {
    "temperature_2m_max": "tmax", "temperature_2m_min": "tmin", "apparent_temperature_max": "app_tmax",
    "precipitation_sum": "precip", "precipitation_hours": "precip_hours", "wind_speed_10m_max": "wind_max",
    "wind_gusts_10m_max": "gust_max", "wind_direction_10m_dominant": "wind_dir",
    "shortwave_radiation_sum": "swrad", "et0_fao_evapotranspiration": "et0",
}
HOURLY = ["temperature_2m", "relative_humidity_2m", "dew_point_2m", "surface_pressure",
          "pressure_msl", "cloud_cover", "soil_moisture_0_to_7cm"]
OPTIONAL_HOURLY = {"soil_moisture_0_to_7cm"}


def _get(client: httpx.Client, url: str, params: dict, retries: int = 6) -> dict:
    last = None
    for a in range(retries):
        try:
            r = client.get(url, params=params)
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(min(60, 5 * 2 ** a)); last = RuntimeError(f"HTTP {r.status_code}"); continue
            r.raise_for_status()
            j = r.json()
            return j[0] if isinstance(j, list) else j
        except httpx.HTTPStatusError:
            raise
        except Exception as exc:                      # network hiccup
            last = exc; time.sleep(2 ** a)
    raise RuntimeError(f"Open-Meteo request failed after {retries} tries: {last}")


def _wet_bulb_stull(t, rh):
    """Stull (2011) wet-bulb approximation, valid for RH 5–99 %, T -20..50 °C."""
    rh = np.clip(rh, 5, 99)
    return (t * np.arctan(0.151977 * np.sqrt(rh + 8.313659)) + np.arctan(t + rh) - np.arctan(rh - 1.676331)
            + 0.00391838 * rh ** 1.5 * np.arctan(0.023101 * rh) - 4.686035)


def fetch_daily_weather(lat: float, lon: float, start: str, end: str, cache_dir: Path, refresh: bool = False,
                        chunk_years: int = 3) -> pd.DataFrame:
    """ERA5 reanalysis daily table for one grid cell. Cached on disk (CSV)."""
    cache_dir = Path(cache_dir); cache_dir.mkdir(parents=True, exist_ok=True)
    cache = cache_dir / f"om_{lat:.3f}_{lon:.3f}_{start}_{end}.csv"
    if cache.exists() and not refresh:
        return pd.read_csv(cache, index_col=0, parse_dates=True)
    s, e = pd.Timestamp(start), pd.Timestamp(end)
    parts = []
    with httpx.Client(timeout=120.0, follow_redirects=True) as c:
        cur = s
        while cur <= e:
            nxt = min(e, cur + pd.DateOffset(years=chunk_years) - pd.Timedelta(days=1))
            base = {"latitude": lat, "longitude": lon, "start_date": cur.date().isoformat(),
                    "end_date": nxt.date().isoformat(), "timezone": "Asia/Kolkata"}
            print(f"   Open-Meteo {base['start_date']} -> {base['end_date']}")
            dj = _get(c, OM_ARCHIVE, {**base, "daily": ",".join(DAILY)})
            d = pd.DataFrame(dj["daily"]).rename(columns={"time": "date", **DAILY})
            d["date"] = pd.to_datetime(d["date"]); d = d.set_index("date")
            hv = list(HOURLY)
            while True:
                try:
                    hj = _get(c, OM_ARCHIVE, {**base, "hourly": ",".join(hv)}); break
                except httpx.HTTPStatusError as exc:
                    drop = [v for v in hv if v in OPTIONAL_HOURLY]
                    if exc.response.status_code == 400 and drop:
                        hv.remove(drop[0]); continue
                    raise
            h = pd.DataFrame(hj["hourly"]); h["time"] = pd.to_datetime(h["time"]); h = h.set_index("time")
            h["wb"] = _wet_bulb_stull(h["temperature_2m"], h["relative_humidity_2m"])
            g = h.resample("D")
            d["rh_mean"] = g["relative_humidity_2m"].mean(); d["dew_mean"] = g["dew_point_2m"].mean()
            d["psfc_mean"] = g["surface_pressure"].mean(); d["pmsl_mean"] = g["pressure_msl"].mean()
            d["cloud_mean"] = g["cloud_cover"].mean(); d["wetbulb_max"] = g["wb"].max()
            d["soil_moist"] = g["soil_moisture_0_to_7cm"].mean() if "soil_moisture_0_to_7cm" in h else np.nan
            parts.append(d); cur = nxt + pd.Timedelta(days=1); time.sleep(0.6)
    out = pd.concat(parts).sort_index(); out = out[~out.index.duplicated()]
    out = out.dropna(subset=["tmax", "precip"])
    out.to_csv(cache)
    return out


def fetch_ibtracs_ni(cache_dir: Path, refresh: bool = False) -> pd.DataFrame:
    cache_dir = Path(cache_dir); cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / "ibtracs.NI.list.v04r01.csv"
    if refresh or not path.exists():
        print(f"   downloading IBTrACS NI -> {path}")
        with httpx.stream("GET", IBTRACS_NI_URL, timeout=300.0, follow_redirects=True) as r:
            r.raise_for_status()
            with open(path, "wb") as f:
                for chunk in r.iter_bytes():
                    f.write(chunk)
    want = {"SID", "SEASON", "NATURE", "ISO_TIME", "LAT", "LON", "WMO_WIND", "WMO_PRES", "STORM_SPEED",
            "STORM_DIR", "DIST2LAND", "TRACK_TYPE"}
    df = pd.read_csv(path, skiprows=[1], usecols=lambda c: c in want, na_values=[" ", ""], low_memory=False)
    df["ISO_TIME"] = pd.to_datetime(df["ISO_TIME"], errors="coerce")
    for c in ["SEASON", "LAT", "LON", "WMO_WIND", "WMO_PRES", "STORM_SPEED", "STORM_DIR", "DIST2LAND"]:
        if c in df:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return df.dropna(subset=["ISO_TIME", "LAT", "LON"])


# ----------------------------------------------------------------------------- SYNTHETIC (smoke tests only)
def synthetic_weather(start="2000-01-01", end="2023-12-31", seed=0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.date_range(start, end, freq="D"); n = len(idx); doy = idx.day_of_year.values
    monsoon = np.exp(-((doy - 215) / 45.0) ** 2)
    z = np.zeros(n)
    for i in range(1, n):
        z[i] = 0.8 * z[i - 1] + rng.normal()
    pmsl = 1009 - 3 * monsoon + 0.9 * z
    wet = rng.random(n) < np.clip(0.03 + 0.5 * monsoon + 0.12 * np.tanh(z), 0, 0.9)
    amt = rng.gamma(0.7, 11 * (0.4 + monsoon), n) * wet
    amt[(rng.random(n) < 0.06 * monsoon) & wet] *= 3.5
    tmax = 33 + 5 * np.cos(2 * np.pi * (doy - 130) / 365) + rng.normal(0, 1.4, n)
    for s_ in rng.choice(np.where((doy > 95) & (doy < 165))[0], size=n // 365 * 3):
        tmax[s_:s_ + rng.integers(3, 7)] += rng.uniform(4, 7)
    tmax -= 0.06 * amt.clip(0, 40)
    rh = np.clip(50 + 30 * monsoon - 1.4 * (tmax - 33) + 15 * wet + rng.normal(0, 6, n), 10, 100)
    dew = tmax - (100 - rh) / 5
    nxt_heavy = np.r_[amt[1:] >= 15.6, False]
    pmsl = pmsl - 2.2 * nxt_heavy; rh = np.clip(rh + 6 * nxt_heavy, 10, 100)
    d = pd.DataFrame({
        "tmax": tmax, "tmin": tmax - 9 + rng.normal(0, 1, n), "app_tmax": tmax + 0.1 * rh / 10, "precip": amt,
        "precip_hours": (amt > 0) * rng.integers(1, 12, n), "wind_max": 12 + 6 * monsoon + rng.gamma(2, 2, n),
        "gust_max": 25 + 8 * monsoon + rng.gamma(2, 3, n), "wind_dir": rng.uniform(0, 360, n),
        "swrad": 22 - 8 * monsoon + rng.normal(0, 2, n), "et0": 5 - 2 * monsoon + rng.normal(0, .5, n),
        "rh_mean": rh, "dew_mean": dew, "psfc_mean": pmsl - 80, "pmsl_mean": pmsl,
        "cloud_mean": np.clip(30 + 50 * monsoon + 20 * wet + rng.normal(0, 10, n), 0, 100),
        "wetbulb_max": dew + 1 + rng.normal(0, .3, n), "soil_moist": 0.15 + 0.2 * monsoon + rng.normal(0, .02, n),
    }, index=idx)
    d.index.name = "date"
    return d


def synthetic_ibtracs(first=1990, last=2023, seed=1) -> pd.DataFrame:
    rng = np.random.default_rng(seed); rows = []; sid = 0
    for season in range(first, last + 1):
        for _ in range(rng.integers(6, 11)):
            sid += 1
            t0 = pd.Timestamp(season, int(rng.choice([4, 5, 6, 9, 10, 11, 12], p=[.07, .1, .08, .1, .3, .3, .05])), int(rng.integers(1, 27)))
            lat, lon = rng.uniform(8, 16), rng.uniform(68, 92); w = rng.uniform(17, 28); pr = 1000 - 0.5 * (w - 20)
            drive = rng.normal(0.3 + (0.6 if lat < 14 else -0.3), 1.0)
            for k in range(int(rng.integers(8, 36))):
                rows.append((f"S{sid}", season, t0 + pd.Timedelta(hours=6 * k), lat, lon, w, pr, 10 + rng.normal(0, 3), 300 + rng.normal(0, 30), max(0, 400 - 30 * k)))
                w = float(np.clip(w + drive * 3 + rng.normal(0, 3) - (0.05 * (w - 60) if w > 60 else 0), 15, 120)); drive = 0.85 * drive + rng.normal(0, 0.5)
                pr = 1010 - 0.55 * (w - 15) + rng.normal(0, 1)
                lat += rng.normal(0.12, 0.15); lon += rng.normal(-0.05, 0.15)
    return pd.DataFrame(rows, columns=["SID", "SEASON", "ISO_TIME", "LAT", "LON", "WMO_WIND", "WMO_PRES", "STORM_SPEED", "STORM_DIR", "DIST2LAND"])
