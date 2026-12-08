"""Shared helpers: build a Config + in-memory DuckDB from small inline tables."""

from __future__ import annotations

import textwrap
from datetime import date
from pathlib import Path

import duckdb
import pytest

from dcq import config as cfgmod
from dcq.checks import run_checks
from dcq.introspect import profile

NOW = date(2025, 4, 1)


def write_cfg(tmp_path: Path, body: str, source: str = 'type = "csv_dir"\npath = "data"') -> Path:
    path = tmp_path / "dcq.toml"
    path.write_text(
        f'[source]\n{source}\n[run]\nreference_date = "2025-04-01"\n' + textwrap.dedent(body),
        encoding="utf-8",
    )
    return path


@pytest.fixture
def make(tmp_path):
    """make(toml_body, {table: 'CREATE TABLE ... ; INSERT ...'}) -> (cfg, results, profiles)."""

    def _make(body: str, sql: str):
        cfg = cfgmod.load(write_cfg(tmp_path, body))
        con = duckdb.connect(":memory:")
        con.execute(sql)
        profiles = profile(con, cfg)
        return cfg, run_checks(con, cfg, profiles), profiles

    return _make
