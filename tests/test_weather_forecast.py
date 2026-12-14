"""Synthetic weather fixtures; no network, database or real tokens."""

import os
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
from fastapi.testclient import TestClient

from climate_health.hri_interval import SEASONS, conformal_quantile, interval_for, season_of
from climate_health.ml_client import MLClient
from climate_health.open_meteo import OpenMeteoProvider
from ml_pipeline.weather_forecast import (
    MODEL_PATH,
    WINDOW,
    WeatherModel,
    feature_vector,
    predict_change,
)
from ml_service.app import app


def history(last=date(2026, 1, 7)):
    return [
        {
            "date": (last - timedelta(days=i)).isoformat(),
            "avg_temp": 1.0,
            "humidity": 80.0,
            "solar": 40.0,
        }
        for i in range(WINDOW - 1, -1, -1)
    ]


class WeatherModelTests(unittest.TestCase):
    def test_saved_model_forecasts_two_days_after_history(self):
        result = WeatherModel().forecast(49.84, 24.03, history())
        self.assertEqual(result["target_date"], "2026-01-09")
        self.assertTrue(0 <= result["values"]["humidity"] <= 100)
        self.assertGreaterEqual(result["values"]["solar"], 0)
        self.assertTrue(-30 < result["values"]["avg_temp"] < 30)

    def test_rejects_outside_area_gaps_and_nonfinite(self):
        model = WeatherModel()
        gap = history()
        gap[0]["date"] = "2025-12-01"
        nan = history()
        nan[3]["avg_temp"] = float("nan")
        for lat, rows in ((40.7, history()), (49.84, gap), (49.84, nan), (49.84, history()[1:])):
            with self.assertRaises(ValueError):
                model.forecast(lat, 24.03, rows)

    def test_saved_ensemble_is_the_mean_of_its_members(self):
        with np.load(MODEL_PATH, allow_pickle=False) as data:
            weights = {key: data[key] for key in data.files if key != "info"}
        features = feature_vector(np.tile([1.0, 80.0, 40.0], (7, 1)), date(2026, 1, 9), 49.8, 24.0)
        shared = {k: weights[k] for k in ("x_mean", "x_scale", "y_mean", "y_scale", "layers")}
        members = [
            predict_change(
                shared | {k[len(f"m{m}_") :]: v for k, v in weights.items() if k.startswith(f"m{m}_")},
                features,
            )
            for m in range(int(weights["members"]))
        ]
        self.assertEqual(len(members), 5)
        self.assertFalse(np.allclose(members[0], members[1]))
        self.assertTrue(np.allclose(predict_change(weights, features), np.mean(members, axis=0)))

    def test_feature_order(self):
        window = np.arange(21).reshape(7, 3)
        features = feature_vector(window, date(2026, 1, 1), 49.0, 24.0)
        self.assertEqual(features.shape, (25,))
        self.assertEqual(list(features[:3]), [0, 1, 2])
        self.assertEqual(list(features[-4:]), [0.0, 1.0, 49.0, 24.0])


class ForecastServiceTests(unittest.TestCase):
    url = "/api/v1/forecast"

    def setUp(self):
        self.client = TestClient(app)
        self.headers = {"Authorization": "Bearer synthetic-test-only"}
        env = patch.dict(os.environ, {"ML_SERVICE_TOKEN": "synthetic-test-only"})
        env.start()
        self.addCleanup(env.stop)
        self.body = {"lat": 49.84, "lon": 24.03, "history": history()}

    def post(self, body):
        return self.client.post(self.url, json=body, headers=self.headers)

    def test_service_requires_token_and_validates(self):
        self.assertEqual(self.client.post(self.url, json=self.body).status_code, 401)
        self.assertEqual(self.post(dict(self.body, lat=10)).status_code, 422)
        self.assertEqual(self.post([]).status_code, 422)
        huge = history()
        huge[0]["avg_temp"] = 10**400
        self.assertEqual(self.post(dict(self.body, history=huge)).status_code, 422)
        self.assertEqual(self.post(self.body).status_code, 200)

    def test_backend_client_checks_response(self):
        body = self.post(self.body).json()
        response = MagicMock(status_code=200)
        response.json.return_value = dict(body, unexpected="dropped")
        client = MLClient(
            "http://127.0.0.1:8001", "synthetic-test-only", MagicMock(return_value=response)
        )
        result, reason = client.forecast(self.body)
        self.assertIsNone(reason)
        self.assertNotIn("unexpected", result)
        response.json.return_value = dict(body, values={"avg_temp": 1})
        self.assertEqual(client.forecast(self.body), (None, "model_contract_mismatch"))
        self.assertEqual(MLClient().forecast(self.body), (None, "service_not_configured"))


class IntervalTests(unittest.TestCase):
    def test_conformal_rank_and_seasons(self):
        self.assertEqual(conformal_quantile(range(1, 20), 0.9), 18.0)
        with self.assertRaises(ValueError):
            conformal_quantile([0.1] * 5, 0.9)
        self.assertEqual([season_of(date(2026, m, 1)) for m in (12, 3, 6, 9)], list(SEASONS))

    def test_saved_calibration_is_clipped_and_version_bound(self):
        # Fails after retraining until scripts/evaluate_hri_forecast.py is run again.
        version = WeatherModel().version
        result = interval_for(0.05, "2026-01-15", version)
        self.assertEqual(result["low"], 0.0)
        self.assertLessEqual(result["high"], 1.0)
        self.assertIsNone(interval_for(0.5, "2026-01-15", "another-model"))
        self.assertIsNone(interval_for(0.5, "bad-date", version))

    def test_changed_model_file_does_not_reuse_calibration(self):
        with tempfile.TemporaryDirectory() as folder:
            retrained = Path(folder) / "model.npz"
            with np.load(MODEL_PATH, allow_pickle=False) as data:
                weights = {key: data[key] for key in data.files}
            weights["m0_b0"] = weights["m0_b0"] + 0.001
            np.savez(retrained, **weights)
            version = WeatherModel(retrained).version
        self.assertNotEqual(version, WeatherModel().version)
        self.assertIsNone(interval_for(0.5, "2026-01-15", version))


class DailyHistoryTests(unittest.TestCase):
    def provider(self, radiation=8.64):
        today = datetime.now(timezone.utc).date()
        days = [(today - timedelta(days=i)).isoformat() for i in range(7, -1, -1)]
        response = MagicMock(status_code=200)
        response.json.return_value = {
            "daily_units": {
                "temperature_2m_mean": "°C",
                "relative_humidity_2m_mean": "%",
                "shortwave_radiation_sum": "MJ/m²",
            },
            "daily": {
                "time": days,
                "temperature_2m_mean": [2.0] * 8,
                "relative_humidity_2m_mean": [70] * 8,
                "shortwave_radiation_sum": [radiation] * 8,
            },
        }
        return OpenMeteoProvider(transport=MagicMock(return_value=response)), today

    def test_only_complete_days_in_training_units(self):
        provider, today = self.provider()
        rows = provider.daily_history(49.84, 24.03)
        self.assertEqual(len(rows), 7)
        self.assertEqual(rows[-1]["date"], (today - timedelta(days=1)).isoformat())
        self.assertEqual(rows[0]["solar"], 100.0)

    def test_missing_value_is_not_imputed_or_cached(self):
        provider, _ = self.provider(radiation=None)
        with self.assertRaises(ValueError):
            provider.daily_history(49.84, 24.03)
        self.assertFalse(provider.cache)


if __name__ == "__main__":
    unittest.main()
