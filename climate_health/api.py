"""Versioned JSON API. Reads MySQL; no schema creation or data writes."""

import os
from datetime import date, datetime, timedelta, timezone

from flask import Blueprint, current_app, jsonify, request
from werkzeug.exceptions import HTTPException

from .ari import (
    ATTRIBUTION_URL,
    SOURCE,
    TERMS,
    AriProvider,
    AriWeatherProvider,
    recent_history,
)
from .hri_interval import WEEK_CALIBRATION_PATH, interval_for
from .ml_client import ARI_HORIZON_WEEKS, MLClient
from .rate_limit import WindowLimiter
from .repository import ClimateRepository, schema_report
from .services import analyze_hri
from .validation import bounded_integer, finite_number
from .weather import CachedWeatherProvider
from .open_meteo import OpenMeteoProvider


def create_api(get_connection, weather_provider=None, ari_provider=None, ari_weather_provider=None):
    api = Blueprint("api_v1", __name__, url_prefix="/api/v1")
    limiter = WindowLimiter(60, 60)
    weather = weather_provider or CachedWeatherProvider(lambda: os.getenv("OPENWEATHER_API_KEY"))
    open_meteo = OpenMeteoProvider()
    ari_data = ari_provider or AriProvider()
    ari_weather = ari_weather_provider or AriWeatherProvider()

    def success(data, **meta):
        return jsonify(
            data=data,
            meta={
                "api_version": "v1",
                "received_at": datetime.now(timezone.utc).isoformat(),
                **meta,
            },
        )

    def failure(code, message, status):
        return jsonify(error={"code": code, "message": message}), status

    @api.before_request
    def rate_limit():
        if not limiter.allow(request.remote_addr or "unknown"):
            response, status = failure("rate_limited", "Забагато запитів; повторіть пізніше", 429)
            return response, status, {"Retry-After": "60"}

    @api.errorhandler(ValueError)
    def invalid(error):
        return failure("invalid_request", str(error), 400)

    @api.errorhandler(HTTPException)
    def http_error(error):
        return failure("http_error", "Некоректний HTTP-запит", error.code)

    @api.errorhandler(Exception)
    def dependency_error(error):
        # Types only: messages may carry database hosts or upstream URLs.
        cause = error.__cause__ or error.__context__
        current_app.logger.warning(
            "Versioned API dependency unavailable: %s %s (cause: %s)",
            request.path,
            type(error).__name__,
            type(cause).__name__ if cause else "none",
        )
        return failure("dependency_unavailable", "Сервіс тимчасово недоступний", 503)

    @api.get("/status")
    def status():
        return success(
            {
                "status": "ok",
                "database_writes_enabled": False,
                "prediction_status": "model_unavailable",
            }
        )

    @api.get("/schema")
    def schema():
        report = schema_report(get_connection())
        if not report["compatible"]:
            return failure("schema_incompatible", "Структура БД потребує перевірки", 503)
        return success(report)

    @api.get("/observations")
    def observations():
        limit = bounded_integer(request.args.get("limit", "50"), "limit", 1, 200)
        after_id = bounded_integer(request.args.get("after_id", "0"), "after_id", 0, 2**63 - 1)
        year = request.args.get("year")
        month = request.args.get("month")
        if year is not None:
            year = bounded_integer(year, "year", 1800, 2200)
        if month is not None:
            month = bounded_integer(month, "month", 1, 12)
        rows, next_id = ClimateRepository(get_connection()).observations(
            after_id, limit, year, month
        )
        return success(
            rows,
            next_after_id=next_id,
            limit=limit,
            source="mysql:climate_data",
            geography="unspecified",
            units={"avg_temp": "degC", "solar_irradiance": "W/m2", "humidity": "%"},
        )

    @api.get("/places")
    def places():
        bounds = [
            finite_number(request.args.get(name), name, low, high)
            for name, low, high in [
                ("south", -90, 90),
                ("north", -90, 90),
                ("west", -180, 180),
                ("east", -180, 180),
            ]
        ]
        if bounds[0] > bounds[1] or bounds[2] > bounds[3]:
            raise ValueError("Некоректні межі карти")
        limit = bounded_integer(request.args.get("limit", "100"), "limit", 1, 1000)
        return success(ClimateRepository(get_connection()).places(*bounds, limit))

    @api.get("/places/search")
    def search_places():
        query = request.args.get("q", "").strip()
        if not 2 <= len(query) <= 100:
            raise ValueError("Введіть від 2 до 100 символів назви")
        limit = bounded_integer(request.args.get("limit", "10"), "limit", 1, 20)
        return success(
            ClimateRepository(get_connection()).search_places(query, limit),
            source="mysql:ua_places",
        )

    @api.post("/hri")
    def hri():
        return success(analyze_hri(request.get_json()))

    @api.get("/weather")
    def current_weather():
        if "lat" in request.args or "lon" in request.args:
            if "city" in request.args:
                raise ValueError("Передайте місто або координати, не обидва варіанти")
            lat = finite_number(request.args.get("lat"), "lat", -90, 90)
            lon = finite_number(request.args.get("lon"), "lon", -180, 180)
            try:
                data = open_meteo.coordinates(lat, lon)
            except (ValueError, KeyError, TypeError) as error:
                raise RuntimeError("Invalid weather source data") from error
            return success(
                data,
                source="Open-Meteo",
                license="CC-BY-4.0",
                attribution_url="https://open-meteo.com/",
                cache_ttl_seconds=300,
            )
        data = weather.city(request.args.get("city"))
        return success(
            data,
            source="OpenWeather",
            solar_method="cloud_cover_approximation",
            cache_ttl_seconds=300,
        )

    def model_forecast(method):
        """(data, None) from Open-Meteo history and the ML service, or (None, failure)."""
        lat = finite_number(request.args.get("lat"), "lat", -90, 90)
        lon = finite_number(request.args.get("lon"), "lon", -180, 180)
        try:
            history = open_meteo.daily_history(lat, lon)
        except (ValueError, KeyError, TypeError, IndexError) as error:
            raise RuntimeError("Invalid weather source data") from error
        client = MLClient(os.getenv("ML_SERVICE_URL"), os.getenv("ML_SERVICE_TOKEN"))
        result, reason = getattr(client, method)({"lat": lat, "lon": lon, "history": history})
        if reason == "unsupported_input":
            return None, failure(reason, "Модель навчена лише для території України", 422)
        if reason:
            return None, failure(reason, "Прогнозна модель недоступна", 503)
        data = {**result, "lat": lat, "lon": lon, "history": history, "medical_prediction": False}
        return data, None

    def forecast_success(data):
        return success(
            data,
            source="Open-Meteo",
            license="CC-BY-4.0",
            attribution_url="https://open-meteo.com/",
        )

    def with_hri(row, model_version, **calibration):
        hri = analyze_hri(row["values"])
        interval = interval_for(hri["hri"], row["target_date"], model_version, **calibration)
        return {**row, "hri": hri, "hri_interval": interval}

    @api.get("/forecast")
    def weather_forecast():
        data, error = model_forecast("forecast")
        return error or forecast_success(with_hri(data, data["model_version"]))

    @api.get("/forecast/week")
    def week_forecast():
        data, error = model_forecast("forecast_week")
        if error:
            return error
        # Day 1 comes from the next-day model, so it takes that model's calibration.
        data["days"] = [
            with_hri(
                row,
                row["model_version"],
                **({} if row["day"] == 1 else {"path": WEEK_CALIBRATION_PATH, "day": row["day"]}),
            )
            for row in data["days"]
        ]
        return forecast_success(data)

    def ari_forecast(history, naive, weather=None):
        """(forecast, None) or (None, reason) from the ML service; never a substitute value."""
        client = MLClient(os.getenv("ML_SERVICE_URL"), os.getenv("ML_SERVICE_TOKEN"))
        result, failed = client.forecast_ari(history, weather)
        if not result:
            return None, (
                "insufficient_history" if failed == "unsupported_input" else "model_unavailable"
            )
        return {
            **result,
            "horizon_weeks": ARI_HORIZON_WEEKS,
            "naive_baseline_rate_per_100k": naive,
            "weather_in_model": weather is not None,
        }, None

    def observed_weather():
        try:
            return ari_weather.data()
        except (OSError, ValueError, KeyError):
            return {"weeks": [], "data_mode": "unavailable", "retrieved_at": None}

    @api.get("/health/ari")
    def weekly_ari():
        data = ari_data.data()
        weeks = data["weeks"]
        naive = weeks[-1]["rate_per_100k"]
        weather = observed_weather()
        by_week = {row["week_start"]: row for row in weather["weeks"]}
        history = recent_history(weeks)
        plain = with_weather = None
        plain_reason = weather_reason = "insufficient_history"
        if history:
            plain, plain_reason = ari_forecast(history, naive)
            target = date.fromisoformat(history[-1]["week_start"]) + timedelta(
                weeks=ARI_HORIZON_WEEKS
            )
            inputs = [by_week.get((target - timedelta(weeks=lag)).isoformat()) for lag in (2, 1)]
            if all(inputs):
                with_weather, weather_reason = ari_forecast(history, naive, inputs)
            else:
                weather_reason = "weather_unavailable"
        temperatures = {week: round(row["temperature_c"], 1) for week, row in by_week.items()}
        return success(
            {
                **data,
                "weeks": [
                    {**row, "temp_mean_c": temperatures.get(row["week_start"])} for row in weeks
                ],
                "latest_week_start": weeks[-1]["week_start"],
                "forecast": plain,
                "forecast_unavailable_reason": plain_reason,
                "forecast_with_weather": with_weather,
                "forecast_with_weather_unavailable_reason": weather_reason,
                "weather": {
                    "source": "Open-Meteo",
                    "license": "CC-BY-4.0",
                    "attribution_url": "https://open-meteo.com/",
                    "description": "Population-weighted weekly mean of 6 large cities",
                    "data_mode": weather["data_mode"],
                    "retrieved_at": weather["retrieved_at"],
                },
                "weather_in_model": False,
                "medical_prediction": False,
            },
            source=SOURCE,
            attribution_url=ATTRIBUTION_URL,
            terms=TERMS,
        )

    @api.post("/predictions")
    def prediction():
        payload = request.get_json()
        result = MLClient(os.getenv("ML_SERVICE_URL"), os.getenv("ML_SERVICE_TOKEN")).predict(
            payload
        )
        return jsonify(data=result, meta={"api_version": "v1"}), 503

    return api
