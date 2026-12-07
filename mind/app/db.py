from __future__ import annotations

import asyncio
import contextlib
import contextvars
import hashlib
from contextlib import asynccontextmanager
from pathlib import Path

import aiosqlite

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"
_tx_conn: contextvars.ContextVar[aiosqlite.Connection | None] = contextvars.ContextVar(
    "mind_db_tx_conn", default=None
)


class Database:
    def __init__(self, path: Path):
        self.path = path
        self._initialized = False
        self._conn: aiosqlite.Connection | None = None
        self._conn_loop: asyncio.AbstractEventLoop | None = None
        self._lock = asyncio.Lock()

    async def _open(self) -> aiosqlite.Connection:
        conn = await aiosqlite.connect(self.path)
        conn.row_factory = aiosqlite.Row
        await conn.execute("PRAGMA journal_mode=WAL")
        await conn.execute("PRAGMA foreign_keys=ON")
        await conn.execute("PRAGMA busy_timeout=5000")
        return conn

    async def _ensure_conn(self) -> tuple[aiosqlite.Connection, bool]:
        """返回 (conn, ephemeral)；同事件循环复用持久连接，跨循环（如 TestClient）用临时连接。"""
        loop = asyncio.get_running_loop()
        if self._conn is None:
            self._conn = await self._open()
            self._conn_loop = loop
            return self._conn, False
        if self._conn_loop is loop:
            return self._conn, False
        return await self._open(), True

    async def close(self) -> None:
        if self._conn is not None:
            with contextlib.suppress(Exception):
                await self._conn.close()
            self._conn = None
            self._conn_loop = None

    @asynccontextmanager
    async def transaction(self):
        active = _tx_conn.get()
        if active is not None:
            yield active
            return
        async with self._lock:
            conn, ephemeral = await self._ensure_conn()
            token = _tx_conn.set(conn)
            try:
                yield conn
                await conn.commit()
            except Exception:
                with contextlib.suppress(Exception):
                    await conn.rollback()
                raise
            finally:
                _tx_conn.reset(token)
                if ephemeral:
                    await conn.close()

    async def init(self) -> None:
        if self._initialized:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        async with self.transaction() as conn:
            await conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations (name TEXT PRIMARY KEY, applied_at_ms INTEGER NOT NULL)"
            )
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
        self._initialized = True

    async def execute(self, sql: str, params: tuple | dict = ()) -> int:
        active = _tx_conn.get()
        if active is not None:
            cur = await active.execute(sql, params)
            return cur.rowcount
        async with self._lock:
            conn, ephemeral = await self._ensure_conn()
            try:
                cur = await conn.execute(sql, params)
                await conn.commit()
                return cur.rowcount
            finally:
                if ephemeral:
                    await conn.close()

    async def executemany(self, sql: str, rows: list[tuple]) -> None:
        if not rows:
            return
        active = _tx_conn.get()
        if active is not None:
            await active.executemany(sql, rows)
            return
        async with self._lock:
            conn, ephemeral = await self._ensure_conn()
            try:
                await conn.executemany(sql, rows)
                await conn.commit()
            finally:
                if ephemeral:
                    await conn.close()

    async def fetchall(self, sql: str, params: tuple | dict = ()) -> list[aiosqlite.Row]:
        active = _tx_conn.get()
        if active is not None:
            return list(await (await active.execute(sql, params)).fetchall())
        async with self._lock:
            conn, ephemeral = await self._ensure_conn()
            try:
                return list(await (await conn.execute(sql, params)).fetchall())
            finally:
                if ephemeral:
                    await conn.close()

    async def fetchone(self, sql: str, params: tuple | dict = ()) -> aiosqlite.Row | None:
        active = _tx_conn.get()
        if active is not None:
            return await (await active.execute(sql, params)).fetchone()
        async with self._lock:
            conn, ephemeral = await self._ensure_conn()
            try:
                return await (await conn.execute(sql, params)).fetchone()
            finally:
                if ephemeral:
                    await conn.close()


def hash_secret(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()
