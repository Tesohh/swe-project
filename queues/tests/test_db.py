"""migrate() waits for postgres. The upgrade itself is a mock, see test_migrations.py for the real one."""

from unittest.mock import MagicMock

import pytest
from alembic.util import CommandError
from sqlalchemy.exc import OperationalError

import src.db


def down() -> OperationalError:
    return OperationalError("SELECT 1", {}, Exception("postgres is down"))


@pytest.fixture
def sleep(monkeypatch) -> MagicMock:
    sleep = MagicMock()
    monkeypatch.setattr(src.db.time, "sleep", sleep)
    return sleep


def mock_upgrade(monkeypatch, side_effect) -> MagicMock:
    upgrade = MagicMock(side_effect=side_effect)
    monkeypatch.setattr(src.db.command, "upgrade", upgrade)
    return upgrade


def test_migrate_retries_then_succeeds(monkeypatch, sleep):
    upgrade = mock_upgrade(monkeypatch, [down(), down(), None])
    src.db.migrate(attempts=5)
    assert upgrade.call_count == 3
    assert sleep.call_count == 2


def test_migrate_raises_after_last_attempt(monkeypatch, sleep):
    upgrade = mock_upgrade(monkeypatch, down())
    with pytest.raises(OperationalError):
        src.db.migrate(attempts=3)
    assert upgrade.call_count == 3
    # no sleep after the last attempt
    assert sleep.call_count == 2


def test_migrate_does_not_retry_a_migration_error(monkeypatch, sleep):
    upgrade = mock_upgrade(monkeypatch, CommandError("no history"))
    with pytest.raises(CommandError):
        src.db.migrate(attempts=3)
    assert upgrade.call_count == 1
    assert sleep.call_count == 0
