# Specification - data-catalog-quality

Status: implemented (v0.1.0). Each requirement below names the automated tests that verify it. Items marked
**not covered by a test** were checked by hand against the code or the demo run and are listed again in section 12.

## 1. Problem

A data team publishes tables that other people depend on, but three things usually go wrong:

* Nobody knows who owns a table or what a column means.
* Quality problems (duplicate keys, orphan foreign keys, a pipeline that silently stopped) are found by a
  downstream user, not by the pipeline.
* The documentation that is supposed to help is itself a risk: profiles and "failing examples" copy
  personal data (e-mails, phones, names) into a file that gets shared widely.

The goal is a small tool that reads one TOML file, profiles a dataset, runs **declarative checks**, and writes a
**self-contained HTML catalog** (owners, descriptions, lineage, per-table score, column profiles) plus a machine
readable result and a badge, with an **exit code** that can gate a pipeline, and with **PII kept out of every
output**.

## 2. Scope

In scope:

* One TOML configuration: source, reference date, catalog metadata, checks, lineage edges.
* Two source types: a folder of CSV files, or a DuckDB database file.
* Nine check types (section 4), each with a severity.
* Column profiling (type, null %, distinct count, min/max, top values) that never exposes values of PII columns.
* Outputs: `report.html`, `results.json`, `badge.svg`, an SVG lineage graph inside the report, CLI exit codes.
* A deterministic synthetic data generator ("Lumen Books") that injects a known, counted set of defects.

Out of scope (deliberate):

* Real data. The repo contains only synthetic data.
* Warehouse-scale tables: data is loaded into DuckDB (see [DESIGN.md](DESIGN.md), section 5 for the path forward).
* Engines other than DuckDB.
* Parsing SQL to infer lineage: lineage is **declared** in the config.
* Certifying privacy compliance: PII detection is a heuristic that reduces risk.
* History, trends, alerting, scheduling, authentication of the report. The integration points are described in the design.
* A replacement for dbt tests, Great Expectations or Soda.

## 3. Configuration file (TOML)

Paths are resolved relative to the configuration file. Example: [examples/lumen/dcq.toml](../examples/lumen/dcq.toml).

| Section | Field | Type | Required | Notes |
|---|---|---|---|---|
| (top level) | `title` | string | no | default `"Data catalog"` |
| `[source]` | `type` | `"csv_dir"` or `"duckdb"` | yes | anything else is rejected |
| `[source]` | `path` | string | yes | folder of `*.csv` or a `.duckdb` file |
| `[run]` | `reference_date` | `YYYY-MM-DD` | no | "today" for freshness; defaults to the local date, pin it for reproducible runs |
| `[[table]]` | `name` | identifier | yes | |
| `[[table]]` | `description`, `owner` | string | no | shown in the catalog; empty owner is displayed as "unassigned" |
| `[table.columns.<col>]` | `description` | string | no | |
| `[table.columns.<col>]` | `pii` | bool | no | default `false`; `true` hides all values of the column |
| `[[check]]` | `type` | one of the 9 types | yes | |
| `[[check]]` | `table`, `column`, ... | per type (section 4) | per type | |
| `[[check]]` | `severity` | `"error"` or `"warn"` | no | default `"error"` |
| `[[lineage]]` | `from`, `to` | identifier | yes | one edge per entry |

Validation happens **before any SQL is built** (`dcq.config.load`). The configuration is rejected with
`ConfigError` (a `ValueError`) when:

* the file is missing or is not valid TOML;
* `source.type` is not `csv_dir`/`duckdb`, or `source.path` is empty or not a string;
* `run.reference_date` is not an ISO date;
* any `table`, `column`, `ref_table`, `ref_column`, `lineage.from`, `lineage.to` or `table.name` does not match
  `^[A-Za-z_][A-Za-z0-9_]*$`;
* a check has an unknown type, a missing required field (an empty string or empty list counts as missing), or a
  severity other than `error`/`warn`;
* a `range` or `row_count` check gives neither `min` nor `max`; a `range` limit is not a number, date or string; a
  `row_count` limit is not a non-negative integer;
