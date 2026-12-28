import logging
import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

import src.db
import src.models
import src.router

logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s - %(name)s - %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    """Runs the migrations before the service takes requests."""
    src.db.migrate()
    log.info("migrations done")
    yield


app = FastAPI(
    title="songs",
    root_path="/api",
    lifespan=lifespan,
    docs_url="/song/docs",
    openapi_url="/song/openapi.json",
)
app.state.is_dev = os.getenv("DEPLOYMENT_ENV") == "development"

app.include_router(src.router.router, tags=["song"])
app.include_router(src.router.internal, tags=["internal"])
