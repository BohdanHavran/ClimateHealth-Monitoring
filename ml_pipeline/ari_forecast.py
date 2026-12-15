"""Weekly ARI forecast for Ukraine: NumPy inference of the research-pilot MLP.

Inputs are the three newest published weekly rates; the target is the week two weeks after
the newest one (the week in between is not published yet). The primary model has no weather
input; a second, comparison model also takes the observed weather of one and two weeks before
the target (in the backtest its error was larger, not smaller).
A population indicator, not a medical prediction for a person.
"""

import hashlib
import json
import math
from datetime import date, timedelta
from pathlib import Path

import numpy as np

MODEL_PATH = Path(__file__).resolve().parents[1] / "models" / "ari_mlp_v1.npz"
HISTORY_WEEKS = 3
HORIZON_WEEKS = 2
FEATURES = ("log_last", "change_3", "change_4", "sin", "cos", "holiday")
WEATHER_MODEL_PATH = MODEL_PATH.with_name("ari_mlp_weather_v1.npz")
WEATHER_LAGS = (1, 2)
# name -> accepted range of a weekly mean; precipitation is the mean daily sum
WEATHER_BOUNDS = {
    "temperature_c": (-60, 60),
    "humidity_pct": (0, 100),
    "precipitation_mm_per_day": (0, 500),
}
WEATHER_FEATURES = FEATURES + tuple(f"{n}_lag{lag}" for lag in WEATHER_LAGS for n in WEATHER_BOUNDS)


def features(rates, target):
    """`rates` are oldest to newest; `target` is the Monday of the forecast week."""
    oldest, middle, newest = np.log(np.asarray(rates, dtype=float))
    week = target.isocalendar().week
    angle = 2 * math.pi * week / 52.18
    holiday = target.month in (6, 7, 8) or week in (52, 53, 1)
    return np.array(
        [newest, newest - middle, newest - oldest, math.sin(angle), math.cos(angle), holiday],
        dtype=float,
    )


def checked_history(history):
    """(rates, newest Monday) from three consecutive weeks; a gap is never filled."""
    if not isinstance(history, list) or len(history) != HISTORY_WEEKS:
        raise ValueError("Expected three weeks of history")
    days, rates = [], []
    for row in history:
        day, rate = date.fromisoformat(row["week_start"]), row["rate_per_100k"]
        if day.weekday() != 0 or (days and day - days[-1] != timedelta(weeks=1)):
            raise ValueError("Weeks must be consecutive Mondays")
        if isinstance(rate, bool) or not isinstance(rate, (int, float)) or not 0 < rate < 1e5:
            raise ValueError("Rate outside the valid range")
        days.append(day)
        rates.append(float(rate))
    return rates, days[-1]


def weather_features(weather, target):
    """Weather of target-1 and target-2 weeks, in the model's order; a missing week is refused."""
    if not isinstance(weather, list) or len(weather) != len(WEATHER_LAGS):
        raise ValueError("Expected two weeks of weather")
    rows = {date.fromisoformat(row["week_start"]): row for row in weather}
    values = []
    for lag in WEATHER_LAGS:
        row = rows.get(target - timedelta(weeks=lag))
        if row is None:
            raise ValueError("Weather weeks do not match the forecast week")
        for name, (low, high) in WEATHER_BOUNDS.items():
            value = row[name]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError("Weather value is not a number")
            if not low <= value <= high:
                raise ValueError("Weather value outside the valid range")
            values.append(float(value))
    return values


class AriModel:
    names, name, default_path = FEATURES, "ari-mlp-v1", MODEL_PATH

    def __init__(self, path=None):
        path = path or self.default_path
        content = Path(path).read_bytes()
        with np.load(path, allow_pickle=False) as data:
            if tuple(data["features"]) != self.names:
                raise ValueError("Model features do not match the code")
            self.mean, self.scale = data["mean"], data["scale"]
            self.members = [
                [(data[f"weight_{seed}_{i}"], data[f"bias_{seed}_{i}"]) for i in range(3)]
                for seed in range(int(data["members"]))
            ]
        self.version = f"{self.name}+" + hashlib.sha256(content).hexdigest()[:12]

    def log_change(self, inputs):
        """Ensemble mean of log rate(target) - log rate(newest published week)."""
        scaled = (inputs - self.mean) / self.scale
        outputs = []
        for layers in self.members:
            x = scaled
            for index, (weight, bias) in enumerate(layers):
                x = x @ weight + bias
                if index < len(layers) - 1:
                    x = np.maximum(x, 0.0)
            outputs.append(x[0])
        return float(np.mean(outputs))

    def inputs(self, rates, target, weather=None):
        return features(rates, target)

    def forecast(self, history, weather=None):
        rates, newest = checked_history(history)
        target = newest + timedelta(weeks=HORIZON_WEEKS)
        rate = rates[-1] * math.exp(self.log_change(self.inputs(rates, target, weather)))
        if not math.isfinite(rate):
            raise ValueError("Forecast is not finite")
        return {
            "model_version": self.version,
            "week_start": target.isoformat(),
            "rate_per_100k": round(rate, 2),
        }


class AriWeatherModel(AriModel):
    names, name, default_path = WEATHER_FEATURES, "ari-mlp-weather-v1", WEATHER_MODEL_PATH

    def inputs(self, rates, target, weather=None):
        return np.concatenate([features(rates, target), weather_features(weather, target)])
