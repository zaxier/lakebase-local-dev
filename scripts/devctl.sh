#!/usr/bin/env bash
# Run a development command with the configured runtime.
#
#   docker  Docker Compose: PostgreSQL container, FastAPI, and an Nginx-served build.
#   native  Local processes: in-memory PGlite, FastAPI with reload, and Vite.
#
# The runtime comes from DEV_RUNTIME (environment or `make ... DEV_RUNTIME=...`),
# then lakebase.config. `make <target>` and `bash scripts/devctl.sh <target>` are
# equivalent; the second form needs no make (for example on Windows).

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/dev-common.sh
source "$SCRIPT_DIR/dev-common.sh"
cd "$DATACART_ROOT"

usage() {
    cat <<'EOF'
Usage: bash scripts/devctl.sh <command> [args]

Commands (same as the make targets):
  init [flags]        Choose machine type, runtime, and Lakebase settings (writes lakebase.config)
  status              Show the runtime and machine type in effect
  dev-local           Start with a local database (SEED=1 loads synthetic fixtures; reviews stay empty)
  seed-local          Load synthetic fixtures into a running dev-local database (never Lakebase)
  dev-lakebase        Start against this Git branch's Lakebase branch
  refresh-lakebase    Refresh the Lakebase credential and restart only the backend
  url                 Print this worktree's storefront URL
  compose <args>      docker runtime: run a Compose command scoped to this worktree
  dev-down            Stop this checkout's development services
  dev-destroy         Stop and delete local data (docker volumes / native session logs)
  bundle-validate     Strict-validate databricks.yml using lakebase.config
  deploy              Prepare Lakebase DB (role, migrations, seed) and deploy the Databricks App
  deploy-db           Prepare Lakebase DB only (owner role, Alembic upgrade head, seed)
  deploy-app          Build frontend, bundle-deploy the Databricks App, grant SP role, and run it
  check               Runtime-independent checks plus the configured runtime's checks
  check-common        Runtime-independent checks only
EOF
}

command_name="${1:-}"
[[ -n "$command_name" ]] || {
    usage >&2
    exit 2
}
shift

load_config

DEV_PLATFORM="${DEV_PLATFORM:-}"
[[ -n "$DEV_PLATFORM" ]] || DEV_PLATFORM="$(detect_platform)"
is_one_of "$DEV_PLATFORM" "$DATACART_PLATFORMS" ||
    die "DEV_PLATFORM must be one of: $DATACART_PLATFORMS (got '$DEV_PLATFORM')."

require_runtime() {
    case "${DEV_RUNTIME:-}" in
        docker | native) ;;
        "")
            die "No development runtime is configured.
Run 'make init' (or 'bash scripts/init.sh') to choose docker or native,
or override it once, for example: DEV_RUNTIME=docker make dev-local"
            ;;
        *) die "DEV_RUNTIME must be docker or native (got '$DEV_RUNTIME'). Run 'make init' to fix it." ;;
    esac
}

# ---------------------------------------------------------------------------
# Docker runtime
# ---------------------------------------------------------------------------

docker_setup() {
    command -v docker >/dev/null 2>&1 ||
        die "Docker is not installed or not on PATH. Install Docker, or run 'make init' and choose the native runtime."
    local context_id
    context_id="$(bash "$SCRIPT_DIR/dev-context-id.sh")" || die "Unable to determine development context ID"
    [[ -n "$context_id" ]] || die "Unable to determine development context ID"
    export COMPOSE_PROJECT_NAME="lakebase-local-dev-$context_id"
    COMPOSE=(docker compose -p "$COMPOSE_PROJECT_NAME")
    if [[ "$DEV_PLATFORM" == "windows" ]]; then
        # Git Bash would rewrite container paths such as /app in Compose arguments.
        # Scope that to Compose: native git.exe in the helper scripts needs it on.
        COMPOSE=(env MSYS_NO_PATHCONV=1 'MSYS2_ARG_CONV_EXCL=*' "${COMPOSE[@]}")
        # Docker Desktop bind mounts do not deliver file events from Windows drives,
        # so the backend's reloader polls instead.
        export WATCHFILES_FORCE_POLLING="${WATCHFILES_FORCE_POLLING:-true}"
    fi
    LAKEBASE_COMPOSE=("${COMPOSE[@]}" -f compose.yaml -f compose.lakebase.yaml --env-file .env.lakebase)
}

