"""Train and evaluate the 7-day weather MLP ensemble and calibrate its HRI intervals.

Usage: .venv/Scripts/python.exe scripts/train_weather_week.py
Needs the cached archive from train_weather_forecast.py. Writes only the week files; the served
next-day model, its calibration and its reports are read, never rewritten.

Protocol, the same as v3, fixed before the test period is looked at:
1. Day h (1..7) is h + 1 days after the last of the 7 input days. An example is in train or
   validation when its latest target is in that period, and in test when its earliest target is
   after 2023, so no target crosses a period boundary.
2. Selection: five seeds on 2015-2022, early stopping on 2023.
3. Final: every seed is refit on 2015-2023 with its own epoch count and scored once on the test.
4. Intervals: split conformal per day and season, 2023 residuals of the selection ensemble.

Day 1 is served by the v3 next-day model; this ensemble's day 1 is reported for comparison only.
"""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import evaluate_hri_forecast as hri_script  # noqa: E402
import train_weather_forecast as t  # noqa: E402
from climate_health.hri_interval import SEASONS, conformal_quantile, season_of  # noqa: E402
from ml_pipeline.weather_forecast import (  # noqa: E402
    DAYS,
    HORIZON,
    MODEL_PATH,
    VARIABLES,
    WEEK_MODEL_PATH,
    WINDOW,
    WeekModel,
    clip_physical,
    feature_vector,
    predict_change,
)

MODEL_VERSION = "weather-mlp-week-v1"
REPORT = ROOT / "experiments" / "weather_week_v1_metrics.json"
SELECTION_PATH = ROOT / "experiments" / "weather_mlp_week_v1_selection.npz"
INTERVAL = ROOT / "climate_health" / "hri_interval_week_v1.json"
LEVEL = hri_script.LEVEL


def build_examples(cities):
    x, y, last, targets, names = [], [], [], [], []
    for name, (days, values) in cities.items():
        lat, lon = t.CITIES[name]
        for end in range(WINDOW - 1, len(days) - HORIZON - DAYS + 1):
            window = values[end - WINDOW + 1 : end + 1]
            first = end + HORIZON
            target = values[first : first + DAYS]
            if np.isnan(window).any() or np.isnan(target).any():
                continue  # no imputation
            x.append(feature_vector(window, days[first], lat, lon))
            y.append(target)
            last.append(window[-1])
            targets.append(days[first])
            names.append(name)
    return (np.array(x), np.array(y), np.array(last), np.array(targets), np.array(names))


def pack(models, scaling):
    """Ensemble weights in the format predict_change reads (no pickle)."""
    weights = scaling | {
        "members": np.array(len(models)),
        "layers": np.array(len(models[0].coefs_)),
    }
    for m, model in enumerate(models):
        for i, (w, b) in enumerate(zip(model.coefs_, model.intercepts_)):
            weights[f"m{m}_w{i}"], weights[f"m{m}_b{i}"] = w, b
    return weights


