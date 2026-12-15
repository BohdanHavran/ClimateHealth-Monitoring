"""Research pilot: do weather features improve a weekly ARI forecast for Ukraine?

Association only, no causal or medical claim. The model without weather is served (see train_ari_forecast.py).
Run: uv run --no-project --python 3.12 --with pandas --with scikit-learn --with matplotlib --with requests python scripts/pilot_weather_health.py
"""

import hashlib
import json
import sys
import urllib.parse
import warnings
from datetime import datetime, timezone
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import requests
import sklearn
from sklearn.linear_model import RidgeCV
from sklearn.metrics import mean_poisson_deviance
from sklearn.neural_network import MLPRegressor
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw" / "pilot"  # git-ignored
OUT = ROOT / "docs" / "presentation" / "pilot"
RESULT = ROOT / "experiments" / "pilot_weather_health_v01.json"

HEALTH_URL = "https://xmart-api-public.who.int/FLUMART/VIW_FID_EPI?" + urllib.parse.urlencode(
    {"$filter": "COUNTRY_CODE eq 'UKR'", "$format": "csv"}
)
# lat, lon, approximate pre-2022 population in millions (used only as weights)
CITIES = {
    "Kyiv": (50.45, 30.52, 2.95),
    "Kharkiv": (49.99, 36.23, 1.42),
    "Odesa": (46.48, 30.72, 1.01),
    "Dnipro": (48.46, 35.05, 0.98),
    "Zaporizhzhia": (47.84, 35.14, 0.72),
    "Lviv": (49.84, 24.03, 0.72),
}
WEATHER = ["temperature_2m_mean", "relative_humidity_2m_mean", "precipitation_sum"]
START, TEST_START = "2015-01-05", "2023-10-02"
SEEDS = [11, 23, 37, 51, 71]
HEALTH_LAGS, WEATHER_LAGS = (2, 3, 4), (1, 2)  # week t-1 health is not yet published


def fetch(url, path):
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        response = requests.get(url, timeout=120)
        response.raise_for_status()
        path.write_bytes(response.content)
    return {
        "url": url,
        "file": path.relative_to(ROOT).as_posix(),
        "checksum": "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest(),
        "retrieved_utc": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(
            timespec="seconds"
        ),
    }


def load_health():
    frame = pd.read_csv(RAW / "who_fluid_ukr.csv", parse_dates=["ISO_WEEKSTARTDATE"])
    total = frame[frame.AGEGROUP_CODE.str.upper() == "ALL"]
    weekly = total.groupby("ISO_WEEKSTARTDATE")[["ARI_CASE", "ARI_POP_COV"]].max()
    weekly = weekly[weekly.index >= START]
    weekly = weekly.reindex(pd.date_range(START, weekly.index.max(), freq="W-MON"))
    valid = (weekly.ARI_CASE > 0) & (weekly.ARI_POP_COV > 0)
    weekly["rate"] = (weekly.ARI_CASE / weekly.ARI_POP_COV * 1e5).where(valid)
    return weekly


def load_weather(index):
    total, weight = 0, 0
    for city, (_, _, population) in CITIES.items():
        daily = pd.DataFrame(json.loads((RAW / f"weather_{city}.json").read_text())["daily"])
        daily.index = pd.to_datetime(daily.pop("time"))
        weekly = daily[WEATHER].resample("W-MON", closed="left", label="left")
        complete = weekly.count() == 7
        total = total + weekly.mean().where(complete) * population
        weight += population
    return (total / weight).reindex(index)


def features(health, weather):
    """One row per target week t; uses only what is published when week t starts."""
    log_rate = np.log(health.rate)
    base = log_rate.shift(HEALTH_LAGS[0])
    week = health.index.isocalendar().week.astype(float).to_numpy()
    a = pd.DataFrame(index=health.index)
    a["log_last"] = base
    for lag in HEALTH_LAGS[1:]:
        a[f"change_{lag}"] = base - log_rate.shift(lag)
    a["sin"], a["cos"] = np.sin(2 * np.pi * week / 52.18), np.cos(2 * np.pi * week / 52.18)
    a["holiday"] = (health.index.month.isin([6, 7, 8]) | np.isin(week, [52, 53, 1])).astype(float)
    b = a.copy()
    for lag in WEATHER_LAGS:
        for name in WEATHER:
            b[f"{name}_lag{lag}"] = weather[name].shift(lag)
    return a, b, log_rate - base, base


