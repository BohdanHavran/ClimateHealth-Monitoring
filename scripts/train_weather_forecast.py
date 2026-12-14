"""Download Open-Meteo daily archive, train the weather MLP and compare baselines.

Usage: .venv/Scripts/python.exe scripts/train_weather_forecast.py
Raw snapshots go to data/raw/ (ignored by Git) and are reused on the next run.
Data: Open-Meteo.com (CC BY 4.0), free API for non-commercial use.
"""

import copy
import hashlib
import json
import platform
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import matplotlib
import numpy as np
import requests
import sklearn
from sklearn.linear_model import Ridge
from sklearn.neural_network import MLPRegressor

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ml_pipeline.weather_forecast import (  # noqa: E402
    HORIZON,
    VARIABLES,
    WINDOW,
    WeatherModel,
    clip_physical,
    feature_vector,
    predict_change,
)

CITIES = {
    "Київ": (50.4501, 30.5234),
    "Львів": (49.8397, 24.0297),
    "Харків": (49.9935, 36.2304),
    "Одеса": (46.4825, 30.7233),
    "Дніпро": (48.4647, 35.0462),
    "Запоріжжя": (47.8388, 35.1396),
    "Вінниця": (49.2331, 28.4682),
    "Тернопіль": (49.5535, 25.5948),
    "Чернігів": (51.4982, 31.2893),
    "Ужгород": (48.6208, 22.2879),
}
START, END = date(2015, 1, 1), date(2026, 12, 13)  # last complete UTC day on 2026-12-14
# Splits by target date; the test period is never used for selection or fitting.
# Seed, epoch count and Ridge alpha are chosen on 2023; the final model is then refit on 2015-2023.
TRAIN_END, VALID_END = date(2022, 12, 31), date(2023, 12, 31)
MODEL_VERSION = "weather-mlp-v2"
PREVIOUS_MODEL = ROOT / "models" / "weather_mlp_v1.npz"
V2_PATH = ROOT / "models" / "weather_mlp_v2.npz"
# Train-only model of the selection stage: its 2023 residuals calibrate the HRI interval.
SELECTION_PATH = ROOT / "experiments" / "weather_mlp_v2_selection.npz"
BLOCK_DAYS, BOOTSTRAP_REPS = 30, 2000
SOURCE = "https://archive-api.open-meteo.com/v1/archive"
DAILY = "temperature_2m_mean,relative_humidity_2m_mean,shortwave_radiation_sum"
SEEDS = (11, 23, 37, 51, 71)
HIDDEN = (64, 32)
MAX_EPOCHS, PATIENCE = 150, 15
RAW = ROOT / "data" / "raw" / "open_meteo_daily"
REPORT = ROOT / "experiments" / "weather_forecast_v2_metrics.json"
FIGURES = ROOT / "experiments" / "figures" / "v2"


def download(name, lat, lon):
    path = RAW / f"{lat}_{lon}_{START}_{END}.json"
    if not path.exists():
        params = {
            "latitude": lat,
            "longitude": lon,
            "start_date": START.isoformat(),
            "end_date": END.isoformat(),
            "daily": DAILY,
            "timezone": "UTC",
        }
        for attempt in range(4):
            response = requests.get(SOURCE, params=params, timeout=60)
            if response.status_code != 429:
                break
            print(f"  quota reached, waiting 65 s ({attempt + 1}/4)", flush=True)
            time.sleep(65)
        response.raise_for_status()
        RAW.mkdir(parents=True, exist_ok=True)
        path.write_bytes(response.content)
        print(f"  downloaded {lat},{lon}", flush=True)
    return path


def load_city(path):
    payload = json.loads(path.read_text(encoding="utf-8"))
    units = payload["daily_units"]
    expected = ("°C", "%", "MJ/m²")
    if tuple(units[key] for key in DAILY.split(",")) != expected:
        raise ValueError(f"Unexpected units: {units}")
    daily = payload["daily"]
    days = [date.fromisoformat(value) for value in daily["time"]]
    if days != [START + timedelta(days=i) for i in range((END - START).days + 1)]:
        raise ValueError("Daily calendar has gaps")
    columns = [
        np.array([np.nan if v is None else v for v in daily[key]], dtype=float)
        for key in DAILY.split(",")
    ]
    columns[2] = columns[2] * 1e6 / 86400  # MJ/m² per day -> mean W/m²
    return days, np.stack(columns, axis=1)


