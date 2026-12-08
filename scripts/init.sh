#!/usr/bin/env bash
# Create or update lakebase.config: machine type, development runtime, and the
# Lakebase settings used by make dev-lakebase.
#
# Interactive by default; pass --yes (or pipe stdin) for non-interactive use.
# Written in Bash rather than Python so it runs before Python is installed and
# reads reliably from Git Bash's mintty terminal. Keep it Bash 3.2 compatible.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/dev-common.sh
source "$SCRIPT_DIR/dev-common.sh"

KEYS="DEV_PLATFORM DEV_RUNTIME LAKEBASE_PROJECT_NAME LAKEBASE_PROFILE LAKEBASE_PG_ROLE LAKEBASE_PARENT_BRANCH LAKEBASE_DATABASE LAKEBASE_BRANCH_TTL LAKEBASE_ENDPOINT_ID LAKEBASE_PG_OPTIONS LAKEBASE_APP_NAME"
LAKEBASE_KEYS="LAKEBASE_PROJECT_NAME LAKEBASE_PROFILE LAKEBASE_PG_ROLE"
ADVANCED_KEYS="LAKEBASE_PARENT_BRANCH LAKEBASE_DATABASE LAKEBASE_BRANCH_TTL LAKEBASE_ENDPOINT_ID LAKEBASE_PG_OPTIONS LAKEBASE_APP_NAME"

usage() {
    cat <<'EOF'
Usage: make init [ARGS='options']   or   bash scripts/init.sh [options]

Creates or updates lakebase.config (Git-ignored) from lakebase.config.example.
Run it again at any time; current values are offered as defaults.

Machine and runtime:
  --platform macos|windows|linux   Machine type (default: detected)
  --runtime docker|native          docker: Docker Compose; native: local Python/Node + PGlite

Lakebase (optional; needed only for make dev-lakebase):
  --project ID                     Lakebase project ID (the part after projects/)
  --profile NAME                   Databricks CLI profile (never chosen automatically)
  --pg-role ROLE                   PostgreSQL OAuth role, usually your workspace user
  --pg-role-from-profile           Use the profile's signed-in Databricks user as the role
  --parent-branch NAME  --database NAME  --branch-ttl SECONDSs
  --endpoint-id ID      --pg-options OPTIONS  --app-name NAME
  --skip-lakebase                  Do not ask about Lakebase; keep current (or --from) values
                                   plus any Lakebase flags given

Behavior:
  -y, --yes                        Do not prompt; use flags, environment, and current values
  --from PATH                      Start from another lakebase.config (e.g. the main worktree's)
  --offline                        Make no Databricks CLI calls
  --no-probe                       Skip the Docker/Python/Node availability checks
  --config PATH                    File to write (default: ./lakebase.config)
  --example PATH                   Template (default: ./lakebase.config.example)
  -h, --help                       Show this help

Environment variables DEV_RUNTIME, DEV_PLATFORM, LAKEBASE_PROJECT_NAME,
LAKEBASE_PROFILE, and LAKEBASE_PG_ROLE are used when the matching flag is absent.
When stdin is not a terminal, --yes is implied; set DATACART_INIT_INTERACTIVE=1
to answer prompts from a pipe.

Examples:
  make init
  make init ARGS='--yes --runtime docker --skip-lakebase'
  bash scripts/init.sh -y --runtime native --profile my-profile --project my-project --pg-role-from-profile
EOF
}

usage_error() {
    printf 'init: %s\n' "$*" >&2
    printf "Run 'bash scripts/init.sh --help' for usage.\n" >&2
    exit 2
}

say() { printf '%s\n' "$*" >&2; }

# ---------------------------------------------------------------------------
# Variables: FLAG_<KEY>, OLD_<KEY>, NEW_<KEY> (Bash 3.2 has no associative arrays)
# ---------------------------------------------------------------------------

get() { eval "printf '%s' \"\${$1:-}\""; }
put() { printf -v "$1" '%s' "$2"; }

CONFIG_FILE="$DATACART_CONFIG"
EXAMPLE_FILE="$DATACART_ROOT/lakebase.config.example"
FROM_FILE=""
ASSUME_YES=false
OFFLINE=false
NO_PROBE=false
SKIP_LAKEBASE=false
ROLE_FROM_PROFILE=false

need_value() {
    [[ $# -ge 2 && -n "${2:-}" && "${2:0:2}" != "--" ]] || usage_error "$1 requires a value"
}

while [[ $# -gt 0 ]]; do
    option="$1"
    value=""
    if [[ "$option" == --*=* ]]; then
        value="${option#*=}"
        option="${option%%=*}"
        set -- "$option" "$value" "${@:2}"
    fi
    case "$option" in
        -h | --help) usage; exit 0 ;;
        -y | --yes) ASSUME_YES=true ;;
        --offline) OFFLINE=true ;;
        --no-probe) NO_PROBE=true ;;
        --skip-lakebase) SKIP_LAKEBASE=true ;;
        --pg-role-from-profile) ROLE_FROM_PROFILE=true ;;
        --platform) need_value "$@"; put FLAG_DEV_PLATFORM "$2"; shift ;;
        --runtime) need_value "$@"; put FLAG_DEV_RUNTIME "$2"; shift ;;
        --project) need_value "$@"; put FLAG_LAKEBASE_PROJECT_NAME "${2#projects/}"; shift ;;
        --profile) need_value "$@"; put FLAG_LAKEBASE_PROFILE "$2"; shift ;;
        --pg-role) need_value "$@"; put FLAG_LAKEBASE_PG_ROLE "$2"; shift ;;
        --parent-branch) need_value "$@"; put FLAG_LAKEBASE_PARENT_BRANCH "$2"; shift ;;
        --database) need_value "$@"; put FLAG_LAKEBASE_DATABASE "$2"; shift ;;
        --branch-ttl) need_value "$@"; put FLAG_LAKEBASE_BRANCH_TTL "$2"; shift ;;
        --endpoint-id) need_value "$@"; put FLAG_LAKEBASE_ENDPOINT_ID "$2"; shift ;;
        --app-name) need_value "$@"; put FLAG_LAKEBASE_APP_NAME "$2"; shift ;;
        --pg-options)
            [[ $# -ge 2 ]] || usage_error "--pg-options requires a value"
            put FLAG_LAKEBASE_PG_OPTIONS "$2"
            put FLAG_SET_LAKEBASE_PG_OPTIONS 1
            shift
            ;;
        --from) need_value "$@"; FROM_FILE="$2"; shift ;;
        --config) need_value "$@"; CONFIG_FILE="$2"; shift ;;
        --example) need_value "$@"; EXAMPLE_FILE="$2"; shift ;;
        *) usage_error "unknown option: $option" ;;
    esac
    shift
