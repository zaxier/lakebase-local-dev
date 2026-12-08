#!/usr/bin/env bash
# Deploy DataCart Storefront (Lakebase schema/seed + Databricks App bundle)
# directly from local lakebase.config without editing workspace notebooks.
#
# Usage:
#   bash scripts/deploy.sh [all|db|app|validate] [--target dev|prod] [--skip-build]
#
# Keep Bash 3.2 compatible (macOS default Bash).

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/dev-common.sh
source "$SCRIPT_DIR/dev-common.sh"
cd "$DATACART_ROOT"

usage() {
    cat <<'EOF'
Usage: bash scripts/deploy.sh [all|db|app|validate] [options]

Subcommands:
  all        Run db setup (role, Alembic, seed) then deploy and run the app (default)
  db         Ensure owner role, run Alembic upgrade head, and seed fixtures
  app        Build frontend, bundle-deploy the app, grant SP role, and start/run it
  validate   Strict-validate databricks.yml against the configured profile

Options:
  -t, --target NAME   Bundle target (default: dev)
  --skip-build        Reuse existing frontend/dist without rebuilding
  -h, --help          Show this help

Reads LAKEBASE_PROFILE, LAKEBASE_PROJECT_NAME, LAKEBASE_APP_NAME,
LAKEBASE_PARENT_BRANCH, LAKEBASE_DATABASE, LAKEBASE_PG_ROLE, and
LAKEBASE_PG_OPTIONS from lakebase.config (or environment overrides).
EOF
}

ACTION="all"
TARGET="${BUNDLE_TARGET:-dev}"
SKIP_BUILD=false

while [[ $# -gt 0 ]]; do
    case "$1" in
        all | db | app | validate) ACTION="$1" ;;
        -t | --target)
            [[ $# -ge 2 ]] || die "--target requires a value"
            TARGET="$2"
            shift
            ;;
        --target=*) TARGET="${1#*=}" ;;
        --skip-build) SKIP_BUILD=true ;;
        -h | --help) usage; exit 0 ;;
        *) die "Unknown argument: $1 (run with --help for usage)" ;;
    esac
    shift
done

load_config

DB_SCHEMA="${DB_SCHEMA:-ecommerce}"
LAKEBASE_PARENT_BRANCH="${LAKEBASE_PARENT_BRANCH:-production}"
LAKEBASE_DATABASE="${LAKEBASE_DATABASE:-databricks_postgres}"
LAKEBASE_PG_OPTIONS="${LAKEBASE_PG_OPTIONS:--c role=datacart_storefront_owner}"

require_tools() {
    command -v databricks >/dev/null 2>&1 || die "databricks CLI is required on PATH."
    command -v jq >/dev/null 2>&1 || die "jq is required on PATH."
    [[ -n "${LAKEBASE_PROFILE:-}" ]] ||
        die "LAKEBASE_PROFILE is not set. Run 'make init' or set it in lakebase.config."
    [[ -n "${LAKEBASE_PROJECT_NAME:-}" ]] ||
        die "LAKEBASE_PROJECT_NAME is not set. Run 'make init' or set it in lakebase.config."
}

validate_app_name() {
    [[ -n "${LAKEBASE_APP_NAME:-}" ]] ||
        die "LAKEBASE_APP_NAME is not set. Set it in lakebase.config (or run: make init ARGS='--yes --app-name <name>')."
    [[ "$LAKEBASE_APP_NAME" =~ ^[a-z][a-z0-9-]{0,28}[a-z0-9]$ ]] ||
        die "LAKEBASE_APP_NAME must be 2-30 lowercase letters, digits, or hyphens (got '$LAKEBASE_APP_NAME')."
}

