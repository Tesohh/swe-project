"""Database engine, session dependency and migrations."""

import logging
import os
import time
from collections.abc import Generator
from typing import Annotated

from alembic import command
from alembic.config import Config
from alembic.util import CommandError
from fastapi import Depends
from sqlalchemy.exc import OperationalError
from sqlmodel import Session, create_engine

engine = create_engine(os.environ["DATABASE_URL"])

log = logging.getLogger(__name__)

MIGRATIONS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "migrations")


def get_session() -> Generator[Session]:
    """One session per request, closed after the response."""
    with Session(engine) as session:
        yield session


SessionDep = Annotated[Session, Depends(get_session)]


def alembic_config() -> Config:
    """Alembic settings with an absolute path, so the working directory does not matter."""
    config = Config()
    config.set_main_option("script_location", MIGRATIONS)
    return config


def migrate(attempts: int = 30) -> None:
    """Upgrades the database to the newest migration. Retries each second, because postgres may still start."""
    for attempt in range(1, attempts + 1):
        try:
            command.upgrade(alembic_config(), "head")
            return
        except CommandError as err:
            log.critical("cannot migrate the database: %s", err)
            raise
        except OperationalError:
            if attempt == attempts:
                raise
            log.info("postgres is not ready, try %s of %s", attempt, attempts)
            time.sleep(1)