done

INTERACTIVE=true
if [[ "$ASSUME_YES" == "true" ]]; then
    INTERACTIVE=false
elif [[ ! -t 0 && "${DATACART_INIT_INTERACTIVE:-0}" != "1" ]]; then
    INTERACTIVE=false
    say "stdin is not a terminal, so make init runs non-interactively (as with --yes)."
    say "To answer prompts, run 'bash scripts/init.sh' directly in a terminal, or set DATACART_INIT_INTERACTIVE=1."
fi

[[ -f "$EXAMPLE_FILE" ]] || die "Template not found: $EXAMPLE_FILE"
[[ -z "$FROM_FILE" || -f "$FROM_FILE" ]] || usage_error "--from file not found: $FROM_FILE"

# ---------------------------------------------------------------------------
# Validation: values are written inside "${VAR:-value}", so reject characters
# that would change how Bash reads the line instead of trying to escape them.
# ---------------------------------------------------------------------------

validation_error() {
    local key="$1" value="$2" cr=$'\r' lf=$'\n'
    case "$value" in
        *\"* | *\$* | *\`* | *\\* | *\}* | *"$cr"* | *"$lf"*)
            printf '%s must not contain quotes, $, backticks, backslashes, } or line breaks' "$key"
            return
            ;;
    esac
    case "$key" in
        DEV_RUNTIME)
            [[ -z "$value" ]] || is_one_of "$value" "$DATACART_RUNTIMES" ||
                printf 'runtime must be docker or native (got %s)' "$value"
            ;;
        DEV_PLATFORM)
            [[ -z "$value" ]] || is_one_of "$value" "$DATACART_PLATFORMS" ||
                printf 'machine type must be macos, windows, or linux (got %s)' "$value"
            ;;
        LAKEBASE_BRANCH_TTL)
            [[ -z "$value" || "$value" =~ ^[0-9]+s$ ]] ||
                printf 'branch TTL must be a number of seconds such as 21600s (got %s)' "$value"
            ;;
        LAKEBASE_APP_NAME)
            [[ -z "$value" || "$value" =~ ^[a-z][a-z0-9-]{0,28}[a-z0-9]$ ]] ||
                printf 'app name must be 2-30 lowercase letters, digits, or hyphens (got %s)' "$value"
            ;;
        LAKEBASE_PG_OPTIONS | LAKEBASE_PG_ROLE) ;;
        *)
            [[ ! "$value" =~ [[:space:]/] ]] ||
                printf '%s must not contain spaces or slashes (got %s)' "$key" "$value"
            ;;
    esac
}