def check_no_leakage(health, weather):
    """Changing anything unpublished at issue time must not change the features of week t."""
    t = health.index.get_loc(pd.Timestamp(TEST_START))
    h, w = health.copy(), weather.copy()
    h.iloc[t - HEALTH_LAGS[0] + 1 :, h.columns.get_loc("rate")] = 1.0
    w.iloc[t - WEATHER_LAGS[0] + 1 :, :] = 99.0
    for before, after in zip(features(health, weather)[:2], features(h, w)[:2]):
        pd.testing.assert_series_equal(before.iloc[t], after.iloc[t])


def forecast(table, target, base, weeks, usable):
    """Expanding-window: refit before every test week on already published weeks only."""
    ridge, seeds = [], []
    for t in weeks:
        train = usable & (table.index <= t - pd.Timedelta(weeks=HEALTH_LAGS[0]))
        scaler = StandardScaler().fit(table[train])
        x, y = scaler.transform(table[train]), target[train].to_numpy()
        now = scaler.transform(table.loc[[t]])
        ridge.append(RidgeCV(alphas=np.logspace(-2, 3, 26)).fit(x, y).predict(now)[0])
        # Settings fixed before the first test run; not tuned on test weeks.
        seeds.append(
            [
                MLPRegressor(
                    hidden_layer_sizes=(16, 8),
                    solver="lbfgs",
                    alpha=1.0,
                    max_iter=1000,
                    random_state=seed,
                )
                .fit(x, y)
                .predict(now)[0]
                for seed in SEEDS
            ]
        )

    def rate(z):
        return np.exp(base.loc[weeks].to_numpy() + np.asarray(z))

    seeds = np.array(seeds)
    return rate(ridge), rate(seeds.mean(axis=1)), [rate(seeds[:, i]) for i in range(len(SEEDS))]


def metrics(actual, predicted, population):
    error = predicted - actual
    return {
        "mae_per_100k": round(float(np.mean(np.abs(error))), 2),
        "rmse_per_100k": round(float(np.sqrt(np.mean(error**2))), 2),
        "mape_percent": round(float(np.mean(np.abs(error) / actual) * 100), 1),
        "poisson_deviance": round(
            float(mean_poisson_deviance(actual * population / 1e5, predicted * population / 1e5)), 1
        ),
    }


