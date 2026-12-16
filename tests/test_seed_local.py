"""Safety-guard and fixture checks for scripts/seed_local.py (stdlib only)."""

import importlib.util
from pathlib import Path
import unittest

SOURCE = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("seed_local", SOURCE / "scripts/seed_local.py")
seed_local = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(seed_local)


class LocalSeedSafetyTests(unittest.TestCase):
    def test_allows_local_hosts_with_ssl_disabled(self):
        for host in ("postgres", "localhost", "127.0.0.1", "::1"):
            self.assertEqual(
                seed_local.validate_local_target({"PGHOST": host, "PGSSLMODE": "disable"}),
                host,
            )
        self.assertEqual(seed_local.validate_local_target({"PGHOST": "localhost"}), "localhost")

    def test_refuses_lakebase_and_remote_targets(self):
        rejected = [
            {"PGHOST": "ep-abc.database.us-west-2.cloud.databricks.com", "PGSSLMODE": "disable"},
            {"PGHOST": "ep-abc.database.us-west-2.cloud.databricks.com", "PGSSLMODE": "require"},
            {"PGHOST": "prod-db.internal.example", "PGSSLMODE": "disable"},
            {"PGHOST": ""},
            {"PGHOST": "postgres", "PGSSLMODE": "require"},
            {"PGHOST": "postgres", "PGSSLMODE": "disable", "ENDPOINT_NAME": "projects/p/branches/b/endpoints/e"},
            {"PGHOST": "postgres", "PGSSLMODE": "disable", "DATABRICKS_APP_NAME": "datacart-storefront"},
            {"PGHOST": "127.0.0.1", "PGSSLMODE": "disable", "DB_MODE": "lakebase"},
        ]
        for env in rejected:
            with self.subTest(env=env):
                with self.assertRaises(seed_local.LocalSeedSafetyError):
                    seed_local.validate_local_target(env)

    def test_synthetic_fixtures_are_clearly_synthetic_and_leave_reviews_empty(self):
        self.assertGreaterEqual(len(seed_local.SYNTHETIC_PRODUCTS), 6)
        self.assertTrue(all(p[1].startswith("Product-") for p in seed_local.SYNTHETIC_PRODUCTS))
        self.assertTrue(all(c[1].startswith("Customer-") for c in seed_local.SYNTHETIC_CUSTOMERS))
        self.assertEqual(seed_local.SYNTHETIC_CUSTOMERS[0][0], 1)
        self.assertFalse(hasattr(seed_local, "SYNTHETIC_REVIEWS"))


if __name__ == "__main__":
    unittest.main()
