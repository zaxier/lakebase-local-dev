import os
import logging
from contextlib import contextmanager
import psycopg
from psycopg_pool import ConnectionPool
from server.config import get_workspace_client

logger = logging.getLogger(__name__)

DB_SCHEMA = os.environ.get("DB_SCHEMA", "ecommerce")
IS_PGLITE = os.environ.get("DB_MODE") == "pglite"
password = os.environ.get("PGPASSWORD")
group_role = os.environ.get("LAKEBASE_PG_ROLE") or os.environ.get("PGUSER")

ENDPOINT_NAME = os.environ.get("ENDPOINT_NAME")
w = None if password is not None else get_workspace_client()

# Connection details come entirely from the environment. When the app is bound
# to its Lakebase project as a resource (see resources/datacart_storefront.app.yml),
# the Apps platform injects PGHOST/PGPORT/PGUSER/PGDATABASE/PGSSLMODE at runtime.
# The app mints a credential as its service principal and logs in as
# LAKEBASE_PG_ROLE (if set) or the injected PGUSER service principal identity,
# assuming the shared owner role via PGOPTIONS. Local PostgreSQL (Docker) and
# PGlite (native) use PGUSER/PGPASSWORD.
if password is None and not ENDPOINT_NAME:
    raise RuntimeError("ENDPOINT_NAME is required when PGPASSWORD is not set")
if password is None and not group_role:
    raise RuntimeError("LAKEBASE_PG_ROLE or PGUSER is required when PGPASSWORD is not set")
LAKEBASE_PROJECT = ENDPOINT_NAME.split("/")[1] if ENDPOINT_NAME else None

username = os.environ["PGUSER"] if password is not None else group_role
host = os.environ["PGHOST"]
port = os.environ.get("PGPORT", "5432")
database = os.environ.get("PGDATABASE", "databricks_postgres")
sslmode = os.environ.get("PGSSLMODE", "require")


class OAuthConnection(psycopg.Connection):
    """psycopg connection using a local password or a fresh Lakebase OAuth token.

    Lakebase DB credentials are short-lived (they expire ~hourly), so the token
    is generated per new connection rather than injected once at deploy time.
    """

    @classmethod
    def connect(cls, conninfo="", **kwargs):
        if IS_PGLITE:
            # Socket clients share one underlying session, including prepared names.
            kwargs["prepare_threshold"] = None
        if password is not None:
            kwargs["password"] = password
            return super().connect(conninfo, **kwargs)

        logger.info(f"Generating DB credential for endpoint: {ENDPOINT_NAME}")
        try:
            assert w is not None
            credential = w.postgres.generate_database_credential(endpoint=ENDPOINT_NAME)
            logger.info(f"Credential generated, expires: {credential.expire_time}")
            kwargs["password"] = credential.token
        except Exception as e:
            logger.error(f"Failed to generate DB credential: {e}")
            raise
        try:
            conn = super().connect(conninfo, **kwargs)
            logger.info("Database connection established")
            return conn
        except Exception as e:
            logger.error(f"Database connection failed: {e}")
            raise


pool = ConnectionPool(
    conninfo=f"dbname={database} user={username} host={host} port={port} sslmode={sslmode} connect_timeout=15",
    connection_class=OAuthConnection,
    kwargs={"prepare_threshold": None},
    min_size=1 if IS_PGLITE else 2,
    max_size=1 if IS_PGLITE else 10,
    max_lifetime=2700,
    open=False,
)


@contextmanager
def read_connection():
    """Borrow a pooled connection in autocommit mode for read-only queries.

    Switching autocommit client-side while idle avoids the implicit BEGIN and
    ROLLBACK round-trips psycopg adds to plain SELECTs while keeping
    pool.connection() transactional for callers that expect rollback.
    """
    with pool.connection() as conn:
        if IS_PGLITE:
            yield conn
            return
        prev = conn.autocommit
        conn.set_autocommit(True)
        try:
            yield conn
        finally:
            conn.set_autocommit(prev)


def get_branch_connection(branch_id: str) -> psycopg.Connection:
    """Get a direct connection to a specific branch endpoint (used by bonus labs)."""
    if w is None or LAKEBASE_PROJECT is None:
        raise RuntimeError("Branch connections require Lakebase OAuth authentication")
    branch_full = f"projects/{LAKEBASE_PROJECT}/branches/{branch_id}"
    endpoints = list(w.postgres.list_endpoints(parent=branch_full))
    if not endpoints:
        raise Exception(f"No endpoint found for branch '{branch_id}'")
    branch_host = endpoints[0].status.hosts.host
    endpoint_name = endpoints[0].name
    cred = w.postgres.generate_database_credential(endpoint=endpoint_name)
    return psycopg.connect(
        dbname=database,
        user=username,
        password=cred.token,
        host=branch_host,
        port=int(port),
        sslmode=sslmode,
        autocommit=True,
        connect_timeout=15,
    )
