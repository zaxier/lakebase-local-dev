"""Runtime dispatch through scripts/devctl.sh and the Makefile, using stub tools."""

import os
from pathlib import Path
import shlex
import shutil
import subprocess
import unittest

from shell_support import SOURCE, ScriptCheckout, bash_executable, context_id

FILES = (
    "Makefile", "lakebase.config.example", "scripts/devctl.sh", "scripts/dev-common.sh",
    "scripts/dev-context-id.sh", "scripts/python.sh", "scripts/init.sh",
)

# Records each invocation as "CALL", its arguments (one per line), and selected environment.
RECORDER = r'''
{
    printf 'CALL %s\n' "$(basename "$0")"
    for arg in "$@"; do printf 'ARG %s\n' "$arg"; done
    printf 'ENV COMPOSE_PROJECT_NAME=%s\n' "${COMPOSE_PROJECT_NAME:-}"
    printf 'ENV MSYS_NO_PATHCONV=%s\n' "${MSYS_NO_PATHCONV:-}"
    printf 'ENV WATCHFILES_FORCE_POLLING=%s\n' "${WATCHFILES_FORCE_POLLING:-}"
    printf 'ENV SEED_LOCAL=%s\n' "${SEED_LOCAL:-}"
} >>"$STUB_LOG"
'''


