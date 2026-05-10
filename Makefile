.PHONY: help setup dev build up down logs migrate test lint format clean shell db-shell redis-cli

# Default target
help:
	@echo "Fintech AI Advisor — Development Commands"
	@echo ""
	@echo "  setup        Copy .env.example → .env (first-time setup)"
	@echo "  dev          Start all services with hot-reload"
	@echo "  build        Rebuild Docker images"
	@echo "  up           Start services in background"
	@echo "  down         Stop all services"
	@echo "  logs         Tail API logs"
	@echo "  migrate      Run Alembic migrations"
	@echo "  migrate-gen  Generate new migration (name=describe_change)"
	@echo "  test         Run test suite"
	@echo "  lint         Check code style"
	@echo "  format       Auto-fix code style"
	@echo "  shell        Open shell in API container"
	@echo "  db-shell     Open psql in Postgres container"
	@echo "  redis-cli    Open redis-cli in Redis container"
	@echo "  clean        Remove containers and volumes (WARNING: deletes data)"

COMPOSE = docker compose -f infrastructure/docker-compose.yml

# ── Setup ──────────────────────────────────────────────────────────────────────
setup:
	@if [ ! -f .env ]; then \
		cp .env.example .env; \
		echo "✓ Created .env from .env.example"; \
		echo "  Edit .env and set SECRET_KEY and POSTGRES_PASSWORD before continuing"; \
	else \
		echo ".env already exists — skipping"; \
	fi

# ── Docker ─────────────────────────────────────────────────────────────────────
dev: ## Start with hot-reload (uses override file automatically)
	$(COMPOSE) -f infrastructure/docker-compose.override.yml up

build:
	$(COMPOSE) build --no-cache

up:
	$(COMPOSE) up -d

down:
	$(COMPOSE) down

logs:
	$(COMPOSE) logs -f api

restart:
	$(COMPOSE) restart api

# ── Migrations ─────────────────────────────────────────────────────────────────
migrate:
	$(COMPOSE) run --rm migrate

migrate-gen: ## Generate migration: make migrate-gen name=add_user_table
	$(COMPOSE) run --rm --no-deps api \
		alembic revision --autogenerate -m "$(name)"

migrate-down: ## Rollback one migration
	$(COMPOSE) run --rm api alembic downgrade -1

migrate-history:
	$(COMPOSE) run --rm api alembic history --verbose

# ── Testing ────────────────────────────────────────────────────────────────────
test:
	$(COMPOSE) run --rm api \
		pytest tests/ -v --tb=short --cov=app --cov-report=term-missing

test-fast: ## Skip slow integration tests
	$(COMPOSE) run --rm api \
		pytest tests/ -v --tb=short -m "not integration"

# ── Code Quality ───────────────────────────────────────────────────────────────
lint:
	cd backend && ruff check app/ && python -m mypy app/

format:
	cd backend && ruff check --fix app/ && ruff format app/

# ── Shells ─────────────────────────────────────────────────────────────────────
shell:
	$(COMPOSE) exec api /bin/bash

db-shell:
	$(COMPOSE) exec postgres psql -U $${POSTGRES_USER:-advisor} -d $${POSTGRES_DB:-advisor_db}

redis-cli:
	$(COMPOSE) exec redis redis-cli

# ── Cleanup ────────────────────────────────────────────────────────────────────
clean: ## WARNING: Removes all containers and volumes (data loss!)
	@echo "WARNING: This will delete all containers and volumes including database data."
	@read -p "Are you sure? [y/N] " confirm && [ "$$confirm" = "y" ] || exit 1
	$(COMPOSE) down -v --remove-orphans
