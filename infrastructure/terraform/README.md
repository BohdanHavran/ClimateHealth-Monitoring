# ClimateHealth — єдиний Terraform root

Один корінь і одинадцять модулів. Зараз є лише оточення `dev` (демонстраційний стенд). Оточення відрізняються тільки файлами в `env/`: значеннями змінних (`<оточення>.tfvars`) і параметрами бекенду (`<оточення>_be.config`), тож нове оточення — це ще одна пара таких файлів. Секрети в `env/` не зберігаються.

```text
terraform/
  main.tf  backend.tf  provider.tf  data.tf  variable.tf  output.tf
  env/
    dev.tfvars   dev_be.config      # значення змінних і S3-бекенд dev
  modules/
    networking/       # VPC, три публічні та дві приватні підмережі, маршрути, базові SG (alb, hosts, database)
    acm-certificate/  # сертифікат ACM з DNS-перевіркою
    ecr/              # незмінні репозиторії backend і ML
    frontend/         # приватний S3, OAC, CloudFront
    mysql/            # захищений приватний RDS MySQL
    alb/              # балансувальник і HTTPS-слухач (за потреби); маршрути додають сервіси
    ecs-cluster/      # кластер ECS: FARGATE, FARGATE_SPOT, групи хостів EC2 і EC2_SPOT (за потреби)
    ecs-service/      # один сервіс: task definition, роль виконання, target group і правило ALB, Cloud Map, autoscaling
    service-discovery/ # приватна DNS-зона Cloud Map для імен сервісів у VPC
    private-tls/      # приватний CA і серверний сертифікат ML, ключ у SSM SecureString
    security-groups/  # SG сервісів awsvpc і всі правила SG з tfvars
```

Кластер і кожний сервіс оновлюються окремо: нове зображення backend змінює лише `module.service["backend"]`, нове зображення ML лише `module.service["ml"]`, а тип чи кількість хостів лише `module.cluster`. `ecs-service` викликається в `main.tf` один раз із `for_each`. Усі сервіси описує змінна `services` у `env/<оточення>.tfvars`: ключ мапи (`backend`, `ml`) є ім'ям сервісу, а в блоці задаються `type`, `image`, `environment`, `secrets`, `container_port`, `host_port`, `app_protocol`, `cpu`, `memory`, `desired_count`, `health_check`, `alb_target_group`, `autoscaling`.

`type = "external"` означає сервіс за балансувальником: режим `bridge`, власна target group і правило на HTTPS-слухачі. Правило пропускає запит, якщо заголовок `Host` дорівнює `<alb_target_group.dns_name>.<домен>`. Доступ до ALB обмежує його група безпеки: порт 443 відкритий лише для адрес CloudFront (керований prefix list). DNS-запис Terraform не створює, бо зона в dynv6. CloudFront передає в `Host` ім'я origin, тому `dns_name` має збігатися з першою міткою `origin_hostname`. `type = "internal"` означає внутрішній сервіс без домену й балансувальника: режим `awsvpc`, ім'я `<ключ>.<проєкт>-<оточення>.internal` у Cloud Map. `autoscaling` задає `min_capacity`, `max_capacity` і цілі `cpu_target` та/або `memory_target` у відсотках. `force_new_deployment = true` перезапускає задачі сервісу на кожному apply, навіть без змін; зазвичай лишається `false`.