* `accepted_values.values` is not a list of strings or numbers; `regex.pattern` or `expression.expression` is not a string;
* `freshness.max_age_days` is not a non-negative integer (`true` is not accepted);
* a **key is not known** at its level (top level, `[source]`, `[run]`, `[[table]]`, a column, a check, a lineage
  edge). A check only accepts the keys of its own type, so `min` on a `not_null` is an error, and a misspelt
  `sevrity` fails instead of silently using the default;
* a section has the wrong shape (`[check]` instead of `[[check]]`, `[checks]` instead of `[[check]]`);
* a table is declared twice;
* a lineage edge points to itself or the lineage graph has a cycle.

Metadata for a table that does not exist in the source is still dropped without a warning (L-7).

## 4. Catalog of checks

Common behaviour: a check returns `pass`, `fail` or `error`, the number of `failing_rows`, the `total_rows` it was
measured against, a message and up to **3** sample values (ordered, distinct). A check on a missing table or column,
an invalid pattern, or a SQL error in the check returns `error` and the run continues. Samples of a PII column are
replaced by the single marker `(hidden: PII)`.

| Type | Required parameters | A row/check **fails** when | `failing_rows` / `total_rows` |
|---|---|---|---|
| `not_null` | `table`, `column` | the column is NULL | NULL count / table rows |
| `unique` | `table`, `column` | a value appears more than once; NULLs are ignored | surplus rows (`COUNT(col) - COUNT(DISTINCT col)`) / table rows; samples = duplicated values |
| `range` | `table`, `column`, `min` and/or `max` | a non-NULL value is `< min` or `> max` (bounds are cast to the column type, so numbers and dates work) | out-of-range rows / table rows |
| `regex` | `table`, `column`, `pattern` | a non-NULL value (cast to text) does **not** fully match the pattern | non-matching rows / table rows |
| `accepted_values` | `table`, `column`, `values` (non-empty list) | a non-NULL value (cast to text) is not in the list | rows outside the list / table rows |
| `freshness` | `table`, `column`, `max_age_days` | `reference_date - MAX(column)` in days is greater than the limit, or the table has no data | 1 / 1 (the check is one unit) |
| `relationships` | `table`, `column`, `ref_table`, `ref_column` | a non-NULL value has no matching row in the referenced column (anti-join); the referenced table and column must exist, otherwise `error` | orphan rows / table rows |
| `row_count` | `table`, `min` and/or `max` | the table row count is outside the inclusive bounds | 1 / 1 |
| `expression` | `table`, `expression` | the SQL predicate is not true for a row; **NULL counts as a violation** | violating rows / table rows; no samples |

Notes:

* All values from the configuration (bounds, pattern, accepted values) are passed as bound parameters. Only
  validated identifiers are interpolated, and they are double-quoted.
* The `regex` pattern is validated with Python `re` first and executed by DuckDB (RE2 syntax). A pattern accepted by
  Python but rejected by RE2 (for example a lookahead) becomes an `error` result, not a crash.
* The `expression` type runs arbitrary SQL from the configuration. See SR-9.

## 5. Severity and score

* `severity = "error"` has weight **3**; `severity = "warn"` has weight **1**.
* A check passes only with status `pass`. Both `fail` and `error` count as not passed.
* **Score** = `round(100 * passed_weight / total_weight, 1)`; `None` ("n/a") when there are no checks.
* **Table status** (colour of the lineage node and the pill on the table card): `none` (no checks), `fail` (any
  non-passing check with severity `error`), `warn` (non-passing checks, all of them `warn`), `pass`.
* **Badge colour**: green when the score is at least 90, amber at least 75, red below 75, grey for "n/a".

Worked example (demo): 14 `error` checks and 2 `warn` checks give a total weight of `14 * 3 + 2 * 1 = 44`; the
6 passing checks are all `error`, so the passed weight is 18 and the score is `18 / 44 = 40.9 %`.

## 6. Outputs

All three files are written to `--out` (default `report`).

