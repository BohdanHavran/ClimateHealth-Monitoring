# CI/CD — варіант B

Активні Application checks та Secret check збережено без змін: Python/API/MLcontracts, Ruff, React/lint/TypeScript/build, disposable MySQL у GitHub-hosted job. Домашня MySQL не є CI target. Terraform source workflow перевіряє Python lexical/module contracts у `infrastructure/terraform`, не запускає Terraform.

## Образи (завдання `images`)

Після тестів сервера й клієнта завдання збирає образ вебсервера (`Dockerfile`, `.dockerignore`) та ML-сервісу (`infrastructure/docker/ml.Dockerfile` з власним `ml.Dockerfile.dockerignore`), позначає їх SHA коміту, сканує Trivy і зупиняється за вразливостей HIGH чи CRITICAL. Потім запускає обидва контейнери з `--link ml` і спільним томом, перевіряє `/health/live`, відповідь 401 без токена та прогноз по HTTPS.

Публікація в ECR виконується лише для `main` і лише коли в репозиторії задано змінні:

| Змінна репозиторію | Значення |
|---|---|
| `AWS_ECR_PUSH_ROLE_ARN` | ARN ролі IAM для OIDC; без нього образи не публікуються |
| `AWS_ACCOUNT_ID` | 12 цифр облікового запису з репозиторіями ECR |

Роль і постачальника OIDC `token.actions.githubusercontent.com` створює власник облікового запису. Зразки: [довіра](../infrastructure/ci/github-ecr-publish-trust.json.example), [права](../infrastructure/ci/github-ecr-publish-policy.json.example). Репозиторії, створені після 15.07.2026, за замовчуванням отримують `sub` з числовими ID власника та репозиторію; перед створенням ролі перевірте формат у налаштуваннях OIDC репозиторію. Репозиторії ECR `climatehealth-dev-backend` і `climatehealth-dev-ml` має вже створити Terraform. Дайджести з підсумку запуску передаються в HCP як `backend_image` та `ml_image`.

## Чернетка релізу

`infrastructure/ci/application-release.yml.example` — НЕ активний workflow, додатково if:false. Після окремого дозволу майбутній release може збирати/публікувати backend image, перевіряти scan та повертати immutable RELEASE_IMAGE digest для review. Немає RegisterTaskDefinition/UpdateService чи HCP API викликів. HCP Terraform володіє ECS task definition і service reference: digest у backend_image → reviewed remote Plan → Manual Apply. ASG desired_capacity делеговано ECS CP; min/max задає HCP. Немає конкуруючого deployment owner.

Frontend object publication у draft лишається assets immutable → index no-store → invalidation; AI release прибрано до готової моделі/приватного runtime. Deploy IAM для майбутнього image publisher повинен мати лише ECR/scanning permissions; ECS PassRole/UpdateService не потрібні. Auth user не змінювали.

Working Directory HCP `infrastructure/terraform`, VCS trigger `/infrastructure/terraform/**`. HCP state/execution/versioning залишається єдиним infrastructure workflow. Push зараз не виконано; нові віддалені CI runs не запускалися. [Runbook](terraform/VARIANT_B_REPORT.md).
