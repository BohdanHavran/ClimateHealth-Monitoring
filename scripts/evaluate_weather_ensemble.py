"""Compare a seed ensemble of weather MLPs, and its blend with Ridge, against the single v2 MLP.

Usage: .venv/Scripts/python.exe scripts/evaluate_weather_ensemble.py
Needs the cached archive from train_weather_forecast.py. Writes experiments/weather_ensemble_metrics.json,
the served ensemble models/weather_mlp_v3.npz and the 2023 selection ensemble used to calibrate HRI intervals.

Protocol, fixed before the test period is looked at:
1. Selection: the five v2 seeds are trained on 2015-2022 with early stopping on 2023.
   "ensemble" is the mean of their predicted changes, then clipped to physical bounds. "blend" is w * ensemble + (1 - w) * Ridge,
   with w from 0, 0.1, ..., 1 chosen per variable by validation (2023) MAE.
2. Final: every seed is refit on 2015-2023 with its own epoch count, Ridge with the v2 alpha,
   and the candidates are scored once on the test period (2024 onwards).
"""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from sklearn.linear_model import Ridge

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import evaluate_hri_forecast as hri_script  # noqa: E402
import train_weather_forecast as t  # noqa: E402
from ml_pipeline.weather_forecast import (  # noqa: E402
    MODEL_PATH,
    VARIABLES,
    WeatherModel,
    clip_physical,
    predict_change,
)

MODEL_VERSION = "weather-mlp-v3"
REPORT = ROOT / "experiments" / "weather_ensemble_metrics.json"
SELECTION_PATH = ROOT / "experiments" / "weather_mlp_v3_selection.npz"
WEIGHTS = np.round(np.linspace(0, 1, 11), 1)


def blend_weights(ensemble, ridge, truth):
    """Per-variable w minimizing validation MAE of w * ensemble + (1 - w) * ridge."""
    errors = [np.abs(w * ensemble + (1 - w) * ridge - truth).mean(0) for w in WEIGHTS]
    return WEIGHTS[np.argmin(errors, axis=0)]


