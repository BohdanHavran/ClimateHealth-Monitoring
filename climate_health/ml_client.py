"""Backend-to-ML boundary: health prediction stays unavailable, weather forecast is real."""

from datetime import date, timedelta
from functools import lru_cache
from urllib.parse import urlsplit
import os
import math
import tempfile
from pathlib import Path

import requests

from ml_contract import evaluate_unavailable_request
from .validation import finite_number

FORECAST_BOUNDS = {"avg_temp": (-100, 70), "humidity": (0, 100), "solar": (0, 1600)}
METHODS = ("mlp", "persistence")  # test MAE sources of the next-day forecast
# The Backend image has no ml_pipeline, so the week's shape is part of this contract.
WEEK_DAYS, FIRST_OFFSET = 7, 2
ARI_HORIZON_WEEKS = 2


def checked_version(version):
    if not isinstance(version, str) or not 0 < len(version) <= 64:
        raise ValueError("version")
    return version


def forecast_fields(body, methods):
    """Rebuild one forecast day from checked fields so unexpected remote data is not forwarded."""
    return {
        "target_date": date.fromisoformat(body["target_date"]).isoformat(),
        "values": {
            name: finite_number(body["values"][name], name, *bounds)
            for name, bounds in FORECAST_BOUNDS.items()
        },
        "test_mae": {
            method: {
                name: finite_number(body["test_mae"][method][name], name, 0, 1600)
                for name in FORECAST_BOUNDS
            }
            for method in methods
        },
    }


@lru_cache(maxsize=4)
def ca_file_from_pem(ca_pem):
    """requests verifies against a file path, so the PEM from Terraform goes to a temp file.
    Cached: a client is built per request, and /tmp is a small tmpfs."""
    with tempfile.NamedTemporaryFile("w", suffix=".crt", delete=False) as handle:
        handle.write(ca_pem)
    return handle.name


class MLClient:
    def __init__(
        self, url=None, token=None, transport=requests.post, *, allowed_host=None, ca_file=None
    ):
        self.url, self.token, self.transport = url, token, transport
        self.allowed_host = (
            allowed_host if allowed_host is not None else os.getenv("ML_SERVICE_ALLOWED_HOST")
        )
        self.ca_file = ca_file if ca_file is not None else os.getenv("ML_TLS_CA_FILE")
        ca_pem = os.getenv("ML_TLS_CA_PEM")
        if not self.ca_file and ca_pem:
            self.ca_file = ca_file_from_pem(ca_pem)

    def _post(self, path, payload):
        """Send to the configured private service; return (response, None) or (None, reason)."""
        if not self.url or not self.token:
            return None, "service_not_configured"
        try:
            if any(ord(c) < 33 or ord(c) == 127 for c in self.url):
                return None, "service_configuration_invalid"
            parsed = urlsplit(self.url)
            port = parsed.port
            connect = float(os.getenv("ML_CONNECT_TIMEOUT", "2"))
            read = float(os.getenv("ML_READ_TIMEOUT", "5"))
        except (ValueError, TypeError):
            return None, "service_configuration_invalid"
        local = parsed.hostname in {"127.0.0.1", "localhost", "::1"}
        secure = parsed.scheme == "https" and parsed.hostname == self.allowed_host
        if (
            not (
                (parsed.scheme == "http" and local and os.getenv("CLIMATE_ENV", "local") != "aws")
                or secure
            )
            or (port is not None and not 1 <= port <= 65535)
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or parsed.path not in {"", "/"}
            or not all(math.isfinite(t) and 0 < t <= 30 for t in (connect, read))
            or "\r" in self.token
            or "\n" in self.token
        ):
            return None, "service_configuration_invalid"
        verify = self.ca_file or True
        if self.ca_file and not Path(self.ca_file).is_file():
            return None, "service_configuration_invalid"
        try:
            response = self.transport(
                self.url.rstrip("/") + path,
                json=payload,
                headers={"Authorization": "Bearer " + self.token},
                timeout=(connect, read),
                allow_redirects=False,
                verify=verify,
            )
        except requests.exceptions.SSLError:
            return None, "service_tls_failed"
        except requests.Timeout:
            return None, "service_timeout"
        except (requests.RequestException, ValueError):
            return None, "service_unavailable"
        return response, None

    def predict(self, payload):
        unavailable = evaluate_unavailable_request(payload)
        if payload["feature_schema_version"] != "climate-v1":
            raise ValueError("Непідтримувана версія ознак")
        response, reason = self._post("/api/v1/predict", payload)
        if reason:
            return dict(unavailable, reason=reason)
        try:
            body = response.json()
        except ValueError:
            return dict(unavailable, reason="service_unavailable")
        valid = (
            response.status_code == 503
            and isinstance(body, dict)
            and set(body) == set(unavailable)
            and body.get("status") == "unavailable"
            and body.get("value") is None
            and body.get("model_version") is None
            and body.get("target") is None
            and body.get("unit") is None
            and body.get("data_quality") == "unavailable"
            and body.get("reason") == "model_unavailable"
        )
        if valid:
            # Do not trust remote timestamps/extra fields in the public response.
            return unavailable
        return dict(unavailable, reason="model_contract_mismatch")

    def forecast(self, payload):
        """Return (validated forecast, None) or (None, reason); never a substitute value."""
        return self._forecast(
            "/api/v1/forecast", payload, lambda body: forecast_fields(body, METHODS)
        )

    def forecast_week(self, payload):
        """The same for the seven days after the history; a missing or shifted day is refused."""

        def days(body):
            first = date.fromisoformat(payload["history"][-1]["date"]) + timedelta(FIRST_OFFSET)
            rows = [
                {
                    "model_version": checked_version(row["model_version"]),
                    **forecast_fields(row, (*METHODS, "climatology")),
                }
                for row in body["days"]
            ]
            expected = [(first + timedelta(i)).isoformat() for i in range(WEEK_DAYS)]
            if [row["target_date"] for row in rows] != expected:
                raise ValueError("days")
            return {"days": [{"day": i + 1, **row} for i, row in enumerate(rows)]}

        return self._forecast("/api/v1/forecast/week", payload, days)

    def forecast_ari(self, history, weather=None):
        """Weekly ARI forecast; the answer must be for the week the history implies."""

        def parse(body):
            newest = date.fromisoformat(history[-1]["week_start"])
            target = newest + timedelta(weeks=ARI_HORIZON_WEEKS)
            if body["week_start"] != target.isoformat():
                raise ValueError("week_start")
            return {
                "week_start": target.isoformat(),
                "week_end": (target + timedelta(days=6)).isoformat(),
                "rate_per_100k": finite_number(body["rate_per_100k"], "rate", 0, 1e5),
            }

        if weather is None:
            return self._forecast("/api/v1/forecast/ari", {"history": history}, parse)
        payload = {"history": history, "weather": weather}
        return self._forecast("/api/v1/forecast/ari/weather", payload, parse)

    def _forecast(self, path, payload, parse):
        response, reason = self._post(path, payload)
        if reason:
            return None, reason
        if response.status_code == 422:
            return None, "unsupported_input"
        if response.status_code != 200:
            return None, "model_unavailable"
        try:
            body = response.json()
            version = checked_version(body["model_version"])
            return {"model_version": version, **parse(body)}, None
        except (ValueError, KeyError, TypeError):
            return None, "model_contract_mismatch"
