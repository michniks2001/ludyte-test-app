"""One asynchronous SQLite connection per application lifespan."""

import asyncio
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import aiosqlite


@asynccontextmanager
async def open_database(path: Path) -> AsyncIterator[aiosqlite.Connection]:
    await asyncio.to_thread(path.parent.mkdir, parents=True, exist_ok=True, mode=0o700)
    schema = await asyncio.to_thread(
        Path(__file__).with_name("schema.sql").read_text, encoding="utf8"
    )
    async with aiosqlite.connect(path, isolation_level=None) as db:
        db.row_factory = sqlite3.Row
        await db.execute("PRAGMA busy_timeout = 5000")
        await db.execute("PRAGMA foreign_keys = ON")
        version = (await db.execute_fetchall("PRAGMA user_version"))[0][0]
        if version not in (0, 1):
            raise RuntimeError(f"Unsupported campaign schema version {version}.")
        # SQLite retains its supported journal mode if WAL is unavailable.
        await db.execute_fetchall("PRAGMA journal_mode = WAL")
        await db.execute("PRAGMA synchronous = FULL")
        await db.executescript(schema)
        yield db
