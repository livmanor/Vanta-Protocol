"""Train + honestly evaluate Vanta hazard models: heavy rain, heat wave, cyclone intensification.

    python scripts/train_hazard_models.py --hazard all
    python scripts/train_hazard_models.py --hazard rain --heavy-mm 64.5 --lead 1
    python scripts/train_hazard_models.py --hazard heat                 # ERA5 heat-stress, not an IMD declaration
    python scripts/train_hazard_models.py --hazard heat --heat-definition imd
    python scripts/train_hazard_models.py --hazard all --synthetic      # offline pipeline smoke test ONLY

Outputs per hazard in models/<heavy_rain|heatwave|cyclone>/ :
    model.joblib  metrics.json  report.md  evaluation.png  threshold_table.csv  test_predictions.csv
Exit code: 0 all gates passed, 2 at least one gate failed (not saved unless --force-save), 1 error.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from backend.ml import data as D  # noqa: E402
from backend.ml import hazards as H  # noqa: E402
from backend.ml.core import InsufficientEvents, run_hazard, split_year_sets  # noqa: E402

NAMES = {"rain": ("heavy_rain", "Heavy-rain (next-day)"), "heat": ("heatwave", "Heat-wave (next-day)"),
         "cyclone": ("cyclone", "Cyclone intensification (24 h)")}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--hazard", choices=["rain", "heat", "cyclone", "all"], default="all")
    ap.add_argument("--lat", type=float, default=D.HYDERABAD_LAT); ap.add_argument("--lon", type=float, default=D.HYDERABAD_LON)
    ap.add_argument("--start", default="1995-01-01"); ap.add_argument("--end", default=None, help="default: today-7d")
    ap.add_argument("--lead", type=int, default=1, help="forecast lead in days (rain/heat)")
    ap.add_argument("--heavy-mm", type=float, default=H.RAIN_MM_DEFAULT)
    ap.add_argument("--heat-definition", choices=["imd", "era5-stress"], default="era5-stress",
                    help="imd = station plains rule (usually too rare on ERA5). era5-stress = Tmax>=35C and >=3C above the training normal.")
    ap.add_argument("--heat-tmax", type=float, default=None)
    ap.add_argument("--heat-departure", type=float, default=None)
    ap.add_argument("--cyclone-min-season", type=int, default=1990)
    ap.add_argument("--val-years", type=int, default=3); ap.add_argument("--test-years", type=int, default=3)
    ap.add_argument("--cyclone-val-seasons", type=int, default=5); ap.add_argument("--cyclone-test-seasons", type=int, default=5)
    ap.add_argument("--beta", type=float, default=2.0, help="F-beta used to pick the alert threshold (2 = favour recall)")
    ap.add_argument("--n-boot", type=int, default=1000); ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", default=str(ROOT / "models")); ap.add_argument("--cache", default=str(ROOT / "data" / "ml_cache"))
    ap.add_argument("--refresh", action="store_true", help="re-download source data")
    ap.add_argument("--force-save", action="store_true", help="save even if the quality gate fails (flagged in metadata)")
    ap.add_argument("--synthetic", action="store_true", help="SYNTHETIC offline smoke test; output goes to models/_synthetic_smoke")
    a = ap.parse_args(argv)

    end = a.end or (pd.Timestamp.today().normalize() - pd.Timedelta(days=7)).date().isoformat()
    out_root = Path(a.out) / ("_synthetic_smoke" if a.synthetic else "")
    todo = ["rain", "heat", "cyclone"] if a.hazard == "all" else [a.hazard]
    if a.synthetic:
        print("\n" + "!" * 72 + "\n  SYNTHETIC DATA MODE — results prove the code runs, NOT real skill.\n" + "!" * 72)
    results, rc = {}, 0
    daily = None
    for hz in todo:
        folder, title = NAMES[hz]
        print("\n" + "=" * 72 + f"\n{title}\n" + "=" * 72)
        try:
            if hz in ("rain", "heat"):
                if daily is None:
                    print("Loading daily weather …")
                    daily = (D.synthetic_weather() if a.synthetic else D.fetch_daily_weather(a.lat, a.lon, a.start, end, Path(a.cache), a.refresh)).asfreq("D")
                    print(f"   {len(daily)} days {daily.index[0].date()} -> {daily.index[-1].date()}")
                src = "SYNTHETIC" if a.synthetic else "Open-Meteo ERA5 archive"
                if hz == "rain":
                    ds = H.build_rain_dataset(daily, a.lead, a.heavy_mm, src, a.synthetic)
                else:
                    tr_y, _, _ = split_year_sets(daily.index.year, a.val_years, a.test_years)
                    normals = H.doy_normals(daily["tmax"], tr_y)
                    print("   heat event-days under alternative definitions (whole history):\n" + H.heat_label_prevalence(daily, normals).to_string(index=False))
                    if a.heat_definition == "imd":
                        tmax_thr = H.HEAT_TMAX if a.heat_tmax is None else a.heat_tmax
                        depart = H.HEAT_DEPART if a.heat_departure is None else a.heat_departure
                        print("   definition: IMD plains (Tmax>=40C and departure>=4.5C, or Tmax>=45C). Often too rare on this ERA5 cell to evaluate.")
                    else:
                        tmax_thr = 35.0 if a.heat_tmax is None else a.heat_tmax
                        depart = 3.0 if a.heat_departure is None else a.heat_departure
                        print("   definition: ERA5 heat-stress (NOT an IMD declaration).")
                        print(f"   label: grid Tmax>={tmax_thr:g}C and >={depart:g}C above the training-year day-of-year normal.")
                        print("   Why: IMD 40C/4.5C has 18 days in 1995-2020 and 0 in 2021-2026 on this cell, so it cannot be tested.")
                    ds = H.build_heat_dataset(daily, normals, a.lead, tmax_thr, depart, source=src, synthetic=a.synthetic)
                vy, ty = a.val_years, a.test_years
            else:
                ib = D.synthetic_ibtracs() if a.synthetic else D.fetch_ibtracs_ni(Path(a.cache), a.refresh)
                ds = H.build_cyclone_dataset(ib, min_season=a.cyclone_min_season, source="SYNTHETIC" if a.synthetic else "NOAA IBTrACS v04r01 (NI)", synthetic=a.synthetic)
                vy, ty = a.cyclone_val_seasons, a.cyclone_test_seasons
            m = run_hazard(ds, title, out_root / folder, val_years=vy, test_years=ty, beta=a.beta, seed=a.seed,
                           n_boot=a.n_boot, force_save=a.force_save)
            results[hz] = m
            if not m["gate"]["passed"]:
                rc = max(rc, 2)
        except InsufficientEvents as exc:
            print(f"\nSTOPPED: {exc}"); rc = max(rc, 2)
        except Exception as exc:  # noqa: BLE001
            print(f"\nERROR in {hz}: {type(exc).__name__}: {exc}"); rc = 1

    if results:
        L = ["# Vanta hazard model summary", "", "**SYNTHETIC SMOKE TEST — not real performance**" if a.synthetic else "",
             "| Hazard | Model | Test events | ROC-AUC | PR-AUC | Brier skill | Precision | Recall | F1 | Accuracy | Gate |", "|" + "---|" * 11]
        for hz, m in results.items():
            p, t = m["test"]["probabilistic"], m["test"]["at_threshold"]
            L.append(f"| {hz} | {m['selected_model']} | {p['positives']}/{p['n']} | {p['roc_auc']} | {p['pr_auc']} | {p['brier_skill_score_vs_climatology']} | "
                     f"{t['precision']} | {t['recall_POD']} | {t['f1']} | {t['accuracy']} | {'PASS' if m['gate']['passed'] else 'FAIL'} |")
        out_root.mkdir(parents=True, exist_ok=True)
        (out_root / "SUMMARY.md").write_text("\n".join(L), encoding="utf-8")
        print("\n" + "\n".join(L))
    return rc


if __name__ == "__main__":
    sys.exit(main())
