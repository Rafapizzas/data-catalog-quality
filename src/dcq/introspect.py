"""Open the source and profile every table. Profiles never expose values of PII columns."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import duckdb

from .config import IDENT, Config

_PII_NAME = re.compile(
    r"(e_?mail|phone|mobile|iban|ssn|passport|first_?name|last_?name|full_?name|birth|address)",
    re.IGNORECASE,
)
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE = re.compile(r"^\+[\d\s\-().]{7,}$")


def q(name: str) -> str:
    """Quote an identifier that already passed ``IDENT`` validation."""
    if not IDENT.match(name):
        raise ValueError(f"unsafe identifier {name!r}")
    return f'"{name}"'


@dataclass
class ColumnProfile:
    name: str
    type: str
    rows: int
    nulls: int
    distinct: int
    min: str | None = None
    max: str | None = None
    top: list[tuple[str, int]] = field(default_factory=list)
    pii: str | None = None  # "declared" | "suspected" | None
    description: str = ""

    @property
    def null_pct(self) -> float:
        return round(100 * self.nulls / self.rows, 1) if self.rows else 0.0


@dataclass
class TableProfile:
    name: str
    rows: int
    columns: list[ColumnProfile]
    description: str = ""
    owner: str = ""

    def column(self, name: str) -> ColumnProfile | None:
        return next((c for c in self.columns if c.name == name), None)


def open_source(cfg: Config) -> tuple[duckdb.DuckDBPyConnection, list[str]]:
    """Return a connection and the names of files that were skipped (unsafe table names)."""
    skipped: list[str] = []
    if cfg.source_type == "duckdb":
        return duckdb.connect(str(cfg.source_path), read_only=True), skipped
    if not cfg.source_path.is_dir():
        raise FileNotFoundError(f"data directory not found: {cfg.source_path}")
    con = duckdb.connect(":memory:")
    for csv in sorted(Path(cfg.source_path).glob("*.csv")):
        if not IDENT.match(csv.stem):
            skipped.append(csv.name)
            continue
        con.execute(
            f"CREATE TABLE {q(csv.stem)} AS SELECT * FROM read_csv_auto(?, header=true)",
            [csv.as_posix()],
        )
    con.execute("SET enable_external_access=false")  # checks cannot read other files
    con.execute("SET lock_configuration=true")
    return con, skipped


def _suspect_pii(con: duckdb.DuckDBPyConnection, table: str, column: str) -> bool:
    if _PII_NAME.search(column):
        return True
    rows = con.execute(
        f"SELECT CAST({q(column)} AS VARCHAR) FROM {q(table)} WHERE {q(column)} IS NOT NULL LIMIT 200"
    ).fetchall()
    values = [r[0] for r in rows]
    if len(values) < 5:
        return False
    hits = sum(bool(_EMAIL.match(v) or _PHONE.match(v)) for v in values)
    return hits / len(values) >= 0.3


def profile(con: duckdb.DuckDBPyConnection, cfg: Config) -> list[TableProfile]:
    tables = [
        r[0]
        for r in con.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main' ORDER BY 1"
        ).fetchall()
    ]
    out: list[TableProfile] = []
    for t in tables:
        if not IDENT.match(t):
            continue
        meta = cfg.tables.get(t)
        rows = con.execute(f"SELECT COUNT(*) FROM {q(t)}").fetchone()[0]
        cols: list[ColumnProfile] = []
        schema = con.execute(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = 'main' AND table_name = ? ORDER BY ordinal_position",
            [t],
        ).fetchall()
        for name, dtype in schema:
            if not IDENT.match(name):
                continue
            col_meta = meta.columns.get(name) if meta else None
            declared = bool(col_meta and col_meta.pii)
            pii = "declared" if declared else ("suspected" if _suspect_pii(con, t, name) else None)
            n, nn, dist, lo, hi = con.execute(
                f"SELECT COUNT(*), COUNT({q(name)}), COUNT(DISTINCT {q(name)}), "
                f"CAST(MIN({q(name)}) AS VARCHAR), CAST(MAX({q(name)}) AS VARCHAR) FROM {q(t)}"
            ).fetchone()
            prof = ColumnProfile(
                name, dtype, n, n - nn, dist,
                description=col_meta.description if col_meta else "", pii=pii,
            )  # fmt: skip
            if pii is None:
                prof.min, prof.max = lo, hi
                if 0 < dist <= 12:
                    prof.top = [
                        (v, c)
                        for v, c in con.execute(
                            f"SELECT CAST({q(name)} AS VARCHAR), COUNT(*) FROM {q(t)} "
                            f"WHERE {q(name)} IS NOT NULL GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 8"
                        ).fetchall()
                    ]
            cols.append(prof)
        out.append(
            TableProfile(
                t, rows, cols, meta.description if meta else "", meta.owner if meta else ""
            )
        )
    return out
