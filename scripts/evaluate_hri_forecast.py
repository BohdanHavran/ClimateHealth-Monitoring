"""Evaluate next-day forecasts of the fuzzy index and calibrate prediction intervals.

Usage: .venv/Scripts/python.exe scripts/evaluate_hri_forecast.py
Needs the cached archive from train_weather_forecast.py. The fuzzy rules are unchanged.
"""

import copy
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import matplotlib
import numpy as np
from sklearn.linear_model import Ridge
from sklearn.neural_network import MLPRegressor
from skfuzzy import control as ctrl

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import train_weather_forecast as train_script  # noqa: E402
from climate_health.fuzzy import FIS_SYSTEM, compute_hri  # noqa: E402
from climate_health.hri_interval import SEASONS, conformal_quantile, season_of  # noqa: E402
from ml_pipeline.weather_forecast import (  # noqa: E402
    MODEL_PATH,
    WeatherModel,
    clip_physical,
    predict_change,
)

# v3: the served model is the five-seed ensemble from evaluate_weather_ensemble.py.
REPORT = ROOT / "experiments" / "hri_forecast_v3_metrics.json"
INTERVAL = ROOT / "climate_health" / "hri_interval_v3.json"
SELECTION_PATH = ROOT / "experiments" / "weather_mlp_v3_selection.npz"
FIGURES = ROOT / "experiments" / "figures" / "v3"
LEVEL = 0.9
# Fuzzy domain in the weather column order: temperature, humidity, solar.
LOW, HIGH = np.array([-5.0, 30.0, 60.0]), np.array([35.0, 100.0, 300.0])


def hri(values):
    """Batch evaluation of the unchanged 27-rule system on clipped inputs."""
    clipped = np.clip(values, LOW, HIGH)
    result = []
    for start in range(0, len(clipped), 4000):
        part = clipped[start : start + 4000]
        sim = ctrl.ControlSystemSimulation(FIS_SYSTEM, flush_after_run=100000)
        sim.input["avg_temp"] = part[:, 0]
        sim.input["humidity"] = part[:, 1]
        sim.input["solar"] = part[:, 2]
        sim.compute()
        result.append(np.asarray(sim.output["hri"], dtype=float))
    return np.concatenate(result)


def levels(values):
    return np.where(values <= 0.30, 0, np.where(values <= 0.70, 1, 2))


def metrics(truth, prediction):
    error = prediction - truth
    return {
        "mae": round(float(np.mean(np.abs(error))), 5),
        "rmse": round(float(np.sqrt(np.mean(error**2))), 5),
        "level_accuracy": round(float(np.mean(levels(truth) == levels(prediction))), 4),
    }


def direct_mlp(seed, x_train, y_train, x_valid, y_valid):
    model = MLPRegressor(
        hidden_layer_sizes=(64, 32),
        alpha=1e-3,
        batch_size=256,
        learning_rate_init=1e-3,
        random_state=seed,
    )
    shuffle = np.random.default_rng(seed)
    best, best_loss, best_epoch, stale = None, np.inf, 0, 0
    for epoch in range(1, 151):
        order = shuffle.permutation(len(x_train))
        model.partial_fit(x_train[order], y_train[order])
        loss = float(np.mean((model.predict(x_valid) - y_valid) ** 2))
        if loss < best_loss - 1e-5:
            best, best_loss, best_epoch, stale = copy.deepcopy(model), loss, epoch, 0
        else:
            stale += 1
            if stale >= 15:
                break
    return best, best_loss, best_epoch


def plot_membership():
    names = ("avg_temp", "solar", "humidity", "hri")
    titles = ("Температура, °C", "Сонячна радіація, Вт/м²", "Відносна вологість, %", "HRI")
    labels = {"low": "низький", "medium": "середній", "high": "високий"}
    variables = {v.label: v for v in [*FIS_SYSTEM.antecedents, *FIS_SYSTEM.consequents]}
    fig, axes = plt.subplots(2, 2, figsize=(10, 6.4), dpi=160)
    for ax, name, title in zip(axes.ravel(), names, titles):
        variable = variables[name]
        for term, label in labels.items():
            ax.plot(variable.universe, variable[term].mf, label=label)
        ax.set_title(title, fontsize=11)
        ax.set_ylabel("Ступінь належності", fontsize=9)
        ax.grid(alpha=0.3)
    axes[0, 0].legend(fontsize=9)
    fig.tight_layout()
    fig.savefig(FIGURES / "membership.png")
    plt.close(fig)