discover_lakebase() {
    local project="projects/${LAKEBASE_PROJECT_NAME#projects/}"
    local branch="$project/branches/$LAKEBASE_PARENT_BRANCH"
    local project_json delete_time databases_json endpoints_json endpoint_json

    project_json="$(databricks postgres get-project "$project" --profile "$LAKEBASE_PROFILE" -o json)" ||
        die "Could not find Lakebase project $project with profile $LAKEBASE_PROFILE."
    delete_time="$(printf '%s' "$project_json" | jq -r '.delete_time // empty')"
    [[ -z "$delete_time" ]] || die "$project is soft-deleted ($delete_time); aborting."

    databases_json="$(databricks postgres list-databases "$branch" --profile "$LAKEBASE_PROFILE" -o json)" ||
        die "Could not list databases on $branch."
    RESOLVED_DATABASE_PATH="$(printf '%s' "$databases_json" | jq -r --arg db "$LAKEBASE_DATABASE" \
        '[.[] | select(.status.postgres_database == $db) | .name] | if length == 1 then .[0] else empty end')"
    [[ -n "$RESOLVED_DATABASE_PATH" ]] ||
        die "Database '$LAKEBASE_DATABASE' not found uniquely on $branch."
    RESOLVED_DATABASE_ID="${RESOLVED_DATABASE_PATH##*/}"

    endpoints_json="$(databricks postgres list-endpoints "$branch" --profile "$LAKEBASE_PROFILE" -o json)" ||
        die "Could not list endpoints on $branch."
    RESOLVED_ENDPOINT_NAME="$(printf '%s' "$endpoints_json" | jq -r \
        '[.[] | select((.spec.endpoint_type // .status.endpoint_type) == "ENDPOINT_TYPE_READ_WRITE") | .name] | if length == 1 then .[0] else empty end')"
    [[ -n "$RESOLVED_ENDPOINT_NAME" ]] ||
        die "Expected one read-write endpoint on $branch."

    endpoint_json="$(databricks postgres get-endpoint "$RESOLVED_ENDPOINT_NAME" --profile "$LAKEBASE_PROFILE" -o json)"
    RESOLVED_HOST="$(printf '%s' "$endpoint_json" | jq -r '.status.hosts.host // empty')"
    [[ -n "$RESOLVED_HOST" ]] || die "Endpoint $RESOLVED_ENDPOINT_NAME has no hostname yet."
    RESOLVED_BRANCH_PATH="$branch"

    if [[ -n "${LAKEBASE_PG_ROLE:-}" ]]; then
        RESOLVED_PG_USER="$LAKEBASE_PG_ROLE"
    else
        RESOLVED_PG_USER="$(databricks current-user me --profile "$LAKEBASE_PROFILE" -o json | jq -r '.userName // empty')"
        [[ -n "$RESOLVED_PG_USER" ]] || die "Could not determine Databricks username for profile $LAKEBASE_PROFILE."
    fi
}

