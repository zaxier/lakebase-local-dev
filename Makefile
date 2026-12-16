# Thin wrapper around scripts/devctl.sh. Each recipe is one command and nothing
# runs while make reads this file, so `make help` and `make init` work on a fresh
# machine. Without make (for example on Windows), run: bash scripts/devctl.sh <target>

# GNU make for Windows cannot resolve /bin/bash; it finds Git Bash's bash.exe on PATH.
ifeq ($(OS),Windows_NT)
SHELL := bash.exe
else
SHELL := /bin/bash
endif

DEVCTL := bash scripts/devctl.sh

# Pass one-off overrides such as `make dev-local DEV_RUNTIME=native` to the scripts.
ifdef DEV_RUNTIME
export DEV_RUNTIME
endif
ifdef DEV_PLATFORM
export DEV_PLATFORM
endif
ifdef SEED
export SEED
endif

.PHONY: help status init dev-local seed-local dev-lakebase refresh-lakebase url compose dev-down dev-destroy hooks-install hooks-uninstall bundle-validate deploy deploy-db deploy-app check check-common

.DEFAULT_GOAL := help

help: ## Show available commands and the configured runtime
	@awk -F ':.*## ' '/^[a-zA-Z_-]+:.*## / {printf "  \033[36m%-20s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)
	@echo
	@$(DEVCTL) status

status: ## Show the runtime and machine type in effect, and where each came from
	@$(DEVCTL) status

init: ## Choose machine type, docker or native runtime, and Lakebase settings (ARGS='--help')
	@bash scripts/init.sh $(ARGS)

dev-local: ## Start with a local database (SEED=1 loads synthetic fixtures; reviews stay empty)
	@$(DEVCTL) dev-local

seed-local: ## Load synthetic fixtures into a running dev-local database (never Lakebase)
	@$(DEVCTL) seed-local

dev-lakebase: ## Start against this Git branch's Lakebase branch
	@$(DEVCTL) dev-lakebase

refresh-lakebase: ## Refresh the hourly Lakebase credential and restart only the backend
	@$(DEVCTL) refresh-lakebase

url: ## Print this worktree's storefront URL
	@$(DEVCTL) url

compose: ## docker runtime: run a scoped Compose command with ARGS='...'
	$(if $(strip $(ARGS)),,$(error Usage: make compose ARGS='logs -f backend'))
	@$(DEVCTL) compose $(ARGS)

dev-down: ## Stop this checkout's development services
	@$(DEVCTL) dev-down

dev-destroy: ## Stop development and delete local data (docker volumes / native session logs)
	@$(DEVCTL) dev-destroy

hooks-install: ## Install standard Git hooks, preserving existing hooks
	@bash scripts/manage-post-checkout-hook.sh install

hooks-uninstall: ## Remove DataCart hooks and restore previous Git settings
	@bash scripts/manage-post-checkout-hook.sh uninstall

bundle-validate: ## Strict-validate databricks.yml using lakebase.config
	@$(DEVCTL) bundle-validate $(ARGS)

deploy: ## Prepare Lakebase DB (role, migrations, seed) and deploy the Databricks App via DAB
	@$(DEVCTL) deploy $(ARGS)

deploy-db: ## Prepare Lakebase DB only (owner role, Alembic upgrade head, seed)
	@$(DEVCTL) deploy-db $(ARGS)

deploy-app: ## Build frontend, bundle-deploy the Databricks App, grant SP role, and run it
	@$(DEVCTL) deploy-app $(ARGS)

check: ## Runtime-independent checks plus the configured runtime's checks
	@$(DEVCTL) check

check-common: ## Runtime-independent checks only (hooks, init, dispatch, naming, lockfiles)
	@$(DEVCTL) check-common
