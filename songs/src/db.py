import logging
import os
import time
from typing import Annotated

from alembic import command
from alembic.config import Config
from fastapi import Depends
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlmodel import Session, create_engine

engine = create_engine(os.environ["DATABASE_URL"])

log = logging.getLogger(__name__)

MIGRATIONS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "migrations")


def get_session():
    with Session(engine) as session:
        yield session


SessionDep = Annotated[Session, Depends(get_session)]


def alembic_config() -> Config:
    config = Config()
    config.set_main_option("script_location", MIGRATIONS)
    return config


def migrate(attempts: int = 30):
    # run the migrations. Postgres may still start when the service starts, so retry
    for attempt in range(1, attempts + 1):
        try:
            create_vector_extension()
            command.upgrade(alembic_config(), "head")
            return
        except OperationalError:
            if attempt == attempts:
                raise
            log.info("postgres is not ready, try %s of %s", attempt, attempts)
            time.sleep(1)


def create_vector_extension():
    # tagger_results.embedding is a pgvector column
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