check_value() {
    local message
    message="$(validation_error "$1" "$2")"
    [[ -z "$message" ]] || usage_error "$message"
}

# ---------------------------------------------------------------------------
# Starting values: template defaults, then the current file (or --from), then
# environment variables, then flags.
# ---------------------------------------------------------------------------

SEED_FILE="$CONFIG_FILE"
if [[ -n "$FROM_FILE" ]]; then
    SEED_FILE="$FROM_FILE"
elif [[ ! -f "$CONFIG_FILE" && "$INTERACTIVE" == "true" ]]; then
    # A new worktree can start from the main worktree's settings.
    main_worktree="$(git -C "$DATACART_ROOT" worktree list --porcelain 2>/dev/null | sed -n '1s/^worktree //p' | tr -d '\r')"
    if [[ -n "$main_worktree" && -f "$main_worktree/lakebase.config" &&
        "$(cd "$main_worktree" && pwd)" != "$DATACART_ROOT" ]]; then
        printf 'Start from the main worktree settings in %s/lakebase.config? [Y/n] ' "$main_worktree" >&2
        read -r reply || die "Aborted."
        case "$reply" in n | N | no | NO) ;; *) SEED_FILE="$main_worktree/lakebase.config" ;; esac
    fi
fi

for key in $KEYS; do
    put "DEFAULT_$key" "$(config_file_value "$EXAMPLE_FILE" "$key")"
    if [[ -f "$CONFIG_FILE" ]]; then
        put "OLD_$key" "$(config_file_value "$CONFIG_FILE" "$key")"
    else
        put "OLD_$key" ""
    fi
    # Keys the file predates (or lacks) start from the template default.
    put "NEW_$key" "$(config_file_value "$SEED_FILE" "$key" "$(get "DEFAULT_$key")")"
done

for key in DEV_RUNTIME DEV_PLATFORM LAKEBASE_PROJECT_NAME LAKEBASE_PROFILE LAKEBASE_PG_ROLE LAKEBASE_APP_NAME; do
    env_value="$(printenv "$key" 2>/dev/null | tr -d '\r' || true)"
    if [[ -z "$(get "FLAG_$key")" && -n "$env_value" ]]; then
        put "FLAG_$key" "$env_value"
        put "FROM_ENV_$key" 1
        if [[ "$env_value" != "$(get "NEW_$key")" ]]; then
            say "Using $key=$env_value from the environment (unset it to keep ${SEED_FILE##*/}'s value)."
        fi
    fi
done

for key in $KEYS; do
    flag="$(get "FLAG_$key")"
    if [[ -n "$flag" || -n "$(get "FLAG_SET_$key")" ]]; then
        check_value "$key" "$flag"
        put "NEW_$key" "$flag"
    fi
done

# ---------------------------------------------------------------------------
# Prompt helpers
# ---------------------------------------------------------------------------

# Helpers assign through `put`, so their locals use unique names that cannot
# shadow the caller's variable (Bash scoping is dynamic).

# ask VAR "Question" DEFAULT: read one line into VAR; Enter keeps DEFAULT.
ask() {
    local __ask_var="$1" __ask_question="$2" __ask_default="${3:-}" __ask_reply
    if [[ -n "$__ask_default" ]]; then
        printf '%s [%s]: ' "$__ask_question" "$__ask_default" >&2
    else
        printf '%s: ' "$__ask_question" >&2
    fi
    read -r __ask_reply || die "Aborted."
    __ask_reply="${__ask_reply%$'\r'}"
    [[ -n "$__ask_reply" ]] || __ask_reply="$__ask_default"
    put "$__ask_var" "$__ask_reply"
}

