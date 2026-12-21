import aiomysql
import logging
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from .config import settings

logger = logging.getLogger(__name__)

_READONLY_SQL_PREFIXES = ("select", "show", "describe", "desc", "explain")


def _assert_readonly_sql(sql: str) -> None:
    """Block any write/DDL statement from ever being sent to the HOSxP database."""
    stripped = (sql or "").lstrip()
    while stripped.startswith("--") or stripped.startswith("/*"):
        if stripped.startswith("--"):
            nl = stripped.find("\n")
            stripped = stripped[nl + 1 :].lstrip() if nl != -1 else ""
        else:
            end = stripped.find("*/")
            stripped = stripped[end + 2 :].lstrip() if end != -1 else ""
    first_word = stripped.split(None, 1)[0].lower() if stripped else ""
    if first_word not in _READONLY_SQL_PREFIXES:
        raise PermissionError(
            f"[HOSxP Read-Only Guard] Blocked non-readonly SQL statement ('{first_word.upper()}') on HOSxP database."
        )


class _ReadOnlyCursorProxy:
    def __init__(self, raw_cursor):
        self._cur = raw_cursor

    async def execute(self, query: str, args=None):
        _assert_readonly_sql(query)
        return await self._cur.execute(query, args)

    async def executemany(self, query: str, args):
        _assert_readonly_sql(query)
        return await self._cur.executemany(query, args)

    def __getattr__(self, name):
        return getattr(self._cur, name)


class _ReadOnlyCursorContext:
    """Supports both `async with conn.cursor(...) as cur:` and `cur = await conn.cursor(...)`."""

    def __init__(self, raw_ctx):
        self._raw_ctx = raw_ctx

    def __await__(self):
        async def _coro():
            raw_cur = await self._raw_ctx
            return _ReadOnlyCursorProxy(raw_cur)

        return _coro().__await__()

    async def __aenter__(self):
        raw_cur = await self._raw_ctx.__aenter__()
        return _ReadOnlyCursorProxy(raw_cur)

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        return await self._raw_ctx.__aexit__(exc_type, exc_val, exc_tb)


class _ReadOnlyConnectionProxy:
    def __init__(self, raw_conn):
        self._conn = raw_conn

    def cursor(self, *args, **kwargs):
        return _ReadOnlyCursorContext(self._conn.cursor(*args, **kwargs))

    def __getattr__(self, name):
        return getattr(self._conn, name)


class DatabasePool:
    """Strictly READ-ONLY connection pool for external HOSxP MySQL database."""

    def __init__(self):
        self.pool: aiomysql.Pool | None = None
        self.simulate_disconnected: bool = False

    async def connect(self):
        try:
            if self.pool is not None:
                try:
                    self.pool.close()
                    await self.pool.wait_closed()
                except Exception:
                    pass
                self.pool = None

            self.pool = await aiomysql.create_pool(
                host=settings.DB_HOST,
                port=settings.DB_PORT,
                user=settings.DB_USER,
                password=settings.DB_PASSWORD,
                db=settings.DB_NAME,
                minsize=settings.DB_MIN_CONNECTIONS,
                maxsize=settings.DB_MAX_CONNECTIONS,
                autocommit=True,
                charset="utf8mb4",
                init_command="SET SESSION TRANSACTION READ ONLY",
            )
            self.simulate_disconnected = False
            logger.info("Successfully connected to MySQL database pool (READ-ONLY enforced).")
        except Exception as e:
            logger.error(f"Error connecting to MySQL: {e}")
            raise e

    async def disconnect(self):
        if self.pool is not None:
            self.pool.close()
            await self.pool.wait_closed()
            self.pool = None
            logger.info("MySQL database pool closed.")

    @asynccontextmanager
    async def get_connection(self) -> AsyncGenerator[aiomysql.Connection, None]:
        if not self.pool:
            raise RuntimeError("Database pool is offline or not initialized. Connection closed.")

        async with self.pool.acquire() as conn:
            # HOSxP servers typically set skip-character-set-client-handshake (defaulting results to tis620).
            # Explicitly issue SET NAMES utf8mb4 once per pooled connection so Thai text is transcoded to UTF-8.
            if not getattr(conn, "_hosxp_utf8_ready", False):
                async with conn.cursor() as setup_cur:
                    await setup_cur.execute("SET NAMES utf8mb4")
                    await setup_cur.execute("SET SESSION TRANSACTION READ ONLY")
                setattr(conn, "_hosxp_utf8_ready", True)
            yield _ReadOnlyConnectionProxy(conn)  # type: ignore[misc]


db_pool = DatabasePool()