def bootstrap(actual, first, second, block=4, reps=5000):
    """95% interval of MAE(first) - MAE(second); negative means `first` is better."""
    diff = np.abs(first - actual) - np.abs(second - actual)
    rng = np.random.default_rng(0)
    starts = rng.integers(0, len(diff) - block + 1, size=(reps, len(diff) // block + 1))
    index = (starts[:, :, None] + np.arange(block)).reshape(reps, -1)[:, : len(diff)]
    low, high = np.percentile(diff[index].mean(axis=1), [2.5, 97.5])
    return {
        "mae_difference": round(float(diff.mean()), 2),
        "ci95": [round(float(low), 2), round(float(high), 2)],
    }


LABELS = {
    "en": {
        "title": "Ukraine ARI: models beat the naive forecast; weather did not clearly help",
        "y": "cases per 100,000",
        "actual": "Reported (WHO FluID / PHC)",
        "mlp": "MLP (served model, no weather)",
        "last": "Baseline: last published week",
        "bars": "Average error (MAE, cases per 100,000; lower is better)",
        "names": [
            "Last published week",
            "Ridge, no weather",
            "Ridge + weather",
            "MLP, no weather",
            "MLP + weather",
        ],
        "note": "Research pilot, {n} test weeks, {a} to {b}. Gaps: no data. Association, not causation. Population indicator.",
    },
    "uk": {
        "title": "ГРВІ в Україні: моделі точніші за наївний прогноз; погода помітно не допомогла",
        "y": "випадків на 100 тис.",
        "actual": "Факт (WHO FluID / ЦГЗ)",
        "mlp": "Нейромережа (MLP, без погоди)",
        "last": "Базова: останній опублікований тиждень",
        "bars": "Середня похибка (MAE на 100 тис.; менше краще)",
        "names": [
            "Останній опублікований тиждень",
            "Ridge без погоди",
            "Ridge + погода",
            "MLP без погоди",
            "MLP + погода",
        ],
        "note": "Дослідницький пілот, {n} тестових тижнів, {a} – {b}. Розриви: немає даних. Зв'язок, а не причинність. Популяційний показник.",
    },
}
ORDER = ["last_published", "ridge_no_weather", "ridge_weather", "mlp_no_weather", "mlp_weather"]


def chart(language, series, table, n, first, last, path):
    text = LABELS[language]
    ink, muted, blue, orange, gray, surface = (
        "#0b0b0b",
        "#52514e",
        "#2a78d6",
        "#eb6834",
        "#b4b2ab",
        "#fcfcfb",
    )
    plt.rcParams.update(
        {
            "font.size": 14,
            "text.color": ink,
            "axes.labelcolor": muted,
            "xtick.color": muted,
            "ytick.color": muted,
        }
    )
    fig = plt.figure(figsize=(13.33, 7.5), dpi=150, layout="constrained", facecolor=surface)
    upper, lower = fig.subfigures(2, 1, height_ratios=[2, 1], facecolor=surface)
    top, bottom = upper.subplots(), lower.subplots()
    fig.suptitle(text["title"], x=0.01, ha="left", fontsize=17, fontweight="bold")
    for key, color, width in (("actual", ink, 2.6), ("last", orange, 1.6), ("mlp", blue, 1.8)):
        top.plot(series.index, series[key], color=color, lw=width, label=text[key])
    top.set_ylabel(text["y"])
    top.set_ylim(0, np.nanmax(series.to_numpy()) * 1.08)
    top.xaxis.set_major_locator(matplotlib.dates.MonthLocator(bymonth=[1, 5, 9]))
    top.xaxis.set_major_formatter(matplotlib.dates.DateFormatter("%m.%Y"))
    upper.legend(frameon=False, ncols=3, loc="outside upper left", fontsize=13)
    top.grid(axis="y", color="#e4e3df", lw=0.8)
    values = [table[key]["mae_per_100k"] for key in ORDER]
    bars = bottom.barh(text["names"], values, color=[orange, gray, gray, blue, gray], height=0.68)
    bottom.bar_label(bars, fmt="%.1f", padding=6)
    bottom.invert_yaxis()
    bottom.set_title(text["bars"], loc="left", fontsize=14)
    bottom.set_xlim(0, max(values) * 1.1)
    bottom.set_xticks([])
    for axis, hidden in ((top, "left"), (bottom, "bottom")):
        axis.set_facecolor(surface)
        axis.spines[["top", "right", hidden]].set_visible(False)
    fig.supxlabel(
        text["note"].format(n=n, a=first, b=last), fontsize=11, color=muted, x=0.01, ha="left"
    )
    fig.savefig(path)
    plt.close(fig)


def main():
    warnings.filterwarnings("ignore", category=sklearn.exceptions.ConvergenceWarning)
    manifest = [fetch(HEALTH_URL, RAW / "who_fluid_ukr.csv")]
    health = load_health()
    end = (health.index.max() + pd.Timedelta(days=6)).date().isoformat()
    for city, (lat, lon, _) in CITIES.items():
        query = urllib.parse.urlencode(
            {
                "latitude": lat,
                "longitude": lon,
                "start_date": "2014-12-01",
                "end_date": end,
                "daily": ",".join(WEATHER),
                "timezone": "Europe/Kyiv",
            }
        )
        manifest.append(
            fetch(
                f"https://archive-api.open-meteo.com/v1/archive?{query}",
                RAW / f"weather_{city}.json",
            )
        )
    weather = load_weather(health.index)
    check_no_leakage(health, weather)
    a, b, target, base = features(health, weather)
    usable = a.notna().all(axis=1) & b.notna().all(axis=1) & target.notna()
    weeks = health.index[usable & (health.index >= TEST_START)]
    actual = health.rate.loc[weeks].to_numpy()
    population = health.ARI_POP_COV.loc[weeks].to_numpy()

    predictions = {"last_published": np.exp(base.loc[weeks].to_numpy())}
    spread = {}
    for suffix, table in (("no_weather", a), ("weather", b)):
        ridge, mlp, seeds = forecast(table, target, base, weeks, usable)
        predictions[f"ridge_{suffix}"], predictions[f"mlp_{suffix}"] = ridge, mlp
        spread[f"mlp_{suffix}"] = [metrics(actual, p, population)["mae_per_100k"] for p in seeds]
    table = {name: metrics(actual, predictions[name], population) for name in ORDER}

    seasonal = health.rate.shift(52).loc[weeks].to_numpy()
    has = ~np.isnan(seasonal)
    subset = {name: metrics(actual[has], predictions[name][has], population[has]) for name in ORDER}
    subset["same_week_last_year"] = metrics(actual[has], seasonal[has], population[has])

    tests = {
        "weather_effect_ridge": bootstrap(
            actual, predictions["ridge_weather"], predictions["ridge_no_weather"]
        ),
        "weather_effect_mlp": bootstrap(
            actual, predictions["mlp_weather"], predictions["mlp_no_weather"]
        ),
        "mlp_weather_vs_last_published": bootstrap(
            actual, predictions["mlp_weather"], predictions["last_published"]
        ),
        "mlp_no_weather_vs_last_published": bootstrap(
            actual, predictions["mlp_no_weather"], predictions["last_published"]
        ),
        "mlp_no_weather_vs_ridge_no_weather": bootstrap(
            actual, predictions["mlp_no_weather"], predictions["ridge_no_weather"]
        ),
        "mlp_weather_vs_ridge_weather": bootstrap(
            actual, predictions["mlp_weather"], predictions["ridge_weather"]
        ),
    }
    seasons = {}
    edges = ["2023-10-01", "2024-10-01", "2025-10-01", "2026-09-01", "2027-10-01"]
    for name, low, high in zip(["2023/24", "2024/25", "2025/26", "2026/27"], edges, edges[1:]):
        mask = (weeks >= low) & (weeks < high)
        if mask.any():
            seasons[name] = {
                "weeks": int(mask.sum()),
                **{
                    m: metrics(actual[mask], predictions[m][mask], population[mask])["mae_per_100k"]
                    for m in ORDER
                },
            }

    first, last = weeks[0].date().isoformat(), (weeks[-1] + pd.Timedelta(days=6)).date().isoformat()
    series = pd.DataFrame(
        {
            "actual": actual,
            "last": predictions["last_published"],
            "mlp": predictions["mlp_no_weather"],
        },
        index=weeks,
    ).reindex(pd.date_range(weeks[0], weeks[-1], freq="W-MON"))  # gaps stay gaps
    OUT.mkdir(parents=True, exist_ok=True)
    for language in LABELS:
        chart(
            language,
            series,
            table,
            len(weeks),
            first,
            last,
            OUT / f"pilot_weather_ari_{language}.png",
        )

    result = {
        "status": "research_pilot_not_deployed_association_only",
        "target": "weekly ARI cases per 100k covered population, Ukraine national, ISO week t",
        "issue_time": "Monday of week t; health lags >= 2 weeks, observed weather lags >= 1 week",
        "health_source": "WHO FluID (VIW_FID_EPI), COUNTRY_CODE=UKR, AGEGROUP=ALL, ARI_CASE / ARI_POP_COV",
        "health_terms": "No dataset licence stated; WHO data policy: non-commercial public-health use with acknowledgement of the country",
        "weather_source": "Open-Meteo archive, CC BY 4.0, population-weighted mean of 6 cities",
        "cities_weights_millions": {city: values[2] for city, values in CITIES.items()},
        "series": {
            "from": START,
            "weeks_in_calendar": len(health),
            "weeks_with_value": int(health.rate.notna().sum()),
        },
        "usable_examples": int(usable.sum()),
        "first_train_examples": int(
            (usable & (health.index <= weeks[0] - pd.Timedelta(weeks=2))).sum()
        ),
        "test": {"weeks": len(weeks), "first": first, "last": last},
        "models": {
            "ridge": "RidgeCV on standardized features",
            "mlp": "16-8, lbfgs, alpha=1.0, mean of 5 seeds",
            "seeds": SEEDS,
            "target_transform": "log rate(t) - log rate(t-2)",
            "features_no_weather": list(a),
            "features_weather": list(b),
        },
        "metrics_all_test_weeks": table,
        "metrics_weeks_with_last_year": {"weeks": int(has.sum()), **subset},
        "mae_per_season": seasons,
        "mlp_mae_per_seed": spread,
        "block_bootstrap_4w": tests,
        "software": {
            "python": sys.version.split()[0],
            "sklearn": sklearn.__version__,
            "pandas": pd.__version__,
            "numpy": np.__version__,
        },
        "manifest": manifest,
        "predictions_per_100k": [
            {
                "week_start": week.date().isoformat(),
                "actual": round(float(actual[i]), 2),
                **{name: round(float(predictions[name][i]), 2) for name in ORDER},
            }
            for i, week in enumerate(weeks)
        ],
    }
    RESULT.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    for name in (
        "series",
        "usable_examples",
        "first_train_examples",
        "test",
        "metrics_all_test_weeks",
        "metrics_weeks_with_last_year",
        "block_bootstrap_4w",
        "mae_per_season",
        "mlp_mae_per_seed",
    ):
        print(name, json.dumps(result[name]))


if __name__ == "__main__":
    main()
