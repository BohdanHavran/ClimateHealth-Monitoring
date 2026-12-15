"""Weekly ARI (acute respiratory infection) counts for Ukraine: WHO FluID, else a saved snapshot."""

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from threading import Lock
from time import monotonic

import requests

from .validation import finite_number

URL = "https://xmart-api-public.who.int/FLUMART/VIW_FID_EPI"
SOURCE = "WHO FluID (data reported by the Public Health Center of Ukraine)"
ATTRIBUTION_URL = (
    "https://www.who.int/teams/global-influenza-programme/surveillance-and-monitoring/"
    "influenza-surveillance-outputs"
)
TERMS = (
    "WHO data policy: non-commercial public-health use with acknowledgement of the country; "
    "not an open licence"
)
SNAPSHOT_PATH = Path(__file__).with_name("ari_snapshot.json")
WEEKS_SHOWN = 16

WEATHER_URL = "https://archive-api.open-meteo.com/v1/archive"
WEATHER_SNAPSHOT_PATH = Path(__file__).with_name("ari_weather_snapshot.json")
# lat, lon, approximate pre-2022 population in millions: the weights used in training
CITIES = (
    (50.45, 30.52, 2.95),  # Kyiv
    (49.99, 36.23, 1.42),  # Kharkiv
    (46.48, 30.72, 1.01),  # Odesa
    (48.46, 35.05, 0.98),  # Dnipro
    (47.84, 35.14, 0.72),  # Zaporizhzhia
    (49.84, 24.03, 0.72),  # Lviv
)
# response field -> (our name, unit, low, high)
DAILY = {
    "temperature_2m_mean": ("temperature_c", "°C", -60, 60),
    "relative_humidity_2m_mean": ("humidity_pct", "%", 0, 100),
    "precipitation_sum": ("precipitation_mm_per_day", "mm", 0, 500),
}


def query(today):
    since = today - timedelta(weeks=40)
    return {
        "$filter": f"COUNTRY_CODE eq 'UKR' and ISO_WEEKSTARTDATE ge {since.isoformat()}",
        "$select": "ISO_WEEKSTARTDATE,AGEGROUP_CODE,ARI_CASE,ARI_POP_COV",
        "$format": "json",
    }


def parse_weeks(records, today):
    """Published all-age totals, oldest first; a week without usable numbers is left out."""
    cases = {}
    for record in records:
        if str(record["AGEGROUP_CODE"]).upper() != "ALL":
            continue
        count, population = record["ARI_CASE"], record["ARI_POP_COV"]
        if count is None or population is None:
            continue
        day = date.fromisoformat(str(record["ISO_WEEKSTARTDATE"])[:10])
        if (
            day.weekday() != 0
            or day + timedelta(days=6) >= today
            or isinstance(count, bool)
            or isinstance(population, bool)
            or not 0 < count < population
        ):
            continue
        if day not in cases or count > cases[day][0]:
            cases[day] = (int(count), int(population))
    return [
        {
            "week_start": day.isoformat(),
            "week_end": (day + timedelta(days=6)).isoformat(),
            "cases": count,
            "population": population,
            "rate_per_100k": round(count / population * 1e5, 2),
        }
        for day, (count, population) in sorted(cases.items())[-WEEKS_SHOWN:]
    ]


def recent_history(weeks):
    """The three newest weeks when they are consecutive, else None."""
    tail = weeks[-3:]
    days = [date.fromisoformat(row["week_start"]) for row in tail]
    if len(tail) < 3 or any(b - a != timedelta(weeks=1) for a, b in zip(days, days[1:])):
        return None
    return [{key: row[key] for key in ("week_start", "rate_per_100k")} for row in tail]


def weather_query(today):
    monday = today - timedelta(days=today.weekday())
    return {
        "latitude": ",".join(str(city[0]) for city in CITIES),
        "longitude": ",".join(str(city[1]) for city in CITIES),
        "start_date": (monday - timedelta(weeks=30)).isoformat(),
        "end_date": (today - timedelta(days=1)).isoformat(),
        "daily": ",".join(DAILY),
        "timezone": "Europe/Kyiv",
    }