# confirm "Question" y|n: return 0 for yes.
confirm() {
    local question="$1" default="${2:-n}" reply hint="[y/N]"
    [[ "$default" == "y" ]] && hint="[Y/n]"
    if [[ "$INTERACTIVE" != "true" ]]; then
        [[ "$default" == "y" ]]
        return
    fi
    printf '%s %s ' "$question" "$hint" >&2
    read -r reply || die "Aborted."
    reply="${reply%$'\r'}"
    [[ -n "$reply" ]] || reply="$default"
    case "$reply" in y | Y | yes | YES | Yes) return 0 ;; *) return 1 ;; esac
}

# choose VAR "Question" DEFAULT choice...: accept a number or a choice name.
choose() {
    local __choose_var="$1" __choose_question="$2" __choose_default="$3" __choose_reply __choose_index __choose_item
    shift 3
    while true; do
        __choose_index=1
        for __choose_item in "$@"; do
            printf '  %d) %s\n' "$__choose_index" "$__choose_item" >&2
            __choose_index=$((__choose_index + 1))
        done
        ask __choose_reply "$__choose_question" "$__choose_default"
        __choose_index=1
        for __choose_item in "$@"; do
            if [[ "$__choose_reply" == "$__choose_index" || "$__choose_reply" == "${__choose_item%% *}" ]]; then
                put "$__choose_var" "${__choose_item%% *}"
                return
            fi
            __choose_index=$((__choose_index + 1))
        done
        say "Please choose one of the numbers or names above."
    done
}

# prompt_validated VAR KEY "Question" DEFAULT: ask until the value is valid; - clears.
prompt_validated() {
    local __pv_var="$1" __pv_key="$2" __pv_question="$3" __pv_default="$4" __pv_reply __pv_message
    while true; do
        ask __pv_reply "$__pv_question" "$__pv_default"
        [[ "$__pv_reply" == "-" ]] && __pv_reply=""
        __pv_message="$(validation_error "$__pv_key" "$__pv_reply")"
        if [[ -z "$__pv_message" ]]; then
            put "$__pv_var" "$__pv_reply"
            return
        fi
        say "$__pv_message"
    done
}

# ---------------------------------------------------------------------------
# Probes
# ---------------------------------------------------------------------------

DOCKER_STATUS="not checked"
NATIVE_STATUS="not checked"
DOCKER_READY=false
NATIVE_READY=false

probe_tools() {
    if command -v docker >/dev/null 2>&1; then
        if ! docker compose version >/dev/null 2>&1; then
            DOCKER_STATUS="installed, but Docker Compose v2 is missing"
        elif docker info >/dev/null 2>&1; then
            DOCKER_STATUS="ready ($(docker compose version --short 2>/dev/null | tr -d '\r'))"
            DOCKER_READY=true
        else
            DOCKER_STATUS="installed, but the Docker daemon is not running"
            DOCKER_READY=true
        fi
    else
        DOCKER_STATUS="not installed"
    fi

    local python_version node_version node_major missing=""
    python_version="$(DATACART_PYTHON_MIN=3.12 bash "$SCRIPT_DIR/python.sh" -c \
        'import ensurepip, platform, venv; print(platform.python_version())' 2>/dev/null | tr -d '\r' || true)"
    [[ -n "$python_version" ]] || missing="Python 3.12+ with venv"
    node_version="$(node -p 'process.versions.node' 2>/dev/null | tr -d '\r' || true)"
    node_major="${node_version%%.*}"
    if [[ -z "$node_version" || ! "$node_major" =~ ^[0-9]+$ || "$node_major" -lt 20 ]]; then
        missing="${missing:+$missing, }Node.js 20+${node_version:+ (found $node_version)}"
    fi
    command -v npm >/dev/null 2>&1 || missing="${missing:+$missing, }npm"
    if [[ -z "$missing" ]]; then
        NATIVE_STATUS="ready (Python $python_version, Node.js $node_version)"
        NATIVE_READY=true
    else
        NATIVE_STATUS="missing $missing"
    fi
}

install_hint() {
    case "$1:$2" in
        docker:windows) say "  Install Docker Desktop (WSL 2 backend), start it, then reopen Git Bash." ;;
        docker:macos) say "  Install and start Docker Desktop (or another Docker engine with Compose v2)." ;;
        docker:*) say "  Install Docker Engine with the Compose v2 plugin and start the daemon." ;;
        native:windows) say "  Install Python 3.12+ (python.org, 'Add python.exe to PATH') and Node.js LTS, then reopen Git Bash." ;;
        native:macos) say "  Install Python 3.12+ and Node.js 20+, for example: brew install python@3.12 node" ;;
        native:*) say "  Install Python 3.12+ (with venv) and Node.js 20+ with npm." ;;
    esac
}

