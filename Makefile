.DEFAULT_GOAL := help
.PHONY: help install hooks format lint security imports typecheck test test-local check audit migrate api build data up services up-vllm down logs clean
# pipefail: a failing step inside a pipeline (e.g. the audit's export) fails the recipe.
SHELL := bash
.SHELLFLAGS := -euo pipefail -c

help: ## List the available targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "} {printf "  %-12s %s\n", $$1, $$2}'

install: hooks ## Install Python 3.14, every dependency group and the git hooks
	uv sync --all-groups

hooks: ## Install the git hooks only
	uv run prek install

format: ## Format and auto-fix lint issues
	uv run ruff format .
	uv run ruff check --fix .

lint: security imports ## Check formatting, lint rules, security lint and dependency direction without changing files
	uv run ruff format --check .
	uv run ruff check .

security: ## Security lint of the source with bandit
	uv run --quiet bandit --quiet -r src/

imports: ## Check the dependency-direction contracts with import-linter
	uv run --quiet lint-imports

typecheck: ## Type-check the source with ty
	uv run --quiet ty check src/

# The Postgres store tests run only when a test database is given (CI always gives one).
SKIP_POSTGRES_MARKER := $(if $(JOBLER_TEST_DATABASE_URL),,and not postgres)

test: ## Run the tests with coverage (skips Ollama and Docling-model tests, and Postgres tests unless JOBLER_TEST_DATABASE_URL is set)
	uv run pytest -m "not ollama and not models $(SKIP_POSTGRES_MARKER)"

test-local: ## Run every test, Ollama and Docling-model tests included, without the coverage gate
	uv run pytest --no-cov

check: ## Every hook on all files, commit and push stages: exactly what CI runs
	uv run prek run --all-files --show-diff-on-failure --hook-stage pre-commit
	uv run prek run --all-files --show-diff-on-failure --hook-stage pre-push

# The audit is the one check that asks the network (PyPI's vulnerability data). PyPI sometimes
# answers slowly, so each request may wait longer than pip-audit's 15-second default, and a failed
# run is tried once more before the audit fails. PyPI does not know the CPU builds of torch and
# torchvision ("2.15.0+cpu"), so the audit checks the same upstream version without the label
# (which drops the hashes; --no-deps is safe because the export already lists every package).
AUDIT_TIMEOUT_SECONDS := 60
AUDIT_COMMAND := uv export --locked --all-groups --no-emit-project --no-hashes --format requirements.txt \
	| sed "s/+cpu//" \
	| uvx pip-audit@2.10.1 --strict --disable-pip --no-deps --timeout $(AUDIT_TIMEOUT_SECONDS) --requirement /dev/stdin

audit: ## Scan the locked dependencies for known vulnerabilities (retried once if PyPI fails)
	$(AUDIT_COMMAND) \
		|| { echo "audit: failed (vulnerability found or PyPI unreachable); running once more"; $(AUDIT_COMMAND); }

# Another service may hold 8000: make api API_PORT=8010
API_PORT ?= 8000
# An open event stream never ends by itself, so uvicorn would wait for it forever before the app
# shuts down. After this many seconds it closes the streams, and the running Search is then
# marked interrupted with reason shutdown.
GRACEFUL_SHUTDOWN_SECONDS ?= 5

api: ## Serve the API from the host on http://localhost:$(API_PORT) with auto-reload (start the services with make services)
	uv run uvicorn jobler.interfaces.api.app:create_app --factory --reload --host 127.0.0.1 --port $(API_PORT) \
		--timeout-graceful-shutdown $(GRACEFUL_SHUTDOWN_SECONDS)

build: ## Build the Jobler image the API and the migrations run on
	docker compose build

# Docker would create a missing bind-mount folder as root, so data/ is created here, owned by you.
data:
	mkdir -p data

up: data ## Build and start the whole stack (Postgres, migrations, Ollama and its models, the API, Langfuse) and wait until it is healthy
	docker compose up --build --detach --wait

services: data ## Like make up, without the API container: for make api on the host
	docker compose up --build --detach --wait --scale api=0

migrate: ## Apply the database migrations from the host (make up already runs them in Docker)
	uv run alembic upgrade head

# --profile replaces COMPOSE_PROFILES instead of adding to it: vLLM serves the chat model and
# Ollama keeps serving the embedder.
up-vllm: data ## Also start the optional vLLM server on http://localhost:8001 by default (needs more than 8 GB VRAM)
	docker compose --profile ollama --profile vllm up --build --detach --wait

down: ## Stop every Docker service, whatever its profile (data stays in their volumes)
	docker compose --profile '*' down

logs: ## Follow every Docker service's logs
	docker compose --profile '*' logs --follow

clean: ## Remove caches and coverage output
	rm -rf .pytest_cache .ruff_cache .import_linter_cache .deepeval .coverage htmlcov build dist
	find . -path ./.venv -prune -o -type d -name __pycache__ -exec rm -rf {} +
