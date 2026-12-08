"""Execute declarative checks. A check never crashes the run: problems become ``status="error"``."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

import duckdb

from .config import Check, Config
from .introspect import TableProfile, q

WEIGHT = {"error": 3, "warn": 1}
HIDDEN = "(hidden: PII)"


@dataclass
class CheckResult:
    check: Check
    status: str  # pass | fail | error
    failing_rows: int = 0
    total_rows: int = 0
    message: str = ""
    samples: list[str] = field(default_factory=list)

    @property
    def label(self) -> str:
        c = self.check
        return f"{c.type} on {c.table}" + (f".{c.column}" if c.column else "")


def _samples(con: duckdb.DuckDBPyConnection, sql: str, params: list, hide: bool) -> list[str]:
    rows = con.execute(sql, params).fetchall()
    if not rows:
        return []
    return [HIDDEN] if hide else [str(r[0]) for r in rows]


def _run(
    con: duckdb.DuckDBPyConnection, check: Check, tables: dict[str, TableProfile], ref: date
) -> CheckResult:
    t = tables.get(check.table)
    if t is None:
        return CheckResult(check, "error", message=f"table {check.table} not found")
    col = t.column(check.column) if check.column else None
    if check.column and col is None:
        return CheckResult(check, "error", message=f"column {check.table}.{check.column} not found")
    tq = q(check.table)
    cq = q(check.column) if check.column else ""
    hide = bool(col and col.pii)
    total = t.rows
    p = check.params

    def result(
        failing: int, msg: str = "", samples: list[str] | None = None, tot: int = total
    ) -> CheckResult:
        status = "pass" if failing == 0 else "fail"
        return CheckResult(check, status, failing, tot, msg, samples or [])

    if check.type == "not_null":
        n = con.execute(f"SELECT COUNT(*) FROM {tq} WHERE {cq} IS NULL").fetchone()[0]
        return result(n, f"{n} null values" if n else "")

    if check.type == "unique":
        n = con.execute(f"SELECT COUNT({cq}) - COUNT(DISTINCT {cq}) FROM {tq}").fetchone()[0]
        s = _samples(
            con,
            f"SELECT {cq} FROM {tq} WHERE {cq} IS NOT NULL GROUP BY {cq} HAVING COUNT(*) > 1 ORDER BY 1 LIMIT 3",
            [], hide,
        ) if n else []  # fmt: skip
        return result(n, f"{n} duplicate rows" if n else "", s)

    if check.type == "range":
        conds, params = [], []
        if p.get("min") is not None:
            conds.append(f"{cq} < CAST(? AS {col.type})")
            params.append(str(p["min"]))
        if p.get("max") is not None:
            conds.append(f"{cq} > CAST(? AS {col.type})")
            params.append(str(p["max"]))
        where = f"{cq} IS NOT NULL AND ({' OR '.join(conds)})"
        n = con.execute(f"SELECT COUNT(*) FROM {tq} WHERE {where}", params).fetchone()[0]
        s = (
            _samples(
                con,
                f"SELECT DISTINCT {cq} FROM {tq} WHERE {where} ORDER BY 1 LIMIT 3",
                params,
                hide,
            )
            if n
            else []
        )
        return result(
            n, f"{n} values outside [{p.get('min', '-inf')}, {p.get('max', 'inf')}]" if n else "", s
        )

    if check.type == "regex":
        pattern = str(p["pattern"])
        try:
            re.compile(pattern)
        except re.error as exc:
            return CheckResult(check, "error", message=f"invalid pattern: {exc}")
        where = f"{cq} IS NOT NULL AND NOT regexp_full_match(CAST({cq} AS VARCHAR), ?)"
        n = con.execute(f"SELECT COUNT(*) FROM {tq} WHERE {where}", [pattern]).fetchone()[0]
        s = (
            _samples(
                con,
                f"SELECT DISTINCT CAST({cq} AS VARCHAR) FROM {tq} WHERE {where} ORDER BY 1 LIMIT 3",
                [pattern],
                hide,
            )
            if n
            else []
        )
        return result(n, f"{n} values do not match the pattern" if n else "", s)

    if check.type == "accepted_values":
        values = [str(v) for v in p["values"]]
        marks = ", ".join("?" for _ in values)
        where = f"{cq} IS NOT NULL AND CAST({cq} AS VARCHAR) NOT IN ({marks})"
        n = con.execute(f"SELECT COUNT(*) FROM {tq} WHERE {where}", values).fetchone()[0]
        s = (
            _samples(
                con,
                f"SELECT DISTINCT CAST({cq} AS VARCHAR) FROM {tq} WHERE {where} ORDER BY 1 LIMIT 3",
                values,
                hide,
            )
            if n
            else []
        )
        return result(n, f"{n} values outside the accepted list" if n else "", s)

    if check.type == "freshness":
        latest = con.execute(f"SELECT CAST(MAX({cq}) AS DATE) FROM {tq}").fetchone()[0]
        if latest is None:
            return result(1, "no data to measure freshness", tot=1)
        age = (ref - latest).days
        limit = int(p["max_age_days"])
        detail = "" if hide else f"latest {latest}, "  # a PII column never shows a real value
        return result(1 if age > limit else 0, f"{detail}{age} days old (limit {limit})", tot=1)

    if check.type == "relationships":
        rt = tables.get(p["ref_table"])
        if rt is None or rt.column(p["ref_column"]) is None:
            return CheckResult(
                check, "error", message=f"{p['ref_table']}.{p['ref_column']} not found"
            )
        rtq, rcq = q(p["ref_table"]), q(p["ref_column"])
        where = f"{cq} IS NOT NULL AND NOT EXISTS (SELECT 1 FROM {rtq} r WHERE r.{rcq} = {tq}.{cq})"
        n = con.execute(f"SELECT COUNT(*) FROM {tq} WHERE {where}").fetchone()[0]
        s = (
            _samples(
                con, f"SELECT DISTINCT {cq} FROM {tq} WHERE {where} ORDER BY 1 LIMIT 3", [], hide
            )
            if n
            else []
        )
        return result(
            n, f"{n} rows without a matching {p['ref_table']}.{p['ref_column']}" if n else "", s
        )

    if check.type == "row_count":
        lo, hi = p.get("min"), p.get("max")
        bad = (lo is not None and total < lo) or (hi is not None and total > hi)
        return result(
            1 if bad else 0,
            f"{total} rows, expected [{lo if lo is not None else '-inf'}, {hi if hi is not None else 'inf'}]",
            tot=1,
        )

    if check.type == "expression":
        expr = str(p["expression"])
        n = con.execute(
            f"SELECT COUNT(*) FROM {tq} WHERE NOT COALESCE(({expr}), FALSE)"
        ).fetchone()[0]
        return result(n, f"{n} rows violate: {expr}" if n else "")

    raise AssertionError(
        f"unhandled check type {check.type}"
    )  # unreachable: config validates types


def _touches_pii(check: Check, tables: dict[str, TableProfile]) -> bool:
    """True when the check reads a PII column. An ``expression`` can read any column of its table."""
    t = tables.get(check.table)
    if t is None:
        return False
    if check.type == "expression":
        return any(c.pii for c in t.columns)
    names = [(t, check.column)]
    ref = tables.get(str(check.params.get("ref_table")))
    if ref is not None:
        names.append((ref, check.params.get("ref_column")))
    return any(
        (c := tab.column(name)) is not None and c.pii for tab, name in names if name is not None
    )


def run_checks(
    con: duckdb.DuckDBPyConnection, cfg: Config, profiles: list[TableProfile]
) -> list[CheckResult]:
    tables = {t.name: t for t in profiles}
    results = []
    for check in cfg.checks:
        try:
            results.append(_run(con, check, tables, cfg.reference_date))
        except duckdb.Error as exc:
            # Engine errors can quote a data value ("could not convert 'jane@x.com'"): hide them for PII.
            message = (
                "check failed on PII data (details hidden)"
                if _touches_pii(check, tables)
                else str(exc).splitlines()[0][:200]
            )
            results.append(CheckResult(check, "error", message=message))
    return results


def score(results: list[CheckResult]) -> float | None:
    """Weighted pass rate in percent (error checks weigh 3, warn 1). ``None`` when nothing is checked."""
    total = sum(WEIGHT[r.check.severity] for r in results)
    if not total:
        return None
    passed = sum(WEIGHT[r.check.severity] for r in results if r.status == "pass")
    return round(100 * passed / total, 1)