class DevctlTests(unittest.TestCase):
    def setUp(self):
        self.checkout = ScriptCheckout(FILES)
        self.addCleanup(self.checkout.cleanup)
        self.log = self.checkout.base / "calls.log"
        self.checkout.env["STUB_LOG"] = str(self.log)
        self.checkout.stub("docker", RECORDER + r'''
if [[ "$*" == *"port frontend 80"* && -n "${STUB_PORT:-}" ]]; then printf '%s\n' "$STUB_PORT"; fi
if [[ "$*" == *"ps --status running --services"* && -n "${STUB_SERVICES:-}" ]]; then printf '%s\n' "$STUB_SERVICES"; fi
exit 0
''')
        # A stand-in interpreter: passes python.sh's version probe and records real runs.
        python = self.checkout.stub("fake-python", RECORDER.replace("$(basename \"$0\")", "python") + '''
exit 0
''')
        self.checkout.env["DATACART_PYTHON"] = python.as_posix()
        self.checkout.write("scripts/lakebase-branch.sh", RECORDER.replace("$(basename \"$0\")", "lakebase") + r'''
if [[ "${1:-}" == "--wait-for-hook" ]]; then exit "${STUB_WAIT_STATUS:-0}"; fi
exit 0
''')

    def configure(self, runtime, platform="macos"):
        self.checkout.write("lakebase.config", (
            f'DEV_RUNTIME="${{DEV_RUNTIME:-{runtime}}}"\n'
            f'DEV_PLATFORM="${{DEV_PLATFORM:-{platform}}}"\n'
        ))

    def devctl(self, *args, env=None):
        return self.checkout.bash("scripts/devctl.sh", *args, env=env)

    def calls(self):
        if not self.log.exists():
            return []
        calls, current = [], None
        for line in self.log.read_text().splitlines():
            kind, _, value = line.partition(" ")
            if kind == "CALL":
                current = {"tool": value, "args": [], "env": {}}
                calls.append(current)
            elif kind == "ARG":
                current["args"].append(value)
            elif kind == "ENV":
                key, _, item = value.partition("=")
                current["env"][key] = item
        return [call for call in calls if call["args"][:1] != ["-c"]]

    def test_unconfigured_runtime_points_to_make_init(self):
        result = self.devctl("dev-local")
        self.assertEqual(result.returncode, 1)
        self.assertIn("make init", result.stderr)
        self.assertEqual(self.calls(), [])

    def test_docker_dev_local_keeps_compose_project_name(self):
        self.configure("docker")
        result = self.devctl("dev-local")
        self.assertEqual(result.returncode, 0, result.stderr)
        project = "lakebase-local-dev-" + context_id(self.checkout.user, self.checkout.branch)
        [call] = self.calls()
        self.assertEqual(call["args"], ["compose", "-p", project, "up", "--build"])
        self.assertEqual(call["env"]["COMPOSE_PROJECT_NAME"], project)
        self.assertEqual(call["env"]["WATCHFILES_FORCE_POLLING"], "")
        self.assertEqual(call["env"]["SEED_LOCAL"], "0")
        self.assertIn(f"docker compose -p {project} up --build", result.stdout)

    def test_docker_dev_local_seed_option_and_seed_local_guard(self):
        self.configure("docker")
        result = self.devctl("dev-local", env={"SEED": "1"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls()[-1]["env"]["SEED_LOCAL"], "1")

        bad = self.devctl("dev-local", env={"SEED": "yes"})
        self.assertEqual(bad.returncode, 1)
        self.assertIn("SEED must be 0 or 1", bad.stderr)

        # dev-lakebase always forces SEED_LOCAL=0 even if SEED=1 is exported.
        self.log.unlink()
        lb = self.devctl("dev-lakebase", env={"SEED": "1", "SEED_LOCAL": "1"})
        self.assertEqual(lb.returncode, 0, lb.stderr)
        self.assertEqual(self.calls()[-1]["env"]["SEED_LOCAL"], "0")

        # seed-local refuses when postgres is not running (e.g. Lakebase mode or stopped stack).
        self.log.unlink()
        no_pg = self.devctl("seed-local", env={"STUB_SERVICES": "backend\nfrontend"})
        self.assertEqual(no_pg.returncode, 1)
        self.assertIn("Local PostgreSQL container is not running", no_pg.stderr)

        # seed-local runs inside backend when local postgres is running.
        self.log.unlink()
        ok = self.devctl("seed-local", env={"STUB_SERVICES": "postgres\nbackend\nfrontend"})
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertEqual(self.calls()[-1]["args"][3:], ["exec", "-T", "backend", "python", "scripts/seed_local.py"])

    def test_context_id_skips_a_python3_that_cannot_run(self):
        # On Windows the Microsoft Store alias is on PATH but only prints an install hint.
        self.checkout.stub("python3", 'echo "Python was not found; install it from the Microsoft Store" >&2\n'
                                      'exit 49\n')
        result = self.checkout.bash("scripts/dev-context-id.sh", "--self-test")
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.checkout.bash("scripts/dev-context-id.sh")
        self.assertEqual(result.stdout.strip(), context_id(self.checkout.user, self.checkout.branch))

    def test_environment_overrides_configured_runtime(self):
        self.configure("docker")
        result = self.devctl("dev-local", env={"DEV_RUNTIME": "native"})
        self.assertEqual(result.returncode, 0, result.stderr)
        [call] = self.calls()
        self.assertEqual(call["tool"], "python")
        self.assertTrue(call["args"][0].endswith("scripts/dev.py"))
        self.assertEqual(call["args"][1:], ["local"])

    def test_native_commands_map_to_supervisor_actions(self):
        self.configure("native")
        for command, action in (("dev-lakebase", "lakebase"), ("seed-local", "seed-local"),
                                ("refresh-lakebase", "refresh"),
                                ("url", "url"), ("dev-down", "down"), ("dev-destroy", "destroy")):
            self.log.unlink(missing_ok=True)
            result = self.devctl(command)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.calls()[-1]["args"][1:], [action])
        result = self.devctl("compose", "ps")
        self.assertEqual(result.returncode, 1)
        self.assertIn("docker runtime", result.stderr)

    def test_docker_lakebase_falls_back_to_direct_provisioning(self):
        self.configure("docker")
        result = self.devctl("dev-lakebase", env={"STUB_WAIT_STATUS": "2"})
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls()
        self.assertEqual([c["tool"] for c in calls], ["lakebase", "lakebase", "docker"])
        self.assertEqual(calls[0]["args"], ["--wait-for-hook"])
        self.assertEqual(calls[1]["args"], [])
        self.assertEqual(calls[2]["args"][3:], [
            "-f", "compose.yaml", "-f", "compose.lakebase.yaml", "--env-file", ".env.lakebase", "up", "--build",
        ])

    def test_docker_lakebase_propagates_provisioning_failure(self):
        self.configure("docker")
        result = self.devctl("dev-lakebase", env={"STUB_WAIT_STATUS": "7"})
        self.assertEqual(result.returncode, 7)
        self.assertEqual([c["tool"] for c in self.calls()], ["lakebase"])

    def test_docker_url_and_compose_arguments(self):
        self.configure("docker")
        result = self.devctl("url", env={"STUB_PORT": "127.0.0.1:5555"})
        self.assertEqual(result.stdout.strip(), "http://127.0.0.1:5555")
        result = self.devctl("url")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Frontend is not running", result.stderr)
        self.log.unlink()
        result = self.devctl("compose", "exec", "backend", "sh", "-c", "echo hi there")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls()[0]["args"][3:], ["exec", "backend", "sh", "-c", "echo hi there"])
        self.assertEqual(self.devctl("compose").returncode, 1)

    def test_windows_docker_polls_and_disables_path_conversion_for_compose_only(self):
        self.configure("docker", platform="windows")
        result = self.devctl("dev-lakebase")
        self.assertEqual(result.returncode, 0, result.stderr)
        lakebase, docker = self.calls()
        # The helper scripts run native git.exe, which needs MSYS path conversion.
        self.assertEqual(lakebase["tool"], "lakebase")
        self.assertEqual(lakebase["env"]["MSYS_NO_PATHCONV"], "")
        self.assertEqual(docker["tool"], "docker")
        self.assertEqual(docker["args"][-2:], ["up", "--build"])
        self.assertEqual(docker["env"]["MSYS_NO_PATHCONV"], "1")
        self.assertEqual(docker["env"]["WATCHFILES_FORCE_POLLING"], "true")

    def test_context_id_ignores_inherited_msys_path_conversion(self):
        # On Git Bash, native git cannot resolve /c/... paths with conversion disabled.
        # A stand-in git fails the same way whenever it inherits the setting.
        real_git = Path(shutil.which("git")).as_posix()
        self.checkout.stub("git", '[[ -z "${MSYS_NO_PATHCONV:-}" ]] || '
                                  '{ echo "fatal: cannot change to /c/..." >&2; exit 128; }\n'
                                  f'exec {shlex.quote(real_git)} "$@"\n')
        result = self.checkout.bash("scripts/dev-context-id.sh",
                                    env={"MSYS_NO_PATHCONV": "1", "MSYS2_ARG_CONV_EXCL": "*"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), context_id(self.checkout.user, self.checkout.branch))

    def test_invalid_runtime_is_rejected(self):
        self.configure("podman")
        result = self.devctl("dev-local")
        self.assertEqual(result.returncode, 1)
        self.assertIn("docker or native", result.stderr)

    def test_status_reports_sources(self):
        self.configure("docker")
        result = self.devctl("status", env={"DEV_PLATFORM": "linux"})
        self.assertIn("Runtime:  docker (from lakebase.config)", result.stdout)
        self.assertIn("Machine:  linux (from environment)", result.stdout)

    @unittest.skipUnless(shutil.which("make"), "GNU make is not installed")
    def test_make_targets_without_git_identity_or_configuration(self):
        self.checkout.git("config", "--unset", "user.name")
        make = shutil.which("make")
        run = lambda *args: subprocess.run([make, "--no-print-directory", *args], cwd=self.checkout.root,
                                           env=self.checkout.env, capture_output=True, text=True, timeout=60)
        result = run("help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("init", result.stdout)
        self.assertIn("not configured", result.stdout)
        result = run("init", "ARGS=--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("lakebase.config", result.stdout)
        result = run("dev-local", "DEV_RUNTIME=native")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls()[-1]["args"][1:], ["local"])
        self.checkout.git("config", "user.name", self.checkout.user)
        self.log.unlink()
        result = run("compose", "DEV_RUNTIME=docker", "ARGS=exec backend sh -c 'echo x y'")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls()[0]["args"][3:], ["exec", "backend", "sh", "-c", "echo x y"])


class LineEndingTests(unittest.TestCase):
    def test_scripts_and_container_files_check_out_with_lf(self):
        paths = [
            "Makefile", "Dockerfile", "frontend/Dockerfile", "frontend/nginx.conf", "compose.yaml",
            "compose.lakebase.yaml", "lakebase.config.example", ".githooks/post-checkout",
            "scripts/devctl.sh", "scripts/init.sh", "scripts/python.sh", "scripts/dev.py",
            "scripts/seed_local.py", "scripts/dev/pglite.mjs", "frontend/dev.mjs",
            "migrations/script.py.mako", "alembic.ini",
        ]
        result = subprocess.run(["git", "check-attr", "eol", "--", *paths], cwd=SOURCE,
                                capture_output=True, text=True, check=True)
        attributes = dict(line.rsplit(": eol: ", 1) for line in result.stdout.splitlines())
        self.assertEqual({path: attributes.get(path) for path in paths}, {path: "lf" for path in paths})


if __name__ == "__main__":
    unittest.main()
