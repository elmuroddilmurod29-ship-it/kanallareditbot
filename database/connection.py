"""
DATABASE/CONNECTION.PY - SQLite ulanishi, sinxron va asinxron xavfsiz so'rov bajaruvchilar.
"""
import asyncio
import logging
import sqlite3
import time
from typing import Any, Optional

from config import DB_PATH

logger = logging.getLogger("automedia.db")

_connection: Optional[sqlite3.Connection] = None


def get_connection() -> sqlite3.Connection:
    """Asosiy SQLite ulanishini WAL va busy_timeout bilan qaytaradi."""
    global _connection
    if _connection is None:
        _connection = sqlite3.connect(DB_PATH, check_same_thread=False)
        _connection.row_factory = sqlite3.Row
        try:
            _connection.execute("PRAGMA journal_mode = WAL;")
            _connection.execute("PRAGMA busy_timeout = 10000;")
            _connection.commit()
        except Exception as e:
            logger.warning(f"PRAGMA sozlamalari xatosi: {e}")
    return _connection


db = get_connection()


def q(sql: str, args: tuple = (), one: bool = False, commit: bool = False) -> Any:
    """Sinxron xavfsiz SQL bajaruvchi (baza band bo'lsa 4 martagacha qayta urinadi)."""
    con = get_connection()
    for attempt in range(4):
        try:
            cur = con.execute(sql, args)
            if commit:
                con.commit()
            return cur.fetchone() if one else cur.fetchall()
        except sqlite3.OperationalError as e:
            if "locked" in str(e).lower() and attempt < 3:
                time.sleep(0.08 * (attempt + 1))
                continue
            logger.error(f"Baza xatosi (q): {e} | SQL: {sql}")
            raise
        except Exception as e:
            logger.error(f"Baza xatosi (q): {e} | SQL: {sql}")
            raise


async def q_async(sql: str, args: tuple = (), one: bool = False, commit: bool = False) -> Any:
    """Asinxron xavfsiz SQL bajaruvchi: baza band bo'lsa event loopni bloklamasdan await asyncio.sleep qiladi."""
    con = get_connection()
    for attempt in range(4):
        try:
            cur = con.execute(sql, args)
            if commit:
                con.commit()
            return cur.fetchone() if one else cur.fetchall()
        except sqlite3.OperationalError as e:
            if "locked" in str(e).lower() and attempt < 3:
                await asyncio.sleep(0.08 * (attempt + 1))
                continue
            logger.error(f"Baza xatosi (q_async): {e} | SQL: {sql}")
            raise
        except Exception as e:
            logger.error(f"Baza xatosi (q_async): {e} | SQL: {sql}")
            raise


async def execute_insert_async(sql: str, args: tuple = (), commit: bool = True) -> int:
    """INSERT so'rovini bajarib, yangi yozuvning lastrowid qiymatini qaytaradi."""
    con = get_connection()
    for attempt in range(4):
        try:
            cur = con.execute(sql, args)
            if commit:
                con.commit()
            return int(cur.lastrowid or 0)
        except sqlite3.OperationalError as e:
            if "locked" in str(e).lower() and attempt < 3:
                await asyncio.sleep(0.08 * (attempt + 1))
                continue
            logger.error(f"Baza insert xatosi: {e} | SQL: {sql}")
            raise
        except Exception as e:
            logger.error(f"Baza insert xatosi: {e} | SQL: {sql}")
            raise