# ---------------------------------------------------------------------------
# Databricks CLI helpers (all optional; failures become warnings)
# ---------------------------------------------------------------------------

databricks_available() {
    [[ "$OFFLINE" != "true" ]] && command -v databricks >/dev/null 2>&1
}

json_strings() {
    # Print the string values of FIELD from JSON on stdin, one per line.
    local field="$1"
    if command -v jq >/dev/null 2>&1; then
        tr -d '\r' | jq -r ".. | objects | .$field? // empty" 2>/dev/null
    else
        tr -d '\r' | grep -o "\"$field\": *\"[^\"]*\"" | sed 's/.*: *"\(.*\)"/\1/'
    fi
}

list_profiles() {
    if databricks_available; then
        databricks auth profiles --skip-validate -o json 2>/dev/null | json_strings name && return
    fi
    local cfg="${DATABRICKS_CONFIG_FILE:-$HOME/.databrickscfg}"
    [[ -f "$cfg" ]] && tr -d '\r' <"$cfg" | sed -n 's/^\[\(.*\)\][[:space:]]*$/\1/p' | grep -v '^__settings__$'
    return 0
}

profile_user() {
    databricks_available || return 0
    databricks current-user me --profile "$1" -o json 2>/dev/null | json_strings userName | head -1
}

# ---------------------------------------------------------------------------
# 1. Machine type
# ---------------------------------------------------------------------------

DETECTED_PLATFORM="$(detect_platform)"
[[ -n "$NEW_DEV_PLATFORM" ]] || NEW_DEV_PLATFORM="$DETECTED_PLATFORM"

if [[ "$INTERACTIVE" == "true" ]]; then
    say ""
    say "DataCart local development setup -> $(basename "$CONFIG_FILE")"
    say ""
    say "1. Machine type (detected: $DETECTED_PLATFORM; uname -s: $(uname -s 2>/dev/null))"
    while true; do
        choose NEW_DEV_PLATFORM "Machine type" "$NEW_DEV_PLATFORM" "macos" "windows (Git Bash)" "linux"
        [[ "$NEW_DEV_PLATFORM" == "$DETECTED_PLATFORM" ]] && break
        confirm "This machine looks like $DETECTED_PLATFORM. Use $NEW_DEV_PLATFORM anyway?" n && break
    done
fi
check_value DEV_PLATFORM "$NEW_DEV_PLATFORM"

# ---------------------------------------------------------------------------
# 2. Runtime
# ---------------------------------------------------------------------------

if [[ "$NO_PROBE" != "true" ]]; then
    probe_tools
fi

if [[ -z "$NEW_DEV_RUNTIME" ]]; then
    if [[ "$DOCKER_READY" == "true" && "$NEW_DEV_PLATFORM" != "windows" ]]; then
        NEW_DEV_RUNTIME=docker
    elif [[ "$NATIVE_READY" == "true" ]]; then
        NEW_DEV_RUNTIME=native
    elif [[ "$DOCKER_READY" == "true" ]]; then
        NEW_DEV_RUNTIME=docker
    fi
fi

if [[ "$INTERACTIVE" == "true" ]]; then
    say ""
    say "2. Development runtime"
    say "   docker: $DOCKER_STATUS"
    say "   native: $NATIVE_STATUS"
    while true; do
        choose NEW_DEV_RUNTIME "Runtime" "$NEW_DEV_RUNTIME" \
            "docker (PostgreSQL container, FastAPI, Nginx; data kept in a Docker volume)" \
            "native (local Python and Node.js processes; in-memory PGlite database)"
        ready="$NATIVE_READY"
        [[ "$NEW_DEV_RUNTIME" == "docker" ]] && ready="$DOCKER_READY"
        if [[ "$ready" == "true" || "$NO_PROBE" == "true" ]]; then
            break
        fi
        say "The $NEW_DEV_RUNTIME runtime does not look ready on this machine."
        install_hint "$NEW_DEV_RUNTIME" "$NEW_DEV_PLATFORM"
        confirm "Use $NEW_DEV_RUNTIME anyway?" n && break
    done