provision_lakebase() {
    local status=0
    bash "$SCRIPT_DIR/lakebase-branch.sh" --wait-for-hook || status=$?
    if [[ $status -eq 2 ]]; then
        bash "$SCRIPT_DIR/lakebase-branch.sh"
    elif [[ $status -ne 0 ]]; then
        exit "$status"
    fi
}

docker_check() {
    command -v jq >/dev/null 2>&1 || die "jq is required for the Docker Compose checks."
    "${COMPOSE[@]}" config --format json | jq -e --arg name "$COMPOSE_PROJECT_NAME" \
        '.name == $name and (.services.postgres.ports == null) and (.services.backend.ports == null) and (.services.frontend.ports == [{host_ip: "127.0.0.1", mode: "ingress", protocol: "tcp", published: "0", target: 80}])' >/dev/null
    PGHOST=lakebase.example PGUSER=developer@example.com PGPASSWORD=test \
        PGOPTIONS='-c role=datacart_storefront_owner' \
        ENDPOINT_NAME=projects/test/branches/test/endpoints/primary \
        "${COMPOSE[@]}" -f compose.yaml -f compose.lakebase.yaml config --format json |
        jq -e '.services.postgres == null and .services.backend.depends_on.postgres.required == false and .services.backend.environment.PGHOST == "lakebase.example" and .services.backend.environment.PGOPTIONS == "-c role=datacart_storefront_owner"' >/dev/null
    # Reload polling is passed through only when requested (Windows sets it).
    env -u WATCHFILES_FORCE_POLLING "${COMPOSE[@]}" config --format json |
        jq -e '.services.backend.environment.WATCHFILES_FORCE_POLLING == null' >/dev/null
    WATCHFILES_FORCE_POLLING=true "${COMPOSE[@]}" config --format json |
        jq -e '.services.backend.environment.WATCHFILES_FORCE_POLLING == "true"' >/dev/null
    # Local synthetic seeding is off by default, enabled only via SEED_LOCAL=1,
    # and forced off in Lakebase mode even when SEED_LOCAL=1 is exported.
    env -u SEED_LOCAL "${COMPOSE[@]}" config --format json |
        jq -e '.services.backend.environment.SEED_LOCAL == "0"' >/dev/null
    SEED_LOCAL=1 "${COMPOSE[@]}" config --format json |
        jq -e '.services.backend.environment.SEED_LOCAL == "1"' >/dev/null
    SEED_LOCAL=1 PGHOST=lakebase.example PGUSER=developer@example.com PGPASSWORD=test \
        PGOPTIONS='-c role=datacart_storefront_owner' \
        ENDPOINT_NAME=projects/test/branches/test/endpoints/primary \
        "${COMPOSE[@]}" -f compose.yaml -f compose.lakebase.yaml config --format json |
        jq -e '.services.backend.environment.SEED_LOCAL == "0"' >/dev/null
    echo "Docker Compose configuration checks passed."
}

resolve_seed_local() {
    local value="${SEED:-${SEED_LOCAL:-0}}"
    case "$value" in
        "" | 0) export SEED_LOCAL=0 ;;
        1) export SEED_LOCAL=1 ;;
        *) die "SEED must be 0 or 1 (got '$value')." ;;
    esac
}

