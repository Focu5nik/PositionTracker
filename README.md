# PositionTracker

Трекер позиций филиалов в локальной поисковой выдаче. Coffee Demo охватывает три филиала, два поисковых запроса и сетку 5×5 на филиал. Для демонстрации выдачи выбери `fake_maps` (150 проверок). По умолчанию внешние запросы выключены. Для `yandex_maps` доступен [экспериментальный HTTP-адаптер](#яндекс-карты). Выключенный адаптер и заглушка `2gis_maps` завершают проверку с `FAILED` и кодом `PROVIDER_NOT_IMPLEMENTED` без наблюдения и повторов.

## Быстрый старт с нуля

Понадобятся Docker с Compose и Linux-контейнерами, GNU Make и PowerShell 7.2 или новее. Выполняй команды из корня репозитория. Python и Node.js для запуска через Docker устанавливать на хост не нужно.

### 1. Подготовь окружение

Этот блок создаёт локальный `.env` из шаблона и генерирует пару ключей для запросов Django к Tracker. Существующий `.env` он оставляет без изменений. Если в нём ещё нет ключей, воспользуйся [инструкцией для OpenSSL](#ключи-сервисных-токенов-tracker).

```powershell
if (-not (Test-Path .env)) {
    $rsa = [System.Security.Cryptography.RSA]::Create(2048)
    try {
        $template = Get-Content .env.example -Raw
        $template = $template.Replace('TRACKER_PRIVATE_KEY=', "TRACKER_PRIVATE_KEY='$($rsa.ExportPkcs8PrivateKeyPem())'")
        $template.Replace('TRACKER_PUBLIC_KEY=', "TRACKER_PUBLIC_KEY='$($rsa.ExportSubjectPublicKeyInfoPem())'") |
            Set-Content .env -Encoding utf8NoBOM -NoNewline
    } finally {
        $rsa.Dispose()
        Remove-Variable template -ErrorAction SilentlyContinue
    }
}
```

### 2. Запусти сервисы и заполни БД

Выполни команды по порядку. После каждой дождись успешного завершения.

```powershell
make up
make migrate
make seed-demo
make seed-companies
```

| Команда | Что произойдёт |
|---|---|
| `make up` | Compose соберёт образы, запустит сервисы и дождётся их готовности. |
| `make migrate` | Django и Alembic применят миграции к базам монолита и Tracker. |
| `make seed-demo` | При первом запуске задай пароли для `demo-owner` и `demo-viewer`. Появится Coffee Demo с тремя филиалами. |
| `make seed-companies` | Импортирует все компании из [fixtures/data.csv](fixtures/data.csv) для существующего `demo-owner`. В текущем файле у «Светофора» 12 филиалов и 24 карточки Яндекса и 2ГИС. |

Обе команды заполнения можно повторять. Пароли сохранятся. Импорт выводит сводку по каждой компании. Для неизменённого «Светофора» она покажет `new=0 unchanged=12 new_listings=0`. Импорт не обращается к картам и не запускает замеры.

### 3. Проверь результат

Открой [кабинет владельца](http://localhost:8000/monitoring/) и войди как `demo-owner` с паролем из шага 2. В списке должны быть **Coffee Demo** и **Светофор**. Для первого замера без внешнего поиска выбери Coffee Demo и следуй [инструкции кабинета](#кабинет-владельца). Для «Светофора» отдельно [включи Яндекс Карты](#яндекс-карты) перед запуском. Проекты и поисковые фразы создаются в кабинете.

Для остановки выполни `make down`. Данные останутся в томах Docker. При следующем запуске достаточно `make up` и, если появились новые миграции, `make migrate`.

## Яндекс Карты

При включении оба воркера `yandex_maps` отправляют фразу и координаты точки сетки на `https://yandex.by/maps/`. Настройка распространяется и на ожидающие проверки. До включения проверь условия использования источника и привяжи к филиалам числовые ID организаций из Карт. Старые тестовые ID вида `fake_directory_101` дают `PROVIDER_INVALID_PLACE_ID` до отправки запроса.

На работающем стенде задай `TRACKER_YANDEX_MAPS_ENABLED=1` в `.env` и пересоздай два воркера. Для отключения верни `0` и повтори команду.

```sh
docker compose up -d --build --no-deps worker-yandex-small worker-yandex-bulk
```

Источник наблюдения — `yandex_maps_html`. Измерение относится к конкретному ответу по области `spn=0.045504,0.027442`. Размер области в километрах меняется с широтой. При смене структуры страницы, CAPTCHA или отказе в доступе проверь коды ошибок и отключи адаптер до диагностики. [ADR-0029](docs/adr/0029-yandex-maps-html.md)

## Импорт филиалов Минска

Для импорта нужен работающий `monolith`. Если он был создан до подключения папки `fixtures/`, один раз выполни `docker compose up -d --build --wait monolith`. После `make migrate` и `make seed-demo` можно загружать новые файлы без пересборки. Владелец всех импортированных компаний по умолчанию — `demo-owner`.

| Команда | Входной файл |
|---|---|
| `make seed-companies` | `fixtures/data.csv` |
| `make seed-companies FILE=shops.csv` | `fixtures/shops.csv` |

Чтобы добавить филиалы существующей компании, положи в `fixtures/` файл с новыми строками и тем же названием компании. Можно добавить в него и другие компании. Удаление строк из CSV не удаляет филиалы из базы.

CSV в UTF-8 без заголовка содержит шесть полей через `;` в порядке «название компании, адрес, ссылка 2ГИС, ссылка Яндекс Карт, широта, долгота». Обе ссылки должны содержать числовой ID.

В одном файле можно чередовать строки разных компаний. В этом примере с условными данными у «Альфы» два филиала, у «Беты» один.

```csv
Альфа;г. Минск, адрес 1;https://2gis.by/minsk/firm/101/;https://yandex.ru/maps/org/201;53.866152;27.521146
Бета;г. Минск, адрес 2;https://2gis.by/minsk/firm/102/;https://yandex.ru/maps/org/202;53.897371;27.600908
Альфа;г. Минск, адрес 3;https://2gis.by/minsk/firm/103/;https://yandex.ru/maps/org/203;53.905143;27.453503
```

Для группировки важны регистр и точное написание названия после удаления пробелов по краям. Имя из первой колонки получат и компания, и её филиалы. Для каждого нового названия команда создаёт отдельный tenant с мониторингом и назначает владельца. Если у владельца уже несколько компаний с одним именем, импорт остановится.

Для проверки файла `fixtures/shops.csv` без записи выполни

```powershell
docker compose exec -T monolith python -m apps.monolith.manage import_locations --file fixtures/shops.csv --dry-run
```

Для записи этого файла выполни `make seed-companies FILE=shops.csv`. Повторный импорт пропускает неизменённые филиалы. Если в CSV у одной компании дважды указан один ID в одном каталоге или данные конфликтуют с существующей карточкой, откатывается весь файл. Адрес и список кодов каталогов доступны в полях `address` и `catalogs` ответа API филиалов.

Для отката на старый код сначала сохрани адреса, затем выполни `python -m apps.monolith.manage migrate catalog 0004` в контейнере монолита. Откат удаляет столбец адреса.

В кабинете выбери **Источник проекта → Яндекс Карты** и настрой фразы, сетку и радиус. Перед запуском [включи воркеры Яндекса](#яндекс-карты). Отметь нужные адреса в окне **Новый запуск**. Фильтр каталога в истории действует только на список запусков. [ADR-0037](docs/adr/0037-branch-import-and-project-catalog.md)

## Локальный запуск

Для запуска без Make подготовь `.env` по [шагу 1](#1-подготовь-окружение). Затем из корня проекта в PowerShell выполни

```powershell
docker compose up --build --wait
docker compose exec -T monolith python -m apps.monolith.manage migrate
docker compose exec -T tracker python -m alembic upgrade head
docker compose exec monolith python -m apps.monolith.manage seed_demo
docker compose exec -T monolith python -m apps.monolith.manage import_locations
```

Копируй `.env.example` только при первом запуске. Значения в нём предназначены для локальной разработки. Базы и учётные данные RabbitMQ инициализируются при первом запуске с пустыми томами. Имеющиеся данные сохраняются при `docker compose down`.

### Сборка и маршрутизация

[compose.yaml](compose.yaml) публикует HTTP-порт шлюза на `127.0.0.1`. По умолчанию это порт `8000`. В существующем `.env` можно переименовать `MONOLITH_PORT` в `GATEWAY_PORT`, сохранив значение. Если заданы оба параметра, приоритет у непустого `GATEWAY_PORT`.

```text
Браузер → gateway:80
            ├── /monitoring/, /assets/                   → frontend:80
            └── /api/, /api-auth/, /admin/, /static/,
                /health/live, /health/ready               → monolith:8000 → tracker:8000 (мониторинг)
```

| Назначение | Файлы |
|---|---|
| Маршруты шлюза | [infra/gateway/nginx.conf](infra/gateway/nginx.conf) |
| Сборка React и раздача файлов | [apps/frontend/Dockerfile](apps/frontend/Dockerfile), [nginx.conf](apps/frontend/nginx.conf) и [.dockerignore](apps/frontend/.dockerignore) в контексте `apps/frontend/` |
| Общий Python-образ Django, Tracker и фоновых процессов | [infra/backend/Dockerfile](infra/backend/Dockerfile) и [.dockerignore](.dockerignore) в корневом контексте сборки |
| Инициализация PostgreSQL | [infra/postgres/init.sql](infra/postgres/init.sql) для основного сервера и [test-django.sql](infra/postgres/test-django.sql) для `django-test-db` |

| Сервис | Имя в сети Compose | Адрес с хоста |
|---|---|---|
| Шлюз | `gateway:80` | `http://localhost:8000` |
| Кабинет владельца | `frontend:80` | [Открыть кабинет](http://localhost:8000/monitoring/) |
| Django | `monolith:8000` | через шлюз, включая `/api/` и `/admin/` |
| FastAPI | `tracker:8000` | только с `compose.diagnostics.yaml` |
| PostgreSQL | `postgres:5432` | — |
| RabbitMQ (AMQP) | `rabbitmq:5672` | — |
| RabbitMQ Management | `rabbitmq:15672` | `http://localhost:15672` только с `compose.diagnostics.yaml` |
| Redis | `redis:6379` | — |
| Планирование и доставка | `planner`, `dispatcher`, `finalizer` | — |
| Celery worker | `worker-{maps,yandex,2gis}-{small,bulk}` | — |

Для входа в RabbitMQ используй `RABBITMQ_USER` и `RABBITMQ_PASSWORD` из `.env`. Имя базы и роль Django задаются через `MONOLITH_DB_NAME` и `MONOLITH_DB_USER`, FastAPI — через `TRACKER_DB_NAME` и `TRACKER_DB_USER`. Compose передаёт эти параметры приложениям и SQL инициализации PostgreSQL. `migrate` применяет встроенные Django-миграции и создаёт пять таблиц каталога в базе монолита. Откат через `python -m apps.monolith.manage migrate catalog zero` удаляет таблицы каталога и их данные. Для проверки отката используй отдельную тестовую БД.

Если `.env` создан ранее, добавь в него четыре параметра имён из `.env.example`. Для существующего тома укажи имена уже созданных баз и ролей. Изменение имён в `.env` применяется при инициализации пустого кластера. Для переименования существующих баз и ролей сначала выполни `ALTER DATABASE ... RENAME TO ...` и `ALTER ROLE ... RENAME TO ...` при остановленных приложениях, затем обнови `.env` и пересоздай контейнеры. После переименования роли проверь её пароль, поскольку PostgreSQL сбрасывает MD5-пароль при смене имени роли.

Проверь Django через шлюз. `/health/live` проверяет HTTP-процесс, `/health/ready` — возможность выполнить `SELECT 1` в своей БД. При недоступной БД `/health/ready` возвращает `503`.

```powershell
curl.exe --fail --silent --show-error http://localhost:8000/health/live
curl.exe --fail --silent --show-error http://localhost:8000/health/ready
docker compose exec -T tracker python -c "from urllib.request import urlopen; print(urlopen('http://127.0.0.1:8000/health/ready').status)"
```

### Локальная диагностика

Запусти весь проект командой `make up-diagnostics`, чтобы открыть с компьютера Tracker и RabbitMQ Management. По умолчанию они доступны на `127.0.0.1:8001` и `127.0.0.1:15672` соответственно. Для возврата к обычному режиму выполни `make up`.

Чтобы открыть [RabbitMQ Management](http://localhost:15672/) без запуска Tracker, выполни первую команду. Вторая убирает публикацию порта. При смене режима Compose пересоздаёт контейнер брокера, поэтому соединения ненадолго прерываются. Том `rabbitmq_data` сохраняется.

```powershell
docker compose -f compose.yaml -f compose.diagnostics.yaml up -d --wait rabbitmq
docker compose up -d --wait rabbitmq
```

Для временного доступа к Tracker с хоста подключи тот же файл диагностики. Последняя команда снова закрывает порт Tracker.

```powershell
docker compose -f compose.yaml -f compose.diagnostics.yaml up -d --wait tracker
curl.exe --fail --silent --show-error http://localhost:8001/health/live
curl.exe --fail --silent --show-error http://localhost:8001/health/ready
docker compose up -d --force-recreate --no-deps --wait tracker
```

## Кабинет владельца

Для запуска только кабинета и Django выполни `docker compose up --build --wait gateway`, затем `docker compose exec -T monolith python -m apps.monolith.manage migrate`. При переходе со старого Compose пересоздай также запущенный Tracker командой `docker compose up -d --wait tracker`, чтобы убрать прежнюю публикацию порта. [ADR-0031](docs/adr/0031-owner-gateway.md)

После [создания демо-данных](#демо-данные-и-админка) открой [кабинет](http://localhost:8000/monitoring/) и войди как `demo-owner`. Единственная компания откроется автоматически. При нескольких компаниях выбери одну из списка. Формат прямой ссылки — `/monitoring/?company_id=<id>`. Пользователь без компаний в роли владельца видит сообщение о правах и кнопку выхода.

Для проектов и истории настрой [ключи Tracker](#ключи-сервисных-токенов-tracker) и запусти сервисы из корня проекта.

```powershell
docker compose up -d --build --wait gateway tracker planner dispatcher finalizer redis worker-maps-small worker-maps-bulk
```

1. Нажми **Создать проект** или **Настройки проекта**. Для Coffee Demo укажи «кофейня рядом» и «кофе с собой» на отдельных строках, сетку 5 × 5 и радиус 2000 м. Сохрани изменения.
2. Открой **Новый запуск**. Для демонстрации выбери источник проекта Fake Maps. У трёх филиалов Coffee Demo с карточками получится 150 проверок. Можно снять отметки с части филиалов.
3. Нажми **Запустить замер**. После подтверждения обновится история компании. В истории и в отчёте видны сетка, радиус и первые две фразы принятого запуска. Кнопка **Ещё N фраз** раскрывает остальные. Для проверки статуса нажми **Обновить**. Если подтверждение не пришло, используй **Повторить отправку** в том же окне. После закрытия окна проверь историю перед новым запуском.
4. В **Истории запусков** выбери каталог, статус или период приёма. Обе даты включены в период по местному времени браузера. **Ещё** добавляет следующую страницу, **Обновить** возвращает к первой с текущими фильтрами. Если новый замер скрыт, нажми **Сбросить фильтры**.
5. Для завершённого запуска нажми **Открыть**. В сводке видны пригодные измерения, покрытие, средняя позиция, топ-3, топ-10, ошибки и пропущенные филиалы. При полном сбое видны только счётчики и пропуски. Прямая ссылка на активный замер возвращает к истории. Автообновления нет.

6. Выбери **Coffee Demo 101** и «кофейня рядом». Открой C3 мышью, касанием или клавишей Enter. В карточке видны позиции 2 и 11. Нажми строку «кофе с собой» под картой. На маркере C3 появится 11, итоги всего запуска сохранятся. **Вся сетка** возвращает исходный масштаб. На телефоне прокручивай таблицу по горизонтали внутри блока.

Формат ссылки на отчёт — `/monitoring/?company_id=<id>&run_id=<uuid>`. Параметры `catalog_code`, `status`, `from` и `to` сохраняют выбранные фильтры. Даты в адресе кабинета записаны в формате `YYYY-MM-DD`. При смене компании фильтры сбрасываются.

Для непустой карты браузер загружает тайлы [© OpenStreetMap contributors](https://www.openstreetmap.org/copyright). Поставщик видит район, масштаб и origin приложения. Если тайлы недоступны, точки, их карточки и таблица остаются доступны. Измерения Fake Maps берутся из сохранённого запуска. [ADR-0033](docs/adr/0033-run-grid-map.md)

Для браузерных тестов нужны Node.js 24, Chrome и запущенный шлюз с демо-данными. В текущей оболочке задай `DEMO_OWNER_PASSWORD` и `DEMO_VIEWER_PASSWORD` со значениями, использованными в `seed_demo`. При нестандартном порте задай в оболочке также `GATEWAY_PORT`. Из корня проекта выполни

```powershell
npm ci --prefix apps/frontend
npm --prefix apps/frontend run build
npm --prefix apps/frontend test
```

Для сквозного теста записи используй отдельный стенд с новой Coffee Demo без проектов и запусков и запущенными обработчиками Fake Maps. Перед `npm --prefix apps/frontend test` задай `$env:TEST_FRESH_TRACKER='1'`. Тест создаёт и меняет проект из двух вкладок, повторяет принятый запуск после потери ответа, сверяет сводку и C3, затем меняет проект на сетку 3 × 3 и повторно открывает старый отчёт. Эталонные сценарии Fake Maps определяются карточками `fake_place_101`–`fake_place_103` независимо от локальных ID филиалов. Для проверки после обновления воркеров создай новый запуск. В обычном прогоне запись проверяется на подменённых ответах API. В обоих режимах тесты используют локальную подмену тайлов.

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

from apps.monolith.integrations.tracker.tokens import issue_tracker_token
from apps.tracker_contract.auth import WHOAMI_SCOPE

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

## Переход на новые коды каталогов

В API, карточках Django, проектах Tracker, очередях и ключах `TRACKER_PROVIDER_RATES` замени `fake_directory` на `yandex_maps`, а `fake_catalog_3` на `2gis_maps`. Старые коды API больше не принимает. История сохраняет ID запусков и исходные тестовые результаты под новыми кодами. Прежние ID карточек остаются тестовыми.

1. Останови старый стек командой `docker compose down` до смены Compose-файла. Обнови код, клиентов и ключи квот, если они заданы.
2. Выполни `docker compose build monolith`, затем `docker compose up --wait postgres`.
3. Примени обе миграции до запуска API и воркеров. Выполни `docker compose run --rm --no-deps monolith python -m apps.monolith.manage migrate` и `docker compose run --rm --no-deps tracker-migrate`.
4. Запусти `docker compose up --wait`. Для незавершённых проверок переименованных каталогов Dispatcher повторно публикует текущие попытки в новые очереди. Номер доставки изменён, поэтому старые сообщения не выполнят проверку.

Для отката останови стек, оставь запущенным только PostgreSQL и на новой сборке выполни `docker compose run --rm --no-deps tracker python -m alembic downgrade 0011` и `docker compose run --rm --no-deps monolith python -m apps.monolith.manage migrate catalog 0003`. Верни прежние коды в конфигурацию и клиенты, затем запусти предыдущую сборку. Завершённые проверки сохранят свои статусы. [ADR-0028](docs/adr/0028-provider-routing.md)

## Переход на v0.10

До переключения с v0.9 выполни `docker compose down` с Compose-файлом v0.9. Это остановит прежний стек и удалит его контейнеры с сохранением именованных томов. После переключения кода выполни `docker compose up --build --wait`. Ревизия `0009` сохраняет Run и наблюдения, назначает класс уже спланированным открытым Run и рассчитывает дедлайн от переключения по оставшимся проверкам. Dispatcher заново публикует актуальные команды в очереди с префиксом `tracking.v3`. Старые команды v2 обслуживаются только сборкой v0.9.

Если код уже переключён, проверь через `docker compose ps -a`, остался ли контейнер сервиса `worker` из v0.9. Для проекта с именем по умолчанию останови этот контейнер через `docker stop positiontracker-worker-1`, затем удали через `docker rm positiontracker-worker-1`.

Для отката останови Tracker API, Planner, Dispatcher, Finalizer и все шесть worker v0.10. Выполни `docker compose run --rm --no-deps tracker-migrate python -m alembic downgrade 0008`, затем запусти v0.9 с его очередью. Актуальные команды `PENDING` будут переопубликованы в v2 с сохранёнными номерами попыток. При наличии Run `PARTIAL_FAILED` или проверок `FAILED` команда отката завершится ошибкой до изменения схемы.

Клиенты Tracker и Django должны принимать `PARTIAL_FAILED` в ответах API. [ADR-0017](docs/adr/0017-run-deadlines-and-provider-quotas.md)

## Переход на v0.9

При обновлении с ранней сборки v0.9 сначала выполни `docker compose down` на старой сборке, затем переключи код. Команда `docker compose up --build --wait` применит миграции и поднимет фоновые процессы. Ревизия `0008` создаёт `requested_jobs`, возвращает незавершённые захваты в `PENDING` и ставит команды для этих проверок. ID заданий, Run и наблюдения сохраняются. Сборка v0.9 использует `tracking.fake.v2`. Если развёртывание v0.9 переопределяет `TRACKER_CHECK_QUEUE`, выдели отдельное имя для команд новой формы.

Для отката останови те же сервисы и выполни `docker compose run --rm --no-deps tracker-migrate python -m alembic downgrade 0007`. Затем запусти прежний образ с прежней очередью. Старый Dispatcher подберёт открытые `PENDING` из PostgreSQL. Новый запуск v0.9 применит `0008` повторно. [ADR-0015](docs/adr/0015-async-check-delivery.md)

## Хранение наблюдений

Ревизия `0005` добавляет наблюдения и статус `SUCCEEDED` для заданий поверх `0004` с существующими проектами, запусками и заданиями. Ревизия `0006` удаляет копию `run_id` из наблюдений, сохраняя связь с запуском через задание. Откат до `0005` восстанавливает столбец из заданий. Откат до `0004` доступен до появления наблюдений или заданий `SUCCEEDED`. [ADR-0014](docs/adr/0014-check-execution.md)

Для проверки 10 эталонных выдач на PostgreSQL запусти `docker compose exec -T -e RUN_TRACKER_DB_TESTS=1 tracker python -m pytest tests/test_tracker_execution.py`.

## Переход на v0.7

Django `catalog.0002_location_listings` переносит старые карточки в `fake_maps`. Существующий GET сохраняет поле `fake_external_place_id` и возвращает `null` при отсутствии такой карточки. `migrate catalog 0001` требует по одной карточке `fake_maps` на филиал и останавливается, если есть привязки других каталогов.

Tracker `0004` перестраивает пустую схему после `0003`. При наличии проектов или запусков сохраните старую БД и укажите новую БД Tracker для `alembic upgrade head`. `alembic downgrade 0003` применим к пустой схеме v0.7. Ревизии v0.6 сохранены в цепочке. См. [ADR-0013](docs/adr/0013-selected-catalog-runs.md).

## Компании и проекты мониторинга через Django

Для проектов, запусков, отчётов и включённого dev-маршрута `whoami` используй `Accept: application/json`, `Accept: */*` или опусти заголовок. Если клиент запрашивает только HTML или XML, DRF возвращает `406`. После входа `OPTIONS` возвращает метаданные маршрута. Заголовок `Allow` перечисляет поддерживаемые методы. Права на конкретную операцию проверяются при её вызове. Для неподдерживаемого метода при допустимом формате и пройденной проверке CSRF без сессии вернётся `403`, после входа — `405`.

Войди как `demo-owner` с помощью [примера PowerShell](#чтение-филиалов-из-powershell). `GET /api/v1/companies` возвращает массив доступных по членству компаний с полями `id`, `name` и `is_owner`. Последнее поле показывает, является ли пользователь владельцем в tenant этой компании. Проекты выбранной компании доступны на `/api/v1/companies/{company_id}/tracking-projects`. `GET` возвращает список, `POST` создаёт проект и возвращает `201` с адресом проекта в `Location`. Добавь `/{project_id}` к пути, чтобы прочитать проект через `GET` или изменить его через `PATCH`. Выполни команды ниже до выхода из сессии.

```powershell
$projectsUrl = "$base/api/v1/companies/$companyId/tracking-projects"
$project = Invoke-RestMethod $projectsUrl -Method Post -WebSession $positionSession `
    -ContentType 'application/json' -Headers @{ 'X-CSRFToken' = $login.csrfToken } `
    -Body (@{ catalog_code = 'fake_maps'; keywords = @('coffee'); grid = @{ size = 5; radius_m = 1000 } } | ConvertTo-Json)
Invoke-RestMethod "$projectsUrl/$($project.id)" -Method Patch -WebSession $positionSession `
    -ContentType 'application/json' -Headers @{ 'X-CSRFToken' = $login.csrfToken } `
    -Body (@{ config_version = $project.config_version; keywords = @('coffee', 'espresso') } | ConvertTo-Json)
```

`owner` и `viewer` читают проекты. `owner` также создаёт, редактирует и запускает замеры. POST и PATCH требуют CSRF. Для дубля проекта POST даёт `409`. PATCH с устаревшей версией даёт `409` с `current_version`.

Перед запуском новой версии монолита примени `python -m apps.monolith.manage migrate`. Миграция `catalog.0003_tenant_tracker_enabled` включает мониторинг существующим tenant. Для новых его можно включить полем `tracker_enabled` в админке Django. Команда `seed_demo` включает флаг при создании Coffee Demo. При выключенном флаге участник компании получает `403` на операции проектов и ручной запуск. Список компаний и филиалы доступны. Откат приложения до предыдущей версии можно сопроводить `python -m apps.monolith.manage migrate catalog 0002`. Он удаляет флаг и его значения. [ADR-0021](docs/adr/0021-django-tracker-projects.md)

## Проекты мониторинга в Tracker

Маршруты `POST` и `GET /api/v1/projects`, а также `GET` и `PATCH /api/v1/projects/{id}` принимают сервисный токен RS256 с `tenant_id` и `company_id`. Для GET нужен scope `tracker:projects:read`, для POST и PATCH — `tracker:projects:write`. Этот же контекст обязателен для истории, статуса, отчётов и команды запуска. JWT без компании даёт `401`, а `company_id` снаружи JWT даёт `422` в теле POST создания проекта или запуска и в query на этих маршрутах. При обновлении разверни Django и Tracker вместе. [ADR-0020](docs/adr/0020-tracker-company-jwt.md)

Проект уникален по tenant, компании и коду каталога. Повторная попытка создать проект с тем же ключом даёт `409`. Проект создаётся с `config_version: 1`. Он принимает от 1 до 50 фраз длиной до 200 символов после нормализации пробелов. Регистр сохраняется. Поддерживаются сетки 3×3, 5×5 и 7×7 и радиусы 100, 200, 500, 1000, 2000 и 10000 м.

PATCH принимает прочитанный `config_version` и изменяемые фразы или `grid`. При совпадении нормализованных настроек версия сохраняется. При `409` перечитай проект и примени правку к актуальной версии. Чужой и отсутствующий проект дают одинаковый `404`.

Пример для PowerShell создаёт по проекту на каталог для компании из `seed_demo`. Токен остаётся внутри процесса Python.

```powershell
@'
import os

import django
import httpx2

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "apps.monolith.config.settings")
django.setup()

from apps.monolith.catalog.models import Membership
from apps.monolith.integrations.tracker.tokens import issue_tracker_token
from apps.tracker_contract.auth import PROJECTS_READ_SCOPE, PROJECTS_WRITE_SCOPE
from apps.tracker_contract.catalog import CatalogCode

owner = Membership.objects.get(user__username="demo-owner", role="owner")
company = owner.tenant.company_set.get(name="Coffee Demo")
token = issue_tracker_token(
    tenant_id=owner.tenant_id,
    company_id=company.pk,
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
    for code in CatalogCode:
        response = client.post(path, json={
            "catalog_code": code,
            "keywords": ["кофейня рядом", "кофе с собой"],
            "grid": {"size": 5, "radius_m": 2000},
        }).raise_for_status()
        print(response.json())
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

Строки и столбцы нумеруются от нуля. Массив упорядочен по строкам, внутри строки столбцы идут слева направо. Ключ `row:col` уникален в пределах сетки. Клиент передаёт широту в диапазоне [−90°, 90°], долготу в диапазоне [−180°, 180°], размер 3, 5 или 7 и радиус 100, 200, 500, 1000, 2000 или 10000 м. Середины сторон находятся на расстоянии `radius_m` от центра, углы — на расстоянии `√2 × radius_m`.

Предпросмотр поддерживает переход через антимеридиан и оба полюса. В центральной точке сохраняются входные координаты. Для остальных точек долгота приводится к диапазону [−180°, 180°). На полюсе входная долгота задаёт ориентацию сетки. Запрос выполняется без обращения к БД. Ошибки авторизации, scope и входных данных дают `401`, `403` и `422` соответственно.

## Ручной запуск мониторинга

Войди как `demo-owner` с сессией и CSRF по [примеру PowerShell](#чтение-филиалов-из-powershell). Перед выходом отправь запрос:

```powershell
$runKey = [guid]::NewGuid().ToString()
$result = Invoke-RestMethod "$base/api/v1/companies/$companyId/tracking-runs" -Method Post -WebSession $positionSession `
    -ContentType 'application/json' -Headers @{ 'X-CSRFToken' = $login.csrfToken; 'Idempotency-Key' = $runKey } `
    -Body (@{ catalogs = @('fake_maps') } | ConvertTo-Json)
$result.runs
```

`catalogs` принимает от одного до трёх уникальных кодов. Без `location_ids` Django выбирает все активные филиалы. Явный список должен содержать активные филиалы этой компании. Ключ содержит 1–128 символов из `A–Z`, `a–z`, `0–9`, `.`, `_`, `~`, `-`.

Django передаёт исходный ключ в `POST /internal/v1/tracking-runs` и подписывает JWT со scope `tracker:runs:write` для tenant и компании из проверенного пути. Пример тела команды:

```json
{
  "scheduled_at": "2026-11-26T06:00:00Z",
  "catalogs": ["fake_maps"],
  "locations": [
    {"location_id": 101, "latitude": "55.755800", "longitude": "37.617600",
     "listings": {"fake_maps": "fake_place_101"}}
  ]
}
```

`202 Accepted` возвращается после общей транзакции. В ответе по одному элементу на каталог, отсортированному по коду:

```json
{
  "runs": [
    {"run_id": "43471bb2-39a2-4e42-b51b-65b8703f7801", "catalog_code": "fake_maps",
     "config_version": 1, "status": "PENDING"}
  ]
}
```

Повтор с тем же ключом и составом каталогов возвращает исходные ID и текущие статусы. Если запрос завершился с `504`, повтори его с тем же `$runKey` и составом каталогов. Другой состав с тем же ключом даёт `409`. Для нового замера используй новый ключ. Отсутствие проекта одного из выбранных каталогов даёт `404` для пакета.

После ответа `202` фоновый сервис `planner` сам подбирает Run в статусе `PENDING` и создаёт задания. После перезапуска он подбирает и ранее принятые Run. Ручной CLI появился в v0.7 как временное решение до появления фонового Planner в v0.9.

`GET /api/v1/runs/{id}` со scope `tracker:projects:read` возвращает закреплённые фразы, карточки и сетки, `scheduled_at`, `accepted_at`, `started_at`, `finished_at`, `skipped_location_ids` и два счётчика. `check_count` показывает число запланированных заданий, `succeeded_check_count` — число сохранённых результатов. Finalizer сохраняет `COMPLETED`, когда все проверки успешны, `PARTIAL_FAILED` при смеси успехов и ошибок и `FAILED`, когда все проверки завершились ошибкой. По дедлайну открытые проверки получают `RUN_DEADLINE_EXCEEDED`. Для филиала без карточки поля `grid` и `external_place_id` равны `null`.

На каталог приходится по очереди и процессу Celery для `small` и `bulk`. Стартовые доли в Redis составляют 3 и 2 вызова в секунду при общем лимите 5. `TRACKER_PROVIDER_RATES` задаёт доли отдельного каталога, например `{"fake_maps":{"small":6,"bulk":4}}`. Применяй одинаковую конфигурацию к Planner, Dispatcher, миграции и всем worker.

Одна реплика Dispatcher пополняет очереди трёх каталогов независимо. В каждом каталоге цикл чередует батчи `small` и `bulk` и берёт следующий, когда в очереди есть место под целый батч. При стандартных долях размер батча равен 3 или 2, а целевой запас готовых сообщений — 30 или 20. Остальные команды ждут в PostgreSQL. При обновлении внутри v0.10 останови `docker compose stop dispatcher`, затем запусти `docker compose up -d --no-deps --build dispatcher`. Для отката запусти предыдущую сборку Dispatcher с теми же очередями и БД. [ADR-0018](docs/adr/0018-dispatcher-batch-refill.md)

Перед опросом очереди Dispatcher проверяет паузу каталога в Redis. Пока действует пауза, обе очереди каталога не пополняются. При ошибке Redis Dispatcher повторяет проверку через секунду. Воркер проверяет квоту и для уже опубликованных сообщений. Если исчерпана секундная квота, он может подождать до 1,5 секунды и повторно запросить слот. Пауза каталога, сбой Redis или нехватка времени на следующее ожидание приводят к переносу доставки той же попытки. [ADR-0030](docs/adr/0030-catalog-pause-and-quota-wait.md)

Для диагностики вызови `docker compose logs --tail=100 planner dispatcher finalizer worker-maps-small`. Пустой `published_at` означает, что для текущей доставки ещё не записано подтверждение. Команда может ждать снятия паузы или свободного места в RabbitMQ. Временная ошибка FakeProvider создаёт следующую логическую попытку в пределах бюджета повторов. Сообщения, исчерпавшие лимит возвратов брокера, можно найти в `tracking.v3.dead`.

Проверка с реальным ожиданием команды в RabbitMQ запускается отдельно и занимает больше двух минут.

```powershell
docker compose exec -T -e RUN_TRACKER_DB_TESTS=1 -e RUN_TRACKER_ASYNC_TESTS=1 -e RUN_TRACKER_LONG_DELIVERY_WAIT=1 dispatcher python -m pytest --tb=short tests/test_tracker_delivery.py::test_post_to_real_celery_worker_without_manual_planning
```

## История и отчёты через Django

После входа открой историю выбранной компании. `GET /api/v1/companies/{company_id}/tracking-runs` возвращает замеры по всем её проектам от новых к старым. Для истории одного проекта используй `GET /api/v1/companies/{company_id}/tracking-projects/{project_id}/runs`. В обоих случаях `limit` по умолчанию равен 20, максимум 100. Для следующей страницы передай `next_cursor` из ответа как `cursor`.

История компании дополнительно принимает необязательные параметры. Они применяются совместно до разбивки на страницы. Для следующей страницы повтори те же фильтры. При изменении фильтров начни без `cursor`.

| Параметр | Допустимые значения |
|---|---|
| `catalog_code` | `fake_maps`, `yandex_maps`, `2gis_maps` |
| `status` | `PENDING`, `RUNNING`, `COMPLETED`, `PARTIAL_FAILED`, `FAILED` |
| `accepted_from` | Время приёма от указанного момента включительно, ISO 8601 с часовым поясом |
| `accepted_before` | Время приёма до указанного момента исключительно, ISO 8601 с часовым поясом |

Для 17 декабря в UTC+3 передай `accepted_from=2026-12-17T00:00:00%2B03:00&accepted_before=2026-12-18T00:00:00%2B03:00`. Неверные значения или начало периода не раньше конца возвращают 422. Старые запросы без фильтров сохраняют формат ответа и порядок. [ADR-0032](docs/adr/0032-company-history-filters.md)

Открой замер через `GET /api/v1/companies/{company_id}/tracking-runs/{run_id}`. Добавь `/summary` для сводки или `/grid` для карты. Каждый GET показывает данные на момент своей выборки. Во время `RUNNING` доступны накопленные результаты, после `PARTIAL_FAILED` — итоговые. Отчёт использует конфигурацию из момента приёма Run. [ADR-0022](docs/adr/0022-company-run-history.md)

Следующий пример открывает последний замер выбранной компании. Выполни его после входа и запуска замера.

```powershell
$runsUrl = "$base/api/v1/companies/$companyId/tracking-runs"
$history = Invoke-RestMethod "${runsUrl}?limit=20" -WebSession $positionSession
if ($history.items.Count -gt 0) {
    $runId = $history.items[0].run_id
    Invoke-RestMethod "$runsUrl/$runId" -WebSession $positionSession
    Invoke-RestMethod "$runsUrl/$runId/summary" -WebSession $positionSession
    Invoke-RestMethod "$runsUrl/$runId/grid" -WebSession $positionSession
}
if ($history.next_cursor) {
    $cursor = [uri]::EscapeDataString($history.next_cursor)
    Invoke-RestMethod "${runsUrl}?limit=20&cursor=$cursor" -WebSession $positionSession
}
```

Историю одного проекта из примера настройки можно получить через `Invoke-RestMethod "$projectsUrl/$($project.id)/runs" -WebSession $positionSession`.

Сквозную проверку v0.13 можно запустить в Compose. Она создаёт отдельную тестовую схему Tracker и использует тестовую БД Django.

```powershell
docker compose run --build --rm -T -e RUN_TRACKER_DB_TESTS=1 tracker python -m pytest -q tests/test_run_integration.py -k v013
```

## Демо-данные и админка

Для запуска без терминала задай в окружении оболочки обе переменные `DEMO_OWNER_PASSWORD` и `DEMO_VIEWER_PASSWORD` перед `make seed-demo`. Make передаст их по имени. Если переменные не заданы, при первом запуске команда запросит пароли интерактивно.

Для доступа к админке дополнительно создай администратора Django.

```powershell
docker compose exec monolith python -m apps.monolith.manage createsuperuser
```

`make seed-demo` выводит ID Coffee Demo. У каждого из трёх филиалов есть тестовые карточки трёх каталогов. У `demo-viewer` есть доступ на чтение к Coffee Demo. Импорт «Светофора» не даёт ему доступа к этой компании.

Админка доступна на [localhost:8000/admin/](http://localhost:8000/admin/). Для входа используй администратора, созданного через `createsuperuser`. Демо-пользователи имеют доступ к каталогу через API. Админка использует права сотрудников Django на модели.

## Чтение филиалов в браузере

Список и карточка филиала требуют сессии Django. Запрос только с Basic Auth вернёт `403` даже с верным паролем. В браузере используй **Log in** в Browsable API. Для скриптов замени Basic Auth на [вход с сохранением cookie](#чтение-филиалов-из-powershell).

1. Открой `http://localhost:8000/api/v1/companies/<id>/locations`, подставив ID компании из `seed_demo`.
2. Нажми **Log in** справа сверху. Войди как `demo-owner` или `demo-viewer`. DRF вернёт тебя на страницу списка и покажет HTTP-статус и тело ответа.
3. Возьми `id` из списка и открой `http://localhost:8000/api/v1/locations/<id>`. Для JSON добавь `?format=json`. Для выхода нажми на имя пользователя и выбери **Log out**. Используй окно инкогнито, чтобы проверить API с отдельной от админки сессией.

## Чтение филиалов из PowerShell

`GET /api/v1/auth/csrf` устанавливает cookie `csrftoken` и возвращает `csrfToken`. `POST /api/v1/auth/login` принимает JSON с `username` и `password`, CSRF-cookie и заголовок `X-CSRFToken`. При успешном входе сервер устанавливает `sessionid` и возвращает новый CSRF-токен. `POST /api/v1/auth/logout` с этим токеном завершает сессию и возвращает `204`.

В примере PowerShell запросит пароль интерактивно, затем получит доступные компании. При нескольких компаниях выбери ID из списка.

```powershell
$base = 'http://localhost:8000'
$csrf = Invoke-RestMethod "$base/api/v1/auth/csrf" -SessionVariable positionSession
$credentials = Get-Credential -UserName 'demo-owner' -Message 'Coffee Demo'
$login = Invoke-RestMethod "$base/api/v1/auth/login" -Method Post -WebSession $positionSession `
    -ContentType 'application/json' -Headers @{ 'X-CSRFToken' = $csrf.csrfToken } `
    -Body (@{ username = $credentials.UserName; password = $credentials.GetNetworkCredential().Password } | ConvertTo-Json)
$companies = Invoke-RestMethod "$base/api/v1/companies" -WebSession $positionSession
if ($companies.Count -eq 0) { throw 'Нет доступных компаний' }
if ($companies.Count -eq 1) {
    $companyId = $companies[0].id
} else {
    $companies | Format-Table id, name
    $companyId = Read-Host 'ID компании'
}
Invoke-RestMethod "$base/api/v1/companies/$companyId/locations" -WebSession $positionSession
```

С той же сессией можно [настроить проект](#компании-и-проекты-мониторинга-через-django), [запустить замер](#ручной-запуск-мониторинга) и [открыть отчёт](#история-и-отчёты-через-django). После проверки выйди из сессии.

```powershell
Invoke-RestMethod "$base/api/v1/auth/logout" -Method Post -WebSession $positionSession `
    -Headers @{ 'X-CSRFToken' = $login.csrfToken }
```

Без сессии каталог возвращает `403`. С сессией запрос `GET /api/v1/locations/{id}` возвращает `404` для чужого или отсутствующего филиала. Список для чужой, отсутствующей или пустой компании возвращает `200` и `[]`.

## Команды разработки

### Форматирование перед коммитом

В VS Code расширение Ruff форматирует Python-файлы при сохранении. Проект рекомендует это расширение и использует Ruff из `.venv`, когда окружение подготовлено.

Установи зависимости разработки и включи хуки для текущего клона.

```bash
uv sync --locked
git config --local core.hooksPath .githooks
```

В Linux и macOS, если хук скопирован без права исполнения, выполни `chmod +x .githooks/pre-commit`.

Хук проверяет содержимое добавленных в индекс `.py` и `.pyi`. Если файл нужно отформатировать и рабочая копия совпадает с индексом, Ruff записывает правку, а Git останавливает коммит. Просмотри правку, добавь файл в индекс и повтори коммит. Если в этом же файле есть незастейдженные изменения, хук оставляет файл и индекс в исходном виде и просит отформатировать и подготовить нужные изменения вручную.

### Docker Compose

| Make | Эквивалент для PowerShell |
|---|---|
| `make up` | `docker compose up --build --wait` |
| `make up-diagnostics` | `docker compose -f compose.yaml -f compose.diagnostics.yaml up --build --wait` |
| `make down` | `docker compose --profile tests down` |
| `make logs` | `docker compose logs --tail=100` |
| `make migrate` | `docker compose exec -T monolith python -m apps.monolith.manage migrate` и `docker compose exec -T tracker python -m alembic upgrade head` |
| `make seed-demo` | `docker compose exec monolith python -m apps.monolith.manage seed_demo` |
| `make seed-companies` | `docker compose exec -T monolith python -m apps.monolith.manage import_locations --file fixtures/data.csv` |
| `make test` | `docker compose run --build --rm -T --no-deps -e TRACKER_ENABLE_DEV_WHOAMI=0 monolith python -m pytest -q --tb=short --no-skips -m fast` |
| `make lint` | `docker compose run --build --rm -T --no-deps monolith ruff check apps tests` и `docker compose run --rm -T --no-deps monolith mypy` |
| `make smoke` | Два запуска из [Makefile](Makefile) внутри работающих контейнеров monolith и tracker |

### Выбор тестов

Скопируй `.env.example` в `.env` при первом запуске. Для полного прогона используй отдельный Compose-проект со свободными портами. `make test-up` запускает HTTP-сервисы, PostgreSQL, RabbitMQ и Redis и применяет миграции к выбранному проекту. Повтори команду после изменения кода, чтобы обновить контейнеры smoke. Для работающего стека после `make up` и `make migrate` можно сразу вызвать `make test-all`.

```powershell
$env:COMPOSE_PROJECT_NAME = "positiontracker-tests"
make test-up
make test-all
make down
Remove-Item Env:COMPOSE_PROJECT_NAME
```

| Команда | Основной маркер | Что выполняется |
|---|---|---|
| `make test` | `fast` | Логика, HTTP-контракты, SQLite, JWT и фикстуры без внешних сервисов |
| `make test-integration` | `integration` | PostgreSQL Tracker, HTTP из Django, транзакции, Planner, отчёты и outbox |
| `make test-django-db` | `django_postgres` | Конкурентные записи в отдельном PostgreSQL профиля `tests` на tmpfs |
| `make test-migrations` | `migration` | Django на SQLite и Alembic на PostgreSQL, переходы с данными и защита отката |
| `make test-delivery` | `delivery` | RabbitMQ, Redis, Celery, отказы и распределение квот |
| `make smoke` | `smoke` | DNS, доступность, права БД, ревизия и авторизация из двух контейнеров |

Каждую группу, кроме `smoke`, можно запустить отдельно без `test-up`. На подготовленном стеке `make test-all` выполняет smoke из двух контейнеров, проверяет Django на отдельной БД и запускает четыре совместимые группы в одном процессе pytest. `make test-profile` добавляет к полному прогону замеры pytest.

`make test-e2e`, `make test-chaos` и `make test-race` фильтруют соответствующие группы. Пример точечного запуска — `make test-integration PYTEST_ARGS="-k same_key_race"`. Долгое ожидание команд в RabbitMQ включается через `make test-delivery LONG_WAIT=1`.

Каждому тесту назначается один основной маркер. Общие проверки Compose выполняются из обоих контейнеров, специальные помечаются `tracker_only` или `monolith_only`. См. [ADR-0027](docs/adr/0027-test-classification-and-isolation.md). CI сохраняет JUnit XML по группам. Итоговый статус `verify` объединяет результаты `quality`, `database` и `delivery`.

Для проверки Django на PostgreSQL вне Compose передай `RUN_DJANGO_DB_TESTS=1` и `DB_HOST`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, при необходимости `DB_PORT`. Тестовый пользователь Django должен иметь право создать отдельную тестовую БД. Для Tracker передай `RUN_TRACKER_DB_TESTS=1` и параметры `TRACKER_DB_*`. При включённом dev-флаге smoke также проверяет `whoami`.

В WSL с Windows Docker CLI можно передать `DOCKER=docker.exe`, например `make DOCKER=docker.exe up`.

## Материалы проекта

- [Спецификация](docs/product-spec.md) содержит сценарий, Mermaid-диаграммы, правила ранжирования и критерии приёмки.
- [Эскизы интерфейса и интерактивный прототип](docs/frontend/README.md) показывают выбор запуска, ход проверок и отчёт на карте.
- [Архитектурные решения](docs/adr/) описывают границы Django и FastAPI, источник отчётов и доставку команд.
- [Филиалы](fixtures/companies.json) и [эталонные выдачи](fixtures/fake_provider_results.json) задают входы и ожидаемые метрики.
- [История изменений](CHANGELOG.md).