class DashboardDatabasePool:
    """Separate connection pool for rtsas_dashboard inside Docker (treatment status & archive)."""

    def __init__(self):
        self.pool: aiomysql.Pool | None = None

    async def connect(self):
        try:
            if self.pool is not None:
                try:
                    self.pool.close()
                    await self.pool.wait_closed()
                except Exception:
                    pass
                self.pool = None

            if settings.DASHBOARD_DB_HOST == settings.DB_HOST and settings.DB_HOST not in (
                "127.0.0.1",
                "localhost",
                "host.docker.internal",
                "auth_db",
            ):
                raise RuntimeError(
                    f"Safety block: DASHBOARD_DB_HOST ({settings.DASHBOARD_DB_HOST}) must not point to external HOSxP server ({settings.DB_HOST})."
                )

            import asyncio
            last_conn_err = None
            for attempt in range(1, 16):
                try:
                    self.pool = await aiomysql.create_pool(
                        host=settings.DASHBOARD_DB_HOST,
                        port=settings.DASHBOARD_DB_PORT,
                        user=settings.DASHBOARD_DB_USER,
                        password=settings.DASHBOARD_DB_PASSWORD,
                        db=settings.DASHBOARD_DB_NAME,
                        minsize=settings.DASHBOARD_DB_MIN_CONNECTIONS,
                        maxsize=settings.DASHBOARD_DB_MAX_CONNECTIONS,
                        autocommit=True,
                        charset="utf8mb4",
                    )
                    last_conn_err = None
                    break
                except Exception as db_err:
                    last_conn_err = db_err
                    if "2003" in str(db_err) or "Connection refused" in str(db_err):
                        logger.info(f"Waiting for Docker MySQL ({settings.DASHBOARD_DB_HOST}) TCP readiness (attempt {attempt}/15)...")
                        await asyncio.sleep(2)
                        continue
                    # Self-heal inside Docker if auth_db_data volume existed before rtsas_dashboard was initialized
                    import os
                    root_pw = os.environ.get("AUTH_DB_ROOT_PASSWORD", "rtsas_root")
                    if settings.DASHBOARD_DB_HOST in ("auth_db", "127.0.0.1", "localhost") and (
                        "1049" in str(db_err) or "1044" in str(db_err) or "1045" in str(db_err) or "caching_sha2" in str(db_err)
                    ):
                        logger.info("Initializing rtsas_dashboard inside Docker MySQL container...")
                        import pymysql
                        admin_conn = pymysql.connect(
                            host=settings.DASHBOARD_DB_HOST,
                            port=settings.DASHBOARD_DB_PORT,
                            user="root",
                            password=root_pw,
                            charset="utf8mb4",
                            autocommit=True,
                        )
                        try:
                            with admin_conn.cursor() as cur:
                                cur.execute(
                                    f"CREATE DATABASE IF NOT EXISTS `{settings.DASHBOARD_DB_NAME}` "
                                    "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
                                )
                                cur.execute(
                                    f"ALTER USER '{settings.DASHBOARD_DB_USER}'@'%' "
                                    f"IDENTIFIED WITH mysql_native_password BY '{settings.DASHBOARD_DB_PASSWORD}';"
                                )
                                cur.execute(
                                    f"GRANT ALL PRIVILEGES ON `{settings.DASHBOARD_DB_NAME}`.* "
                                    f"TO '{settings.DASHBOARD_DB_USER}'@'%';"
                                )
                                cur.execute("FLUSH PRIVILEGES;")
                        finally:
                            admin_conn.close()
                        self.pool = await aiomysql.create_pool(
                            host=settings.DASHBOARD_DB_HOST,
                            port=settings.DASHBOARD_DB_PORT,
                            user=settings.DASHBOARD_DB_USER,
                            password=settings.DASHBOARD_DB_PASSWORD,
                            db=settings.DASHBOARD_DB_NAME,
                            minsize=settings.DASHBOARD_DB_MIN_CONNECTIONS,
                            maxsize=settings.DASHBOARD_DB_MAX_CONNECTIONS,
                            autocommit=True,
                            charset="utf8mb4",
                        )
                        last_conn_err = None
                        break
                    else:
                        raise db_err
            if last_conn_err is not None:
                raise last_conn_err
            logger.info("Successfully connected to Dashboard database pool (rtsas_dashboard inside Docker).")
        except Exception as e:
            logger.error(f"Error connecting to Dashboard DB: {e}")
            raise e

    async def disconnect(self):
        if self.pool is not None:
            self.pool.close()
            await self.pool.wait_closed()
            self.pool = None
            logger.info("Dashboard database pool closed.")

    @asynccontextmanager
    async def get_connection(self) -> AsyncGenerator[aiomysql.Connection, None]:
        if not self.pool:
            raise RuntimeError("Dashboard database pool is offline or not initialized.")

        async with self.pool.acquire() as conn:
            yield conn


dashboard_pool = DashboardDatabasePool()
