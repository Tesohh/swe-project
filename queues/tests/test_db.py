import pytest
from sqlalchemy.exc import OperationalError
from sqlmodel import SQLModel

import src.db


def down() -> OperationalError:
    return OperationalError("CREATE TABLE", {}, Exception("postgres is down"))


@pytest.fixture
def sleeps(monkeypatch) -> list[float]:
    calls: list[float] = []
    monkeypatch.setattr(src.db.time, "sleep", calls.append)
    return calls


def test_create_db_retries_then_succeeds(monkeypatch, sleeps):
    calls: list[int] = []

    def create_all(engine):
        calls.append(1)
        if len(calls) < 3:
            raise down()

    monkeypatch.setattr(SQLModel.metadata, "create_all", create_all)
    src.db.create_db_and_tables(attempts=5)
    assert len(calls) == 3
    assert sleeps == [1, 1]


def test_create_db_raises_after_last_attempt(monkeypatch, sleeps):
    calls: list[int] = []

    def create_all(engine):
        calls.append(1)
        raise down()

    monkeypatch.setattr(SQLModel.metadata, "create_all", create_all)
    with pytest.raises(OperationalError):
        src.db.create_db_and_tables(attempts=3)
    assert len(calls) == 3
    assert sleeps == [1, 1]
