"""Compare a seed ensemble of weather MLPs, and its blend with Ridge, against the single v2 MLP.

Usage: .venv/Scripts/python.exe scripts/evaluate_weather_ensemble.py
Needs the cached archive from train_weather_forecast.py. Writes experiments/weather_ensemble_metrics.json.

Protocol, fixed before the test period is looked at:
1. Selection: the five v2 seeds are trained on 2015-2022 with early stopping on 2023.
   "ensemble" is the mean of their predictions. "blend" is w * ensemble + (1 - w) * Ridge,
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
from ml_pipeline.weather_forecast import VARIABLES, clip_physical  # noqa: E402

REPORT = ROOT / "experiments" / "weather_ensemble_metrics.json"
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
        x_mean, x_scale = x[mask].mean(0), x[mask].std(0)
        y_mean, y_scale = change[mask].mean(0), change[mask].std(0)
        return (x - x_mean) / x_scale, (change - y_mean) / y_scale, y_mean, y_scale

    # Stage 1: selection on 2023 with models fitted on 2015-2022 only.
    xs, ys, y_mean, y_scale = scaled(train)

    def restore(z):
        return clip_physical(last + z * y_scale + y_mean)

    runs = []
    for seed in t.SEEDS:
        model, loss, curve = t.train_mlp(seed, xs[train], ys[train], xs[valid], ys[valid])
        epoch = 1 + int(np.argmin([c[1] for c in curve]))
        runs.append(
            {"seed": seed, "epochs": epoch, "valid_mse": loss, "valid": restore(model.predict(xs))}
        )
        print(f"  seed {seed}: best epoch {epoch}, valid mse {loss:.4f}", flush=True)
    alpha = json.loads(t.REPORT.read_text(encoding="utf-8"))["ridge_alpha"]
    ridge_valid = restore(Ridge(alpha=alpha).fit(xs[train], ys[train]).predict(xs))
    ensemble_valid = np.mean([r["valid"] for r in runs], axis=0)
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
    xs, ys, y_mean, y_scale = scaled(fit)
    members = {
        r["seed"]: restore(t.fit_epochs(r["seed"], xs[fit], ys[fit], r["epochs"]).predict(xs))
        for r in runs
    }
    ensemble = np.mean(list(members.values()), axis=0)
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
    for key in ("test", "test_hri_mae", "test_mae_difference"):
        print(key, json.dumps(report[key], ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
