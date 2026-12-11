import os
from contextlib import contextmanager
import mysql.connector
from mysql.connector import pooling
from config import Config


class DatabaseManager:
    """Thread-safe MySQL connection pool manager."""

    _pool = None

    @classmethod
    def get_pool(cls):
        if cls._pool is None:
            pool_kwargs = {
                "pool_name": "care_med_pool",
                "pool_size": 5 if os.environ.get("VERCEL") == "1" else 10,
                "pool_reset_session": True,
                "host": Config.MYSQL_HOST,
                "port": Config.MYSQL_PORT,
                "user": Config.MYSQL_USER,
                "password": Config.MYSQL_PASSWORD,
                "database": Config.MYSQL_DATABASE,
                "autocommit": False,
                "use_pure": True,
            }
            if Config.MYSQL_SSL_CA:
                pool_kwargs["ssl_ca"] = Config.MYSQL_SSL_CA
            cls._pool = pooling.MySQLConnectionPool(**pool_kwargs)
        return cls._pool

    @classmethod
    def reset_pool(cls):
        cls._pool = None

    @classmethod
    def get_connection(cls):
        return cls.get_pool().get_connection()


@contextmanager
def get_db_cursor(dictionary=True, commit=False):
    """Yields a MySQL cursor and handles commit/rollback and connection release."""
    conn = DatabaseManager.get_connection()
    cursor = conn.cursor(dictionary=dictionary, buffered=True)
    try:
        yield cursor, conn
        if commit:
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()
        conn.close()


def fetch_all(query, params=None):
    with get_db_cursor(dictionary=True) as (cursor, _):
        cursor.execute(query, params or ())
        return cursor.fetchall()


def fetch_one(query, params=None):
    with get_db_cursor(dictionary=True) as (cursor, _):
        cursor.execute(query, params or ())
        return cursor.fetchone()


def execute_query(query, params=None, return_last_id=False):
    with get_db_cursor(dictionary=True, commit=True) as (cursor, _):
        cursor.execute(query, params or ())
        if return_last_id:
            return cursor.lastrowid
        return cursor.rowcount


def generate_code(table_name, id_column, code_column, prefix):
    """Generate a sequential human-readable code such as RES-0001."""
    row = fetch_one(f"SELECT MAX({id_column}) AS max_id FROM {table_name}")
    next_num = (row["max_id"] or 0) + 1 if row else 1
    candidate = f"{prefix}-{next_num:04d}"
    while fetch_one(f"SELECT 1 FROM {table_name} WHERE {code_column} = %s", (candidate,)):
        next_num += 1
        candidate = f"{prefix}-{next_num:04d}"
    return candidate
