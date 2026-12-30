import sqlite3

import pytest

from backend.database.connection import open_database


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_initialization_reopen_and_foreign_keys(campaign_database):
    assert not campaign_database.exists()
    for _ in range(2):
        async with open_database(campaign_database) as db:
            names = await db.execute_fetchall("SELECT name FROM sqlite_master WHERE type='table'")
            assert {row[0] for row in names} == {"campaigns", "generations", "video_results"}
            assert (await db.execute_fetchall("PRAGMA user_version"))[0][0] == 1
            assert (await db.execute_fetchall("PRAGMA journal_mode"))[0][0] == "wal"
            assert (await db.execute_fetchall("PRAGMA busy_timeout"))[0][0] == 5000
            with pytest.raises(sqlite3.IntegrityError):
                await db.execute("INSERT INTO generations(campaign_id) VALUES (?)", ("missing",))
        with pytest.raises(ValueError):
            await db.execute("SELECT 1")


@pytest.mark.anyio
async def test_future_schema_does_not_get_downgraded(campaign_database):
    async with open_database(campaign_database) as db:
        await db.execute("PRAGMA user_version = 99")
    with pytest.raises(RuntimeError, match="Unsupported campaign schema"):
        async with open_database(campaign_database):
            pytest.fail("unknown schema was accepted")