def plot_surface():
    temperature, humidity = np.meshgrid(np.linspace(-5, 35, 81), np.linspace(30, 100, 71))
    fig, axes = plt.subplots(1, 3, figsize=(11, 3.6), dpi=160, sharey=True)
    for ax, radiation in zip(axes, (80, 180, 280)):
        grid = np.stack(
            [temperature.ravel(), humidity.ravel(), np.full(temperature.size, radiation)], axis=1
        )
        mesh = ax.pcolormesh(
            temperature,
            humidity,
            hri(grid).reshape(temperature.shape),
            vmin=0,
            vmax=1,
            cmap="viridis",
            shading="auto",
        )
        ax.set_title(f"Радіація {radiation} Вт/м²", fontsize=10)
        ax.set_xlabel("Температура, °C")
    axes[0].set_ylabel("Вологість, %")
    fig.colorbar(mesh, ax=axes, label="HRI", fraction=0.025)
    fig.savefig(FIGURES / "hri_surface.png", bbox_inches="tight")
    plt.close(fig)


def plot_results(report, intervals):
    order = ("persistence", "climatology", "ridge", "mlp", "direct_ridge", "direct_mlp")
    titles = (
        "Останній індекс",
        "Кліматична норма",
        "Ridge → правила",
        "MLP → правила",
        "Прямий Ridge",
        "Прямий MLP",
    )
    fig, ax = plt.subplots(figsize=(9, 4.2), dpi=160)
    colors = ["#9aa9a3"] * 3 + ["#1c6254"] + ["#9aa9a3"] * 2
    bars = ax.bar(titles, [report["test"][k]["mae"] for k in order], color=colors)
    ax.bar_label(bars, fmt="%.4f", fontsize=9)
    ax.set_ylabel("MAE індексу HRI")
    ax.tick_params(axis="x", rotation=25)
    ax.margins(y=0.12)
    fig.tight_layout()
    fig.savefig(FIGURES / "hri_mae.png")
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(8.5, 4), dpi=160)
    position = np.arange(len(SEASONS))
    series = (
        (-0.2, "global", "спільна межа", "#9aa9a3"),
        (0.2, "seasonal", "сезонні межі", "#1c6254"),
    )
    for offset, kind, label, color in series:
        values = [100 * intervals[kind]["by_season"][s]["coverage"] for s in SEASONS]
        bars = ax.bar(position + offset, values, 0.4, label=label, color=color)
        ax.bar_label(bars, fmt="%.1f", fontsize=9)
    ax.axhline(100 * LEVEL, ls="--", color="#444", lw=1, label="номінальні 90 %")
    ax.set_xticks(position, ["Зима", "Весна", "Літо", "Осінь"])
    ax.set_ylabel("Емпіричне покриття, %")
    ax.set_ylim(0, 115)
    ax.legend(ncol=3, fontsize=9, loc="upper center")
    fig.tight_layout()
    fig.savefig(FIGURES / "hri_coverage.png")
    plt.close(fig)