run_deploy_db() {
    local token
    token="$(databricks postgres generate-database-credential "$RESOLVED_ENDPOINT_NAME" \
        --profile "$LAKEBASE_PROFILE" -o json | jq -r '.token // empty')"
    [[ -n "$token" ]] || die "Failed to mint Lakebase database credential."

    if [[ -n "${DATACART_DEPLOY_PYTHON:-}" ]]; then
        PGHOST="$RESOLVED_HOST" \
        PGPORT="5432" \
        PGUSER="$RESOLVED_PG_USER" \
        PGPASSWORD="$token" \
        PGDATABASE="$LAKEBASE_DATABASE" \
        PGSSLMODE="require" \
        DB_SCHEMA="$DB_SCHEMA" \
        LAKEBASE_PG_OPTIONS="$LAKEBASE_PG_OPTIONS" \
            "$DATACART_DEPLOY_PYTHON" "$SCRIPT_DIR/deploy_db.py" "$@"
        return
    fi

    if [[ "${DEV_RUNTIME:-docker}" == "docker" ]]; then
        command -v docker >/dev/null 2>&1 || die "Docker is required to run deploy_db.py when DEV_RUNTIME=docker."
        local context_id
        context_id="$(bash "$SCRIPT_DIR/dev-context-id.sh")"
        COMPOSE_PROJECT_NAME="lakebase-local-dev-$context_id" \
        PGHOST="$RESOLVED_HOST" \
        PGPORT="5432" \
        PGUSER="$RESOLVED_PG_USER" \
        PGPASSWORD="$token" \
        PGDATABASE="$LAKEBASE_DATABASE" \
        PGSSLMODE="require" \
        DB_SCHEMA="$DB_SCHEMA" \
        LAKEBASE_PG_OPTIONS="$LAKEBASE_PG_OPTIONS" \
            docker compose -p "lakebase-local-dev-$context_id" run --rm --no-deps --build \
                -e PGHOST -e PGPORT -e PGUSER -e PGPASSWORD -e PGDATABASE -e PGSSLMODE \
                -e DB_SCHEMA -e LAKEBASE_PG_OPTIONS \
                backend python scripts/deploy_db.py "$@"
    else
        local venv_py="$DATACART_ROOT/.venv/bin/python"
        [[ -x "$venv_py" ]] || venv_py="$DATACART_ROOT/.venv/Scripts/python.exe"
        [[ -x "$venv_py" ]] || die "Native .venv not found; run 'make dev-local' once or set DATACART_DEPLOY_PYTHON."
        PGHOST="$RESOLVED_HOST" \
        PGPORT="5432" \
        PGUSER="$RESOLVED_PG_USER" \
        PGPASSWORD="$token" \
        PGDATABASE="$LAKEBASE_DATABASE" \
        PGSSLMODE="require" \
        DB_SCHEMA="$DB_SCHEMA" \
        LAKEBASE_PG_OPTIONS="$LAKEBASE_PG_OPTIONS" \
            "$venv_py" "$SCRIPT_DIR/deploy_db.py" "$@"
    fi
}

build_frontend() {
    if [[ "$SKIP_BUILD" == "true" && -f "$DATACART_ROOT/frontend/dist/index.html" ]]; then
        echo "Skipping frontend build (--skip-build); reusing frontend/dist."
        return
    fi
    if command -v npm >/dev/null 2>&1; then
        echo "Building React frontend..."
        local npm_args=("--no-audit" "--no-fund")
        if [[ -n "${NPM_REGISTRY:-}" ]]; then
            npm_args+=("--registry=$NPM_REGISTRY")
        fi
        if [[ ! -d "$DATACART_ROOT/frontend/node_modules" || \
              "$DATACART_ROOT/frontend/package-lock.json" -nt "$DATACART_ROOT/frontend/node_modules/.package-lock.json" ]]; then
            (cd "$DATACART_ROOT/frontend" && npm ci "${npm_args[@]}")
        fi
        (cd "$DATACART_ROOT/frontend" && npm run build)
    else
        die "npm is required on PATH to build frontend/dist before bundle deploy."
    fi
}

bundle_args() {
    BUNDLE_ARGS=(
        --profile "$LAKEBASE_PROFILE"
        -t "$TARGET"
        --var "project_id=${LAKEBASE_PROJECT_NAME#projects/}"
        --var "branch_id=$LAKEBASE_PARENT_BRANCH"
        --var "database_id=$RESOLVED_DATABASE_ID"
        --var "endpoint_name=$RESOLVED_ENDPOINT_NAME"
        --var "app_name=$LAKEBASE_APP_NAME"
        --var "db_schema=$DB_SCHEMA"
        --var "pg_options=$LAKEBASE_PG_OPTIONS"
    )
}

