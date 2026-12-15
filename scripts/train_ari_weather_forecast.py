"""Fit the comparison ARI model (with weather) and save its weights and a weather snapshot.

Run after scripts/pilot_weather_health.py (it reads that run's raw files). The primary model
file is not touched. Run:
uv run --no-project --python 3.12 --with pandas --with scikit-learn --with matplotlib --with requests python scripts/train_ari_weather_forecast.py
"""

import json
import math
import sys
import warnings
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import requests
import sklearn
from sklearn.neural_network import MLPRegressor
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import pilot_weather_health as pilot  # noqa: E402

from climate_health import ari  # noqa: E402
from ml_pipeline import ari_forecast  # noqa: E402


def main():
    warnings.filterwarnings("ignore", category=sklearn.exceptions.ConvergenceWarning)
    health = pilot.load_health()
    weather = pilot.load_weather(health.index)
    _, table, target, _ = pilot.features(health, weather)
    assert list(table.columns[-6:]) == [f"{n}_lag{lag}" for lag in (1, 2) for n in pilot.WEATHER]
    assert list(ari.DAILY) == pilot.WEATHER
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
        "features": np.array(ari_forecast.WEATHER_FEATURES),
        "mean": scaler.mean_,
        "scale": scaler.scale_,
        "members": np.array(len(models)),
        "trained_through": np.array(health.index[usable][-1].date().isoformat()),
    }
    for seed, model in enumerate(models):
        for i, (weight, bias) in enumerate(zip(model.coefs_, model.intercepts_)):
            arrays[f"weight_{seed}_{i}"], arrays[f"bias_{seed}_{i}"] = weight, bias
    np.savez(ari_forecast.WEATHER_MODEL_PATH, **arrays)

    served = ari_forecast.AriWeatherModel()
    reference = []
    for week in list(health.index[usable][-2:]):
        rates = [float(health.rate.loc[week - pd.Timedelta(weeks=lag)]) for lag in (4, 3, 2)]
        rows = []
        for lag in (2, 1):
            monday = week - pd.Timedelta(weeks=lag)
            values = {
                name: float(weather.loc[monday, source]) for source, (name, *_) in ari.DAILY.items()
            }
            rows.append({"week_start": monday.date().isoformat(), **values})
        inputs = served.inputs(rates, week.date(), rows)
        np.testing.assert_allclose(inputs, table.loc[week].to_numpy(), atol=1e-9)
        expected = float(np.mean([m.predict(scaler.transform(inputs[None]))[0] for m in models]))
        assert math.isclose(served.log_change(inputs), expected, abs_tol=1e-9)
        case = {"target": week.date().isoformat(), "rates": rates, "weather": rows}
        reference.append({**case, "log_change": expected})

    now = datetime.now(timezone.utc)
    query = ari.weather_query(now.date())
    response = requests.get(ari.WEATHER_URL, params=query, timeout=60)
    response.raise_for_status()
    weeks = ari.parse_weather(response.json(), now.date())
    # The served weighted mean must agree with the pilot's on the weeks both have.
    compared = 0
    for row in weeks:
        monday = pd.Timestamp(row["week_start"])
        if monday in weather.index and weather.loc[monday].notna().all():
            values = [row[name] for name, *_ in ari.DAILY.values()]
            np.testing.assert_allclose(values, weather.loc[monday].to_numpy(), atol=0.2)
            compared += 1
    assert compared > 10
    snapshot = {
        "source_url": ari.WEATHER_URL,
        "query": query,
        "license": "CC-BY-4.0",
        "retrieved_at": now.isoformat(timespec="seconds"),
        "weeks": weeks,
    }
    ari.WEATHER_SNAPSHOT_PATH.write_text(json.dumps(snapshot, indent=1) + "\n", encoding="utf-8")
    print("model", served.version, "examples", int(usable.sum()), "compared weeks", compared)
    print("weather", weeks[0]["week_start"], "to", weeks[-1]["week_start"], weeks[-2:])
    print("reference", json.dumps(reference))


if __name__ == "__main__":
    main()
