# ClimateHealth

Дослідницька система моніторингу кліматичних умов для міст України: поточна погода, прогноз на завтра, індекс погодного ризику HRI (27 нечітких правил) і карта населених пунктів. HRI оцінює погодні умови, це не медичний прогноз і не ймовірність захворювання. Нейромережа прогнозує лише погоду; медичний прогноз (`POST /api/v1/predictions`) моделі не має і чесно повертає `model_unavailable`.

Робочий стенд: <https://www.climatehealth.dynv6.net> (AWS, `eu-north-1`). Репозиторій: <https://github.com/BohdanHavran/ClimateHealth-Monitoring>, гілка `main`.

## Склад

| Частина | Де | Що робить |
|---|---|---|
| Frontend | `frontend/` (React 19, TypeScript, Vite, ECharts, React-Leaflet) | Сторінки `#dashboard`, `#map`, `#hri`, `#forecast`, `#history` |
| Backend | `climat.py`, `climate_health/` (Flask, gunicorn) | API `/api/v1/*`, читання MySQL лише в режимі `READ ONLY`, погода Open-Meteo, HRI, звернення до ML |
| ML-сервіс | `ml_service/`, `ml_pipeline/`, `models/` (FastAPI, NumPy) | Прогноз середньодобових температури, вологості й радіації (`weather-mlp-v3`, середнє п'яти MLP) |
| База | MySQL 8 (`infrastructure/docker/mysql-init/001_schema.sql`) | Довідник населених пунктів `ua_places`, історичні записи `climate_data` |
| Інфраструктура | `infrastructure/terraform/` (11 модулів) | VPC, ECS на EC2 Spot, ALB, RDS MySQL, ECR, S3 + CloudFront, Cloud Map, приватний TLS для ML |
| CI/CD | `.github/workflows/` | Тести, збирання й сканування образів, публікація в ECR, Terraform plan/apply |
| Експерименти | `scripts/train_weather_forecast.py`, `scripts/evaluate_*.py`, `experiments/` | Навчання й оцінка моделі, метрики з бутстреп-інтервалами |

```mermaid
flowchart LR
  User[Браузер] --> CF[CloudFront]
  CF -->|статичні файли| S3[(S3)]
  CF -->|/api/*| ALB[ALB, HTTPS]
  ALB --> BE[backend: Flask, ECS на EC2 Spot]
  BE -->|TLS, READ ONLY| RDS[(RDS MySQL)]
  BE --> OM[Open-Meteo]
  BE -->|https, токен, Cloud Map| ML[ml: FastAPI, ECS awsvpc]
```

## API

Backend (`api/backend.openapi.yaml`): `GET /api/v1/status`, `/schema`, `/observations`, `/places`, `/places/search?q=` (кирилиця й латиниця), `/weather?lat=&lon=`, `/forecast?lat=&lon=`, `POST /api/v1/hri`, `POST /api/v1/predictions`. Старі Jinja-сторінки `/`, `/map`, `/analyze` з `/api/hri_at`, `/api/places_in_bounds`, `/api/analyze` збережено.

ML (`api/ml.openapi.yaml`): `GET /health/live`, `POST /api/v1/forecast`, `POST /api/v1/predict`. Доступ лише з токеном `ML_SERVICE_TOKEN`.

## Прогноз погоди

`/forecast` бере з Open-Meteo сім останніх повних діб для координат, ML-сервіс повертає значення на наступну добу, backend рахує за ними HRI і конформний інтервал HRI (90 %). Модель `weather-mlp-v3`: п'ять MLP 25→64→32→3 з різними seed, прогноз є середнім їхніх змін. Інференс на NumPy з `models/weather_mlp_v3.npz`, без pickle. Модель навчена лише для території України.

Тест 2024-01-01…2026-12-13 (10780 прикладів, 10 міст), MAE:

| Метод | Температура, °C | Вологість, % | Радіація, Вт/м² |
|---|---|---|---|
| Останнє значення | 2.568 | 8.730 | 38.146 |
| Ridge | 2.348 | 7.826 | 33.496 |
| Одна MLP (v2) | 2.413 | 7.805 | 34.305 |
| Ансамбль MLP (v3) | 2.373 | 7.731 | 33.648 |

Ансамбль значуще кращий за одну мережу з усіх трьох змінних і за «останнє значення»; від Ridge значуще кращий лише з вологості. Повні результати: `experiments/weather_ensemble_metrics.json`, `experiments/hri_forecast_v3_metrics.json`.

Перенавчання (дані Open-Meteo, CC BY 4.0, лише некомерційне використання, кешуються в `data/raw/`):

```powershell
.venv/Scripts/python.exe -m pip install -r requirements-train.txt
.venv/Scripts/python.exe scripts/train_weather_forecast.py     # v2 і базові моделі
.venv/Scripts/python.exe scripts/evaluate_weather_ensemble.py  # v3: models/weather_mlp_v3.npz
.venv/Scripts/python.exe scripts/evaluate_hri_forecast.py      # калібрування інтервалу HRI
```

Останній крок обов'язковий після будь-якого перенавчання: версія моделі містить відбиток файлу, і старе калібрування до нової моделі не застосовується.

## Локальний запуск

Потрібні Python 3.12 і Node 22.12 або новіший.

```powershell
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements-dev.txt
Copy-Item .env.example .env   # лише якщо .env ще немає
.venv/Scripts/python.exe scripts/run_local.py
```

Backend слухає `http://127.0.0.1:8000`. Підключення до MySQL задають `DB_HOST`, `DB_NAME`, `DB_USER` і `DB_PASS_FILE` (файл з паролем у `.secrets/`) у `.env`. Без доступної бази працюють погода, прогноз і HRI за координатами, а пошук міст, карта та архів повертають 503.

ML-сервіс, другий термінал (той самий випадковий `ML_SERVICE_TOKEN` має бути в `.env` для Flask і в середовищі uvicorn, бо uvicorn `.env` не читає):

```powershell
$env:ML_SERVICE_TOKEN = "<той самий токен, що в .env>"
.venv/Scripts/python.exe -m uvicorn ml_service.app:app --host 127.0.0.1 --port 8001
```

Frontend, третій термінал:

```powershell
cd frontend
npm ci
npm run dev
```

Сайт відкривається на `http://127.0.0.1:5173`; Vite проксує `/api` на Flask `:8000`.

## Перевірки

```powershell
.venv/Scripts/python.exe -m unittest discover -s tests -p "test_*.py"
.venv/Scripts/python.exe -m ruff check .
.venv/Scripts/python.exe -m ruff format --check climate_health ml_service ml_pipeline climate_data_quality.py ml_contract.py
.venv/Scripts/python.exe scripts/scan_secrets.py --staged
```

У `frontend`: `npm run lint`, `npm run typecheck`, `npm test`, `npm run build`. Тести Python не звертаються до справжньої бази й мережі; три тести MySQL запускаються лише в CI з тимчасовою базою.

## Деплой

Push у `main` запускає `application-ci.yml`: визначення змінених частин, тести, збирання образів backend і ML з перевіркою Trivy, публікацію в ECR, бот-коміт нового тегу образу в `infrastructure/terraform/env/dev.tfvars`, `terraform plan` і автоматичний apply, якщо план змінює лише `module.service[...]`. Статичний сайт збирається й копіюється в S3 з інвалідацією CloudFront. Зміни в `infrastructure/terraform/**` дають лише plan; apply запускається вручну через Run workflow `terraform-ci.yml` з `apply = true`. State Terraform лежить у S3. Деталі модулів: `infrastructure/terraform/README.md`.

Через `min_healthy_percent = 0` кожна заміна задачі дає коротку перерву, приблизно до хвилини.

## Безпека

`.env`, `.secrets/`, `.venv`, архіви, сирі дані, Terraform state і plan не потрапляють у Git. Задачі ECS отримують `DB_USER`, `DB_PASS` і `ML_SERVICE_TOKEN` як secrets, сертифікат ML видає Terraform, ALB приймає запити лише від CloudFront. Первинний архів `course.zip` містить старий API-ключ OpenWeather: його не публікувати.