def main():
    FIGURES.mkdir(parents=True, exist_ok=True)
    paths = {n: train_script.download(n, *c) for n, c in train_script.CITIES.items()}
    cities = {n: train_script.load_city(p) for n, p in paths.items()}
    x, y, last, targets, names = train_script.build_examples(cities)
    train = np.array([t <= train_script.TRAIN_END for t in targets])
    valid = np.array([train_script.TRAIN_END < t <= train_script.VALID_END for t in targets])
    test = np.array([t > train_script.VALID_END for t in targets])
    fit = train | valid  # the deployed model and every alternative are refit on 2015-2023
    season = np.array([season_of(t) for t in targets])

    with np.load(MODEL_PATH, allow_pickle=False) as data:
        weights = {k: data[k] for k in data.files if k != "info"}
    with np.load(SELECTION_PATH, allow_pickle=False) as data:
        selection = {k: data[k] for k in data.files}
    ridge_alpha = json.loads(train_script.REPORT.read_text(encoding="utf-8"))["ridge_alpha"]
    xs = (x - x[fit].mean(0)) / x[fit].std(0)
    change = (y - last - weights["y_mean"]) / weights["y_scale"]
    ridge = Ridge(alpha=ridge_alpha).fit(xs[fit], change[fit])
    weather = {
        "persistence": last,
        "climatology": train_script.climatology(
            cities, targets, names, until=train_script.VALID_END
        ),
        "ridge": clip_physical(last + ridge.predict(xs) * weights["y_scale"] + weights["y_mean"]),
        "mlp": clip_physical(last + predict_change(weights, x)),
    }
    # 2023 residuals come from the train-only selection model, so the calibration year is unseen.
    calibration_weather = clip_physical(last + predict_change(selection, x))
    truth = hri(y)
    # The batch evaluation must match the application function.
    for i in range(0, 200, 20):
        t, h, s = np.clip(y[i], LOW, HIGH)
        assert abs(truth[i] - compute_hri({"avg_temp": t, "solar": s, "humidity": h})) < 1e-9
    forecasts = {name: hri(value) for name, value in weather.items()}

    # Direct alternative: learn the change of the index itself from the same features.
    hri_last = forecasts["persistence"]
    delta = truth - hri_last
    # Selection on 2023 with train-only scaling, then a refit on 2015-2023 (as for the weather MLP).
    sel_xs = (x - x[train].mean(0)) / x[train].std(0)
    sel_scale = delta[train].std()
    runs = [
        (
            *direct_mlp(
                seed,
                sel_xs[train],
                delta[train] / sel_scale,
                sel_xs[valid],
                delta[valid] / sel_scale,
            ),
            seed,
        )
        for seed in train_script.SEEDS
    ]
    _, _, epochs, seed = min(runs, key=lambda run: run[1])
    scale = delta[fit].std()
    model = train_script.fit_epochs(seed, xs[fit], delta[fit] / scale, epochs)
    forecasts["direct_mlp"] = np.clip(hri_last + model.predict(xs) * scale, 0, 1)
    direct_ridge = Ridge(alpha=1.0).fit(xs[fit], delta[fit])
    forecasts["direct_ridge"] = np.clip(hri_last + direct_ridge.predict(xs), 0, 1)

    clipped = np.any((y < LOW) | (y > HIGH), axis=1)
    report = {
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "model_version": WeatherModel().version,
        "medical_validation": False,
        "protocol": "all methods refit on 2015-2023; no validation metrics, 2023 is in their fit. "
        "Interval calibration uses 2023 residuals of the train-only selection model.",
        "examples": {"calibration": int(valid.sum()), "test": int(test.sum())},
        "test": {k: metrics(truth[test], v[test]) for k, v in forecasts.items()},
        "test_by_season": {
            s: {
                "examples": int((test & (season == s)).sum()),
                "clipped_share": round(float(clipped[test & (season == s)].mean()), 4),
                "mae": {
                    k: metrics(truth[test & (season == s)], v[test & (season == s)])["mae"]
                    for k, v in forecasts.items()
                },
            }
            for s in SEASONS
        },
        "test_clipped_share": round(float(clipped[test].mean()), 4),
    }

    # Split conformal intervals for the deployed pipeline (weather MLP -> fuzzy rules).
    residual = np.zeros(len(truth))
    residual[valid] = np.abs(truth[valid] - hri(calibration_weather[valid]))
    global_q = conformal_quantile(residual[valid], LEVEL)
    seasonal_q = {s: conformal_quantile(residual[valid & (season == s)], LEVEL) for s in SEASONS}
    year = np.array([t.year for t in targets])
    intervals = {}
    for kind, q in (
        ("global", np.full(len(truth), global_q)),
        ("seasonal", np.array([seasonal_q[s] for s in season])),
    ):
        low = np.clip(forecasts["mlp"] - q, 0, 1)
        high = np.clip(forecasts["mlp"] + q, 0, 1)
        covered = (truth >= low - 1e-12) & (truth <= high + 1e-12)
        width = high - low
        intervals[kind] = {
            "coverage": round(float(covered[test].mean()), 4),
            "mean_width": round(float(width[test].mean()), 4),
            "by_season": {
                s: {
                    "coverage": round(float(covered[test & (season == s)].mean()), 4),
                    "mean_width": round(float(width[test & (season == s)].mean()), 4),
                }
                for s in SEASONS
            },
            "by_year": {
                str(v): round(float(covered[test & (year == v)].mean()), 4)
                for v in (2024, 2025, 2026)
            },
        }
    report["interval"] = {
        "nominal_level": LEVEL,
        "method": "split conformal, absolute residuals of the train-only selection model on 2023, "
        "applied to the model refit on 2015-2023",
        "global_quantile": round(global_q, 5),
        "seasonal_quantiles": {s: round(q, 5) for s, q in seasonal_q.items()},
        "test": intervals,
    }
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    INTERVAL.write_text(
        json.dumps(
            {
                "model_version": WeatherModel().version,
                "level": LEVEL,
                "calibration": "2023",
                "quantiles": {s: round(q, 5) for s, q in seasonal_q.items()},
                "test_coverage": intervals["seasonal"]["coverage"],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    plot_results(report, intervals)
    plot_membership()
    plot_surface()
    print(json.dumps({k: report[k] for k in ("test", "test_by_season", "interval")}))


if __name__ == "__main__":
    main()
