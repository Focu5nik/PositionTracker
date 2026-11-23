# PositionTracker

Трекер позиций филиалов в локальной поисковой выдаче. Демо Coffee Demo охватывает три филиала, два поисковых запроса и сетку 5×5 на филиал. Один запуск даёт 150 проверок на синтетической платформе `fake_maps`.

В **v0.5** Tracker рассчитывает геосетки WGS84 для предварительного просмотра.

## Локальный запуск

Понадобится Docker с плагином Compose и Linux-контейнерами. Из корня проекта в PowerShell выполни:

```powershell
Copy-Item .env.example .env
docker compose up --build --wait
docker compose exec -T monolith python -m apps.monolith.manage migrate
docker compose exec -T tracker python -m alembic upgrade head
```

Копируй `.env.example` только при первом запуске. Значения в нём предназначены для локальной разработки. Базы и учётные данные RabbitMQ инициализируются при первом запуске с пустыми томами. Имеющиеся данные сохраняются при `docker compose down`.

| Сервис | Имя в сети Compose | Адрес с хоста |
|---|---|---|
| Django | `monolith:8000` | `http://localhost:8000` |
| FastAPI | `tracker:8000` | `http://localhost:8001` |
| PostgreSQL | `postgres:5432` | — |
| RabbitMQ | `rabbitmq:5672` | `http://localhost:15672` для веб-интерфейса |

Для входа в RabbitMQ используй `RABBITMQ_USER` и `RABBITMQ_PASSWORD` из `.env`. Имя базы и роль Django задаются через `MONOLITH_DB_NAME` и `MONOLITH_DB_USER`, FastAPI — через `TRACKER_DB_NAME` и `TRACKER_DB_USER`. Compose передаёт эти параметры приложениям и SQL инициализации PostgreSQL. `migrate` применяет встроенные Django-миграции и создаёт четыре таблицы каталога в базе монолита. Откат через `python -m apps.monolith.manage migrate catalog zero` удаляет таблицы каталога и их данные. Для проверки отката используй отдельную тестовую БД.

Если `.env` создан ранее, добавь в него четыре параметра имён из `.env.example`. Для существующего тома укажи имена уже созданных баз и ролей. Изменение имён в `.env` применяется при инициализации пустого кластера. Для переименования существующих баз и ролей сначала выполни `ALTER DATABASE ... RENAME TO ...` и `ALTER ROLE ... RENAME TO ...` при остановленных приложениях, затем обнови `.env` и пересоздай контейнеры. После переименования роли проверь её пароль, поскольку PostgreSQL сбрасывает MD5-пароль при смене имени роли.

Проверь оба приложения. `/health/live` проверяет HTTP-процесс, `/health/ready` — возможность выполнить `SELECT 1` в своей БД. При недоступной БД `/health/ready` возвращает `503`.

```powershell
curl.exe --fail --silent --show-error http://localhost:8000/health/live
curl.exe --fail --silent --show-error http://localhost:8000/health/ready
curl.exe --fail --silent --show-error http://localhost:8001/health/live
curl.exe --fail --silent --show-error http://localhost:8001/health/ready
```

## Ключи сервисных токенов Tracker

Сгенерируй пару PEM-ключей через OpenSSL. Файлы `*.local` игнорируются Git.

```powershell
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out tracker-private.pem.local
openssl pkey -in tracker-private.pem.local -pubout -out tracker-public.pem.local
```

В локальном `.env` задай `TRACKER_PRIVATE_KEY` и `TRACKER_PUBLIC_KEY`. Для каждой переменной вставь весь PEM, включая строки `BEGIN` и `END`, в одинарных кавычках с сохранением переносов строк. Compose передаёт приватный ключ монолиту, публичный ключ — Tracker.

При переходе с HS256 убери прежнюю переменную `TRACKER_DEV_SIGNING_KEY` из `.env`. Пересобери и пересоздай оба сервиса вместе командой `docker compose up --build --wait monolith tracker`. Все ранее выпущенные HS256-токены получат `401`, поэтому клиентам внутренних маршрутов потребуется новый токен.

## Внутренний маршрут Tracker

Для локального `GET /internal/v1/whoami` добавь `TRACKER_ENABLE_DEV_WHOAMI=1` в `.env` перед запуском. Для релиза оставь флаг выключенным. Tracker принимает Bearer JWT с алгоритмом RS256, `iss=positiontracker-dev`, `aud=positiontracker-tracker`, `exp`, `sub`, положительным целым `tenant_id` и списком `scopes`. Неавторизованный запрос получает `401`, токен без `tracker:whoami` получает `403`.

