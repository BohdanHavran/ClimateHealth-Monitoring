"""Runs inside the Backend container (CI): forecast from the ML container over TLS.

Synthetic weather history and the disposable CI token only; no database or network access.
"""

import os
from datetime import date, timedelta

import requests

from climate_health.ml_client import MLClient

history = [
    {
        "date": (date(2026, 1, 1) + timedelta(days=day)).isoformat(),
        "avg_temp": 1.0,
        "humidity": 80.0,
        "solar": 40.0,
    }
    for day in range(7)
]
payload = {"lat": 49.84, "lon": 24.03, "history": history}
url, ca_file = os.environ["ML_SERVICE_URL"], os.environ["ML_TLS_CA_FILE"]

anonymous = requests.post(url + "/api/v1/forecast", json=payload, verify=ca_file, timeout=10)
assert anonymous.status_code == 401, anonymous.status_code
result, reason = MLClient(url, os.environ["ML_SERVICE_TOKEN"]).forecast(payload)
assert reason is None and result["target_date"] == "2026-01-09", reason
week, reason = MLClient(url, os.environ["ML_SERVICE_TOKEN"]).forecast_week(payload)
assert reason is None and week["days"][0]["values"] == result["values"], reason
ari_history = [
    {"week_start": (date(2026, 1, 5) + timedelta(weeks=week)).isoformat(), "rate_per_100k": 300.0}
    for week in range(3)
]
ari, reason = MLClient(url, os.environ["ML_SERVICE_TOKEN"]).forecast_ari(ari_history)
assert reason is None and ari["week_start"] == "2026-02-02", reason
ari_weather = [
    {
        "week_start": (date(2026, 1, 19) + timedelta(weeks=week)).isoformat(),
        "temperature_c": 0.0,
        "humidity_pct": 80.0,
        "precipitation_mm_per_day": 1.0,
    }
    for week in range(2)
]
ari, reason = MLClient(url, os.environ["ML_SERVICE_TOKEN"]).forecast_ari(ari_history, ari_weather)
assert reason is None and ari["week_start"] == "2026-02-02", reason
print("Backend to ML: 401 without a token; day, week and both ARI forecasts over verified TLS with it")