Кластер описує блок `cluster`. `default_capacity` задає, де працюють сервіси без власного `capacity`: ключі `FARGATE`, `FARGATE_SPOT`, `EC2` (хости on-demand) і `EC2_SPOT` (хости Spot), у кожного `weight` (частка задач) і `base` (скільки задач спершу ставиться саме туди). AWS не дозволяє змішувати Fargate і EC2 в одній стратегії, тому поділ «половина на Fargate, половина на хостах» для одного сервісу неможливий: змішують FARGATE з FARGATE_SPOT або EC2 з EC2_SPOT, а різні сервіси можуть працювати на різних типах. Блок `ec2` описує хости (AMI, тип, резерв пам'яті, диск, `min`/`max` окремо для on-demand і Spot); групи хостів створюються лише тоді, коли їх використовує увімкнений сервіс. На Fargate кожен сервіс працює в режимі `awsvpc` з публічною IP-адресою, бо NAT у VPC немає; задача на Fargate оплачується посекундно, а кожна публічна IPv4-адреса окремо.

Групи безпеки керуються з tfvars: `alb.security_group`, `cluster.security_group` (хости та сервіси в режимі `bridge`) і `services.<ключ>.security_group` (власна група сервісу в режимі `awsvpc`). Правило має рівно одне джерело чи ціль: `cidr`, `prefix_list` або `security_group` (`alb`, `hosts`, `database` чи ключ сервісу). Зв'язок між двома групами пишеться один раз, як egress того, хто з'єднується; відповідний ingress Terraform додає сам. Правило ALB до кожного сервісу `external` теж додається автоматично, з правильним портом для `bridge` чи `awsvpc`. Правила до вимкненого сервісу пропускаються. Логіку перевіряє `terraform test` у `modules/security-groups`. Блок `alb` задає ще TLS-політику, `idle_timeout` і захист від видалення.

Кожний модуль має `terraform.tf` (версія провайдера), `variables.tf`, `main.tf` і `outputs.tf`; усі змінні та виходи мають `description`.

## Запуск за оточенням

State лежить у S3 (`backend.tf` містить порожній `backend "s3" {}`, решту дає `*_be.config`). HCP Terraform не використовується. Plan і apply виконує GitHub Actions (`.github/workflows/terraform-ci.yml`): push у `infrastructure/terraform/**` дає лише plan, apply запускається через Run workflow з `apply = true`, а нові образи з `application-ci.yml` застосовуються автоматично, якщо план змінює тільки `module.service[...]`. Вручну з власного термінала (з ключами AWS):

```powershell
cd infrastructure/terraform
terraform init -reconfigure -backend-config=env/dev_be.config
terraform plan  -var-file=env/dev.tfvars -out=tfplan
terraform apply tfplan
```

Для іншого оточення додай `env/<оточення>.tfvars` і `env/<оточення>_be.config` з окремим ключем state і повтори `init -reconfigure`, щоб не працювати зі state іншого оточення.

Перед комітом: `pre-commit run --all-files` (`terraform fmt`, `validate`, `tflint`). Конфіги не перевірялися в цьому середовищі, бо `pre-commit` і `tflint` не встановлено.

Два сервіси ECS. `backend` (256 CPU, 1024 МіБ) за замовчуванням працює на хостах EC2 Spot у режимі `bridge` з адресою й виходом у інтернет самого хоста, бо ходить у зовнішні API погоди, а NAT у проєкті немає. `ml` (256 CPU, 512 МіБ) працює в режимі `awsvpc` з власною групою безпеки: порт 8001 відкритий лише для backend. Backend знаходить його за приватним іменем `ml.<проєкт>-<оточення>.internal` (Cloud Map) і звертається за `https://`. Якщо перевести ML на Fargate, йому треба додати egress 443 для ECR і SSM.

Сертифікат ML видає Terraform (`private-tls`). Приватний ключ сервера лежить у state і в SSM SecureString, тому доступ до state треба обмежити; контейнер ML ключ не створює. Хост t3.small дає лише два мережеві інтерфейси задач. `ECS_RESERVED_MEMORY=256`, щоб 1536 МіБ двох задач помістилися на t3.small; з грудня 2026 року обидва сервіси працюють на стенді `dev` (<https://www.climatehealth.dynv6.net>).

Змінні та runbook лишаються в локальній документації.

Змінні `environment` і `aws_region` задає `env/<оточення>.tfvars`. Базове ім’я ресурсів має формат `climatehealth-<environment>`.

Базовий Apply створює RDS, поки жоден сервіс не вимкнено (`enabled = false`), тому витрати починаються вже на цьому етапі. GitHub Actions не керує ECS task definition.

Автоматичні бекапи RDS зберігаються 1 день: AWS Free plan відхилив 7 днів. Після переходу на платний план строк можна збільшити.

## Запуск API через dynv6

1. У зоні dynv6 обери два піддомени, наприклад `app.<зона>` для CloudFront і `api-origin.<зона>` для ALB. Застосунок викликає `/api/*` через CloudFront.
2. Передай `origin_hostname` (наприклад, `api.<зона>`). Terraform створить у ACM (`eu-north-1`) сертифікат на зону та `*.<зона>` з DNS-перевіркою. Додай CNAME з виходу `acm_validation_records` у dynv6 (значення із крапкою в кінці) і збережи його для поновлення.
3. Опублікуй образи API (з пакетом CA RDS для Стокгольма за шляхом `/app/infrastructure/certificates/rds-eu-north-1-bundle.crt`) та ML через завдання `images` у CI (`.github/workflows/application-ci.yml`). Створи SSM-параметр `ML_SERVICE_TOKEN`. Впиши обидва образи у поле `image` (digest `@sha256:…` або тег із SHA коміту `:<40 hex>`: репозиторії ECR незмінні) сервісів `services` в `env/<оточення>.tfvars`, задай решту змінних ECS і постав `enabled = true` потрібним сервісам з `desired_count = 0`. Виконай Plan/Apply і перевір прив’язку ECS Capacity Provider.
4. У dynv6 додай CNAME `api-origin.<зона>` на вихід `alb_dns`. Коли запис резолвиться публічно і сертифікат має статус `Issued`, постав `desired_count = 1` у сервісі `backend`. Цей Apply запускає задачу ECS і додає `/api/*` до CloudFront. ASG використовує тільки Spot у трьох зонах доступності. За відсутності Spot у всіх трьох API може бути недоступний.

Якщо старий `aws_route53_record.origin` уже є у state, HCP Plan покаже його видалення. Перевір, що чинний DNS-маршрут замінено, перед підтвердженням Apply.

## Власний HTTPS-домен для CloudFront

CloudFront бере сертифікати ACM лише з `us-east-1`, а акаунт, створений через новий «Sign up for AWS», працює тільки в одному регіоні (тут `eu-north-1`). Консоль ACM в `us-east-1` для нього закрита, але майстер CloudFront (Distribution → Domains → Add domain) сам створює там сертифікат і показує його ARN. Цей сертифікат живе поза Terraform, а Terraform лише передає його ARN у розподіл через глобальний API CloudFront.

1. У майстрі CloudFront додай `www.<зона>`, створи сертифікат на `*.<зона>` і скопіюй ARN. Майстер не завершуй (Cancel): alias і сертифікат прописує Terraform.
2. Запис DNS-валідації для `<зона>` і `*.<зона>` той самий, що в сертифіката ALB, тож у dynv6 він уже є. ACM поновлює сертифікат сам, поки цей CNAME на місці.
3. В `env/<оточення>.tfvars` вкажи `frontend_domain = { hostname = "www.<зона>", certificate_arn = "<ARN>" }`, виконай `plan` і `apply`.
4. У dynv6 додай CNAME `www` на вихід `cloudfront_domain` з крапкою в кінці. Вершину зони (`<зона>` без префікса) на CloudFront не направити: dynv6 дозволяє там лише A і AAAA, а постійної IP-адреси CloudFront не має.
