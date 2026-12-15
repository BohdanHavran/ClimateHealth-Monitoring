"""Weekly ARI: model inference, data provider and both HTTP boundaries. No network calls."""

import json
import os
import unittest
from datetime import date, timedelta
from unittest.mock import MagicMock, patch

import requests
from fastapi.testclient import TestClient
from flask import Flask

from climate_health.api import create_api
from climate_health.ari import (
    CITIES,
    DAILY,
    SNAPSHOT_PATH,
    WEATHER_SNAPSHOT_PATH,
    AriProvider,
    AriWeatherProvider,
    parse_weather,
    parse_weeks,
    recent_history,
)
from climate_health.ml_client import MLClient
from ml_pipeline.ari_forecast import AriModel, AriWeatherModel, features
from ml_service.app import app as ml_app

# scikit-learn outputs printed by scripts/train_ari_forecast.py for the last three training rows.
REFERENCE = [
    ("2026-11-16", [317.505979222987, 287.9278732667275, 283.5404396789957], 0.12394193338191331),
    ("2026-11-23", [287.9278732667275, 283.5404396789957, 304.0820025002847], 0.12240126712743855),
    ("2026-11-30", [283.5404396789957, 304.0820025002847, 317.35188115794404], 0.1052797939707687),
]
SNAPSHOT = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
HISTORY = recent_history(SNAPSHOT["weeks"])
WEATHER = json.loads(WEATHER_SNAPSHOT_PATH.read_text(encoding="utf-8"))
TARGET = date.fromisoformat(HISTORY[-1]["week_start"]) + timedelta(weeks=2)
BY_WEEK = {row["week_start"]: row for row in WEATHER["weeks"]}
INPUTS = [BY_WEEK[(TARGET - timedelta(weeks=lag)).isoformat()] for lag in (2, 1)]


def down():
    return MagicMock(side_effect=requests.ConnectionError())


def city_answer(days, temperature=1.0):
    """One city's Open-Meteo answer for consecutive days from Monday 2026-11-02."""
    dates = [(date(2026, 11, 2) + timedelta(i)).isoformat() for i in range(days)]
    return {
        "daily_units": {field: spec[1] for field, spec in DAILY.items()},
        "daily": {"time": dates, **{field: [temperature] * days for field in DAILY}},
    }


def record(week_start, cases=100_000, group="All", population=34_000_000):
    return {
        "ISO_WEEKSTARTDATE": week_start,
        "AGEGROUP_CODE": group,
        "ARI_CASE": cases,
        "ARI_POP_COV": population,
    }


def who_answer(status=200, records=()):
    response = MagicMock(status_code=status)
    response.json.return_value = {"value": list(records)}
    return MagicMock(return_value=response)


class AriModelTests(unittest.TestCase):
    def test_numpy_inference_matches_scikit_learn(self):
        model = AriModel()
        for target, rates, expected in REFERENCE:
            inputs = features(rates, date.fromisoformat(target))
            self.assertAlmostEqual(model.log_change(inputs), expected, places=9)

    def test_numpy_inference_of_the_weather_model_matches_scikit_learn(self):
        model = AriWeatherModel()
        rates = [283.5404396789957, 304.0820025002847, 317.35188115794404]
        weather = [
            {
                "week_start": "2026-11-16",
                "temperature_c": 6.166794871794873,
                "humidity_pct": 85.44945054945057,
                "precipitation_mm_per_day": 4.909194139194141,
            },
            {
                "week_start": "2026-11-23",
                "temperature_c": -0.11012820512820526,
                "humidity_pct": 79.34065934065934,
                "precipitation_mm_per_day": 1.8164102564102567,
            },
        ]
        inputs = model.inputs(rates, date(2026, 11, 30), weather)
        self.assertAlmostEqual(model.log_change(inputs), 0.07443920884086323, places=9)
        # Order of the rows does not matter, their dates do.
        again = model.inputs(rates, date(2026, 11, 30), weather[::-1])
        self.assertEqual(list(inputs), list(again))
        for wrong in (None, weather[:1], [weather[0], weather[0]]):
            with self.assertRaises(ValueError):
                model.inputs(rates, date(2026, 11, 30), wrong)
        with self.assertRaises(ValueError):
            model.inputs(rates, date(2026, 12, 7), weather)

    def test_target_is_two_weeks_after_the_newest_published_week(self):
        result = AriModel().forecast(HISTORY)
        newest = date.fromisoformat(HISTORY[-1]["week_start"])
        self.assertEqual((date.fromisoformat(result["week_start"]) - newest).days, 14)
        self.assertGreater(result["rate_per_100k"], 0)

    def test_gaps_and_bad_numbers_are_refused(self):
        bad = [HISTORY[:2], [HISTORY[0], HISTORY[0], HISTORY[2]]]
        for rate in (0, -1, float("nan"), float("inf"), True, "300"):
            bad.append(HISTORY[:2] + [{**HISTORY[2], "rate_per_100k": rate}])
        for history in bad:
            with self.subTest(history=history), self.assertRaises((ValueError, TypeError)):
                AriModel().forecast(history)


