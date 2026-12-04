from __future__ import annotations

import hashlib
from pathlib import Path

import aiosqlite

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"


class Database:
    def __init__(self, path: Path):
        self.path = path
        self._initialized = False

    async def _connect(self) -> aiosqlite.Connection:
        conn = await aiosqlite.connect(self.path)
        conn.row_factory = aiosqlite.Row
        await conn.execute("PRAGMA journal_mode=WAL")
        await conn.execute("PRAGMA foreign_keys=ON")
        await conn.execute("PRAGMA busy_timeout=5000")
        return conn

    async def init(self) -> None:
        if self._initialized:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = await self._connect()
        try:
            await conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations (name TEXT PRIMARY KEY, applied_at_ms INTEGER NOT NULL)"
            )
            await conn.commit()
            applied = {
                row["name"]
                for row in await (await conn.execute("SELECT name FROM schema_migrations")).fetchall()
            }
            for sql_file in sorted(MIGRATIONS_DIR.glob("*.sql")):
                if sql_file.name in applied:
                    continue
                await conn.executescript(sql_file.read_text(encoding="utf-8"))
                await conn.execute(
                    "INSERT INTO schema_migrations(name, applied_at_ms) VALUES (?, CAST(strftime('%s','now') AS INTEGER)*1000)",
                    (sql_file.name,),
                )
                await conn.commit()
        finally:
            await conn.close()
        self._initialized = True

    async def execute(self, sql: str, params: tuple | dict = ()) -> int:
        conn = await self._connect()
        try:
            cur = await conn.execute(sql, params)
            await conn.commit()
            return cur.rowcount
        finally:
            await conn.close()

    async def executemany(self, sql: str, rows: list[tuple]) -> None:
        if not rows:
            return
        conn = await self._connect()
        try:
            await conn.executemany(sql, rows)
            await conn.commit()
        finally:
            await conn.close()

    async def fetchall(self, sql: str, params: tuple | dict = ()) -> list[aiosqlite.Row]:
        conn = await self._connect()
        try:
            return list(await (await conn.execute(sql, params)).fetchall())
        finally:
            await conn.close()

    async def fetchone(self, sql: str, params: tuple | dict = ()) -> aiosqlite.Row | None:
        conn = await self._connect()
        try:
            return await (await conn.execute(sql, params)).fetchone()
        finally:
            await conn.close()


def hash_secret(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()
