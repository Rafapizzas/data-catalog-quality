# Design - data-catalog-quality

## 1. Pipeline

```mermaid
flowchart LR
    CFG[dcq.toml<br/>metadata, checks, lineage] --> V[config.load<br/>validate before any SQL]
    SRC[(CSV folder<br/>or DuckDB file)] --> O[introspect.open_source<br/>CSV: in-memory + sandbox]
    V --> O
    O --> P[introspect.profile<br/>PII-safe column profiles]
    P --> C[checks.run_checks<br/>parameterised SQL]
    V --> C
    C --> S[checks.score<br/>weights 3 / 1]
    C --> J[results.json]
    C --> H[report.render_html<br/>CSP + escaping]
    V -->|lineage edges| L[lineage.render_svg<br/>longest-path layers]
    L --> H
    S --> B[badge.svg]
    S --> H
    C --> X{cli gate<br/>--fail-on}
    X -->|0 / 1| EXIT[exit code]
    V -->|ConfigError| E2[exit 2]
```

| Stage | Module | Input -> output |
|---|---|---|
| Validate | `config.py` | TOML file -> `Config` (frozen dataclasses) or `ConfigError` |
| Open | `introspect.open_source` | `Config` -> DuckDB connection + skipped file names |
| Profile | `introspect.profile` | connection + config -> `TableProfile` / `ColumnProfile` (PII-aware) |
| Check | `checks.py` | one `Check` -> `CheckResult` (`pass`/`fail`/`error`, counts, samples); `score()` |
| Lineage | `lineage.py` | edge list -> layers -> SVG string |
| Report | `report.py` | profiles + results -> HTML, `results.json`, badge SVG |
| Sample data | `sample.py` | seed -> five CSV files + dictionary of injected defect counts |
| CLI | `cli.py` / `__main__.py` | `dcq run`, `dcq sample`, exit codes |

## 2. Decisions

Each decision lists the alternative that was rejected and why.

| # | Decision | Alternative rejected | Reason |
|---|---|---|---|
| D1 | Checks are **declarative** (nine types in TOML) | Checks written as Python functions or a plugin API | The set of types is small and each maps to one parameterised SQL statement. A config can be reviewed in a pull request, validated up front and edited without touching code. The cost is expressiveness; `expression` is the escape hatch. |
| D2 | Validate the whole config first; identifiers must match `^[A-Za-z_][A-Za-z0-9_]*$` and are then double-quoted; values are bound parameters | Escape or quote arbitrary identifiers | A whitelist is easy to reason about and test (6 hostile identifiers in a test). Quoting rules for arbitrary names are easy to get wrong. Unusual names are rejected rather than supported. |
| D3 | A check returns **counts** of failing rows plus up to 3 samples | A boolean per check | Counts let a person judge severity ("4 duplicates" vs "40,000") and let tests assert exact numbers against the injected defects. |
| D4 | A broken check becomes a result with status `error` | Fail fast with an exception | One typo in one check should not hide the other 15 results. It still fails the gate, because `error` is not `pass`. Containment covers DuckDB errors and explicit pre-checks only (see limitation L-5 in the specification). |
| D5 | **Fail-safe PII**: a column is hidden when declared *or* suspected (name pattern, or value pattern on up to 200 values) | Hide only what the author declared | A false positive costs a hidden min/max; a false negative leaks personal data into a widely shared file. Suspected columns are reported as "not declared", so the owner can fix the config. The heuristic is simple on purpose and is documented as incomplete. |
| D6 | The report is **one self-contained HTML file** with a CSP (`default-src 'none'`) and all strings escaped | A static site with external scripts/fonts, or a server-rendered app | Something that can be e-mailed, attached to a CI run or opened offline, with nothing to host. The price is inline script and style, so `'unsafe-inline'` is needed and escaping becomes the primary XSS defence; the CSP is a second layer against network loads. |
| D7 | **Lineage is declared** in the config (edges between names), validated for self-loops and cycles | Infer lineage by parsing SQL, dbt manifests or query logs | In the demo the derived tables arrive as files, so there is no SQL to parse. Parsing is dialect-dependent and fragile; declared edges are explicit and reviewable. The price is drift between the declaration and reality (limitation L-6). |
| D8 | **Layered layout** (longest path from a source) rendered to SVG in a few lines of code | A graph library or an external renderer | No dependency and a deterministic picture. Good enough for tens of nodes; not designed for hundreds. |
| D9 | One engine: **DuckDB**, for CSV folders and `.duckdb` files | pandas, or a multi-engine abstraction (SQLAlchemy) | The checks are SQL, so one engine with `regexp_full_match`, `CAST` and `information_schema` is enough, and a single dependency. It makes the tool a reference, not a warehouse product. |
| D10 | For CSV sources, after loading, `enable_external_access=false` and `lock_configuration=true` | Filter or blocklist dangerous SQL in `expression` | Removing the capability is sturdier than guessing which strings are dangerous. Not applied to `.duckdb` sources, whose file is opened read-only (limitation L-3). |
| D11 | **Weighted score**: error 3, warn 1; badge green >= 90, amber >= 75, red below | Plain pass rate, or a score based on failing rows | Simple to explain and compute by hand (18 / 44 in the demo). The weights are a convention, not a measure, and the score ignores how many rows fail (limitation L-8). |
| D12 | A **synthetic generator that injects counted defects** and returns the counts | Hand-written fixtures, or a public real dataset | It gives an exact oracle: tests assert that the checks find *exactly* those defects, including that the other six checks pass. It also removes any personal-data risk. |
| D13 | The gate is the **exit code** (`--fail-on error|warn|none`) | A separate "gate" command or only a report | One command works locally and in CI. `warn` severities allow non-blocking findings. |
| D14 | `results.json` has no data values, only counts, types and PII flags | Include samples for debugging | The JSON is meant to be stored and sent to other systems; keeping values out removes a leak path. Samples exist only in the HTML, and never for PII columns. |

