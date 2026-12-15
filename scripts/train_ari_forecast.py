"""Fit the served ARI model on all pilot data and save the weights and a data snapshot.

Run after scripts/pilot_weather_health.py (it reads that run's raw file and metrics):
uv run --no-project --python 3.12 --with pandas --with scikit-learn --with matplotlib --with requests python scripts/train_ari_forecast.py
"""

import hashlib
import json
import math
import sys
import warnings
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import sklearn
from sklearn.neural_network import MLPRegressor
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import pilot_weather_health as pilot  # noqa: E402

from climate_health.ari import SNAPSHOT_PATH, parse_weeks  # noqa: E402
from ml_pipeline import ari_forecast  # noqa: E402


def backtest_summary():
    result = json.loads(pilot.RESULT.read_text(encoding="utf-8"))
    table = result["metrics_all_test_weeks"]
    return {
        "test_weeks": result["test"]["weeks"],
        "first_week": result["test"]["first"],
        "last_week": result["test"]["last"],
        "mae_per_100k": {
            "model": table["mlp_no_weather"]["mae_per_100k"],
            "last_published_week": table["last_published"]["mae_per_100k"],
            "linear_model": table["ridge_no_weather"]["mae_per_100k"],
            "model_with_weather": table["mlp_weather"]["mae_per_100k"],
        },
    }


def main():
    warnings.filterwarnings("ignore", category=sklearn.exceptions.ConvergenceWarning)
    health = pilot.load_health()
    empty = pd.DataFrame(np.nan, index=health.index, columns=pilot.WEATHER)
    table, _, target, _ = pilot.features(health, empty)
    assert tuple(table) == ari_forecast.FEATURES
    usable = table.notna().all(axis=1) & target.notna()
    scaler = StandardScaler().fit(table[usable].to_numpy())
    x, y = scaler.transform(table[usable].to_numpy()), target[usable].to_numpy()
    models = [
        MLPRegressor(
            hidden_layer_sizes=(16, 8), solver="lbfgs", alpha=1.0, max_iter=1000, random_state=seed
        ).fit(x, y)
        for seed in pilot.SEEDS
    ]
    arrays = {
        "features": np.array(ari_forecast.FEATURES),
        "mean": scaler.mean_,
        "scale": scaler.scale_,
        "members": np.array(len(models)),
        "trained_through": np.array(health.index[usable][-1].date().isoformat()),
    }
    for seed, model in enumerate(models):
        for i, (weight, bias) in enumerate(zip(model.coefs_, model.intercepts_)):
            arrays[f"weight_{seed}_{i}"], arrays[f"bias_{seed}_{i}"] = weight, bias
    np.savez(ari_forecast.MODEL_PATH, **arrays)

    # NumPy serving must give the sklearn answer on real rows; the cases go into the tests.
    served = ari_forecast.AriModel()
    reference = []
    for week in list(health.index[usable][-3:]):
        rates = [float(health.rate.loc[week - pd.Timedelta(weeks=lag)]) for lag in (4, 3, 2)]
        inputs = ari_forecast.features(rates, week.date())
        np.testing.assert_allclose(inputs, table.loc[week].to_numpy(), atol=1e-12)
        expected = np.mean([m.predict(scaler.transform(inputs[None]))[0] for m in models])
        assert math.isclose(served.log_change(inputs), expected, abs_tol=1e-9)
        reference.append(
            {"target": week.date().isoformat(), "rates": rates, "log_change": float(expected)}
        )

    csv = pilot.RAW / "who_fluid_ukr.csv"
    today = datetime.now(timezone.utc).date()
    records = pd.read_csv(csv).astype(object)
    records = records.where(records.notna(), None).to_dict("records")
    weeks = parse_weeks([r for r in records if str(r["ISO_WEEKSTARTDATE"]) >= "2026-01-01"], today)
    snapshot = {
        "source_url": pilot.HEALTH_URL,
        "source_file_checksum": "sha256:" + hashlib.sha256(csv.read_bytes()).hexdigest(),
        "retrieved_at": datetime.fromtimestamp(csv.stat().st_mtime, timezone.utc).isoformat(
            timespec="seconds"
        ),
        "backtest": backtest_summary(),
        "weeks": weeks,
    }
    SNAPSHOT_PATH.write_text(json.dumps(snapshot, indent=1) + "\n", encoding="utf-8")
    print("model", served.version, "examples", int(usable.sum()))
    print("reference", json.dumps(reference))
    history = [{k: w[k] for k in ("week_start", "rate_per_100k")} for w in weeks[-3:]]
    print("forecast", served.forecast(history), "from", history)


if __name__ == "__main__":
    main()
