import logging
import os
import time
import traceback
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from server.runtime import get_runtime_info

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app):
    from server.db import pool
    try:
        logger.info("Opening connection pool...")
        pool.open(wait=False)
        logger.info("Connection pool opened (lazy mode).")
    except Exception as e:
        logger.error(f"Pool open failed: {e}\n{traceback.format_exc()}")
    yield
    try:
        pool.close()
    except Exception:
        pass


app = FastAPI(title="DataCart Storefront", lifespan=lifespan)


@app.middleware("http")
async def add_server_timing(request: Request, call_next):
    start = time.perf_counter()
    response = await call_next(request)
    dur_ms = (time.perf_counter() - start) * 1000.0
    response.headers["Server-Timing"] = f"app;dur={dur_ms:.1f}"
    return response

from server.routes import shop, cart, orders, account, supplier, insights  # noqa: E402

app.include_router(shop.router, prefix="/api")
app.include_router(cart.router, prefix="/api")
app.include_router(orders.router, prefix="/api")
app.include_router(account.router, prefix="/api")
app.include_router(insights.router, prefix="/api")
# Supplier view defines its own full paths (/supplier, /api/supplier/*), so it
# is included without a prefix — and before the SPA catch-all mount below.
app.include_router(supplier.router)


@app.get("/api/health")
def health():
    return {"status": "ok", "app": "DataCart Storefront"}


@app.get("/api/ready")
def ready():
    """Readiness probe: the database answers and the storefront schema exists."""
    from fastapi.responses import JSONResponse
    from server.db import DB_SCHEMA, read_connection

    try:
        with read_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(f"SELECT 1 FROM {DB_SCHEMA}.products LIMIT 1")
                cur.fetchall()
    except Exception as e:
        logger.warning(f"Readiness check failed: {type(e).__name__}")
        return JSONResponse(status_code=503, content={"status": "unavailable"})
    return {"status": "ready"}


@app.get("/api/runtime")
def runtime():
    return get_runtime_info()


@app.get("/api/features")
def features():
    """Return feature flags based on current database schema."""
    from server.schema_detector import get_features
    return get_features()


# Serve the built React SPA (frontend/dist) when it exists: hashed assets under /assets,
# files at the top level of dist (favicons, manifest) by path, and index.html for every
# other non-API path so client-side routes such as /shop or /product/3 load on refresh.
frontend_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "frontend", "dist")
if os.path.exists(frontend_dir):
    app.mount(
        "/assets",
        StaticFiles(directory=os.path.join(frontend_dir, "assets")),
        name="assets",
    )
    dist_root = os.path.realpath(frontend_dir)

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa(full_path: str):
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not found")

        # Only serve regular files that resolve inside dist; anything else falls back to the SPA shell.
        candidate = os.path.realpath(os.path.join(dist_root, full_path))
        if candidate.startswith(dist_root + os.sep) and os.path.isfile(candidate):
            return FileResponse(candidate)
        return FileResponse(os.path.join(dist_root, "index.html"))