def parse_weather(body, today):
    """Weighted weekly means; a week counts only with 7 full days in every city."""
    if not isinstance(body, list) or len(body) != len(CITIES):
        raise ValueError("Expected one answer per city")
    weeks = None
    for (_, _, weight), city in zip(CITIES, body):
        daily, units = city["daily"], city["daily_units"]
        if any(units.get(field) != spec[1] for field, spec in DAILY.items()):
            raise ValueError("Unexpected weather units")
        days = {}
        for index, text in enumerate(daily["time"]):
            day = date.fromisoformat(text)
            values = [daily[field][index] for field in DAILY]
            if day >= today or any(value is None for value in values):
                continue
            checked = [
                finite_number(value, spec[0], spec[2], spec[3])
                for value, spec in zip(values, DAILY.values())
            ]
            days.setdefault(day - timedelta(days=day.weekday()), {})[day] = checked
        means = {
            monday: [weight * sum(column) / 7 for column in zip(*rows.values())]
            for monday, rows in days.items()
            if len(rows) == 7
        }
        if weeks is None:
            weeks = means
        else:
            weeks = {
                monday: [a + b for a, b in zip(total, means[monday])]
                for monday, total in weeks.items()
                if monday in means
            }
    population = sum(city[2] for city in CITIES)
    names = [spec[0] for spec in DAILY.values()]
    return [
        {
            "week_start": monday.isoformat(),
            **{name: round(value / population, 3) for name, value in zip(names, weeks[monday])},
        }
        for monday in sorted(weeks)
    ]


class AriProvider:
    """Live data is cached for 6 h and a failure for 10 min, so WHO being down costs one wait."""

    def __init__(self, transport=requests.get, clock=monotonic, snapshot_path=SNAPSHOT_PATH):
        self.transport, self.clock, self.snapshot_path = transport, clock, snapshot_path
        self.lock, self.cached, self.expires = Lock(), None, 0.0

    def _snapshot(self):
        data = json.loads(Path(self.snapshot_path).read_text(encoding="utf-8"))
        return {
            "weeks": data["weeks"],
            "backtest": data["backtest"],
            "data_mode": "snapshot",
            "data_retrieved_at": data["retrieved_at"],
        }

    def _live(self, snapshot):
        today = datetime.now(timezone.utc).date()
        response = self.transport(URL, params=query(today), timeout=(3, 12), allow_redirects=False)
        if response.status_code != 200:
            raise RuntimeError("Health data source unavailable")
        weeks = parse_weeks(response.json()["value"], today)
        # A gappy or older answer is incomplete: the saved copy is better.
        older = bool(weeks) and weeks[-1]["week_start"] < snapshot["weeks"][-1]["week_start"]
        if not recent_history(weeks) or older:
            raise RuntimeError("Health data source incomplete")
        return {
            **snapshot,
            "weeks": weeks,
            "data_mode": "live",
            "data_retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }

    def data(self):
        if self.cached and self.clock() < self.expires:
            return self.cached
        snapshot = self._snapshot()
        # While another request is fetching, answer at once with what is at hand.
        if not self.lock.acquire(blocking=False):
            return self.cached or snapshot
        try:
            try:
                self.cached, lifetime = self._live(snapshot), 6 * 3600
            except (requests.RequestException, RuntimeError, ValueError, KeyError, TypeError):
                self.cached, lifetime = snapshot, 600
            self.expires = self.clock() + lifetime
            return self.cached
        finally:
            self.lock.release()


class AriWeatherProvider(AriProvider):
    """The same cache and fallback for the weekly weather of the weather model and the chart."""

    def __init__(
        self, transport=requests.get, clock=monotonic, snapshot_path=WEATHER_SNAPSHOT_PATH
    ):
        super().__init__(transport, clock, snapshot_path)

    def _snapshot(self):
        data = json.loads(Path(self.snapshot_path).read_text(encoding="utf-8"))
        return {
            "weeks": data["weeks"],
            "data_mode": "snapshot",
            "retrieved_at": data["retrieved_at"],
        }

    def _live(self, snapshot):
        today = datetime.now(timezone.utc).date()
        response = self.transport(
            WEATHER_URL, params=weather_query(today), timeout=(3, 6), allow_redirects=False
        )
        if response.status_code != 200:
            raise RuntimeError("Weather source unavailable")
        weeks = parse_weather(response.json(), today)
        if not weeks or weeks[-1]["week_start"] < snapshot["weeks"][-1]["week_start"]:
            raise RuntimeError("Weather source incomplete")
        return {
            "weeks": weeks,
            "data_mode": "live",
            "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
