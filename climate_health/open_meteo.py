"""Non-commercial Open-Meteo model data with explicit source, time and units."""

from collections import OrderedDict
from datetime import date, datetime, timedelta, timezone
from threading import Lock
from time import monotonic

import requests

from .rate_limit import WindowLimiter
from .validation import finite_number


class OpenMeteoProvider:
    def __init__(self, transport=requests.get, clock=monotonic):
        self.transport, self.clock = transport, clock
        self.cache, self.lock = OrderedDict(), Lock()
        self.quota = WindowLimiter(30, 60, clock=clock)
        self.daily_quota = WindowLimiter(9000, 86400, clock=clock)

    def daily_history(self, lat, lon, days=7):
        """Last complete UTC days of model data: the weather MLP input."""
        lat = round(finite_number(lat, "lat", -90, 90), 4)
        lon = round(finite_number(lon, "lon", -180, 180), 4)
        today = datetime.now(timezone.utc).date()
        key = ("daily", lat, lon, today, days)
        # response field, unit, bounds, factor into the training unit
        fields = {
            "avg_temp": ("temperature_2m_mean", "°C", -100, 70, 1.0),
            "humidity": ("relative_humidity_2m_mean", "%", 0, 100, 1.0),
            "solar": ("shortwave_radiation_sum", "MJ/m²", 0, 1600, 1e6 / 86400),  # mean W/m²
        }
        with self.lock:
            cached = self.cache.get(key)
            if cached and self.clock() - cached[0] < 300:
                return list(cached[1])
            if not self.quota.allow("provider") or not self.daily_quota.allow("provider"):
                raise RuntimeError("Weather quota exceeded")
            response = self.transport(
                "https://api.open-meteo.com/v1/forecast",
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "daily": ",".join(field[0] for field in fields.values()),
                    "past_days": days,
                    "forecast_days": 1,
                    "timezone": "UTC",
                },
                timeout=(3, 7),
                allow_redirects=False,
            )
            if response.status_code != 200:
                raise RuntimeError("Weather provider unavailable")
            payload = response.json()
            daily, units = payload["daily"], payload["daily_units"]
            if any(units.get(source) != unit for source, unit, *_ in fields.values()):
                raise RuntimeError("Unexpected weather units")
            rows = []
            for index, day in enumerate(daily["time"]):
                if date.fromisoformat(day) >= today:
                    continue  # today is incomplete
                row = {"date": day}
                for name, (source, _, low, high, factor) in fields.items():
                    value = finite_number(daily[source][index], name, low, high / factor)
                    row[name] = round(value * factor, 3)
                rows.append(row)
            rows = rows[-days:]
            if len(rows) != days or date.fromisoformat(rows[-1]["date"]) != today - timedelta(1):
                raise RuntimeError("Incomplete daily weather history")
            self.cache[key] = (self.clock(), rows)
            if len(self.cache) > 256:
                self.cache.popitem(last=False)
            return list(rows)

    def coordinates(self, lat, lon):
        lat = round(finite_number(lat, "lat", -90, 90), 4)
        lon = round(finite_number(lon, "lon", -180, 180), 4)
        key = (lat, lon)
        with self.lock:
            cached = self.cache.get(key)
            if cached and self.clock() - cached[0] < 300:
                return dict(cached[1], cached=True)
            if not self.quota.allow("provider") or not self.daily_quota.allow("provider"):
                raise RuntimeError("Weather quota exceeded")
            response = self.transport(
                "https://api.open-meteo.com/v1/forecast",
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "current": "temperature_2m,relative_humidity_2m,shortwave_radiation",
                    "timezone": "UTC",
                },
                timeout=(3, 7),
                allow_redirects=False,
            )
            if response.status_code != 200:
                raise RuntimeError("Weather provider unavailable")
            payload = response.json()
            current, units = payload["current"], payload["current_units"]
            if (
                units.get("temperature_2m") != "°C"
                or units.get("relative_humidity_2m") != "%"
                or units.get("shortwave_radiation") != "W/m²"
            ):
                raise RuntimeError("Unexpected weather units")
            when = datetime.fromisoformat(current["time"].replace("Z", "+00:00"))
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)  # API explicitly requested timezone=UTC
            now = datetime.now(timezone.utc)
            result = {
                "avg_temp": finite_number(current["temperature_2m"], "temperature", -100, 70),
                "humidity": finite_number(current["relative_humidity_2m"], "humidity", 0, 100),
                "solar": finite_number(current["shortwave_radiation"], "solar", 0, 1600),
                "lat": lat,
                "lon": lon,
                "source": "Open-Meteo",
                "data_time": when.astimezone(timezone.utc).isoformat(),
                "fetched_at": now.isoformat(),
                "cached": False,
                "data_kind": "model_current_conditions",
                "solar_method": "model_shortwave_radiation",
                "quality_issues": [
                    "conditions:model_not_station_observation",
                ],
            }
            if abs((now - when).total_seconds()) > 3600:
                result["quality_issues"].append("data_time:stale")
            self.cache[key] = (self.clock(), result)
            self.cache.move_to_end(key)
            if len(self.cache) > 256:
                self.cache.popitem(last=False)
            return dict(result)