| File | Content |
|---|---|
| `results.json` | `score`; `checks[]` with `table`, `column`, `type`, `severity`, `status`, `failing_rows`, `total_rows`, `message`; `tables[]` with `name`, `rows` and per-column `name`, `type`, `null_pct`, `distinct`, `pii` (`"declared"`, `"suspected"` or `null`). **No data values.** |
| `report.html` | One file, no external resources. Header with title and reference date; KPIs (score, tables, columns, checks failed, suspected undeclared PII); the lineage SVG; a search box (tables, columns, owners); one card per table with owner, row and column counts, check results, alerts and a collapsible column profile. |
| `badge.svg` | 150 x 20 badge "data quality: NN.N%" (or "n/a"). |

Lineage SVG (`dcq.lineage.render_svg`): nodes are placed in columns by **longest path from a source**, nodes in a column
are sorted by name, edges are Bezier curves with an arrowhead, and each node border is coloured by table status
(`pass` green, `warn` amber, `fail` red, `none` grey). Node names are HTML-escaped. A lineage node that is not a table
in the source is allowed and is drawn grey. With no edges the lineage section is omitted.

Column profile: type, null percentage, distinct count; for non-PII columns also min, max and, when there are at most
12 distinct values, the top 8 values with counts. For PII columns the profile shows "values hidden".

## 7. Interfaces and exit codes

```bash
dcq run --config PATH [--out DIR] [--fail-on {error,warn,none}]   # defaults: report, error
dcq sample [--out DIR] [--seed N]                                 # defaults: examples/lumen/data, 1
python -m dcq ...                                                  # same entry point
```

`dcq run` prints one line per non-passing check and a summary line
(`score: 40.9% | checks failed: 10/16 | report: ...`).

| Exit code | Meaning |
|---|---|
| `0` | Success: no check failed at the level selected by `--fail-on`. |
| `1` | Quality gate failed: with `--fail-on error` (default) a non-passing check with severity `error`; with `--fail-on warn` any non-passing check; `--fail-on none` never returns 1 for checks. |
| `2` | Invalid or unreadable configuration (`ConfigError`), a missing CSV directory, a missing or unreadable DuckDB file, or a CSV that DuckDB cannot read (`error: ...` on stderr, one line). Command-line usage errors also exit 2 (argparse). |

A check in status `error` (broken check) is a non-passing check, so it fails the gate like a `fail` of the same severity.
An unexpected Python exception would still exit with 1, which is indistinguishable from "quality gate failed"; the cases
found so far (bad limit types, missing DuckDB file) are now handled and tested (section 12, L-5).

## 8. Functional requirements

