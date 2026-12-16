# DataCart Storefront

Includes the React frontend, FastAPI backend, Alembic migrations, two local
development runtimes, and Lakebase branch tooling. Credentials, caches, build
output, and installed dependencies are generated locally.

## Quick start

```bash
make init        # choose machine type, runtime, and (optionally) Lakebase settings
make dev-local   # start with a local database
make url         # in a second terminal: print this worktree's storefront URL
```

`make init` asks a few questions in the terminal and writes `lakebase.config`
(Git-ignored) from the tracked `lakebase.config.example`. Run it again at any
time; current values are offered as defaults. Without GNU make, run the same
commands as `bash scripts/init.sh` and `bash scripts/devctl.sh <target>`, for
example `bash scripts/devctl.sh dev-local`.

## Choose a runtime

| Runtime | What runs | Local database | Best for |
| --- | --- | --- | --- |
| `docker` | Docker Compose: FastAPI, an Nginx-served frontend build, PostgreSQL 17 | Persistent Docker volume per branch context | Closest to production; no local Python/Node needed |
| `native` | Local processes: FastAPI with reload, Vite with hot reload, PGlite | In-memory PGlite, discarded when the session stops | Machines without Docker, fast frontend iteration |

Both runtimes support `make dev-lakebase` against a Lakebase branch.

Prerequisites (both runtimes need Git with `user.name` configured):

| | Docker runtime | Native runtime |
| --- | --- | --- |
| macOS | Docker Desktop (Compose v2), make, `jq` for `make check` | Python 3.12+, Node.js 20+ with npm, make |
| Windows (Git Bash) | Docker Desktop with the WSL 2 backend, GNU make, `jq` for `make check` | Python 3.12+, Node.js 20+ with npm; make optional |
| Linux | Docker Engine with Compose v2, make, `jq` for `make check` | Python 3.12+ with venv, Node.js 20+ with npm, make |

Lakebase mode additionally needs the Databricks CLI (0.294.0 or newer, with
`databricks postgres`) and `jq`. Docker users need only Python 3.9+ for the
optional Git hooks and `make check`.

## Configure with `make init`

The interactive flow:

1. **Machine type**: macOS, Windows (Git Bash), or Linux, detected from `uname`.
2. **Runtime**: shows whether Docker and the native toolchain are ready on this
   machine, suggests one, and explains what to install for the other.
