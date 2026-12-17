"""DuckDB access.

Writers use write_session(): they write a temp file, then atomically replace data/logpulse.duckdb.
Readers (dashboard, Advisor) use read_df() / try_read_df(): short-lived read-only connections
that never hold the file open, so a reader never blocks a run (DuckDB allows one writer OR many readers).
"""
from __future__ import annotations

import os
import shutil
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

import duckdb
import pandas as pd

from . import schema
from .settings import db_path


def _tmp_path(final: Path) -> Path:
    return final.with_name(final.stem + ".tmp" + final.suffix)


def _remove(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def _replace(src: Path, dst: Path, attempts: int = 40, delay: float = 0.25) -> None:
    for i in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:  # Windows: a reader has the file open right now
            if i == attempts - 1:
                raise
            time.sleep(delay)


@contextmanager
def write_session(path: str | Path | None = None, fresh: bool = True) -> Iterator[duckdb.DuckDBPyConnection]:
    """Open a writable connection on a temp copy; publish it atomically on success.

    fresh=True starts from an empty database; fresh=False starts from a copy of the current one
    (used by single-stage commands such as `analyze`).
    """
    final = Path(path) if path else db_path()
    final.parent.mkdir(parents=True, exist_ok=True)
    tmp = _tmp_path(final)
    _remove(tmp)
    _remove(tmp.with_name(tmp.name + ".wal"))
    if not fresh and final.exists():
        shutil.copy2(final, tmp)
    con = duckdb.connect(str(tmp))
    ok = False
    try:
        schema.init_schema(con)
        yield con
        ok = True
    finally:
        con.close()
        if ok:
            _replace(tmp, final)
        else:
            _remove(tmp)


def insert_df(con, table: str, df: pd.DataFrame) -> int:
    """Insert a DataFrame into a contract table; missing columns become NULL, extra columns are ignored."""
    if df is None or df.empty:
        return 0
    cols = schema.columns(table)
    frame = df.reindex(columns=cols)
    con.register("_lp_insert", frame)
    try:
        con.execute(f"INSERT INTO {table} ({', '.join(cols)}) SELECT {', '.join(cols)} FROM _lp_insert")
    finally:
        con.unregister("_lp_insert")
    return len(frame)


def read_df(sql: str, params: list | None = None, path: str | Path | None = None) -> pd.DataFrame:
    """Run a query on the published database with a short-lived read-only connection."""
    p = Path(path) if path else db_path()
    if not p.exists():
        return pd.DataFrame()
    # readers never need files, extensions or settings outside the database (and LLM-written SQL must not get them)
    con = duckdb.connect(str(p), read_only=True, config={"enable_external_access": False})
    try:
        return con.execute(sql, params or []).df()
    finally:
        con.close()


def try_read_df(sql: str, params: list | None = None, path: str | Path | None = None) -> pd.DataFrame:
    """Like read_df, but returns an empty DataFrame instead of raising (for UI empty states)."""
    try:
        return read_df(sql, params, path)
    except Exception:
        return pd.DataFrame()