### Вызов из Django

После [создания демо-данных](#демо-данные-и-админка) узнай ID tenant пользователя `demo-viewer`.

```powershell
docker compose exec -T monolith python -m apps.monolith.manage shell -c "from apps.monolith.catalog.models import Membership; print(Membership.objects.get(user__username='demo-viewer', tenant__name='Coffee Demo').tenant_id)"
```

Войди как `demo-viewer` по инструкции для [браузера](#чтение-филиалов-в-браузере) и открой `http://localhost:8000/api/v1/tenants/<tenant_id>/tracker/whoami`. Django проверит членство в tenant, подпишет минутный JWT и вызовет Tracker. Ответ содержит `service`, `tenant_id`, `scopes` и `database`. Без сессии Django вернёт `403`. Для чужого или отсутствующего tenant и при выключенном флаге вернёт `404`.

### Прямой вызов Tracker

Этот пример для PowerShell выпускает минутный токен в монолите и выводит JSON-ответ Tracker.

```powershell
@'
import os
from urllib.request import Request, urlopen

from apps.monolith.tracker_tokens import issue_tracker_token
from apps.tracker_contract import WHOAMI_SCOPE

token = issue_tracker_token(
    tenant_id=7,
    scopes=[WHOAMI_SCOPE],
    private_key_pem=os.environ["TRACKER_PRIVATE_KEY"],
)
request = Request("http://tracker:8000/internal/v1/whoami", headers={"Authorization": f"Bearer {token}"})
with urlopen(request, timeout=5) as response:
    print(response.read().decode())
'@ | docker compose exec -T monolith python -
```

Ответ содержит `service`, `tenant_id`, `scopes` и имя подключённой базы `database`.

## Проекты мониторинга в Tracker

После сборки примени `docker compose exec -T tracker python -m alembic upgrade head`. Ревизия `0002` добавляет четыре таблицы проектов в базу Tracker. На тестовой базе `docker compose exec -T tracker python -m alembic downgrade 0001` удалит таблицы вместе с проектами и историей. Повторный `upgrade head` создаст пустые таблицы.

Маршруты `POST` и `GET /api/v1/projects`, а также `GET` и `PATCH /api/v1/projects/{id}` принимают сервисный токен RS256. Для GET нужен scope `tracker:projects:read`, для POST и PATCH — `tracker:projects:write`.

Проект создаётся с `config_version: 1`. Допустимы от 1 до 50 фраз длиной до 200 символов после нормализации пробелов. Регистр сохраняется. Допустимы сетки 3×3, 5×5 и 7×7 с радиусом от 100 до 10 000 м включительно. Платформа — `fake_maps`, расписание — `manual`. Для tenant `1` fixture разрешает компанию `42` и филиалы `101`, `102`, `103`.

В PATCH передай версию, которую прочитал, и изменяемые поля. При изменении сетки передай оба поля `grid`. Успешная правка создаёт следующую версию. При совпадении конфигурации версия сохраняется. При `409` перечитай проект и примени правку к актуальной конфигурации. Чужой и отсутствующий проект дают одинаковый `404`. Ошибка формы или принадлежности филиала даёт `422`.

Радиус вне допустимого диапазона в `grid` даёт `422` при создании и обновлении сетки. Проекты со старым радиусом читаются и допускают правки других полей. Для обновления сетки передай в PATCH размер и допустимый радиус. Новый радиус сохранится в следующей версии конфигурации.

Пример для PowerShell создаёт проект, читает его, меняет сетку и читает список проектов. Токен остаётся внутри процесса Python.

```powershell
@'
import os

import httpx2

from apps.monolith.tracker_tokens import issue_tracker_token
from apps.tracker_contract import PROJECTS_READ_SCOPE, PROJECTS_WRITE_SCOPE

token = issue_tracker_token(
    tenant_id=1,
    scopes=[PROJECTS_READ_SCOPE, PROJECTS_WRITE_SCOPE],
    private_key_pem=os.environ["TRACKER_PRIVATE_KEY"],
)
path = "/api/v1/projects"
with httpx2.Client(
    base_url="http://tracker:8000",
    headers={"Authorization": f"Bearer {token}"},
    timeout=5,
    trust_env=False,
) as client:
    created = client.post(path, json={
        "company_id": 42,
        "location_ids": [101],
        "keywords": [" coffee   nearby ", "takeaway coffee"],
        "platforms": ["fake_maps"],
        "grid": {"size": 5, "radius_m": 2000},
    }).raise_for_status()
    project_url = created.headers["Location"]
    current = client.get(project_url).raise_for_status().json()
    updated = client.patch(project_url, json={
        "config_version": current["config_version"],
        "grid": {"size": 7, "radius_m": 2000},
    }).raise_for_status().json()
    print(updated)
    print(client.get(path).raise_for_status().json())
'@ | docker compose exec -T monolith python -
```

## Предварительный просмотр геосетки

`POST /api/v1/grids/preview` принимает сервисный токен RS256 со scope `tracker:projects:read`. Тело запроса для филиала 101:

```json
{"center_lat": 55.7558, "center_lon": 37.6176, "size": 5, "radius_m": 2000}
```

При успехе Tracker возвращает `200` и объект с массивом `points`. Для этого запроса в массиве 25 элементов. Центральная точка имеет индекс 12:

```json
{"row": 2, "col": 2, "latitude": 55.7558, "longitude": 37.6176, "key": "2:2"}
```

Строки и столбцы нумеруются от нуля. Массив упорядочен по строкам, внутри строки столбцы идут слева направо. Ключ `row:col` уникален в пределах сетки. Клиент передаёт широту в диапазоне [−90°, 90°], долготу в диапазоне [−180°, 180°], размер 3, 5 или 7 и радиус от 100 до 10 000 м включительно. Середины сторон находятся на расстоянии `radius_m` от центра, углы — на расстоянии `√2 × radius_m`.

Предпросмотр поддерживает переход через антимеридиан и оба полюса. В центральной точке сохраняются входные координаты. Для остальных точек долгота приводится к диапазону [−180°, 180°). На полюсе входная долгота задаёт ориентацию сетки. Запрос выполняется без обращения к БД. Ошибки авторизации, scope и входных данных дают `401`, `403` и `422` соответственно.

## Ручной запуск мониторинга

`POST /api/v1/projects/{id}/runs` требует сервисный токен со scope `tracker:projects:write` и один заголовок `Idempotency-Key`. Ключ чувствителен к регистру и содержит от 1 до 128 символов из `A–Z`, `a–z`, `0–9`, `.`, `_`, `~`, `-`. Отправь POST без тела. Для нового ключа Tracker фиксирует текущую версию проекта. Любое непустое тело, включая JSON с `config_version`, даёт `422`.

После записи в PostgreSQL Tracker возвращает `202 Accepted` и `Location: /api/v1/runs/{run_id}`.

```json
{"run_id": "43471bb2-39a2-4e42-b51b-65b8703f7801", "status": "PENDING", "config_version": 1}
```

При повторе для того же проекта отправь исходный ключ. Tracker вернёт исходный запуск и его версию даже после PATCH проекта. Для нового запуска используй новый ключ. Если старый проект использует радиус вне диапазона 100–10 000 м, новый запуск вернёт `409` до правки сетки через PATCH.

`GET /api/v1/runs/{run_id}` требует scope `tracker:projects:read` и возвращает `200` со статусом `PENDING`, временем приёма и полем `config` из закреплённой версии. В `config` входят ID компании, фразы, филиалы с координатами центров и ID целевых карточек, параметры сетки, платформа и расписание. Геоточки будет материализовать Planner при создании проверок. У `started_at` и `finished_at` начальное значение `null`. Отсутствующие и чужие проекты и запуски возвращают `404`.

Перед использованием маршрутов примени `python -m alembic upgrade head` в окружении Tracker. Миграция `0003` создаёт `tracking_runs` со ссылкой на версию проекта. Откат `python -m alembic downgrade 0002` удаляет сохранённые запуски. Если в одноразовой локальной БД уже применялась черновая `0003` с JSONB, откати её до `0002` и примени новую `0003`. Для БД, где эти запуски нужно сохранить, потребуется отдельная миграция данных.

## Демо-данные и админка

После `migrate` создай данные Coffee Demo и отдельного администратора Django.

```powershell
docker compose exec monolith python -m apps.monolith.manage seed_demo
docker compose exec monolith python -m apps.monolith.manage createsuperuser
```

`seed_demo` запросит пароли для `demo-owner` и `demo-viewer` и выведет ID компании. Команда создаёт один tenant, одну компанию и два филиала. Повторный запуск на готовом наборе сохраняет учётные записи и пароли. Для запуска без терминала передай в окружение контейнера `DEMO_OWNER_PASSWORD` и `DEMO_VIEWER_PASSWORD`.

Админка доступна на [localhost:8000/admin/](http://localhost:8000/admin/). Для входа используй администратора, созданного через `createsuperuser`. Демо-пользователи имеют доступ к каталогу через API. Админка использует права сотрудников Django на модели.

## Чтение филиалов в браузере

1. Открой `http://localhost:8000/api/v1/companies/<id>/locations`, подставив ID компании из `seed_demo`.
2. Нажми **Log in** справа сверху. Войди как `demo-owner` или `demo-viewer`. DRF вернёт тебя на страницу списка и покажет HTTP-статус и тело ответа.
3. Возьми `id` из списка и открой `http://localhost:8000/api/v1/locations/<id>`. Для JSON добавь `?format=json`. Для выхода нажми на имя пользователя и выбери **Log out**. Используй окно инкогнито, чтобы проверить API с отдельной от админки сессией.

## Чтение филиалов из PowerShell

`GET /api/v1/auth/csrf` устанавливает cookie `csrftoken` и возвращает `csrfToken`. `POST /api/v1/auth/login` принимает JSON с `username` и `password`, CSRF-cookie и заголовок `X-CSRFToken`. При успешном входе сервер устанавливает `sessionid` и возвращает новый CSRF-токен. `POST /api/v1/auth/logout` с этим токеном завершает сессию и возвращает `204`.

В примере PowerShell запросит пароль интерактивно. Подставь ID компании из вывода `seed_demo`.

```powershell
$base = 'http://localhost:8000'
$companyId = Read-Host 'Company ID from seed_demo'
$csrf = Invoke-RestMethod "$base/api/v1/auth/csrf" -SessionVariable positionSession
$credentials = Get-Credential -UserName 'demo-owner' -Message 'Coffee Demo'
$login = Invoke-RestMethod "$base/api/v1/auth/login" -Method Post -WebSession $positionSession `
    -ContentType 'application/json' -Headers @{ 'X-CSRFToken' = $csrf.csrfToken } `
    -Body (@{ username = $credentials.UserName; password = $credentials.GetNetworkCredential().Password } | ConvertTo-Json)
Invoke-RestMethod "$base/api/v1/companies/$companyId/locations" -WebSession $positionSession
Invoke-RestMethod "$base/api/v1/auth/logout" -Method Post -WebSession $positionSession `
    -Headers @{ 'X-CSRFToken' = $login.csrfToken }
```

Без сессии каталог возвращает `403`. С сессией запрос `GET /api/v1/locations/{id}` возвращает `404` для чужого или отсутствующего филиала. Список для чужой, отсутствующей или пустой компании возвращает `200` и `[]`.

## Команды разработки

| Make | Эквивалент для PowerShell |
|---|---|
| `make up` | `docker compose up --build --wait` |
| `make down` | `docker compose down` |
| `make logs` | `docker compose logs --tail=100` |
| `make migrate` | `docker compose exec -T monolith python -m apps.monolith.manage migrate` и `docker compose exec -T tracker python -m alembic upgrade head` |
| `make test` | `docker compose run --build --rm -T --no-deps -e TRACKER_ENABLE_DEV_WHOAMI=0 monolith python -m pytest` |
| `make lint` | `docker compose run --build --rm -T --no-deps monolith ruff check apps tests` и `docker compose run --rm -T --no-deps monolith mypy` |
| `make smoke` | `docker compose exec -T -e RUN_COMPOSE_TESTS=1 -e DJANGO_SETTINGS_MODULE=apps.monolith.config.settings monolith python -m pytest tests/test_compose.py`, `docker compose exec -T -e RUN_COMPOSE_TESTS=1 tracker python -m pytest tests/test_compose.py` и `docker compose exec -T -e RUN_TRACKER_DB_TESTS=1 tracker python -m pytest tests/test_tracker_projects.py tests/test_tracker_runs.py` |

`make test` проверяет HTTP-контракты, изоляцию каталога на SQLite в памяти, токены Tracker и границы транзакции. После `make up` и `make migrate` команда `make smoke` проверяет изоляцию баз, ревизию Alembic, HTTP-ответ Tracker и интерфейс RabbitMQ. Тесты проектов и запусков используют временные схемы PostgreSQL для проверки версий, конкурентной записи, повторов и миграций. При включённом dev-флаге добавляется сквозная проверка от входа в Django до ответа Tracker.

В WSL с Windows Docker CLI можно передать `DOCKER=docker.exe`, например `make DOCKER=docker.exe up`.

## Материалы проекта

- [Спецификация](docs/product-spec.md) содержит сценарий, Mermaid-диаграммы, правила ранжирования и критерии приёмки.
- [Архитектурные решения](docs/adr/) описывают границы Django и FastAPI, источник отчётов и доставку команд.
- [Филиалы](fixtures/companies.json) и [эталонные выдачи](fixtures/fake_provider_results.json) задают входы и ожидаемые метрики.
- [История изменений](CHANGELOG.md).
