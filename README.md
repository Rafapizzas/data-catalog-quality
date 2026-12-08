# data-catalog-quality

[![ci](../../actions/workflows/ci.yml/badge.svg)](../../actions/workflows/ci.yml)

Profile a dataset, run **declarative data-quality checks** from a TOML file, and publish a
**self-contained HTML catalog**: lineage graph, per-table quality score, column profiles and a badge.
Built to show the habits that make a data catalog trustworthy: owners, descriptions, checks that gate a
pipeline, and **PII that never leaks into the documentation**.

**Documentation:** [Specification](docs/SPECIFICATION.md) · [Design](docs/DESIGN.md).

> All data is synthetic ("Lumen Books", a fictional online bookstore). The sample generator injects a
> **known, counted** set of defects, so the tests prove the checks find exactly those: no misses, no false alarms.

**[Open the sample report](docs/sample_report.html)** (download and open locally: GitHub shows HTML as text).

```mermaid
flowchart LR
    CFG[dcq.toml<br/>metadata + checks + lineage] --> V[validate config<br/>identifiers, types, cycles]
    SRC[(CSV folder<br/>or DuckDB file)] --> P[profile<br/>PII-safe]
    V --> C[run checks<br/>parameterised SQL]
    P --> C
    C --> R[report.html<br/>results.json<br/>badge.svg]
    C --> G{quality gate<br/>exit code}
```

## Quick start

```bash
pip install -e ".[dev]"
dcq sample --out examples/lumen/data          # synthetic CSVs with injected defects
dcq run --config examples/lumen/dcq.toml --out report
# score: 40.9% | checks failed: 10/16 | report: report/report.html
```

`dcq run` exits with **1** when an `error`-severity check fails (`--fail-on warn` also fails on warnings,
`--fail-on none` never fails), **2** for an invalid config. Use it as a CI gate.

## Checks

| type | what it verifies | key parameters |
|---|---|---|
| `not_null` | no NULLs | |
| `unique` | no duplicates (NULLs ignored) | |
| `range` | values within bounds (numbers and dates) | `min`, `max` |
| `regex` | full-match of a pattern | `pattern` |
| `accepted_values` | value is in a list | `values` |
| `freshness` | newest value is recent | `max_age_days` (vs `run.reference_date`) |
| `relationships` | no orphan foreign keys (anti-join) | `ref_table`, `ref_column` |
| `row_count` | table size within bounds | `min`, `max` |
| `expression` | any row-level SQL predicate | `expression` |

Each check has a `severity` (`error` weighs 3, `warn` weighs 1). The quality score is the weighted pass rate.

## What the demo finds (measured, seed 1)

| defect injected | check | found |
|---|---|---|
| duplicated customer ids | `unique` | 4 / 4 |
| NULL emails | `not_null` (warn) | 7 / 7 |
| malformed emails | `regex` | 5 / 5 |
| invalid country codes | `accepted_values` | 3 / 3 |
| signup dates in the future | `range` | 2 / 2 |
| negative prices | `range` | 2 / 2 |
| orders for unknown customers | `relationships` | 9 / 9 |
| zero or negative quantity | `range` | 6 / 6 |
| revenue != qty x price | `expression` (warn) | 5 / 5 |
| stale `daily_sales` (pipeline stopped) | `freshness` | 1 / 1 |

Also shown: `customer_value` has **no checks** (flagged in the report) and the undeclared `phone` column is
**suspected PII**.

## Safety properties (each one has a test)

- **No SQL injection through config**: every identifier is validated against `^[A-Za-z_][A-Za-z0-9_]*$`
  before it is quoted; all values are bound as parameters.
- **PII never reaches the outputs**: columns declared `pii = true` *or* detected by name/value heuristics
  (email, phone, names, IBAN...) have no min/max, top values or failing samples, in HTML or JSON.
  Detection fails safe: suspected PII is hidden and reported as "not declared". The `freshness` date and
  the engine's error text are hidden too when a check reads PII.
- **Strict configuration**: unknown keys, wrong types, a table declared twice or a section of the wrong shape
  are rejected with exit code 2 and one line, before any SQL is built. A missing DuckDB file also exits 2.
- **Self-contained and XSS-safe HTML**: a CSP that blocks every network load (`default-src 'none'`), no external
  resources, every string escaped (a test feeds `<script>` in metadata). The CSP still allows inline script and
  style because the report is a single file, so escaping is the main defence.
- **Checks cannot read other files**: for CSV sources the in-memory DuckDB runs with external access off
  and a locked configuration (a test tries `read_csv_auto` on another file inside an `expression`).
- A broken check (missing column, bad regex, SQL error) becomes `ERROR` in the report; it never aborts the run.

## Honest limits

- Not a replacement for dbt tests, Great Expectations or Soda. It is a small, readable reference for the
  ideas: catalog metadata, declarative checks, lineage, PII-safe profiling.
- Data is loaded into DuckDB: fine for files and extracts, not for warehouse-scale tables.
- PII detection is heuristic (name and value patterns). It reduces risk; it does not certify compliance.
- `expression` runs SQL from the config, so treat the config as trusted code. For a `duckdb` source the
  file is opened read-only, but external access is not disabled.
- Lineage is declared in the config, not parsed from SQL.

## Layout

```text
src/dcq/        config.py  introspect.py  checks.py  lineage.py  report.py  sample.py  cli.py
examples/lumen/ dcq.toml + generated synthetic CSVs
tests/          73 tests (ruff clean)
```

---

## Resumen en español

Herramienta para **perfilar datos, ejecutar validaciones de calidad declarativas (TOML) y publicar un
catálogo HTML autocontenido** con linaje, puntuación de calidad por tabla, perfil de columnas y badge.
Los datos son sintéticos (librería ficticia "Lumen Books") y el generador inyecta **defectos contados**:
las pruebas demuestran que las validaciones encuentran exactamente esos defectos (10 de 10, sin falsos
positivos).

Puntos clave: identificadores validados (sin inyección SQL), configuración estricta (claves desconocidas o tipos
incorrectos fallan con código 2), **PII nunca aparece en los informes** (declarada o sospechada), HTML sin
recursos externos (la CSP bloquea toda carga de red, pero permite script y estilo en línea), y código de salida
para usarlo como *quality
gate* en CI. Límites: no sustituye a dbt/Great Expectations/Soda; la detección de PII es heurística; el
linaje se declara, no se infiere.