class AriDataTests(unittest.TestCase):
    def test_only_complete_all_age_weeks_are_published(self):
        rows = parse_weeks(
            [
                record("2026-11-23", 10),
                record("2026-11-23", 999, group="0TO4"),
                record("2026-11-30", None),
                record("2026-12-07", 20, group="ALL"),
                record("2026-12-14", 30),  # the week is not over yet
            ],
            date(2026, 12, 15),
        )
        self.assertEqual([row["week_start"] for row in rows], ["2026-11-23", "2026-12-07"])
        self.assertIsNone(recent_history(rows))

    def test_live_data_is_used_and_cached(self):
        records = [record(w["week_start"], w["cases"]) for w in SNAPSHOT["weeks"]]
        transport = who_answer(records=records)
        provider = AriProvider(transport=transport)
        self.assertEqual(provider.data()["data_mode"], "live")
        self.assertEqual(provider.data()["data_mode"], "live")
        transport.assert_called_once()
        self.assertFalse(transport.call_args.kwargs["allow_redirects"])

    def test_failure_or_incomplete_answer_gives_the_dated_snapshot(self):
        old = [record(w) for w in ("2025-01-06", "2025-01-13", "2025-01-20")]
        for transport in (
            MagicMock(side_effect=requests.Timeout()),
            who_answer(status=500),
            who_answer(records=[]),
            who_answer(records=old),
            who_answer(records=[{"unexpected": 1}]),
        ):
            clock = MagicMock(return_value=0.0)
            provider = AriProvider(transport=transport, clock=clock)
            data = provider.data()
            self.assertEqual(data["data_mode"], "snapshot")
            self.assertEqual(data["data_retrieved_at"], SNAPSHOT["retrieved_at"])
            self.assertEqual(data["weeks"], SNAPSHOT["weeks"])
            provider.data()
            transport.assert_called_once()  # the failure is cached too
            clock.return_value = 601.0
            provider.data()
            self.assertEqual(transport.call_count, 2)


class AriWeatherDataTests(unittest.TestCase):
    def test_only_weeks_with_seven_days_in_every_city_count(self):
        body = [city_answer(14, temperature=2.0) for _ in CITIES]
        self.assertEqual(len(parse_weather(body, date(2026, 11, 16))), 2)
        self.assertEqual(parse_weather(body, date(2026, 11, 16))[0]["temperature_c"], 2.0)
        self.assertEqual(len(parse_weather(body, date(2026, 11, 15))), 1)  # Sunday not over
        body[3]["daily"]["precipitation_sum"][9] = None
        self.assertEqual(
            [row["week_start"] for row in parse_weather(body, date(2026, 11, 16))],
            ["2026-11-02"],
        )
        with self.assertRaises(ValueError):
            parse_weather(body[:5], date(2026, 11, 16))

    def test_the_cities_are_weighted_by_population(self):
        body = [city_answer(7, temperature=0.0) for _ in CITIES]
        body[0] = city_answer(7, temperature=8.0)
        expected = 8.0 * CITIES[0][2] / sum(city[2] for city in CITIES)
        week = parse_weather(body, date(2026, 11, 16))[0]
        self.assertAlmostEqual(week["temperature_c"], expected, places=3)

    def test_failure_or_an_older_answer_gives_the_dated_snapshot(self):
        old = MagicMock(status_code=200)
        old.json.return_value = [city_answer(14) for _ in CITIES]
        for transport in (down(), who_answer(status=500), MagicMock(return_value=old)):
            data = AriWeatherProvider(transport=transport).data()
            self.assertEqual(data["data_mode"], "snapshot")
            self.assertEqual(data["retrieved_at"], WEATHER["retrieved_at"])


class AriHTTPTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"ML_SERVICE_TOKEN": "synthetic-test-only"})
        env.start()
        self.addCleanup(env.stop)
        self.headers = {"Authorization": "Bearer synthetic-test-only"}
        self.backend = self.client_with(AriWeatherProvider(transport=down()))

    def client_with(self, weather):
        app = Flask(__name__)
        providers = {
            "ari_provider": AriProvider(transport=down()),
            "ari_weather_provider": weather,
        }
        app.register_blueprint(create_api(lambda: None, **providers))
        return app.test_client()

    def ml_answers(self, url, json=None, **options):
        """The real ML service behind the Backend's HTTP call."""
        path = url.split("8001", 1)[1]
        return TestClient(ml_app).post(path, json=json, headers=options["headers"])

    def get_with_ml(self, client):
        env = {"ML_SERVICE_URL": "http://127.0.0.1:8001"}
        with patch.dict(os.environ, env), patch.object(MLClient, "__init__", self.ml_init()):
            return client.get("/api/v1/health/ari").get_json()["data"]

    def ml_init(self):
        original, transport = MLClient.__init__, self.ml_answers

        def init(client, url, token):
            original(client, url, token, transport)

        return init

    def test_ml_service_requires_a_token_and_complete_history(self):
        client = TestClient(ml_app)
        url, body = "/api/v1/forecast/ari", {"history": HISTORY}
        self.assertEqual(client.post(url, json=body).status_code, 401)
        self.assertEqual(client.post(url, json=body, headers=self.headers).status_code, 200)
        weather_url, both = url + "/weather", {**body, "weather": INPUTS}
        self.assertEqual(client.post(weather_url, json=both).status_code, 401)
        self.assertEqual(client.post(weather_url, json=both, headers=self.headers).status_code, 200)
        self.assertEqual(client.post(weather_url, json=body, headers=self.headers).status_code, 422)
        for wrong in ({"history": HISTORY[:2]}, {}, {"history": [{}, {}, {}]}):
            self.assertEqual(client.post(url, json=wrong, headers=self.headers).status_code, 422)

    def test_backend_returns_actuals_temperature_and_both_forecasts(self):
        data = self.get_with_ml(self.backend)
        plain, weather = data["forecast"], data["forecast_with_weather"]
        self.assertEqual(plain["rate_per_100k"], AriModel().forecast(HISTORY)["rate_per_100k"])
        self.assertEqual(
            weather["rate_per_100k"],
            AriWeatherModel().forecast(HISTORY, INPUTS)["rate_per_100k"],
        )
        self.assertEqual((plain["weather_in_model"], weather["weather_in_model"]), (False, True))
        self.assertEqual(weather["week_start"], TARGET.isoformat())
        self.assertIsNone(data["forecast_with_weather_unavailable_reason"])
        self.assertEqual(data["latest_week_start"], SNAPSHOT["weeks"][-1]["week_start"])
        newest = data["weeks"][-1]
        self.assertEqual(
            newest["temp_mean_c"], round(BY_WEEK[newest["week_start"]]["temperature_c"], 1)
        )
        self.assertIs(data["weather_in_model"], False)
        self.assertIs(data["medical_prediction"], False)
        self.assertEqual(data["data_mode"], "snapshot")
        self.assertEqual(data["weather"]["data_mode"], "snapshot")
        errors = data["backtest"]["mae_per_100k"]
        self.assertEqual((errors["model"], errors["model_with_weather"]), (34.5, 39.19))

    def test_missing_weather_drops_only_the_weather_forecast(self):
        missing = MagicMock()
        missing.data.side_effect = OSError("no snapshot")
        data = self.get_with_ml(self.client_with(missing))
        self.assertIsNotNone(data["forecast"])
        self.assertIsNone(data["forecast_with_weather"])
        self.assertEqual(data["forecast_with_weather_unavailable_reason"], "weather_unavailable")
        self.assertEqual(data["weather"]["data_mode"], "unavailable")
        self.assertIsNone(data["weeks"][-1]["temp_mean_c"])

    def test_without_the_ml_service_the_forecast_is_null_not_invented(self):
        with patch.dict(os.environ, {"ML_SERVICE_URL": ""}):
            data = self.backend.get("/api/v1/health/ari").get_json()["data"]
        self.assertIsNone(data["forecast"])
        self.assertIsNone(data["forecast_with_weather"])
        self.assertEqual(data["forecast_unavailable_reason"], "model_unavailable")
        self.assertEqual(data["forecast_with_weather_unavailable_reason"], "model_unavailable")
        published = [{k: w[k] for k in SNAPSHOT["weeks"][0]} for w in data["weeks"]]
        self.assertEqual(published, SNAPSHOT["weeks"])

    def test_a_forecast_for_the_wrong_week_is_rejected(self):
        body = {"model_version": "x", "week_start": "2000-01-03", "rate_per_100k": 1.0}
        with patch.object(MLClient, "_post") as post:
            post.return_value = (MagicMock(status_code=200, json=lambda: body), None)
            data = self.backend.get("/api/v1/health/ari").get_json()["data"]
        self.assertIsNone(data["forecast"])


if __name__ == "__main__":
    unittest.main()
