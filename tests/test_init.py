"""make init / scripts/init.sh: generated lakebase.config, prompts, and validation."""

import os
import subprocess
import unittest

from shell_support import ScriptCheckout, bash_executable

FILES = ("lakebase.config.example", "scripts/init.sh", "scripts/dev-common.sh",
         "scripts/dev-context-id.sh", "scripts/python.sh")

DATABRICKS_STUB = r'''
case "$*" in
    "auth profiles"*) printf '{"profiles":[{"name":"only-profile","host":"https://example.invalid"},{"name":"second","host":"https://two.invalid"}]}\n' ;;
    "current-user me --profile only-profile"*|"current-user me --profile second"*) printf '{"userName":"dev@example.com"}\n' ;;
    "postgres --help"*|"postgres get-project"*) exit 0 ;;
    "postgres list-projects"*) printf '[{"name":"projects/demo-a"},{"name":"projects/demo-b"}]\n' ;;
    *) exit 1 ;;
esac
'''


class InitTests(unittest.TestCase):
    def setUp(self):
        self.checkout = ScriptCheckout(FILES)
        self.addCleanup(self.checkout.cleanup)
        self.checkout.stub("databricks", DATABRICKS_STUB)
        self.config = self.checkout.root / "lakebase.config"

    def init(self, *args, env=None, input=None):
        return self.checkout.bash("scripts/init.sh", *args, env=env, input=input)

    def interactive(self, answers, *args):
        return self.init(*args, env={"DATACART_INIT_INTERACTIVE": "1"}, input=answers)

    def value(self, key, env=None):
        """Source the generated file exactly as lakebase-branch.sh does."""
        merged = dict(self.checkout.env)
        merged.update(env or {})
        result = subprocess.run(
            [bash_executable(), "-c", 'eval "$(tr -d "\\r" <lakebase.config)"; printf %s "${!1}"', "value", key],
            cwd=self.checkout.root, env=merged, capture_output=True, text=True, check=True)
        return result.stdout

    def test_yes_writes_every_setting_from_the_template(self):
        result = self.init("--yes", "--runtime", "docker", "--platform", "linux", "--skip-lakebase", "--no-probe")
        self.assertEqual(result.returncode, 0, result.stderr)
        text = self.config.read_text()
        template = (self.checkout.root / "lakebase.config.example").read_text()
        # Comments and layout come from the template; only values change.
        self.assertEqual([l for l in text.splitlines() if not l[:1].isupper()],
                         [l for l in template.splitlines() if not l[:1].isupper()])
        self.assertIn('DEV_RUNTIME="${DEV_RUNTIME:-docker}"', text)
        self.assertIn('LAKEBASE_PROFILE="${LAKEBASE_PROFILE:-}"', text)
        self.assertEqual(self.value("DEV_PLATFORM"), "linux")
        self.assertEqual(self.value("LAKEBASE_PG_OPTIONS"), "-c role=datacart_storefront_owner")
        self.assertEqual(self.value("DEV_RUNTIME", env={"DEV_RUNTIME": "native"}), "native")
        if os.name != "nt":
            self.assertEqual(self.config.stat().st_mode & 0o777, 0o600)

    def test_rerun_without_changes_leaves_the_file_untouched(self):
        self.init("-y", "--runtime", "docker", "--skip-lakebase", "--no-probe")
        before = self.config.read_bytes()
        os.utime(self.config, (1_000_000_000, 1_000_000_000))
        result = self.init("-y", "--no-probe")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("already up to date", result.stderr)
        self.assertEqual(self.config.read_bytes(), before)
        self.assertEqual(int(self.config.stat().st_mtime), 1_000_000_000)

    def test_flags_change_only_named_values_and_unknown_settings_survive(self):
        self.init("-y", "--runtime", "docker", "--skip-lakebase", "--no-probe", "--platform", "macos")
        with self.config.open("a", newline="\n") as handle:
            handle.write('MY_EXTRA_SETTING="kept"\n')
        result = self.init("-y", "--no-probe", "--project", "projects/demo-a", "--branch-ttl", "3600s", "--app-name", "datacart-demo")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.value("LAKEBASE_PROJECT_NAME"), "demo-a")
        self.assertEqual(self.value("LAKEBASE_BRANCH_TTL"), "3600s")
        self.assertEqual(self.value("LAKEBASE_APP_NAME"), "datacart-demo")
        self.assertEqual(self.value("DEV_RUNTIME"), "docker")
        self.assertEqual(self.value("DEV_PLATFORM"), "macos")
        self.assertEqual(self.value("MY_EXTRA_SETTING"), "kept")

    def test_missing_runtime_fails_without_prompting(self):
        result = self.init("--yes", "--no-probe")
        self.assertEqual(result.returncode, 1)
        self.assertIn("--runtime docker or --runtime native", result.stderr)
        self.assertFalse(self.config.exists())
        # A non-terminal stdin implies --yes rather than waiting for input.
        result = self.init("--no-probe")
        self.assertEqual(result.returncode, 1)
        self.assertIn("non-interactively", result.stderr)

    def test_unsafe_or_invalid_values_are_rejected(self):
        self.init("-y", "--runtime", "docker", "--skip-lakebase", "--no-probe")
        before = self.config.read_bytes()
        for args in (("--runtime", "podman"), ("--project", 'x"y'), ("--pg-role", "$(id)"),
                     ("--pg-options", "-c x=}"), ("--branch-ttl", "6h"), ("--platform", "beos"),
                     ("--profile", "two words"), ("--app-name", "UPPERCASE"),
                     ("--app-name", "a" * 31), ("--bogus",)):
            result = self.init("-y", "--no-probe", *args)
            self.assertEqual(result.returncode, 2, (args, result.stderr))
        self.assertEqual(self.config.read_bytes(), before)

    def test_profile_is_never_chosen_automatically(self):
        result = self.init("-y", "--runtime", "native", "--no-probe")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.value("LAKEBASE_PROFILE"), "")
        self.assertEqual(self.value("LAKEBASE_PG_ROLE"), "")
        result = self.init("-y", "--no-probe", "--profile", "only-profile", "--pg-role-from-profile")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.value("LAKEBASE_PROFILE"), "only-profile")
        self.assertEqual(self.value("LAKEBASE_PG_ROLE"), "dev@example.com")
        self.assertEqual(self.init("-y", "--pg-role-from-profile", "--profile", "x", "--offline").returncode, 2)

    def test_crlf_configuration_is_read_and_rewritten_with_lf(self):
        self.checkout.write("lakebase.config", "")
        self.config.write_bytes(b'DEV_RUNTIME="${DEV_RUNTIME:-native}"\r\nLAKEBASE_PROJECT_NAME="${LAKEBASE_PROJECT_NAME:-demo-b}"\r\n')
        result = self.init("-y", "--no-probe")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(b"\r", self.config.read_bytes())
        self.assertEqual(self.value("DEV_RUNTIME"), "native")
        self.assertEqual(self.value("LAKEBASE_PROJECT_NAME"), "demo-b")

    def test_from_seeds_values_from_another_configuration(self):
        source = self.checkout.base / "main.config"
        source.write_text('DEV_RUNTIME="${DEV_RUNTIME:-native}"\nLAKEBASE_PROFILE="${LAKEBASE_PROFILE:-second}"\n')
        result = self.init("-y", "--no-probe", "--from", str(source))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.value("DEV_RUNTIME"), "native")
        self.assertEqual(self.value("LAKEBASE_PROFILE"), "second")

    def test_skip_lakebase_keeps_seeded_values_and_applies_lakebase_flags(self):
        result = self.init("-y", "--runtime", "docker", "--skip-lakebase", "--no-probe", "--project", "demo-a")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.value("LAKEBASE_PROJECT_NAME"), "demo-a")
        source = self.checkout.base / "main.config"
        source.write_text('DEV_RUNTIME="${DEV_RUNTIME:-native}"\nLAKEBASE_PROFILE="${LAKEBASE_PROFILE:-second}"\n'
                          'LAKEBASE_PROJECT_NAME="${LAKEBASE_PROJECT_NAME:-demo-b}"\n')
        result = self.init("-y", "--no-probe", "--skip-lakebase", "--from", str(source))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.value("LAKEBASE_PROFILE"), "second")
        self.assertEqual(self.value("LAKEBASE_PROJECT_NAME"), "demo-b")

    def test_settings_an_older_file_lacks_get_template_defaults(self):
        self.checkout.write("lakebase.config", 'DEV_RUNTIME="${DEV_RUNTIME:-docker}"\n'
                                               'LAKEBASE_ENDPOINT_ID="${LAKEBASE_ENDPOINT_ID:-}"\n')
        result = self.init("-y", "--no-probe")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.value("LAKEBASE_PG_OPTIONS"), "-c role=datacart_storefront_owner")
        self.assertRegex(self.value("LAKEBASE_BRANCH_TTL"), r"^[0-9]+s$")
        # A key the file sets, even to empty, keeps the file's value.
        self.assertEqual(self.value("LAKEBASE_ENDPOINT_ID"), "")

    def test_environment_values_that_change_the_file_are_reported(self):
        self.init("-y", "--runtime", "docker", "--skip-lakebase", "--no-probe")
        result = self.init("-y", "--no-probe", env={"DEV_RUNTIME": "native"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Using DEV_RUNTIME=native from the environment", result.stderr)
        self.assertEqual(self.value("DEV_RUNTIME"), "native")
        result = self.init("-y", "--no-probe", env={"DEV_RUNTIME": "native"})
        self.assertNotIn("from the environment", result.stderr)

    def test_profile_number_zero_is_rejected_and_asked_again(self):
        answers = "\n".join([
            "",           # keep the detected machine type
            "1",          # runtime: docker
            "y",          # configure Lakebase
            "0",          # not a profile number
            "2",          # profile number 2 -> second
            "demo-a",     # project
            "",           # accept the profile's user as role
            "n",          # no advanced settings
            "",           # write the file
        ]) + "\n"
        result = self.interactive(answers, "--no-probe")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("No profile number 0.", result.stderr)
        self.assertEqual(self.value("LAKEBASE_PROFILE"), "second")
        self.assertEqual(self.value("LAKEBASE_PROJECT_NAME"), "demo-a")

    def test_machine_type_is_detected(self):
        for system, expected in (("Darwin", "macos"), ("MINGW64_NT-10.0-26100", "windows"),
                                 ("MSYS_NT-10.0", "windows"), ("Linux", "linux")):
            self.checkout.stub("uname", f'printf "%s\\n" "{system}"\n')
            self.config.unlink(missing_ok=True)
            result = self.init("-y", "--runtime", "docker", "--no-probe", "--skip-lakebase")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.value("DEV_PLATFORM"), expected, system)

    def test_probes_explain_why_a_runtime_is_unavailable(self):
        self.checkout.stub("docker", 'case "$1" in compose) exit 0 ;; info) exit 1 ;; esac\n')
        self.checkout.stub("node", 'printf "18.19.0\\n"\n')
        result = self.init("--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        # Docker is installed (daemon stopped) and native lacks Node 20, so Docker is chosen.
        self.assertEqual(self.value("DEV_RUNTIME"), "docker")
        self.checkout.stub("docker", "exit 127\n")
        self.config.unlink()
        result = self.init("--yes")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Docker Compose v2 is missing", result.stderr)
        self.assertIn("Node.js 20+ (found 18.19.0)", result.stderr)

    def test_interactive_answers_select_by_number_and_list_projects(self):
        answers = "\n".join([
            "3",          # machine type: linux
            "y",          # confirm a type that differs from the detected one (unless on Linux)
            "2",          # runtime: native (--no-probe skips the readiness question)
            "y",          # configure Lakebase
            "1",          # profile number 1 -> only-profile
            "?",          # list projects
            "demo-b",     # project
            "",           # accept the profile's user as role
            "n",          # no advanced settings
            "",           # write the file
        ]) + "\n"
        self.checkout.stub("uname", 'printf "Darwin\\n"\n')
        result = self.interactive(answers, "--no-probe")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("demo-a", result.stderr)
        self.assertEqual(self.value("DEV_PLATFORM"), "linux")
        self.assertEqual(self.value("DEV_RUNTIME"), "native")
        self.assertEqual(self.value("LAKEBASE_PROFILE"), "only-profile")
        self.assertEqual(self.value("LAKEBASE_PROJECT_NAME"), "demo-b")
        self.assertEqual(self.value("LAKEBASE_PG_ROLE"), "dev@example.com")

    def test_interactive_end_of_input_aborts_without_writing(self):
        result = self.interactive("\n", "--no-probe")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Aborted", result.stderr)
        self.assertFalse(self.config.exists())


if __name__ == "__main__":
    unittest.main()
