"""Seasonal split conformal interval around the forecast fuzzy index.

Empirical research interval, not a medical or guaranteed bound: daily weather is
not exchangeable, so coverage is only what was measured on the held-out period.
"""

import json
import math
from datetime import date
from pathlib import Path

import numpy as np

SEASONS = ("winter", "spring", "summer", "autumn")
CALIBRATION_PATH = Path(__file__).with_name("hri_interval_v3.json")
WEEK_CALIBRATION_PATH = CALIBRATION_PATH.with_name("hri_interval_week_v1.json")


def season_of(day):
    return SEASONS[(day.month % 12) // 3]


def conformal_quantile(residuals, level):
    """Finite-sample split conformal quantile: the ceil((n+1)*level)-th smallest residual."""
    ordered = np.sort(np.asarray(residuals, dtype=float))
    rank = math.ceil((len(ordered) + 1) * level)
    if len(ordered) == 0 or rank > len(ordered):
        raise ValueError("Not enough calibration residuals for the requested level")
    return float(ordered[rank - 1])


def interval_for(value, target_date, model_version, path=CALIBRATION_PATH, day=None):
    """Return the interval for a forecast, or None when no matching calibration exists.

    `day` picks that forecast day's entry of the week calibration.
    """
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if data["model_version"] != model_version:
            return None
        quantiles, coverage = data["quantiles"], data["test_coverage"]
        if day is not None:
            quantiles, coverage = quantiles[str(day)], coverage[str(day)]
        half = float(quantiles[season_of(date.fromisoformat(target_date))])
        level, coverage = float(data["level"]), float(coverage)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not (math.isfinite(half) and 0 <= half <= 1 and 0 < level < 1 and 0 <= coverage <= 1):
        return None
    return {
        "low": max(0.0, value - half),
        "high": min(1.0, value + half),
        "nominal_level": level,
        "test_coverage": coverage,
    }
