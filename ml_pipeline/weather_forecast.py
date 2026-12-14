"""Daily weather MLP: features shared by training and numpy-only inference.

Forecasts weather, not health: the result only feeds the existing fuzzy HRI.
"""

import hashlib
import json
import math
from datetime import date, timedelta
from pathlib import Path

import numpy as np

VARIABLES = ("avg_temp", "humidity", "solar")
BOUNDS = {"avg_temp": (-100, 70), "humidity": (0, 100), "solar": (0, 1600)}
WINDOW = 7  # complete days given to the model
HORIZON = 2  # days after the last complete day, i.e. "tomorrow"
# Training area; coordinates outside it are refused rather than extrapolated.
AREA = {"lat": (44.0, 52.5), "lon": (22.0, 40.5)}
MODEL_PATH = Path(__file__).resolve().parents[1] / "models" / "weather_mlp_v3.npz"


def check_area(lat, lon):
    for name, value in (("lat", lat), ("lon", lon)):
        low, high = AREA[name]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"Invalid {name}")
        if not low <= value <= high:
            raise ValueError("Coordinates are outside the model training area")


def check_history(history):
    """Require WINDOW consecutive, finite daily records; never impute."""
    if not isinstance(history, list) or len(history) != WINDOW:
        raise ValueError(f"History must contain exactly {WINDOW} days")
    previous = None
    for row in history:
        if not isinstance(row, dict) or set(row) != {"date", *VARIABLES}:
            raise ValueError("Unexpected history fields")
        if not isinstance(row["date"], str):
            raise ValueError("History date must be text")
        day = date.fromisoformat(row["date"])
        if previous is not None and day - previous != timedelta(days=1):
            raise ValueError("History days must be consecutive")
        previous = day
        for name in VARIABLES:
            value, (low, high) = row[name], BOUNDS[name]
            # The range test also rejects NaN, infinity and integers too large for a float.
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not low <= value <= high
            ):
                raise ValueError(f"Invalid {name} in history")
    return previous


def feature_vector(window, target_day, lat, lon):
    """window: array (WINDOW, 3) in VARIABLES order, oldest day first."""
    angle = 2 * math.pi * (target_day.timetuple().tm_yday - 1) / 365.25
    return np.concatenate(
        [np.asarray(window, dtype=float).ravel(), [math.sin(angle), math.cos(angle), lat, lon]]
    )


def clip_physical(values):
    result = np.array(values, dtype=float)
    result[..., 1] = np.clip(result[..., 1], 0, 100)
    result[..., 2] = np.maximum(result[..., 2], 0)
    return result


def predict_change(weights, features):
    """ReLU MLP forward pass; returns the change from the last complete day.

    An ensemble file holds shared scaling and the layers of each member as m<k>_w<i>, m<k>_b<i>;
    its forecast is the mean of the members.
    """
    if "members" in weights:
        shared = {k: weights[k] for k in ("x_mean", "x_scale", "y_mean", "y_scale", "layers")}
        return np.mean(
            [
                predict_change(
                    shared
                    | {k.split("_", 1)[1]: v for k, v in weights.items() if k.startswith(f"m{m}_")},
                    features,
                )
                for m in range(int(weights["members"]))
            ],
            axis=0,
        )
    hidden = (features - weights["x_mean"]) / weights["x_scale"]
    layers = int(weights["layers"])
    for index in range(layers):
        hidden = hidden @ weights[f"w{index}"] + weights[f"b{index}"]
        if index < layers - 1:
            hidden = np.maximum(hidden, 0)
    return hidden * weights["y_scale"] + weights["y_mean"]


class WeatherModel:
    def __init__(self, path=MODEL_PATH):
        with np.load(path, allow_pickle=False) as data:
            self.weights = {key: data[key] for key in data.files}
        self.info = json.loads(str(self.weights.pop("info")))
        # Retrained weights get a new version, so an older calibration cannot match them.
        digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()[:12]
        self.version = f"{self.info['model_version']}+{digest}"

    def forecast(self, lat, lon, history):
        check_area(lat, lon)
        last_day = check_history(history)
        target = last_day + timedelta(days=HORIZON)
        window = np.array([[row[name] for name in VARIABLES] for row in history], dtype=float)
        change = predict_change(self.weights, feature_vector(window, target, lat, lon))
        values = clip_physical(window[-1] + change)
        return {
            "target_date": target.isoformat(),
            "values": {name: round(float(v), 2) for name, v in zip(VARIABLES, values)},
            "model_version": self.version,
            "test_mae": self.info["test_mae"],
        }