| ID | Requirement | Verified by |
|---|---|---|
| FR-1 | A valid config loads; severity defaults to `error`; lineage edges are parsed; the data path is resolved relative to the config file. | `test_valid_config` |
| FR-2 | Invalid configs are rejected before any SQL runs: unknown check type, missing field, bad severity, `range` without bounds, non-list `values`, negative `max_age_days`, self-loop and cycle in the lineage. | `test_invalid_configs_are_rejected` (8 cases) |
| FR-2b | Strict validation: unknown keys (typos, a key of another check type), wrong value types (`row_count` limit, `range` limit, `pattern`, `expression`, `values`, boolean `max_age_days`), wrong section shape, a table declared twice. Valid bounds (dates, floats) are still accepted. | `test_strict_validation_rejects_typos_and_wrong_types` (16 cases), `test_unknown_source_and_run_keys_are_rejected`, `test_valid_bounds_are_accepted` |
| FR-3 | A bad `source.type`, a non-date `reference_date`, a missing file and malformed TOML raise `ConfigError`, which is a `ValueError`. | `test_bad_source_and_date`, `test_missing_and_malformed_file`, `test_config_error_type` |
| FR-4 | `not_null` counts NULLs and passes on a clean column. | `test_not_null`, `test_not_null_passes_on_clean_column` |
| FR-5 | `unique` counts surplus rows, ignores NULLs and reports the duplicated value as a sample. | `test_unique_counts_surplus_and_ignores_nulls` |
| FR-6 | `range` works for numbers and for dates, and passes when the bounds are wide enough (negative control). | `test_range_numeric_and_negative_control`, `test_range_on_dates` |
| FR-7 | `regex` requires a full match. | `test_regex` |
| FR-8 | `accepted_values` flags values outside the list. | `test_accepted_values` |
| FR-9 | `relationships` is an anti-join; a NULL foreign key is not an orphan. | `test_relationships_anti_join` |
| FR-10 | `freshness` passes or fails against the limit; an empty table fails. | `test_freshness_pass_and_fail`, `test_freshness_on_empty_table_fails` |
| FR-11 | `row_count` honours `min` and `max` bounds. | `test_row_count` |
| FR-12 | `expression` counts rows where the predicate is false **or NULL**. | `test_expression_treats_null_as_violation` |
| FR-13 | A broken check becomes `error` instead of aborting the run: invalid regex, missing table or column, missing referenced column, SQL error in an expression. | `test_invalid_regex_is_an_error_not_a_crash`, `test_missing_table_column_are_errors`, `test_sql_error_in_expression_is_contained` |
| FR-14 | The score is the weighted pass rate (and `None` with no checks); table status and badge colours follow section 5. | `test_score_is_weighted`, `test_table_status_and_badge` |
| FR-15 | `dcq run` writes `report.html`, `results.json` and `badge.svg`; the JSON has the score and all checks. | `test_cli_exit_codes_and_outputs` |
| FR-16 | Exit codes: 1 on an `error`-severity failure, 0 with `--fail-on none`, 2 for a missing config, a missing DuckDB file or a bad config value (no traceback); a `warn`-only failure passes by default and fails with `--fail-on warn`. | `test_cli_exit_codes_and_outputs`, `test_cli_warn_only_failure_depends_on_fail_on`, `test_cli_missing_duckdb_file_exits_2_without_traceback`, `test_cli_bad_config_value_exits_2` |
| FR-17 | The lineage layout puts each node one layer after its deepest predecessor; the SVG has one box per node and one arrow per edge, colours nodes by status, and is empty with no edges. | `test_lineage_layers_and_svg` |
| FR-18 | The HTML contains the lineage graph, the search box and the table cards. | `test_html_is_self_contained_and_escaped` |
| FR-19 | CSV files whose names are not valid identifiers are skipped and reported; a missing data directory raises `FileNotFoundError`. | `test_unsafe_csv_name_is_skipped`, `test_missing_data_dir` |
| FR-20 | `dcq sample` writes the synthetic CSVs and prints the injected defect counts. | `test_cli_sample` |
| FR-21 | Tables with no checks are flagged "This table has no quality checks." and suspected undeclared PII is flagged in the card and the KPIs. | **not covered by a test** (present in the demo report: `customer_value`, and `phone` in `customers`) |
| FR-22 | A DuckDB file can be used as a source and is opened read-only (a `DROP TABLE` on the connection fails: negative control). | `test_duckdb_source_type_is_opened_read_only` |

## 9. Security and privacy requirements