def build_examples(cities):
    x, y, last, targets, names = [], [], [], [], []
    for name, (days, values) in cities.items():
        lat, lon = CITIES[name]
        for end in range(WINDOW - 1, len(days) - HORIZON):
            window = values[end - WINDOW + 1 : end + 1]
            target = values[end + HORIZON]
            if np.isnan(window).any() or np.isnan(target).any():
                continue  # no imputation
            x.append(feature_vector(window, days[end + HORIZON], lat, lon))
            y.append(target)
            last.append(window[-1])
            targets.append(days[end + HORIZON])
            names.append(name)
    return (np.array(x), np.array(y), np.array(last), np.array(targets), np.array(names))


def climatology(cities, targets, names, until=TRAIN_END):
    """Mean of values up to `until` within ±7 calendar days, per city."""
    table = {}
    for name, (days, values) in cities.items():
        train = np.array([d <= until for d in days])
        doy = np.array([d.timetuple().tm_yday for d in days])[train]
        rows = values[train]
        for day in range(1, 367):
            distance = np.abs(doy - day)
            near = np.minimum(distance, 365 - distance) <= 7
            table[name, day] = np.nanmean(rows[near], axis=0)
    return np.array([table[n, d.timetuple().tm_yday] for n, d in zip(names, targets)])


def new_mlp(seed):
    return MLPRegressor(
        hidden_layer_sizes=HIDDEN,
        activation="relu",
        solver="adam",
        learning_rate_init=1e-3,
        alpha=1e-3,
        batch_size=256,
        random_state=seed,
    )


def fit_epochs(seed, x, y, epochs):
    """Final fit: the epoch count chosen on validation, no look at later data."""
    model, shuffle = new_mlp(seed), np.random.default_rng(seed)
    for _ in range(epochs):
        order = shuffle.permutation(len(x))
        model.partial_fit(x[order], y[order])
    return model


