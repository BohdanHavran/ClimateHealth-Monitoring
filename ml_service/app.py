import hmac
import json
import os
from functools import lru_cache

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from ml_contract import ContractError, evaluate_unavailable_request
from ml_pipeline.ari_forecast import AriModel, AriWeatherModel
from ml_pipeline.weather_forecast import WeatherModel, WeekModel

app = FastAPI(title="Climate health ML boundary", version="0.3.0", docs_url=None, redoc_url=None)


def error(code, status):
    return JSONResponse({"error": {"code": code}}, status_code=status)


async def authorized_payload(request):
    """Return (payload, None) or (None, error response); shared trust boundary."""
    token = os.getenv("ML_SERVICE_TOKEN", "")
    header = request.headers.get("authorization", "")
    if not token or not hmac.compare_digest(header.encode(), ("Bearer " + token).encode()):
        return None, error("unauthorized", 401)
    # Enforce the limit while receiving, even if Content-Length is absent.
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > 262144:
            return None, error("request_too_large", 413)
        chunks.append(chunk)
    try:
        return json.loads(b"".join(chunks)), None
    except ValueError:
        return None, error("invalid_features", 422)


@lru_cache(maxsize=1)
def weather_model():
    return WeatherModel()


@lru_cache(maxsize=1)
def week_model():
    return WeekModel()


@lru_cache(maxsize=1)
def ari_model():
    return AriModel()


@lru_cache(maxsize=1)
def ari_weather_model():
    return AriWeatherModel()


@app.get("/health/live")
def live():
    # model_status describes the health-outcome model, which does not exist.
    return {"status": "ok", "model_status": "unavailable"}


@app.post("/api/v1/predict")
async def predict(request: Request):
    payload, failure = await authorized_payload(request)
    if failure:
        return failure
    try:
        result = evaluate_unavailable_request(payload)
        if payload["feature_schema_version"] != "climate-v1":
            raise ContractError("Unsupported feature schema")
    except (ValueError, TypeError, KeyError):
        return error("invalid_features", 422)
    return JSONResponse(result, status_code=503)


@app.post("/api/v1/forecast")
async def forecast(request: Request):
    return await run_forecast(request, weather_model)


@app.post("/api/v1/forecast/week")
async def forecast_week(request: Request):
    return await run_forecast(request, week_model)


@app.post("/api/v1/forecast/ari")
async def forecast_ari(request: Request):
    return await run_ari(request, ari_model, {"history"})


@app.post("/api/v1/forecast/ari/weather")
async def forecast_ari_weather(request: Request):
    return await run_ari(request, ari_weather_model, {"history", "weather"})


async def run_ari(request, load, keys):
    payload, failure = await authorized_payload(request)
    if failure:
        return failure
    if not isinstance(payload, dict) or set(payload) != keys:
        return error("invalid_features", 422)
    try:
        model = load()
    except (OSError, ValueError, KeyError):
        return error("model_unavailable", 503)
    try:
        return model.forecast(**payload)
    except (ValueError, TypeError, KeyError):
        return error("invalid_features", 422)


async def run_forecast(request, load):
    payload, failure = await authorized_payload(request)
    if failure:
        return failure
    if not isinstance(payload, dict) or set(payload) != {"lat", "lon", "history"}:
        return error("invalid_features", 422)
    try:
        model = load()
    except (OSError, ValueError, KeyError):
        return error("model_unavailable", 503)
    try:
        return model.forecast(payload["lat"], payload["lon"], payload["history"])
    except (ValueError, TypeError):
        return error("invalid_features", 422)