def main():
    paths = {name: t.download(name, *coords) for name, coords in t.CITIES.items()}
    cities = {name: t.load_city(path) for name, path in paths.items()}
    x, y, last, first, names = build_examples(cities)
    latest = first + timedelta(days=DAYS - 1)
    train = latest <= t.TRAIN_END
    valid = (first > t.TRAIN_END) & (latest <= t.VALID_END)
    test = first > t.VALID_END
    fit = latest <= t.VALID_END
    change = (y - last[:, None, :]).reshape(len(x), -1)
    print(f"examples: train={train.sum()} valid={valid.sum()} test={test.sum()}", flush=True)

    def scaled(mask):
        scaling = {
            "x_mean": x[mask].mean(0),
            "x_scale": x[mask].std(0),
            "y_mean": change[mask].mean(0),
            "y_scale": change[mask].std(0),
        }
        xs = (x - scaling["x_mean"]) / scaling["x_scale"]
        return xs, (change - scaling["y_mean"]) / scaling["y_scale"], scaling

    def forecast(weights):
        """(examples, DAYS, variables), exactly as served."""
        return clip_physical(last[:, None, :] + predict_change(weights, x).reshape(y.shape))

    xs, ys, scaling = scaled(train)
    runs = []
    for seed in t.SEEDS:
        model, loss, curve = t.train_mlp(seed, xs[train], ys[train], xs[valid], ys[valid])
        epoch = 1 + int(np.argmin([c[1] for c in curve]))
        runs.append({"seed": seed, "epochs": epoch, "valid_mse": float(loss), "model": model})
        print(f"  seed {seed}: best epoch {epoch}, valid mse {loss:.4f}", flush=True)
    selection = pack([r["model"] for r in runs], scaling)
    np.savez(SELECTION_PATH, **selection)

    xs, ys, scaling = scaled(fit)
    models = [t.fit_epochs(r["seed"], xs[fit], ys[fit], r["epochs"]) for r in runs]
    final = pack(models, scaling)
    mlp = forecast(final)
    # The numpy forward pass must reproduce the library models.
    library = np.mean([model.predict(xs[test]) for model in models], axis=0)
    library = (library * scaling["y_scale"] + scaling["y_mean"]).reshape(y[test].shape)
    assert np.allclose(mlp[test], clip_physical(last[test][:, None, :] + library))

    calibration = forecast(selection)
    with np.load(MODEL_PATH, allow_pickle=False) as data:
        v3 = {key: data[key] for key in data.files if key != "info"}
    # The served next-day model on the same inputs and the same test days as day 1.
    v3_day1 = clip_physical(last + predict_change(v3, x))

    persistence_hri = hri_script.hri(last[test])
    days_report, quantiles, coverage = [], {}, {}
    for d in range(DAYS):
        dates = first + timedelta(days=d)
        season = np.array([season_of(day) for day in dates])
        climate = t.climatology(cities, dates, names, until=t.VALID_END)
        predictions = {"mlp": mlp[:, d], "persistence": last, "climatology": climate}
        errors = {k: v[test] - y[test, d] for k, v in predictions.items()}
        truth_hri = hri_script.hri(y[test, d])
        forecasts_hri = {
            "mlp": hri_script.hri(mlp[test, d]),
            "persistence": persistence_hri,
            "climatology": hri_script.hri(climate[test]),
        }
        residual = np.abs(hri_script.hri(y[valid, d]) - hri_script.hri(calibration[valid, d]))
        q = {s: conformal_quantile(residual[season[valid] == s], LEVEL) for s in SEASONS}
        half = np.array([q[s] for s in season[test]])
        low = np.clip(forecasts_hri["mlp"] - half, 0, 1)
        high = np.clip(forecasts_hri["mlp"] + half, 0, 1)
        covered = (truth_hri >= low - 1e-12) & (truth_hri <= high + 1e-12)
        key = str(d + 1)
        quantiles[key] = {s: round(v, 5) for s, v in q.items()}
        coverage[key] = round(float(covered.mean()), 4)
        days_report.append(
            {
                "day": d + 1,
                "target_dates": [min(dates[test]).isoformat(), max(dates[test]).isoformat()],
                "weather": {k: t.metrics(y[test, d], v[test]) for k, v in predictions.items()},
                "mae_difference": {
                    f"mlp_minus_{k}": t.block_bootstrap(dates[test], errors["mlp"], errors[k])
                    for k in ("persistence", "climatology")
                },
                "hri": {k: hri_script.metrics(truth_hri, v) for k, v in forecasts_hri.items()},
                "interval": {
                    "quantiles": quantiles[key],
                    "coverage": coverage[key],
                    "mean_width": round(float((high - low).mean()), 4),
                    "coverage_by_season": {
                        s: round(float(covered[season[test] == s].mean()), 4) for s in SEASONS
                    },
                },
            }
        )
        print(f"  day {d + 1} scored", flush=True)

    report = {
        "model_version": MODEL_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "medical_prediction": False,
        "protocol": __doc__.split("looked at:\n")[1].strip(),
        "split_examples": {
            "train": int(train.sum()),
            "valid": int(valid.sum()),
            "test": int(test.sum()),
        },
        "inputs": int(x.shape[1]),
        "outputs": int(change.shape[1]),
        "hidden_layers": list(t.HIDDEN),
        "parameters_per_member": int(sum(w.size for w in models[0].coefs_ + models[0].intercepts_)),
        "seeds": [{k: r[k] for k in ("seed", "epochs", "valid_mse")} for r in runs],
        "days": days_report,
        "day1_next_day_model_v3": {
            "weather": t.metrics(y[test, 0], v3_day1[test]),
            "hri": hri_script.metrics(hri_script.hri(y[test, 0]), hri_script.hri(v3_day1[test])),
            "week_minus_v3": t.block_bootstrap(
                first[test], mlp[test, 0] - y[test, 0], v3_day1[test] - y[test, 0]
            ),
        },
    }
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    info = {
        "model_version": MODEL_VERSION,
        "members": [r["seed"] for r in runs],
        "test_mae": [
            {
                method: {name: day["weather"][method][name]["mae"] for name in VARIABLES}
                for method in ("mlp", "persistence", "climatology")
            }
            for day in days_report
        ],
    }
    np.savez(WEEK_MODEL_PATH, info=np.array(json.dumps(info)), **final)
    model = WeekModel()
    assert model.info == info
    INTERVAL.write_text(
        json.dumps(
            {
                "model_version": model.version,
                "level": LEVEL,
                "calibration": "2023",
                "quantiles": quantiles,
                "test_coverage": coverage,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    for day in days_report:
        print(
            day["day"],
            {k: {n: v["mae"] for n, v in m.items()} for k, m in day["weather"].items()},
            {k: v["mae"] for k, v in day["hri"].items()},
            day["interval"]["coverage"],
            day["interval"]["mean_width"],
        )
    print("day1 v3", json.dumps(report["day1_next_day_model_v3"]))


if __name__ == "__main__":
    main()