| ID | Requirement | Verified by |
|---|---|---|
| SR-1 | Identifiers from the config are validated against a whitelist before being quoted; injection attempts (`a"; DROP TABLE x; --`, spaces, a leading digit, a dot, empty, a hyphen) are rejected. | `test_identifier_injection_is_rejected` (6 cases) |
| SR-2 | Failing samples of a PII column are never shown. | `test_pii_samples_are_hidden` |
| SR-3 | Values of declared PII columns (e-mails, first names) never appear in `report.html` or `results.json`, and their profile has no min/max/top values. | `test_pii_values_never_reach_outputs` |
| SR-4 | An undeclared column whose **name** looks like PII (`phone`) is flagged "suspected", its values are hidden, and a non-PII column keeps its profile (negative control). | `test_undeclared_phone_is_flagged_and_hidden` |
| SR-5 | An undeclared column whose **values** look like e-mails or international phones (at least 30 % of up to 200 non-null values, minimum 5 values) is also treated as PII; fewer than 5 values, or ordinary words, are not. | `test_pii_is_suspected_from_values_not_only_from_names` (e-mails, phones, words as negative control, too few values) |
| SR-6 | The HTML is self-contained: a CSP with `default-src 'none'`, and no `src=`/`href=` pointing to `http(s)://`. | `test_html_is_self_contained_and_escaped` |
| SR-7 | Every string from the config or the data is HTML-escaped: `<script>` in a description, an `<img onerror>` in an owner and `<b>` in an expression are rendered as text; lineage node names are escaped too. | `test_html_escapes_hostile_metadata`, `test_lineage_layers_and_svg` |
| SR-8 | For CSV sources, external access is disabled and the configuration is locked after loading, so an `expression` cannot read another file (`read_csv_auto`); the check ends as `error`. | `test_checks_cannot_read_other_files` |
| SR-9 | For a `duckdb` source the file is opened read-only, but external access is **not** disabled; `expression` is treated as trusted code written by the config author. | **not covered by a test**; documented limitation (section 12, L-3) |
| SR-10 | The `freshness` message of a PII column shows the age but not the date; an engine error on a check that reads PII data (a PII column, a PII reference column, or any `expression` on a table with a PII column) is replaced by a generic message, so a conversion error cannot quote a value. Other tables keep the engine message (negative control). | `test_freshness_message_hides_the_date_of_a_pii_column`, `test_engine_error_on_pii_data_does_not_quote_the_value` |

## 10. Quality requirements (demo with injected defects)

The generator injects exactly these defects (seed 1) and returns the count of each, so the tests can compare
"what was injected" with "what the checks found".

| ID | Requirement | Verified by |
|---|---|---|
| QR-1 | The failing checks on the demo data are **exactly** the 10 expected checks with exactly the injected counts: no missed defect and no false alarm among the other 6 checks. | `test_checks_find_exactly_the_injected_defects` |
| QR-2 | The demo score is 40.9 % with 16 checks. | `test_score_is_weighted`, `test_cli_exit_codes_and_outputs` |
| QR-3 | The generator is deterministic: same seed, identical CSV bytes. | `test_generator_is_deterministic` |
| QR-4 | Negative controls exist at check level (a clean column passes; wide bounds pass) and at profile level (a non-PII column keeps its min/max/top values). | `test_not_null_passes_on_clean_column`, `test_range_numeric_and_negative_control`, `test_undeclared_phone_is_flagged_and_hidden` |

## 11. Measured results

Measured on 2026-12-08 on the committed code, with the demo run from a temporary folder (the repo outputs were not touched).

**Test suite:** `python -m pytest -q` -> **73 passed**. `ruff check .` -> **All checks passed!**
(19 tests in `test_checks.py`, 35 in `test_config.py` including parametrized cases, 19 in `test_end_to_end.py`.)

**Demo:** `dcq sample` then `dcq run --config dcq.toml` (reference date 2025-04-01):

* Generated files (rows): `customers.csv` 204 (200 + 4 duplicated ids), `products.csv` 50, `orders.csv` 1,500,
  `daily_sales.csv` 360, `customer_value.csv` 209.
* Result: `score: 40.9% | checks failed: 10/16`; exit code **1**. With `--fail-on none` the exit code is 0; with
  `--fail-on warn` it is 1; with a missing config it is 2 (all four runs measured).
* Report: 5 tables, 26 columns, 1 suspected undeclared PII column (`phone`), no external resource, `results.json` and
  `badge.svg` written next to `report.html` (the badge reads 40.9 % in red).

| Defect injected | Check (severity) | Found / injected | Measured message |
|---|---|---|---|
| duplicated customer ids | `unique` on `customers.customer_id` (error) | 4 / 4 | 4 duplicate rows |
| NULL e-mails | `not_null` on `customers.email` (warn) | 7 / 7 | 7 null values |
| malformed e-mails | `regex` on `customers.email` (error) | 5 / 5 | 5 values do not match the pattern |
| invalid country codes | `accepted_values` on `customers.country` (error) | 3 / 3 | 3 values outside the accepted list |
| signup dates in the future | `range` on `customers.signup_date` (error) | 2 / 2 | 2 values outside [-inf, 2025-04-01] |
| negative prices | `range` on `products.list_price` (error) | 2 / 2 | 2 values outside [0, inf] |
| orders for unknown customers | `relationships` on `orders.customer_id` (error) | 9 / 9 | 9 rows without a matching customers.customer_id |
| zero or negative quantity | `range` on `orders.qty` (error) | 6 / 6 | 6 values outside [1, inf] |
| revenue != qty x price | `expression` on `orders` (warn) | 5 / 5 | 5 rows violate: ABS(revenue - qty * unit_price) < 0.005 |
| stale `daily_sales` | `freshness` on `daily_sales.ds` (error) | 1 / 1 | latest 2025-03-20, 12 days old (limit 3) |

