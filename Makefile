DOCKER ?= docker
COMPOSE = $(DOCKER) compose
MANAGE = $(COMPOSE) exec -T monolith python -m apps.monolith.manage
FILE ?= data.csv
PYTEST = python -m pytest -q --tb=short --no-skips $(PYTEST_ARGS)
RUN = $(COMPOSE) run --rm -T --no-deps $(if $(REPORTS),-v ./test-results:/reports)
report = $(if $(REPORTS),--junitxml=/reports/$(1).xml)
smoke_report = $(if $(REPORTS),--junitxml=/tmp/$(1).xml)
select = -m "$(1)$(if $(FILTER), and ($(FILTER)))"

.PHONY: up up-diagnostics down logs lint migrate seed-demo seed-companies build test-up test-postgres test test-integration \
	test-django-db test-migrations test-delivery smoke test-all test-profile \
	test-e2e test-race test-chaos

up:
	$(COMPOSE) up --build --wait

up-diagnostics:
	$(COMPOSE) -f compose.yaml -f compose.diagnostics.yaml up --build --wait

down:
	$(COMPOSE) --profile tests down

logs:
	$(COMPOSE) logs --tail=100

build:
	$(COMPOSE) build monolith

lint: build
	$(COMPOSE) run --rm -T --no-deps monolith ruff check apps tests
	$(COMPOSE) run --rm -T --no-deps monolith mypy

migrate:
	$(MANAGE) migrate
	$(COMPOSE) exec -T tracker python -m alembic upgrade head

ifneq ($(and $(value DEMO_OWNER_PASSWORD),$(value DEMO_VIEWER_PASSWORD)),)
DEMO_EXEC_FLAGS = -T -e DEMO_OWNER_PASSWORD -e DEMO_VIEWER_PASSWORD
endif

seed-demo:
	$(COMPOSE) exec $(DEMO_EXEC_FLAGS) monolith python -m apps.monolith.manage seed_demo

#make seed-companies FILE=shops.csv
seed-companies:
	$(MANAGE) import_locations --file "fixtures/$(FILE)"

test-up: build
	$(COMPOSE) up --wait monolith tracker rabbitmq redis
	$(MAKE) migrate

test-postgres:
	$(COMPOSE) up --wait postgres

test: build
	$(RUN) -e TRACKER_ENABLE_DEV_WHOAMI=0 monolith $(PYTEST) $(call select,fast) $(call report,fast)

test-integration: build test-postgres
	$(RUN) -e TRACKER_ENABLE_DEV_WHOAMI=0 -e RUN_TRACKER_DB_TESTS=1 tracker $(PYTEST) $(call select,integration) $(call report,integration)

test-django-db: build
	$(COMPOSE) up --wait django-test-db
	$(RUN) -e TRACKER_ENABLE_DEV_WHOAMI=0 -e DB_HOST=django-test-db -e DB_NAME=postgres -e RUN_DJANGO_DB_TESTS=1 monolith $(PYTEST) $(call select,django_postgres) $(call report,django-postgres)

test-migrations: build test-postgres
	$(RUN) -e TRACKER_ENABLE_DEV_WHOAMI=0 -e RUN_TRACKER_DB_TESTS=1 tracker $(PYTEST) $(call select,migration) $(call report,migration)

run_delivery = $(RUN) -e RUN_TRACKER_DB_TESTS=1 -e RUN_TRACKER_ASYNC_TESTS=1 -e RUN_TRACKER_LONG_DELIVERY_WAIT=$(LONG_WAIT) dispatcher $(PYTEST) $(call select,$(1)) $(call report,$(2))

test-delivery: build test-postgres
	$(COMPOSE) up --wait rabbitmq redis
	$(call run_delivery,delivery,delivery)

smoke:
	$(COMPOSE) exec -T -e RUN_COMPOSE_TESTS=1 -e DJANGO_SETTINGS_MODULE=apps.monolith.config.settings monolith $(PYTEST) tests/smoke -m "smoke and not tracker_only" $(call smoke_report,smoke-monolith)
	$(COMPOSE) exec -T -e RUN_COMPOSE_TESTS=1 tracker $(PYTEST) tests/smoke -m "smoke and not monolith_only" $(call smoke_report,smoke-tracker)

.NOTPARALLEL: test-all test-e2e test-race

test-all: smoke test-django-db
	$(call run_delivery,fast or migration or integration or delivery,combined)

test-profile: PYTEST_ARGS += --durations=30 --durations-min=0.1
test-profile: test-all

test-e2e: FILTER = e2e
test-e2e: test-integration test-delivery

test-chaos: FILTER = chaos
test-chaos: test-delivery

test-race: FILTER = race
test-race: test test-integration test-django-db test-delivery
