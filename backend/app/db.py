from contextlib import contextmanager
import os
from queue import Empty, Queue
import threading
import time
import psycopg
from psycopg.rows import dict_row
from app.config import DB_DSN

try:
    from psycopg_pool import ConnectionPool  # type: ignore

    _HAS_PSYCOPG_POOL = True
except ImportError:
    ConnectionPool = None  # type: ignore
    _HAS_PSYCOPG_POOL = False

_POOL_MAX = int(os.getenv("MERC_DB_POOL_MAX", "10" if _HAS_PSYCOPG_POOL else "12"))
_MAX_IDLE_SECONDS = 240.0
_CHECK_AFTER_IDLE_SECONDS = 30.0
_pool_lock = threading.Lock()
_pg_pool = None
_queue_pool: Queue = Queue(maxsize=_POOL_MAX)


def _create_conn():
    return psycopg.connect(DB_DSN, row_factory=dict_row, autocommit=False)


def _get_pg_pool():
    global _pg_pool
    if _pg_pool is None:
        with _pool_lock:
            if _pg_pool is None:
                _pg_pool = ConnectionPool(
                    DB_DSN,
                    min_size=0,
                    max_size=_POOL_MAX,
                    max_idle=_MAX_IDLE_SECONDS,
                    timeout=30.0,
                    check=ConnectionPool.check_connection,
                    kwargs={"row_factory": dict_row, "autocommit": False},
                    open=True,
                )
    return _pg_pool


def _is_conn_healthy(conn, last_used: float) -> bool:
    if conn is None or conn.closed or conn.broken:
        return False
    idle = time.monotonic() - last_used
    if idle > _MAX_IDLE_SECONDS:
        return False
    if idle > _CHECK_AFTER_IDLE_SECONDS:
        try:
            conn.execute("SELECT 1;")
            conn.rollback()
        except (psycopg.OperationalError, psycopg.InterfaceError):
            return False
    return True


def close_pool() -> None:
    """Closes pooled database connections cleanly on shutdown."""
    global _pg_pool
    with _pool_lock:
        if _pg_pool is not None:
            _pg_pool.close()
            _pg_pool = None
    while True:
        try:
            conn, _ = _queue_pool.get_nowait()
        except Empty:
            break
        try:
            if not conn.closed:
                conn.close()
        except Exception:
            pass


@contextmanager
def get_conn():
    """Thread-safe connection checkout with automatic rollback/commit safety."""
    if _HAS_PSYCOPG_POOL:
        pool = _get_pg_pool()
        with pool.connection() as conn:
            try:
                yield conn
                if conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
                    conn.commit()
            except Exception:
                if not conn.closed:
                    conn.rollback()
                raise
        return

    conn = None
    try:
        conn, last_used = _queue_pool.get_nowait()
        if not _is_conn_healthy(conn, last_used):
            try:
                if not conn.closed:
                    conn.close()
            except Exception:
                pass
            conn = _create_conn()
    except Empty:
        conn = _create_conn()

    try:
        yield conn
        if conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
            conn.commit()
    except Exception:
        if not conn.closed:
            conn.rollback()
        raise
    finally:
        if not conn.closed and not conn.broken:
            try:
                _queue_pool.put_nowait((conn, time.monotonic()))
            except Exception:
                conn.close()
        elif not conn.closed:
            try:
                conn.close()
            except Exception:
                pass