def main():
    cities = {name: t.load_city(t.download(name, *coords)) for name, coords in t.CITIES.items()}
    x, y, last, targets, names = t.build_examples(cities)
    train = np.array([d <= t.TRAIN_END for d in targets])
    valid = np.array([t.TRAIN_END < d <= t.VALID_END for d in targets])
    test = np.array([d > t.VALID_END for d in targets])
    fit, change = train | valid, y - last

    def scaled(mask):
        scaling = {
            "x_mean": x[mask].mean(0),
            "x_scale": x[mask].std(0),
            "y_mean": change[mask].mean(0),
            "y_scale": change[mask].std(0),
        }
        xs = (x - scaling["x_mean"]) / scaling["x_scale"]
        return xs, (change - scaling["y_mean"]) / scaling["y_scale"], scaling

    def restore(z):
        return clip_physical(last + z * scaling["y_scale"] + scaling["y_mean"])

    def pack(models):
        """Ensemble weights in the format predict_change reads (no pickle)."""
        weights = scaling | {
            "members": np.array(len(models)),
            "layers": np.array(len(models[0].coefs_)),
        }
        for m, model in enumerate(models):
            for i, (w_, b_) in enumerate(zip(model.coefs_, model.intercepts_)):
                weights[f"m{m}_w{i}"], weights[f"m{m}_b{i}"] = w_, b_
        # Serving clips the mean change, so evaluation does the same.
        assert np.allclose(
            clip_physical(last + predict_change(weights, x)),
            restore(np.mean([model.predict(xs) for model in models], axis=0)),
        )
        return weights

    # Stage 1: selection on 2023 with models fitted on 2015-2022 only.
    xs, ys, scaling = scaled(train)
    runs = []
    for seed in t.SEEDS:
        model, loss, curve = t.train_mlp(seed, xs[train], ys[train], xs[valid], ys[valid])
        epoch = 1 + int(np.argmin([c[1] for c in curve]))
        runs.append({"seed": seed, "epochs": epoch, "valid_mse": loss, "model": model})
        runs[-1]["valid"] = restore(model.predict(xs))
        print(f"  seed {seed}: best epoch {epoch}, valid mse {loss:.4f}", flush=True)
    selection = pack([r["model"] for r in runs])
    np.savez(SELECTION_PATH, **selection)
    alpha = json.loads(t.REPORT.read_text(encoding="utf-8"))["ridge_alpha"]
    ridge_valid = restore(Ridge(alpha=alpha).fit(xs[train], ys[train]).predict(xs))
    ensemble_valid = clip_physical(last + predict_change(selection, x))
    w = blend_weights(ensemble_valid[valid], ridge_valid[valid], y[valid])
    single = min(runs, key=lambda r: r["valid_mse"])  # the v2 choice
    print(f"blend weights on 2023: {dict(zip(VARIABLES, w.tolist()))}", flush=True)
    validation = {
        "mlp_single": t.metrics(y[valid], single["valid"][valid]),
        "mlp_ensemble": t.metrics(y[valid], ensemble_valid[valid]),
        "ridge": t.metrics(y[valid], ridge_valid[valid]),
        "blend": t.metrics(y[valid], (w * ensemble_valid + (1 - w) * ridge_valid)[valid]),
    }

    # Stage 2: refit on 2015-2023, score once on the test period.
    xs, ys, scaling = scaled(fit)
    models = {r["seed"]: t.fit_epochs(r["seed"], xs[fit], ys[fit], r["epochs"]) for r in runs}
    members = {seed: restore(model.predict(xs)) for seed, model in models.items()}
    final = pack(list(models.values()))
    ensemble = clip_physical(last + predict_change(final, x))
    ridge = restore(Ridge(alpha=alpha).fit(xs[fit], ys[fit]).predict(xs))
    predictions = {
        "persistence": last,
        "ridge": ridge,
        "mlp_single": members[single["seed"]],
        "mlp_ensemble": ensemble,
        "blend": w * ensemble + (1 - w) * ridge,
    }
    errors = {k: v[test] - y[test] for k, v in predictions.items()}
    pairs = [
        ("mlp_ensemble", "mlp_single"),
        ("mlp_ensemble", "ridge"),
        ("mlp_ensemble", "persistence"),
        ("blend", "mlp_single"),
        ("blend", "ridge"),
        ("blend", "mlp_ensemble"),
    ]
    truth_hri = hri_script.hri(y[test])
    report = {
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "protocol": __doc__.split("looked at:\n")[1].strip(),
        "split_examples": {
            "train": int(train.sum()),
            "valid": int(valid.sum()),
            "test": int(test.sum()),
        },
        "test_period": [min(targets[test]).isoformat(), max(targets[test]).isoformat()],
        "seeds": [
            {"seed": r["seed"], "epochs": r["epochs"], "valid_mse": round(float(r["valid_mse"]), 4)}
            for r in runs
        ],
        "single_seed": single["seed"],
        "ridge_alpha": alpha,
        "blend_weight_on_ensemble": dict(zip(VARIABLES, w.tolist())),
        "validation": validation,
        "test": {k: t.metrics(y[test], v[test]) for k, v in predictions.items()},
        "test_member_mae": {str(s): t.metrics(y[test], p[test]) for s, p in members.items()},
        "test_hri_mae": {
            k: round(float(np.abs(hri_script.hri(v[test]) - truth_hri).mean()), 5)
            for k, v in predictions.items()
        },
        "test_mae_difference": {
            f"{a}_minus_{b}": t.block_bootstrap(targets[test], errors[a], errors[b])
            for a, b in pairs
        },
    }
    # The single model must reproduce the published v2 test MAE (same data, seed and epochs).
    published = json.loads(t.REPORT.read_text(encoding="utf-8"))["test"]["mlp"]
    assert report["test"]["mlp_single"] == published, (report["test"]["mlp_single"], published)
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    info = {
        "model_version": MODEL_VERSION,
        "members": [r["seed"] for r in runs],
        "test_mae": {
            "mlp": {k: v["mae"] for k, v in report["test"]["mlp_ensemble"].items()},
            "persistence": {k: v["mae"] for k, v in report["test"]["persistence"].items()},
        },
    }
    np.savez(MODEL_PATH, info=np.array(json.dumps(info)), **final)
    assert WeatherModel().info == info
    for key in ("test", "test_hri_mae", "test_mae_difference"):
        print(key, json.dumps(report[key], ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
