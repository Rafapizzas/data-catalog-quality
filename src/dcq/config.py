"""Load and validate the TOML configuration. Everything is checked *before* any SQL is built."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
SEVERITIES = ("error", "warn")
REQUIRED: dict[str, tuple[str, ...]] = {
    "not_null": ("table", "column"),
    "unique": ("table", "column"),
    "range": ("table", "column"),
    "regex": ("table", "column", "pattern"),
    "accepted_values": ("table", "column", "values"),
    "freshness": ("table", "column", "max_age_days"),
    "relationships": ("table", "column", "ref_table", "ref_column"),
    "row_count": ("table",),
    "expression": ("table", "expression"),
}
_IDENT_FIELDS = ("table", "column", "ref_table", "ref_column")
_TOP_KEYS = {"title", "source", "run", "table", "check", "lineage"}
_COMMON_CHECK_KEYS = {"type", "table", "severity"}
_OPTIONAL_CHECK_KEYS: dict[str, tuple[str, ...]] = {
    "range": ("min", "max"),
    "row_count": ("min", "max"),
}


class ConfigError(ValueError):
    """The configuration is invalid."""


@dataclass(frozen=True)
class ColumnMeta:
    description: str = ""
    pii: bool = False


@dataclass(frozen=True)
class TableMeta:
    name: str
    description: str = ""
    owner: str = ""
    columns: dict[str, ColumnMeta] = field(default_factory=dict)


@dataclass(frozen=True)
class Check:
    type: str
    table: str
    column: str | None
    severity: str
    params: dict


@dataclass(frozen=True)
class Config:
    title: str
    source_type: str
    source_path: Path
    reference_date: date
    tables: dict[str, TableMeta]
    checks: list[Check]
    lineage: list[tuple[str, str]]


def _ident(value: object, where: str) -> str:
    if not isinstance(value, str) or not IDENT.match(value):
        raise ConfigError(
            f"{where}: {value!r} is not a valid identifier (letters, digits, underscore)"
        )
    return value


def _reject_unknown(section: dict, allowed: set[str], where: str) -> None:
    """A typo such as ``sevrity`` must fail loudly instead of silently falling back to a default."""
    unknown = sorted(set(section) - allowed)
    if unknown:
        raise ConfigError(f"{where}: unknown key(s) {unknown}; allowed: {sorted(allowed)}")


def _mapping(raw: dict, key: str) -> dict:
    value = raw.get(key, {})
    if not isinstance(value, dict):
        raise ConfigError(f"[{key}] must be a table")
    return value


def _array(raw: dict, key: str) -> list[dict]:
    value = raw.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, dict) for v in value):
        raise ConfigError(f"[[{key}]] must be an array of tables")
    return value


def _bound(value: object, where: str) -> None:
    """A range limit: a number, a date or a string that DuckDB can cast to the column type."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str, date)):
        raise ConfigError(f"{where}: must be a number, a date or a string, got {value!r}")