fi

if [[ -z "$NEW_DEV_RUNTIME" ]]; then
    say "Choose a development runtime: --runtime docker or --runtime native."
    if [[ "$NO_PROBE" != "true" ]]; then
        say "  docker: $DOCKER_STATUS"
        say "  native: $NATIVE_STATUS"
    fi
    exit 1
fi
check_value DEV_RUNTIME "$NEW_DEV_RUNTIME"

if [[ -n "$OLD_DEV_RUNTIME" && "$OLD_DEV_RUNTIME" != "$NEW_DEV_RUNTIME" ]]; then
    running=false
    if [[ "$OLD_DEV_RUNTIME" == "native" && -f "$DATACART_ROOT/.dev/session.json" ]]; then
        running=true
    elif [[ "$OLD_DEV_RUNTIME" == "docker" ]] && command -v docker >/dev/null 2>&1; then
        context_id="$(bash "$SCRIPT_DIR/dev-context-id.sh" 2>/dev/null || true)"
        if [[ -n "$context_id" && -n "$(docker compose -p "lakebase-local-dev-$context_id" ps -q 2>/dev/null || true)" ]]; then
            running=true
        fi
    fi
    if [[ "$running" == "true" ]]; then
        say "A $OLD_DEV_RUNTIME development session appears to be running in this checkout."
        say "Stop it first so it is not left behind: DEV_RUNTIME=$OLD_DEV_RUNTIME make dev-down"
    fi
fi

# ---------------------------------------------------------------------------
# 3. Lakebase
# ---------------------------------------------------------------------------

configure_lakebase=false
if [[ "$SKIP_LAKEBASE" != "true" ]]; then
    if [[ "$INTERACTIVE" == "true" ]]; then
        default=n
        [[ -n "$NEW_LAKEBASE_PROJECT_NAME$NEW_LAKEBASE_PROFILE" ]] && default=y
        say ""
        say "3. Lakebase (optional): make dev-lakebase connects to a branch of an existing Lakebase project."
        confirm "Configure Lakebase settings now?" "$default" && configure_lakebase=true
    fi
fi