ensure_app_bound_if_existing() {
    local app_json matched
    if ! app_json="$(databricks apps get "$LAKEBASE_APP_NAME" --profile "$LAKEBASE_PROFILE" -o json 2>/dev/null)"; then
        return 0
    fi

    # Safety check: refuse to adopt an existing app bound to a different database.
    matched="$(printf '%s' "$app_json" | jq -r \
        --arg branch "$RESOLVED_BRANCH_PATH" --arg db "$RESOLVED_DATABASE_PATH" \
        '[.resources[]? | select(.name == "postgres" and .postgres.branch == $branch and .postgres.database == $db)] | length')"
    if [[ "$matched" == "0" ]]; then
        die "App '$LAKEBASE_APP_NAME' already exists with a different Lakebase database binding. Choose a different LAKEBASE_APP_NAME."
    fi

    # Bind existing workspace app to the bundle if not already tracked in state.
    local summary_json modified_status
    summary_json="$(databricks bundle summary "${BUNDLE_ARGS[@]}" -o json 2>/dev/null || true)"
    modified_status="$(printf '%s' "$summary_json" | jq -r '.resources.apps.datacart_storefront.modified_status // empty' 2>/dev/null || true)"
    if [[ -z "$summary_json" || "$modified_status" == "created" ]]; then
        echo "Binding existing app '$LAKEBASE_APP_NAME' to bundle target '$TARGET'..."
        databricks bundle deployment bind datacart_storefront "$LAKEBASE_APP_NAME" \
            --auto-approve "${BUNDLE_ARGS[@]}"
    fi
}

ensure_sp_role_and_grant() {
    local app_json client_id roles_json role_exists tries=0
    while [[ $tries -lt 60 ]]; do
        app_json="$(databricks apps get "$LAKEBASE_APP_NAME" --profile "$LAKEBASE_PROFILE" -o json)"
        client_id="$(printf '%s' "$app_json" | jq -r '.service_principal_client_id // empty')"
        [[ -n "$client_id" ]] && break
        tries=$((tries + 1))
        sleep 2
    done
    [[ -n "$client_id" ]] || die "Service principal for app '$LAKEBASE_APP_NAME' was not provisioned in time."

    roles_json="$(databricks postgres list-roles "$RESOLVED_BRANCH_PATH" --profile "$LAKEBASE_PROFILE" -o json)"
    role_exists="$(printf '%s' "$roles_json" | jq -r --arg role "$client_id" \
        '[.[] | select(.status.postgres_role == $role or .spec.postgres_role == $role)] | length')"
    if [[ "$role_exists" == "0" ]]; then
        echo "Creating Lakebase OAuth role for app service principal $client_id..."
        databricks postgres create-role "$RESOLVED_BRANCH_PATH" "$client_id" \
            --profile "$LAKEBASE_PROFILE" \
            --json "{\"spec\":{\"postgres_role\":\"$client_id\",\"identity_type\":\"SERVICE_PRINCIPAL\",\"auth_method\":\"LAKEBASE_OAUTH_V1\"}}"
    fi

    run_deploy_db grant-app --role "$client_id"
}

do_validate() {
    require_tools
    validate_app_name
    discover_lakebase
    build_frontend
    bundle_args
    run databricks bundle validate --strict "${BUNDLE_ARGS[@]}"
}

do_db() {
    require_tools
    discover_lakebase
    echo "Preparing Lakebase database $RESOLVED_DATABASE_PATH ($RESOLVED_HOST)..."
    run_deploy_db setup
}

do_app() {
    require_tools
    validate_app_name
    discover_lakebase
    build_frontend
    bundle_args
    ensure_app_bound_if_existing
    run databricks bundle deploy --auto-approve "${BUNDLE_ARGS[@]}"
    ensure_sp_role_and_grant
    run databricks bundle run datacart_storefront "${BUNDLE_ARGS[@]}"
    local url
    url="$(databricks apps get "$LAKEBASE_APP_NAME" --profile "$LAKEBASE_PROFILE" -o json | jq -r '.url // empty')"
    echo ""
    echo "DataCart Storefront deployed: ${url:-$LAKEBASE_APP_NAME}"
}

case "$ACTION" in
    validate) do_validate ;;
    db) do_db ;;
    app) do_app ;;
    all)
        do_db
        do_app
        ;;
esac
