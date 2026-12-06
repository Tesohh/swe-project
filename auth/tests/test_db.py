from unittest.mock import MagicMock

import pytest
from sqlalchemy.exc import OperationalError

import src.db


def operational_error() -> OperationalError:
    return OperationalError("SELECT 1", {}, Exception("postgres is down"))


def test_create_db_and_tables_retries_then_succeeds(monkeypatch):
    create_all = MagicMock(side_effect=[operational_error(), operational_error(), None])
    sleep = MagicMock()
    monkeypatch.setattr(src.db.SQLModel.metadata, "create_all", create_all)
    monkeypatch.setattr(src.db.time, "sleep", sleep)

    src.db.create_db_and_tables(attempts=5)
    assert create_all.call_count == 3
    assert sleep.call_count == 2


def test_create_db_and_tables_raises_after_last_attempt(monkeypatch):
    create_all = MagicMock(side_effect=operational_error())
    sleep = MagicMock()
    monkeypatch.setattr(src.db.SQLModel.metadata, "create_all", create_all)
    monkeypatch.setattr(src.db.time, "sleep", sleep)

    with pytest.raises(OperationalError):
        src.db.create_db_and_tables(attempts=3)
    assert create_all.call_count == 3
    # no sleep after the last attempt
    assert sleep.call_count == 2