PROFILE_USER=""
if [[ "$configure_lakebase" == "true" ]]; then
    if databricks_available; then
        if ! databricks postgres --help >/dev/null 2>&1; then
            say "Warning: this Databricks CLI has no 'databricks postgres' commands; upgrade it (0.294.0 or newer)."
        fi
    elif [[ "$OFFLINE" != "true" ]]; then
        say "Warning: the Databricks CLI is not on PATH. Lakebase mode needs it (0.294.0 or newer) and jq."
    fi

    profiles="$(list_profiles | tr -d '\r' || true)"
    if [[ -n "$profiles" ]]; then
        say "Databricks CLI profiles:"
        index=1
        while IFS= read -r name; do
            marker=""
            [[ "$name" == "$NEW_LAKEBASE_PROFILE" ]] && marker=" (current)"
            say "  $index) $name$marker"
            index=$((index + 1))
        done <<<"$profiles"
    else
        say "No Databricks CLI profiles found. Create one with: databricks auth login --host <workspace-url> --profile <name>"
    fi
    while true; do
        prompt_validated reply LAKEBASE_PROFILE "Profile number or name (Enter keeps the current value, - clears)" "$NEW_LAKEBASE_PROFILE"
        if [[ "$reply" =~ ^[0-9]+$ && -n "$profiles" ]]; then
            picked=""
            (( 10#$reply >= 1 )) && picked="$(sed -n "$((10#$reply))p" <<<"$profiles")"
            if [[ -z "$picked" ]]; then
                say "No profile number $reply."
                continue
            fi
            reply="$picked"
        fi
        NEW_LAKEBASE_PROFILE="$reply"
        break
    done

    if [[ -n "$NEW_LAKEBASE_PROFILE" ]] && databricks_available; then
        PROFILE_USER="$(profile_user "$NEW_LAKEBASE_PROFILE" || true)"
        if [[ -z "$PROFILE_USER" ]]; then
            say "Warning: could not sign in with profile $NEW_LAKEBASE_PROFILE."
            say "  Authenticate with: databricks auth login --profile $NEW_LAKEBASE_PROFILE"
        else
            say "Profile $NEW_LAKEBASE_PROFILE is signed in as $PROFILE_USER."
        fi
    fi

    while true; do
        prompt_validated reply LAKEBASE_PROJECT_NAME "Lakebase project ID ('?' lists projects, - clears)" "$NEW_LAKEBASE_PROJECT_NAME"
        if [[ "$reply" == "?" ]]; then
            if [[ -n "$NEW_LAKEBASE_PROFILE" ]] && databricks_available; then
                databricks postgres list-projects --profile "$NEW_LAKEBASE_PROFILE" -o json 2>/dev/null |
                    json_strings name | sed 's#^projects/##; s/^/  /' >&2 || say "Could not list projects."
            else
                say "Choose a signed-in profile first to list projects."
            fi
            continue
        fi
        NEW_LAKEBASE_PROJECT_NAME="${reply#projects/}"
        break
    done
    if [[ -n "$NEW_LAKEBASE_PROJECT_NAME" && -n "$PROFILE_USER" ]] &&
        ! databricks postgres get-project "projects/$NEW_LAKEBASE_PROJECT_NAME" --profile "$NEW_LAKEBASE_PROFILE" -o json >/dev/null 2>&1; then
        say "Warning: project projects/$NEW_LAKEBASE_PROJECT_NAME was not found with profile $NEW_LAKEBASE_PROFILE."
    fi

    role_default="$NEW_LAKEBASE_PG_ROLE"
    if [[ -n "$PROFILE_USER" && "$role_default" != "$PROFILE_USER" ]]; then
        if [[ -n "$role_default" ]]; then
            say "The current role is $role_default; the profile's user is $PROFILE_USER."
        else
            role_default="$PROFILE_USER"
        fi
    fi
    prompt_validated NEW_LAKEBASE_PG_ROLE LAKEBASE_PG_ROLE "PostgreSQL role (usually your workspace user; - clears)" "$role_default"

    if confirm "Change advanced Lakebase settings (parent branch, database, TTL, endpoint, session options)?" n; then
        prompt_validated NEW_LAKEBASE_PARENT_BRANCH LAKEBASE_PARENT_BRANCH "Parent branch" "$NEW_LAKEBASE_PARENT_BRANCH"
        prompt_validated NEW_LAKEBASE_DATABASE LAKEBASE_DATABASE "Database" "$NEW_LAKEBASE_DATABASE"
        prompt_validated NEW_LAKEBASE_BRANCH_TTL LAKEBASE_BRANCH_TTL "Development branch TTL" "$NEW_LAKEBASE_BRANCH_TTL"
        prompt_validated NEW_LAKEBASE_ENDPOINT_ID LAKEBASE_ENDPOINT_ID "Endpoint ID to create if none exists" "$NEW_LAKEBASE_ENDPOINT_ID"
        prompt_validated NEW_LAKEBASE_PG_OPTIONS LAKEBASE_PG_OPTIONS "PostgreSQL session options (- for none)" "$NEW_LAKEBASE_PG_OPTIONS"
        prompt_validated NEW_LAKEBASE_APP_NAME LAKEBASE_APP_NAME "Databricks App name for make deploy (2-30 chars; - clears)" "$NEW_LAKEBASE_APP_NAME"
    fi
elif [[ "$ROLE_FROM_PROFILE" == "true" ]]; then
    [[ -n "$NEW_LAKEBASE_PROFILE" ]] || usage_error "--pg-role-from-profile needs --profile (or LAKEBASE_PROFILE)"
    [[ "$OFFLINE" != "true" ]] || usage_error "--pg-role-from-profile cannot be used with --offline"
    PROFILE_USER="$(profile_user "$NEW_LAKEBASE_PROFILE" || true)"
    [[ -n "$PROFILE_USER" ]] || die "Could not read the signed-in user of profile $NEW_LAKEBASE_PROFILE; run: databricks auth login --profile $NEW_LAKEBASE_PROFILE"
    NEW_LAKEBASE_PG_ROLE="$PROFILE_USER"
fi

for key in $KEYS; do
    check_value "$key" "$(get "NEW_$key")"
done

# ---------------------------------------------------------------------------
# 4. Review and write
# ---------------------------------------------------------------------------

SETTING_RE='^([A-Z_][A-Z0-9_]*)="\$\{([A-Z_][A-Z0-9_]*):-.*\}"$'
ASSIGNMENT_RE='^(export[[:space:]]+)?([A-Za-z_][A-Za-z0-9_]*)='

render_config() {
    local line key value known
    while IFS= read -r line || [[ -n "$line" ]]; do
        line="${line%$'\r'}"
        key=""
        if [[ "$line" =~ $SETTING_RE ]] && [[ "${BASH_REMATCH[1]}" == "${BASH_REMATCH[2]}" ]]; then
            key="${BASH_REMATCH[1]}"
        fi
        if [[ -n "$key" ]] && is_one_of "$key" "$KEYS"; then
            value="$(get "NEW_$key")"
            printf '%s="${%s:-%s}"\n' "$key" "$key" "$value"
        else
            printf '%s\n' "$line"
        fi
    done <"$EXAMPLE_FILE"

    # Keep settings this script does not manage, such as personal additions.
    [[ -f "$SEED_FILE" ]] || return 0
    local preserved=""
    while IFS= read -r line || [[ -n "$line" ]]; do
        line="${line%$'\r'}"
        [[ "$line" =~ $ASSIGNMENT_RE ]] || continue
        key="${BASH_REMATCH[2]}"
        known=false
        is_one_of "$key" "$KEYS" && known=true
        grep -q "^$key=" "$EXAMPLE_FILE" && known=true
        [[ "$known" == "true" ]] || preserved="$preserved$line"$'\n'
    done <"$SEED_FILE"
    if [[ -n "$preserved" ]]; then
        printf '\n# Preserved from the previous configuration.\n%s' "$preserved"
    fi
}

rendered="$(render_config)"
current=""
[[ -f "$CONFIG_FILE" ]] && current="$(tr -d '\r' <"$CONFIG_FILE")"

if [[ "$rendered" == "$current" ]]; then
    say ""
    say "$(basename "$CONFIG_FILE") is already up to date."
else
    say ""
    if [[ -f "$CONFIG_FILE" ]]; then
        say "Changes to $(basename "$CONFIG_FILE"):"
    else
        say "Settings for a new $(basename "$CONFIG_FILE"):"
    fi
    for key in $KEYS; do
        old="$(get "OLD_$key")"
        new="$(get "NEW_$key")"
        if [[ ! -f "$CONFIG_FILE" ]]; then
            say "  $key=${new:-(empty)}"
        elif [[ "$old" != "$new" ]]; then
            say "  $key: ${old:-(empty)} -> ${new:-(empty)}"
        fi
    done
    if ! confirm "Write $(basename "$CONFIG_FILE")?" y; then
        say "Nothing written."
        exit 1
    fi
    config_dir="$(cd "$(dirname "$CONFIG_FILE")" && pwd)"
    tmp_file="$(mktemp "$config_dir/$(basename "$CONFIG_FILE").tmp.XXXXXX")"
    trap 'rm -f "$tmp_file"' EXIT
    printf '%s\n' "$rendered" >"$tmp_file"
    chmod 600 "$tmp_file"
    mv "$tmp_file" "$CONFIG_FILE"
    trap - EXIT
    say "Wrote $CONFIG_FILE"
fi

# ---------------------------------------------------------------------------
# 5. Next steps
# ---------------------------------------------------------------------------

if command -v make >/dev/null 2>&1; then
    run_cmd="make"
else
    run_cmd="bash scripts/devctl.sh"
fi
say ""
say "Next steps ($NEW_DEV_RUNTIME runtime on $NEW_DEV_PLATFORM):"
say "  $run_cmd dev-local      # start with a local database"
say "  $run_cmd url            # in another terminal: print the storefront URL"
if [[ -n "$NEW_LAKEBASE_PROJECT_NAME" && -n "$NEW_LAKEBASE_PROFILE" ]]; then
    say "  $run_cmd dev-lakebase   # start against this Git branch's Lakebase branch"
    say "  $run_cmd hooks-install  # optional: provision Lakebase branches on git checkout"
fi
if [[ "$run_cmd" != "make" && "$NEW_DEV_PLATFORM" == "windows" ]]; then
    say "  (Optional) Install GNU make to use the make commands: winget install ezwinports.make"
fi
if [[ -z "$(git -C "$DATACART_ROOT" config user.name 2>/dev/null || true)" ]]; then
    say "Warning: set your Git name first; development names derive from it: git config --global user.name \"Your Name\""
fi
if [[ "$NEW_DEV_RUNTIME" == "native" ]]; then
    say "The first native start creates .venv and installs Python and npm dependencies (network access needed)."
fi