Checks that passed (the 6 with no injected defect): `unique` on `products.product_id` and `orders.order_id`,
`relationships` on `orders.product_id`, `accepted_values` on `orders.status`, `freshness` on `orders.order_date`
(latest 2025-03-31, 1 day old) and `row_count` on `daily_sales` (360 rows).

Also measured: the demo report flags `customer_value` as having no checks, and PII columns in `customers`
(`first_name`, `last_name`, `email` declared; `phone` suspected) have no values in the output.

## 12. Non-functional requirements and known limitations

Non-functional:

* **Dependencies:** one runtime dependency (`duckdb>=1.0`); Python 3.11 or newer (`tomllib`); `pytest` and `ruff` for development.
* **Reproducibility:** fixed seeds and a pinned `reference_date`; no network access at any point.
* **CI:** `ruff check` and `pytest` on Python 3.11 and 3.12, then a step that runs the demo and **expects** exit code 1.

Known limitations (stated honestly):

* **L-1 PII detection is heuristic.** It matches a list of column-name fragments and, for values, e-mail-shaped text
  or phone numbers that start with `+`. National-format phones, free-text names under a neutral column name, and
  identifiers such as tax ids will not be detected unless the column is declared `pii = true`. It reduces risk; it
  does not certify compliance.
* **L-2 PII text is hidden only where the tool knows it.** For a PII column, `freshness` shows the age but not the
  date, samples are replaced by `(hidden: PII)` and engine errors are generic (SR-10). Messages of other checks contain
  counts and configuration values only. The protection depends on the column being declared or detected (L-1): the
  engine error of a check on an undetected PII column can still quote a value.
* **L-3 `expression` is trusted code.** For a `duckdb` source the file is opened read-only but external access is not
  disabled, so an expression can read other files the process can read. Treat the config like source code.
* **L-4 DuckDB only, data loaded locally.** CSV files are loaded fully into memory; there is no sampling, partitioning or
  push-down to a warehouse. Type inference by `read_csv_auto` decides column types and was not tuned or tested for
  hard cases (for example identifiers with leading zeros).
* **L-5 Containment of broken checks is good, not total.** The run survives DuckDB errors and the config is validated
  strictly, so a `row_count` bound that is not a number or a missing DuckDB file now exit with code 2 and one line
  (both tested; both used to end in a traceback). Any other unexpected Python exception would still exit with 1,
  which is indistinguishable from "quality gate failed".
* **L-6 Lineage is declared, not inferred.** It can drift from reality; nodes are not checked against the tables, and
  there is no column-level lineage.
* **L-7 Some leniency remains in the config.** Metadata for a table that does not exist in the source is dropped without
  a warning, and a column named in a check is only looked up at run time (a typo becomes a check in status `error`).
  Unknown keys and duplicate tables are rejected (FR-2b).
* **L-8 The score is a summary, not a measure of data quality.** It counts checks, not rows, with fixed weights 3 and 1.
  A table with one failing row and a table with a million failing rows score the same for one check.
* **L-9 CSP allows inline script and style.** The report is a single file, so `style-src` and `script-src` allow
  `'unsafe-inline'`. Escaping is the main XSS defence; the CSP blocks network loads (scripts, styles, images other than
  `data:`, fetch/XHR) but does not restrict navigation or form submission.
* **L-10 Narrow type of demo.** The demo proves the 9 check types find injected defects in a small, clean synthetic
  schema; it says nothing about performance or accuracy on real data.