3. **Lakebase (optional)**: pick a Databricks CLI profile from a numbered list
   (never chosen automatically), a project (`?` lists your projects), and the
   PostgreSQL role (defaults to the profile's signed-in user).
4. **Review**: shows the changes and writes `lakebase.config` with mode 0600.

Non-interactive use, for scripts and CI:

```bash
make init ARGS='--yes --runtime docker --skip-lakebase'
bash scripts/init.sh -y --runtime native --profile <profile> --project <project-id> --pg-role-from-profile
bash scripts/init.sh --help
```

Every setting keeps the `VAR="${VAR:-value}"` form, so an exported environment
variable wins over the file. Override the runtime once with
`DEV_RUNTIME=native make dev-local`; `make status` shows the runtime in effect
and where it came from. Run `make dev-down` before switching runtimes so the
previous session does not keep running. A new worktree can start from the main
worktree's settings: `make init` offers to copy them.

## Commands

| Command | Docker runtime | Native runtime |
| --- | --- | --- |
| `make dev-local` (`SEED=1` optional) | Compose with PostgreSQL (`SEED=1` loads synthetic local fixtures) | PGlite, FastAPI, Vite (`SEED=1` loads synthetic local fixtures) |
| `make seed-local` | Load synthetic fixtures into a running local PostgreSQL container | Load synthetic fixtures into a running local PGlite session |
| `make dev-lakebase` | Compose with `compose.lakebase.yaml` | FastAPI and Vite against Lakebase |
| `make refresh-lakebase` | New credential; recreates only the backend container | New credential; restarts only the backend process |
| `make url` | Storefront URL from Compose | Storefront URL from the session |
| `make compose ARGS='...'` | Scoped Compose command | Not available; logs are under `.dev/<context-id>/` |
| `make dev-down` / `make dev-destroy` | Stop / also delete volumes | Stop / also delete session logs |
| `make deploy` / `make deploy-db` / `make deploy-app` | Prepare Lakebase DB and deploy Databricks App via DAB | Same (uses `.venv` for DB setup) |
| `make bundle-validate` | Strict-validate `databricks.yml` using `lakebase.config` | Same |
| `make check` | Common checks plus Compose configuration | Common checks plus PGlite integration tests and a frontend build |

Every `make <target>` also works as `bash scripts/devctl.sh <target>`.

## Windows setup (Git Bash)

Install [Git for Windows](https://gitforwindows.org/) and run every command from
**Git Bash** (on Windows, `System32\bash.exe` is the WSL launcher, not Git
Bash). Then install, for your chosen runtime:

- Docker runtime: Docker Desktop with the WSL 2 backend.
- Native runtime: Python 3.12+ from python.org with **Add python.exe to PATH**
  enabled, and a current Node.js LTS release (20+). Reopen Git Bash afterwards.
- Optional: GNU make (`winget install ezwinports.make`), `jq` (`winget install
  jqlang.jq`), and for Lakebase the Databricks CLI (`winget install
  Databricks.DatabricksCLI`).

Set `git config --global user.name "Your Name"` if Git is not configured yet,
then run `make init` (or `bash scripts/init.sh`). WSL, administrator rights,
and Unix symlinks are not required. Use a normal user folder rather than a
synced OneDrive folder.

Shell scripts, hooks, and the files read inside containers keep LF line endings
through `.gitattributes`, even with `core.autocrlf=true`. A clone made before
`.gitattributes` existed may report `$'\r': command not found`; commit or stash
your work and re-clone. The native launcher finds `python3`, `python`, or
`py -3` and skips the Microsoft Store alias; set `DATACART_PYTHON` to choose an
interpreter. With Docker Desktop, the backend's reloader polls for changes
because bind mounts from Windows drives do not deliver file events.
Keep this checkout and its `.dev/` and `.env.lakebase` files in your private
user folder; Windows protects them through inherited NTFS permissions rather
than POSIX mode bits.

## Prepare a Databricks workspace

### Option A: Deploy locally with Databricks Asset Bundles (`make deploy`)

Once a Lakebase project exists, you can prepare its database and deploy the
Databricks App directly from your local checkout using `lakebase.config` — no
workspace Git folder or manual notebook edits required.

1. Set `LAKEBASE_PROFILE`, `LAKEBASE_PROJECT_NAME`, and `LAKEBASE_APP_NAME`
   (2–30 lowercase letters, digits, or hyphens) via `make init` or in
   `lakebase.config`:
   ```bash
   make init ARGS='--yes --app-name datacart-storefront-me'
   ```
2. Validate and deploy:
   ```bash
   make bundle-validate   # build frontend/dist and strict-validate databricks.yml
   make deploy            # run deploy-db (role, Alembic, seed) then deploy-app
   ```
   You can also run `make deploy-db` or `make deploy-app` independently, or pass
   `ARGS='--target prod'` / `ARGS='--skip-build'`. If `LAKEBASE_APP_NAME`
   already exists on the same Lakebase database (for example from an earlier
   notebook run), `make deploy-app` automatically binds it to the bundle before
   deploying.

### Option B: Workshop notebooks

Start with [notebook 0, Run all](notebooks/0_run_all.py), to create/reuse the
Lakebase project, apply migrations and seed data, and deploy the app with one
Python input block. For a guided workshop, run the individual notebooks instead:
project creation (1, optional), schema and seed (2), and app deployment (3).
Notebook 4 previews and explicitly tears down the app and dedicated project.
You can use an existing clickops project in notebook 0 or start directly at 2.
Import the complete repository so supporting files remain available.

## Docker runtime

The local stack builds the React storefront from source and serves it with
Nginx, alongside the FastAPI backend and PostgreSQL 17. Use the Make targets
rather than raw `docker compose` commands. Each development context gets one
eight-character ID shared by its Compose project (`lakebase-local-dev-<id>`)
and Lakebase branch. Cursor worktrees reuse the ID embedded in an exact
`cursor/<id>` Git branch; other branches derive it from the raw Git user and
branch names. This isolates containers, networks, images, and `postgres-data`
volumes between feature branches.

The Compose build uses the Databricks PyPI and npm proxies by default. Override
`PIP_INDEX_URL` or `NPM_REGISTRY` when different package indexes are required.

Docker assigns each development context a free loopback port for the
storefront; `make url` prints it. Append `/supplier` for the supplier view or
`/api/health` for backend health. FastAPI and PostgreSQL are not published on
host ports; the storefront proxies API requests to FastAPI over the worktree's
private Compose network.

The backend source is bind-mounted, so Python changes trigger an automatic
reload. Frontend source changes require rebuilding the frontend image:

```bash
make compose ARGS='build frontend'
make compose ARGS='up -d frontend'
```

Useful commands:

```bash
make compose ARGS='logs -f backend'
make compose ARGS='exec postgres psql -U datacart -d datacart'
make dev-down
make dev-destroy  # Also deletes only this branch context's local database data.
```

Alembic migrations run automatically before the backend starts. A fresh
PostgreSQL volume creates an empty `ecommerce` schema by default (`SEED=0`).
Pass `SEED=1` (`make dev-local SEED=1`) or run `make seed-local` against a
running local stack to idempotently populate clearly synthetic fixtures
(`Product-1`..`Product-6`, `Customer-1`..`Customer-2`, inventory, and two
example orders). `ecommerce.reviews` is intentionally left empty so local
fixtures mirror real-world incomplete seed data. Both `SEED=1` and
`make seed-local` refuse to run against Lakebase.
Run `make dev-down` before switching branches in the same checkout so the old
branch context does not keep running.

## Native runtime

`make dev-local` creates a checkout-local `.venv`, installs missing or changed
Python and Node dependencies, and starts three native processes: PGlite,
FastAPI with Python reload, and Vite with frontend hot reload. Alembic applies
the migrations before FastAPI starts. PGlite packages have a separate lockfile
under `scripts/dev/`; they are not production app dependencies. The first start
needs network access; package installation honours your pip/npm configuration,
`PIP_INDEX_URL`, and `NPM_REGISTRY`.

Each session uses free loopback ports; `make url` prints the storefront URL.
Vite proxies `/api` and `/supplier` to FastAPI, and all services bind to
`127.0.0.1`. The terminal streams labelled service logs, also saved under
`.dev/<context-id>/`. Stop with Ctrl+C or `make dev-down` from another terminal.

A local database starts with **schema only, without seed data**. Records added
manually survive frontend edits, browser refreshes, and Python reloads, and are
discarded when the session stops. Restart the session to apply migration
changes. Only one session can run in a checkout at a time; separate worktrees
get independent processes, ports, logs, and databases. A startup failure or an
unexpected service exit stops the whole session; PGlite is never restarted with
an empty replacement database.

PGlite has one underlying PostgreSQL session, so local requests serialize
database access. One extra socket client is allowed for maintenance (host
`127.0.0.1`, port `database_port` in `.dev/session.json`, database, user, and
password `postgres`, SSL disabled). Use Lakebase mode for realistic
concurrency, permissions, and PostgreSQL integration.

## Lakebase development

Lakebase mode omits the local database and connects the backend to an
ephemeral Lakebase Autoscaling branch copied from `production`, in either
runtime. It needs an existing Lakebase project and an authorized PostgreSQL
OAuth role (your workspace user after the notebook setup). Configure it with
`make init`, or edit `lakebase.config`: set `LAKEBASE_PROJECT_NAME`,
`LAKEBASE_PROFILE`, and `LAKEBASE_PG_ROLE` (empty uses the profile's signed-in
user). No profile is selected by default. The example's
`LAKEBASE_PG_OPTIONS="-c role=datacart_storefront_owner"` assumes the
notebooks' shared owner role; see the notebook README.

```bash
make dev-lakebase
make refresh-lakebase   # the credential expires after about an hour
```

This creates or reuses a branch named
`dev-<sanitized git user.name>-<sanitized git branch>-<context-id>`, omitting a
duplicate suffix when a Cursor branch already ends in that ID. It waits for the
read-write endpoint and writes a mode-0600 worktree-local `.env.lakebase`. For
non-Cursor branches, the derived ID preserves distinctions between Git refs that
sanitize to the same text. The optional `LAKEBASE_PG_OPTIONS` session role keeps
migration ownership consistent with the seeded parent database. Refresh keeps
the frontend running and restarts only the backend.

Stop either mode with `make dev-down`. Development branches expire after six
hours; stopping local services does not delete one immediately. Local databases
start with the schema only; notebook 2 seeds the selected Lakebase database, and
development branches inherit their parent branch's data.

### Optional post-checkout provisioning

To enable checkout-triggered provisioning, first set your chosen
`LAKEBASE_PROFILE` and `LAKEBASE_PROJECT_NAME` in `lakebase.config` (copied
from `lakebase.config.example`) or export them in your Git environment, then
register this clone:

```bash
make hooks-install
```

The installer works with standard Git and Python 3. It sets a repository-local
`core.hooksPath` to a generated dispatcher directory in Git's metadata. Existing
hooks stay in their original location, including hooks selected by a global or
repository-local `core.hooksPath`. The dispatcher forwards all standard Git hooks
(and custom hook files present at installation) with their arguments, input, and
exit status. Existing `post-checkout` runs first; DataCart setup runs afterward,
even if the existing hook fails. DataCart provisioning failures do not change the
existing hook's exit status.

Relative hook paths are resolved from Git's hook working directory, so linked
worktrees use their own checkout's hooks and `lakebase.config`. The installation
is shared by the clone's worktrees unless a worktree has an explicit
`core.hooksPath` override. Run installation in that worktree to configure it
separately. The installer never edits global configuration or existing scripts.
Installation is idempotent and does not provision Lakebase immediately.

Branch checkouts provision Lakebase asynchronously; file checkouts are ignored.
On Windows, Git Bash's mintty terminal ends background jobs when `git` exits, so
the hook starts its worker in a hidden console through Python (3.9+); if that
launch fails, the log records `failed` and `make dev-lakebase` provisions
directly. Each checkout writes progress to `lakebase-branch-post-commit.log`. The hook
prepares `.env.lakebase` but does not restart running services. `make dev-lakebase`
waits for provisioning or retries synchronously when necessary.

To remove the dispatcher and restore the previous local setting (or resume the
inherited global/default hooks directory):

```bash
make hooks-uninstall
```

Uninstall refuses to overwrite subsequently changed configuration or remove
modified wrapper files. If `core.hooksPath` was changed to a different directory
after installation, uninstall leaves it and the saved installation alone; restore
the DataCart path first to use automatic cleanup. Keep generated hook files
unchanged. Reinstall to capture additional nonstandard hook names.

Earlier versions registered a user hook under `~/.databricks/user-githooks/`.
This installer leaves that external file alone. While forwarding an older hook,
the dispatcher suppresses duplicate DataCart provisioning.

Run the local checks with:

```bash
make check          # common checks plus the configured runtime's checks
make check-common   # hooks, make init, dispatch, naming, and lockfile checks only
```

## Current limitations

- Local databases (PostgreSQL in Docker, PGlite in native mode) have no
  automatic seed data. Add products, inventory, and customer ID 1 before
  exercising a purchase; `/api/account` returns HTTP 500 when that customer is
  missing.
- Carts live in backend memory and use a shared demo customer (ID 1). They reset
  when the backend restarts; this is not a multi-user account system.
- The optional supplier view reads an externally maintained `product_demand`
  table. This app does not create or update demand summaries; the view is empty
  without that table and can show stale data if its external source stops updating.
  It has no separate supplier authorization.
- Reviews and product descriptions are built in (migration `0002`). Loyalty,
  promotions, and other optional features require additional tables or columns
  beyond the core migrations.
- Lakebase requires an existing project, selected CLI profile, and the configured
  group role. Credentials expire after about an hour; use `make refresh-lakebase`.
- Deployment uses `databricks.yml` + `make deploy` with settings from
  `lakebase.config` (or `--var` flags when running `databricks bundle`
  directly). The bundle name is `datacart-storefront`; existing deployments
  under a different bundle name keep their original state and require an
  explicit migration if they are to be reused.