## 3. Score and status

```
weight(check)  = 3 if severity == "error" else 1
score          = round(100 * sum(weight of checks with status "pass") / sum(weight of all checks), 1)
table_status   = none  (no checks)
               | fail  (any non-pass check with severity "error")
               | warn  (any other non-pass check)
               | pass
```

Both `fail` and `error` are "not pass". With no checks the score is `None` and the badge is grey ("n/a").

## 4. PII handling

A column is **declared** when `pii = true` in the config. Otherwise it is **suspected** when either:

* its name contains one of: e-mail, phone, mobile, iban, ssn, passport, first/last/full name, birth, address; or
* among up to 200 non-null values (at least 5), 30 % or more look like an e-mail or like a phone number starting with `+`.

For declared or suspected columns the profile has no min, max or top values, the check samples are replaced with
`(hidden: PII)`, and the report says "values hidden". Suspected columns that were not declared are counted in the KPIs
and in a warning on the table card. Known holes (documented in the specification): national-format phones, names under
neutral column names, tax ids, the freshness message, and DuckDB error text copied into `error` results.

## 5. Path to production

This section is conceptual; none of it is implemented.

1. **CI gate.** The repo CI already runs the demo and expects exit 1. In a real pipeline the same command runs after the
   load job, uploads `report.html` and `results.json` as artifacts, and blocks promotion on exit 1. Start with
   `--fail-on error` and move individual checks from `warn` to `error` as they prove stable.
2. **Scheduling.** Run on a schedule (an orchestrator task or a cron job) after each load. A pinned `reference_date`
   is for demos; production runs use the default (today).
3. **Other engines.** Because the checks are SQL, the natural step is to push them down to the warehouse instead of
   loading data: an engine adapter that supplies the quoting, `CAST`, regex function and `information_schema` queries,
   and aggregate-only queries (counts, min/max) so no rows leave the warehouse. Sampling for large tables.
4. **History and trends.** Store `results.json` per run and compare: score over time, new failures, a failure count
   that jumps. A single run cannot tell a one-off from a trend.
5. **Alerts.** Route `error`-severity failures to a channel with the table owner (already in the config) as the
   recipient; send `warn` to a digest.
6. **Catalog integration.** Publish owners, descriptions and PII flags to a metadata catalog, or read them from it
   instead of repeating them in TOML. Take the PII classification from governed tags, with the name/value
   heuristic as a safety net.
7. **Lineage.** Replace the declared edges with edges extracted from the orchestrator or from the SQL of the models,
   keeping the config only for overrides; add column-level lineage if needed.
8. **Access and configuration hygiene.** The report exposes table names, owners and counts, so host it behind
   authentication. Review config changes like code (they can contain SQL via `expression`), and run the tool under a
   least-privilege read-only account.
9. **Calibration.** Choose weights, `max_age_days` and thresholds with the data owners, not from the demo.

## 6. Testing strategy

* **Per-check unit tests** on a tiny in-memory table with known answers (`test_checks.py`), including negative
  controls and NULL semantics.
* **Config rejection tests**, parametrized: eight invalid shapes and six hostile identifiers (`test_config.py`).
* **Oracle test**: the generator injects counted defects; the checks must find exactly those numbers and nothing else
  (`test_checks_find_exactly_the_injected_defects`).
* **Security regression tests**: SQL-injection identifiers, PII leak scan of the HTML and JSON, XSS strings in
  metadata, CSP and "no external reference" assertion, an attempt to read another file from an `expression`.
* **CLI tests**: exit codes for `error`, `warn`, `none` and a missing config; the three output files.
* **CI**: `ruff check`, `pytest` on Python 3.11 and 3.12, and the demo run that must exit with 1.
* **Gaps**: no test for a `duckdb` source, for the value-based PII heuristic, for the `freshness` message on a PII column,
  or for non-DuckDB exceptions inside a check; no coverage measurement was run; no performance tests.

## 7. Risks

| Risk | Effect | Mitigation / status |
|---|---|---|
| PII heuristic misses a column | Personal data appears in the HTML (samples, min/max, top values) | Fail-safe by name and value; declare `pii = true` for anything sensitive; review the "suspected" list. Not a guarantee. |
| Config treated as data but is code | `expression` runs arbitrary SQL; for `.duckdb` sources external reads are possible | CSV sources are sandboxed; for others, review config changes and use read-only credentials. |
| A broken check aborts the run | No report and an ambiguous exit code 1 | Most cases are contained; two reproduced exceptions remain (non-numeric `row_count` bound, missing DuckDB file). |
| Score read as a quality verdict | False confidence or alarm | Show per-check counts next to the score; treat the score as a summary. |
| Declared lineage drifts | The graph is wrong without anyone noticing | Move to extracted lineage (section 5, item 7). |
| Type inference on CSV differs from the real schema | Range or freshness checks behave differently from production | Use the real database as a source; not measured here. |
| Config leniency that remains (metadata for a table missing in the source, a column typo in a check) | The typo is found at run time as a check in status `error`, not at load time | Cross-check the config against the source schema before running. Unknown keys and duplicates are already rejected. |
| Report shared more widely than intended | Table names and owners disclosed | Host behind authentication; contains no data values for PII columns, but it does for other columns. |