def _count_bound(value: object, where: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ConfigError(f"{where}: must be a non-negative integer, got {value!r}")


def _check_lineage(edges: list[tuple[str, str]]) -> None:
    """Reject cycles (Kahn)."""
    nodes = {n for e in edges for n in e}
    indeg = dict.fromkeys(nodes, 0)
    for _, dst in edges:
        indeg[dst] += 1
    queue = [n for n, d in indeg.items() if d == 0]
    seen = 0
    while queue:
        node = queue.pop()
        seen += 1
        for src, dst in edges:
            if src == node:
                indeg[dst] -= 1
                if indeg[dst] == 0:
                    queue.append(dst)
    if seen != len(nodes):
        raise ConfigError("lineage contains a cycle")


def load(path: str | Path) -> Config:
    path = Path(path)
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"cannot read {path}: {exc}") from exc

    source = _mapping(raw, "source")
    _reject_unknown(raw, _TOP_KEYS, "config")
    _reject_unknown(source, {"type", "path"}, "[source]")
    if source.get("type") not in ("csv_dir", "duckdb"):
        raise ConfigError("source.type must be 'csv_dir' or 'duckdb'")
    if not isinstance(source.get("path"), str) or not source["path"]:
        raise ConfigError("source.path is required and must be a string")
    run = _mapping(raw, "run")
    _reject_unknown(run, {"reference_date"}, "[run]")
    try:
        default_ref = date.today()  # noqa: DTZ011 - local calendar day is what "today" means here
        ref = date.fromisoformat(str(run.get("reference_date", default_ref)))
    except ValueError as exc:
        raise ConfigError("run.reference_date must be YYYY-MM-DD") from exc

    tables: dict[str, TableMeta] = {}
    for t in _array(raw, "table"):
        _reject_unknown(t, {"name", "description", "owner", "columns"}, "[[table]]")
        name = _ident(t.get("name"), "table.name")
        if name in tables:
            raise ConfigError(f"table {name} is declared twice")
        columns = t.get("columns", {})
        if not isinstance(columns, dict) or not all(isinstance(m, dict) for m in columns.values()):
            raise ConfigError(f"table {name}: columns must be a table of tables")
        for c, m in columns.items():
            _reject_unknown(m, {"description", "pii"}, f"table {name} column {c}")
        cols = {
            _ident(c, f"table {name} column"): ColumnMeta(
                str(m.get("description", "")), bool(m.get("pii", False))
            )
            for c, m in columns.items()
        }
        tables[name] = TableMeta(name, str(t.get("description", "")), str(t.get("owner", "")), cols)

    checks: list[Check] = []
    for i, c in enumerate(_array(raw, "check"), start=1):
        ctype = c.get("type")
        where = f"check #{i}"
        if ctype not in REQUIRED:
            raise ConfigError(f"{where}: unknown type {ctype!r}; valid: {sorted(REQUIRED)}")
        allowed = (
            _COMMON_CHECK_KEYS | set(REQUIRED[ctype]) | set(_OPTIONAL_CHECK_KEYS.get(ctype, ()))
        )
        _reject_unknown(c, allowed, f"{where} ({ctype})")
        missing = [f for f in REQUIRED[ctype] if c.get(f) in (None, "", [])]
        if missing:
            raise ConfigError(f"{where} ({ctype}): missing {missing}")
        for f in _IDENT_FIELDS:
            if f in c:
                _ident(c[f], f"{where} {f}")
        severity = c.get("severity", "error")
        if severity not in SEVERITIES:
            raise ConfigError(f"{where}: severity must be one of {SEVERITIES}")
        if ctype in ("range", "row_count") and c.get("min") is None and c.get("max") is None:
            raise ConfigError(f"{where} ({ctype}): give min and/or max")
        for limit in ("min", "max"):
            if c.get(limit) is not None:
                check_bound = _count_bound if ctype == "row_count" else _bound
                check_bound(c[limit], f"{where} {limit}")
        if ctype == "regex" and not isinstance(c["pattern"], str):
            raise ConfigError(f"{where}: pattern must be a string")
        if ctype == "expression" and not isinstance(c["expression"], str):
            raise ConfigError(f"{where}: expression must be a string")
        if ctype == "accepted_values" and (
            not isinstance(c["values"], list)
            or not all(isinstance(v, (str, int, float, bool)) for v in c["values"])
        ):
            raise ConfigError(f"{where}: values must be a list of strings or numbers")
        if ctype == "freshness" and (
            isinstance(c["max_age_days"], bool)
            or not isinstance(c["max_age_days"], int)
            or c["max_age_days"] < 0
        ):
            raise ConfigError(f"{where}: max_age_days must be a non-negative integer")
        params = {k: v for k, v in c.items() if k not in ("type", "table", "column", "severity")}
        checks.append(Check(ctype, c["table"], c.get("column"), severity, params))

    edges: list[tuple[str, str]] = []
    for e in _array(raw, "lineage"):
        _reject_unknown(e, {"from", "to"}, "[[lineage]]")
        src, dst = _ident(e.get("from"), "lineage.from"), _ident(e.get("to"), "lineage.to")
        if src == dst:
            raise ConfigError("lineage: a node cannot depend on itself")
        edges.append((src, dst))
    _check_lineage(edges)

    return Config(
        title=str(raw.get("title", "Data catalog")),
        source_type=source["type"],
        source_path=(path.parent / source["path"]).resolve(),
        reference_date=ref,
        tables=tables,
        checks=checks,
        lineage=edges,
    )