def block_bootstrap(targets, error_a, error_b, seed=0):
    """95% interval of MAE(a) - MAE(b): circular blocks of whole days keep the
    serial and cross-city dependence inside each block."""
    days = np.array(sorted(set(targets)))
    position = {day: i for i, day in enumerate(days)}
    index = np.array([position[t] for t in targets])
    sums = np.zeros((len(days), error_a.shape[1]))
    np.add.at(sums, index, np.abs(error_a) - np.abs(error_b))
    counts = np.bincount(index, minlength=len(days))
    rng, n = np.random.default_rng(seed), len(days)
    blocks = -(-n // BLOCK_DAYS)
    samples = []
    for _ in range(BOOTSTRAP_REPS):
        pick = ((rng.integers(0, n, blocks)[:, None] + np.arange(BLOCK_DAYS)) % n).ravel()[:n]
        samples.append(sums[pick].sum(0) / counts[pick].sum())
    low, high = np.percentile(samples, [2.5, 97.5], axis=0)
    point = sums.sum(0) / counts.sum()
    return {
        name: {
            "mae_difference": round(float(point[i]), 3),
            "ci95": [round(float(low[i]), 3), round(float(high[i]), 3)],
        }
        for i, name in enumerate(VARIABLES)
    }


def train_mlp(seed, x_train, y_train, x_valid, y_valid):
    """Epoch loop with early stopping on the later (validation) year only."""
    model = new_mlp(seed)
    shuffle = np.random.default_rng(seed)
    best, best_loss, curve, stale = None, np.inf, [], 0
    for _ in range(MAX_EPOCHS):
        order = shuffle.permutation(len(x_train))
        model.partial_fit(x_train[order], y_train[order])
        train_loss = float(np.mean((model.predict(x_train) - y_train) ** 2))
        valid_loss = float(np.mean((model.predict(x_valid) - y_valid) ** 2))
        curve.append((train_loss, valid_loss))
        if valid_loss < best_loss - 1e-5:
            best, best_loss, stale = copy.deepcopy(model), valid_loss, 0
        else:
            stale += 1
            if stale >= PATIENCE:
                break
    return best, best_loss, curve


def metrics(truth, prediction):
    error = prediction - truth
    return {
        name: {
            "mae": round(float(np.mean(np.abs(error[:, i]))), 3),
            "rmse": round(float(np.sqrt(np.mean(error[:, i] ** 2))), 3),
        }
        for i, name in enumerate(VARIABLES)
    }


def plot_figures(curve, best_epoch, targets, names, truth, predictions, report):
    FIGURES.mkdir(parents=True, exist_ok=True)
    labels = ("Температура, °C", "Вологість, %", "Радіація, Вт/м²")

    fig, ax = plt.subplots(figsize=(8, 4.2), dpi=160)
    epochs = range(1, len(curve) + 1)
    ax.plot(epochs, [c[0] for c in curve], label="навчання")
    ax.plot(epochs, [c[1] for c in curve], label="валідація (2023 р.)")
    ax.axvline(best_epoch, ls="--", color="#666", lw=1, label="обрана епоха")
    ax.set_xlabel("Епоха")
    ax.set_ylabel("MSE (стандартизовані значення)")
    ax.grid(alpha=0.3)
    ax.legend()
    fig.tight_layout()
    fig.savefig(FIGURES / "training_curve.png")
    plt.close(fig)

    shown = (names == "Львів") & np.array([t.year == 2025 for t in targets])
    fig, axes = plt.subplots(3, 1, figsize=(9, 8), dpi=160, sharex=True)
    for i, ax in enumerate(axes):
        ax.plot(targets[shown], truth[shown, i], lw=1.1, label="архів Open-Meteo")
        ax.plot(targets[shown], predictions["mlp"][shown, i], lw=1.0, label="прогноз MLP")
        ax.set_ylabel(labels[i])
        ax.grid(alpha=0.3)
    axes[0].legend(loc="upper left")
    fig.tight_layout()
    fig.savefig(FIGURES / "test_lviv_2025.png")
    plt.close(fig)

    methods = ("persistence", "climatology", "ridge", "mlp")
    titles = ("Останнє значення", "Кліматична норма", "Ridge-регресія", "MLP")
    fig, axes = plt.subplots(1, 3, figsize=(10, 3.8), dpi=160)
    for i, ax in enumerate(axes):
        values = [report["test"][m][VARIABLES[i]]["mae"] for m in methods]
        bars = ax.bar(titles, values, color=["#9aa9a3"] * 3 + ["#1c6254"])
        ax.bar_label(bars, fmt="%.2f", fontsize=8)
        ax.set_title("MAE: " + labels[i], fontsize=10)
        ax.tick_params(axis="x", rotation=35, labelsize=8)
        ax.margins(y=0.12)
    fig.tight_layout()
    fig.savefig(FIGURES / "test_mae.png")
    plt.close(fig)


def main():
    started = time.monotonic()
    paths = {name: download(name, *coords) for name, coords in CITIES.items()}
    cities = {name: load_city(path) for name, path in paths.items()}
    x, y, last, targets, names = build_examples(cities)
    train = np.array([t <= TRAIN_END for t in targets])
    valid = np.array([TRAIN_END < t <= VALID_END for t in targets])
    test = np.array([t > VALID_END for t in targets])
    change = y - last

    fit = train | valid

    def scaling(mask):
        return x[mask].mean(0), x[mask].std(0), change[mask].mean(0), change[mask].std(0)

    def to_weights(model, x_mean, x_scale, y_mean, y_scale):
        weights = {
            "x_mean": x_mean,
            "x_scale": x_scale,
            "y_mean": y_mean,
            "y_scale": y_scale,
            "layers": np.array(len(model.coefs_)),
        }
        for i, (w, b) in enumerate(zip(model.coefs_, model.intercepts_)):
            weights[f"w{i}"], weights[f"b{i}"] = w, b
        return weights

    # Stage 1, selection: scaling from 2015-2022, early stopping and alpha on 2023.
    sel_x_mean, sel_x_scale, sel_y_mean, sel_y_scale = scaling(train)
    xs, ys = (x - sel_x_mean) / sel_x_scale, (change - sel_y_mean) / sel_y_scale
    print(f"examples: train={train.sum()} valid={valid.sum()} test={test.sum()}", flush=True)

    runs = []
    for seed in SEEDS:
        model, loss, curve = train_mlp(seed, xs[train], ys[train], xs[valid], ys[valid])
        epoch = 1 + int(np.argmin([c[1] for c in curve]))
        runs.append((loss, seed, model, curve, epoch))
        print(f"  seed {seed}: epochs={len(curve)} best={epoch} valid_mse={loss:.4f}", flush=True)
    loss, seed, selection, curve, best_epoch = min(runs, key=lambda run: run[0])
    np.savez(
        SELECTION_PATH,
        **to_weights(selection, sel_x_mean, sel_x_scale, sel_y_mean, sel_y_scale),
    )

    ridge_alpha = min(
        (0.1, 1.0, 10.0, 100.0),
        key=lambda a: np.mean(
            (Ridge(alpha=a).fit(xs[train], ys[train]).predict(xs[valid]) - ys[valid]) ** 2
        ),
    )

    # Stage 2, final fit on 2015-2023 with the chosen seed, epoch count and alpha.
    x_mean, x_scale, y_mean, y_scale = scaling(fit)
    xs, ys = (x - x_mean) / x_scale, (change - y_mean) / y_scale
    model = fit_epochs(seed, xs[fit], ys[fit], best_epoch)
    ridge = Ridge(alpha=ridge_alpha).fit(xs[fit], ys[fit])
    weights = to_weights(model, x_mean, x_scale, y_mean, y_scale)

    def restore(change_scaled):
        return clip_physical(last + change_scaled * y_scale + y_mean)

    with np.load(PREVIOUS_MODEL, allow_pickle=False) as data:
        previous = {key: data[key] for key in data.files if key != "info"}
    predictions = {
        "persistence": last,
        "climatology": climatology(cities, targets, names, until=VALID_END),
        "ridge": restore(ridge.predict(xs)),
        "mlp": clip_physical(last + predict_change(weights, x)),
        "mlp_v1": clip_physical(last + predict_change(previous, x)),
    }
    # The numpy forward pass must reproduce the library model.
    assert np.allclose(predictions["mlp"], restore(model.predict(xs)))

    seed_mae = [
        metrics(y[test], restore(fit_epochs(r[1], xs[fit], ys[fit], r[4]).predict(xs))[test])
        for r in runs
    ]
    errors = {key: value[test] - y[test] for key, value in predictions.items()}
    comparisons = {
        f"mlp_minus_{other}": block_bootstrap(targets[test], errors["mlp"], errors[other])
        for other in ("persistence", "climatology", "ridge", "mlp_v1")
    }
    report = {
        "model_version": MODEL_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "task": "daily mean temperature, humidity, shortwave radiation, "
        f"{HORIZON} days after the last of {WINDOW} complete input days",
        "medical_prediction": False,
        "data": {
            "source": SOURCE,
            "license": "CC-BY-4.0",
            "kind": "gridded reanalysis/model data, not station observations",
            "daily_variables": DAILY.split(","),
            "period": [START.isoformat(), END.isoformat()],
            "cities": CITIES,
            "files_sha256": {
                n: "sha256:" + hashlib.sha256(p.read_bytes()).hexdigest() for n, p in paths.items()
            },
        },
        "split": {
            key: {
                "target_dates": [
                    min(targets[mask]).isoformat(),
                    max(targets[mask]).isoformat(),
                ],
                "examples": int(mask.sum()),
            }
            for key, mask in (("train", train), ("validation", valid), ("test", test))
        },
        "protocol": {
            "selection": "seed, epoch count and Ridge alpha chosen on validation (2023) "
            "with scaling and fitting on train (2015-2022)",
            "final_fit": "MLP, Ridge, scaling and climatology refit on train+validation "
            "(2015-2023) with the chosen settings; test untouched",
            "previous_model": "mlp_v1 is weather-mlp-v1 (fit on 2015-2022) on the same test days",
            "ci": f"circular block bootstrap of whole days, block {BLOCK_DAYS} days, "
            f"{BOOTSTRAP_REPS} resamples, percentile 95%",
        },
        "mlp": {
            "inputs": int(x.shape[1]),
            "hidden_layers": list(HIDDEN),
            "outputs": 3,
            "parameters": int(sum(w.size for w in model.coefs_ + model.intercepts_)),
            "seeds": list(SEEDS),
            "selected_seed": seed,
            "validation_mse_by_seed": {str(r[1]): round(r[0], 5) for r in runs},
            "epochs_run": len(curve),
            "best_epoch": best_epoch,
            "final_fit_epochs": best_epoch,
            "patience": PATIENCE,
            "alpha": 1e-3,
            "batch_size": 256,
            "learning_rate": 1e-3,
        },
        "ridge_alpha": ridge_alpha,
        "test": {key: metrics(y[test], value[test]) for key, value in predictions.items()},
        "test_mae_difference": comparisons,
        "test_mae_seed_range": {
            name: [min(m[name]["mae"] for m in seed_mae), max(m[name]["mae"] for m in seed_mae)]
            for name in VARIABLES
        },
        "test_mlp_by_city": {
            city: metrics(y[test & (names == city)], predictions["mlp"][test & (names == city)])
            for city in CITIES
        },
        "software": {
            "python": platform.python_version(),
            "numpy": np.__version__,
            "scikit-learn": sklearn.__version__,
        },
    }
    report["duration_seconds"] = round(time.monotonic() - started, 1)

    info = {
        "model_version": report["model_version"],
        "test_mae": {
            method: {name: report["test"][method][name]["mae"] for name in VARIABLES}
            for method in ("mlp", "persistence")
        },
    }
    # The served model is the v3 ensemble (evaluate_weather_ensemble.py); v2 keeps its own file.
    V2_PATH.parent.mkdir(exist_ok=True)
    np.savez(V2_PATH, info=np.array(json.dumps(info)), **weights)
    assert WeatherModel(V2_PATH).info == info
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    plot_figures(
        curve,
        best_epoch,
        targets[test],
        names[test],
        y[test],
        {key: value[test] for key, value in predictions.items()},
        report,
    )
    print(json.dumps(report["test"], indent=2))
    print(f"done in {report['duration_seconds']} s")


if __name__ == "__main__":
    main()