run_docker() {
    docker_setup
    case "$command_name" in
        dev-local)
            resolve_seed_local
            run_exec "${COMPOSE[@]}" up --build
            ;;
        seed-local)
            if ! "${COMPOSE[@]}" ps --status running --services 2>/dev/null | grep -qx postgres; then
                die "Local PostgreSQL container is not running; start it with 'make dev-local' (seed-local never runs against Lakebase)."
            fi
            run "${COMPOSE[@]}" exec -T backend python scripts/seed_local.py
            ;;
        dev-lakebase)
            export SEED_LOCAL=0
            provision_lakebase
            run_exec "${LAKEBASE_COMPOSE[@]}" up --build
            ;;
        refresh-lakebase)
            bash "$SCRIPT_DIR/lakebase-branch.sh" --refresh-only
            run "${LAKEBASE_COMPOSE[@]}" up -d --force-recreate backend
            ;;
        url)
            local address
            address="$("${COMPOSE[@]}" port frontend 80 2>/dev/null)" && [[ -n "$address" ]] ||
                die "Frontend is not running; start it with make dev-local or make dev-lakebase."
            printf 'http://%s\n' "$address"
            ;;
        compose)
            [[ $# -gt 0 ]] || die "Usage: make compose ARGS='logs -f backend'"
            run "${COMPOSE[@]}" "$@"
            ;;
        dev-down) run "${COMPOSE[@]}" down ;;
        dev-destroy) run "${COMPOSE[@]}" down --volumes ;;
        check) docker_check ;;
    esac
}

# ---------------------------------------------------------------------------
# Native runtime
# ---------------------------------------------------------------------------

run_native() {
    local action
    case "$command_name" in
        dev-local)
            resolve_seed_local
            action=local
            ;;
        seed-local) action=seed-local ;;
        dev-lakebase)
            export SEED_LOCAL=0
            action=lakebase
            ;;
        refresh-lakebase) action=refresh ;;
        url) action=url ;;
        dev-down) action=down ;;
        dev-destroy) action=destroy ;;
        check) action=check ;;
        compose) die "make compose is for the docker runtime; native service logs are under .dev/<context-id>/." ;;
    esac
    exec bash "$SCRIPT_DIR/python.sh" "$SCRIPT_DIR/dev.py" "$action"
}

# ---------------------------------------------------------------------------
# Runtime-independent commands
# ---------------------------------------------------------------------------

check_common() {
    local test_file
    # These checks need only the Python standard library, so Docker users may use 3.9.
    for test_file in test_git_hooks.py test_init.py test_devctl.py test_runtime_info.py test_lockfiles.py test_seed_local.py; do
        DATACART_PYTHON_MIN=3.9 bash "$SCRIPT_DIR/python.sh" -m unittest discover -s tests -p "$test_file"
    done
    bash "$SCRIPT_DIR/dev-context-id.sh" --self-test
    bash "$SCRIPT_DIR/lakebase-branch.sh" --self-test
}

show_status() {
    local runtime platform runtime_source platform_source detected
    IFS='|' read -r runtime runtime_source <<<"$(value_with_source DEV_RUNTIME)"
    IFS='|' read -r platform platform_source <<<"$(value_with_source DEV_PLATFORM)"
    detected="$(detect_platform)"
    if [[ -n "$runtime" ]]; then
        printf 'Runtime:  %s (from %s)\n' "$runtime" "$runtime_source"
    else
        printf "Runtime:  not configured; run 'make init'\n"
    fi
    if [[ -n "$platform" ]]; then
        printf 'Machine:  %s (from %s)\n' "$platform" "$platform_source"
        [[ "$platform" == "$detected" ]] ||
            printf 'Warning:  this machine looks like %s; rerun make init if that is wrong.\n' "$detected"
    else
        printf 'Machine:  %s (detected)\n' "$detected"
    fi
}

case "$command_name" in
    -h | --help | help) usage ;;
    init) exec bash "$SCRIPT_DIR/init.sh" "$@" ;;
    status) show_status ;;
    bundle-validate) exec bash "$SCRIPT_DIR/deploy.sh" validate "$@" ;;
    deploy) exec bash "$SCRIPT_DIR/deploy.sh" all "$@" ;;
    deploy-db) exec bash "$SCRIPT_DIR/deploy.sh" db "$@" ;;
    deploy-app) exec bash "$SCRIPT_DIR/deploy.sh" app "$@" ;;
    check-common) check_common ;;
    check)
        require_runtime
        check_common
        if [[ "$DEV_RUNTIME" == "docker" ]]; then run_docker; else run_native; fi
        ;;
    dev-local | seed-local | dev-lakebase | refresh-lakebase | url | compose | dev-down | dev-destroy)
        require_runtime
        if [[ "$DEV_RUNTIME" == "docker" ]]; then run_docker "$@"; else run_native; fi
        ;;
    *)
        usage >&2
        exit 2
        ;;
esac
