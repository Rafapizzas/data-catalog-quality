from __future__ import annotations

SQL = """
CREATE TABLE users(id INTEGER, email VARCHAR, country VARCHAR, age INTEGER, seen DATE);
INSERT INTO users VALUES
 (1,'a@x.com','ES',20,DATE '2025-03-31'),
 (2,'b@x.com','IE',30,DATE '2025-03-30'),
 (2,'not-an-email','XX',-5,DATE '2025-03-29'),
 (NULL,NULL,'ES',200,DATE '2025-03-28'),
 (NULL,'c@x.com',NULL,NULL,NULL);
CREATE TABLE orders(oid INTEGER, user_id INTEGER);
INSERT INTO orders VALUES (1,1),(2,2),(3,99),(4,NULL);
"""


def one(make, check: str, sql: str = SQL):
    body = f"[[check]]\n{check}\n"
    _, results, _ = make(body, sql)
    assert len(results) == 1
    return results[0]


def test_not_null(make):
    r = one(make, 'type="not_null"\ntable="users"\ncolumn="id"')
    assert (r.status, r.failing_rows, r.total_rows) == ("fail", 2, 5)


def test_not_null_passes_on_clean_column(make):
    assert one(make, 'type="not_null"\ntable="orders"\ncolumn="oid"').status == "pass"


def test_unique_counts_surplus_and_ignores_nulls(make):
    r = one(make, 'type="unique"\ntable="users"\ncolumn="id"')
    assert r.failing_rows == 1  # id 2 appears twice; the two NULLs are not duplicates
    assert r.samples == ["2"]


def test_range_numeric_and_negative_control(make):
    r = one(make, 'type="range"\ntable="users"\ncolumn="age"\nmin=0\nmax=120')
    assert r.failing_rows == 2 and r.samples == ["-5", "200"]
    assert one(make, 'type="range"\ntable="users"\ncolumn="age"\nmin=-10\nmax=500').status == "pass"


def test_range_on_dates(make):
    r = one(make, 'type="range"\ntable="users"\ncolumn="seen"\nmax="2025-03-29"')
    assert r.failing_rows == 2


def test_regex(make):
    r = one(make, 'type="regex"\ntable="users"\ncolumn="country"\npattern="ES|IE"')
    assert r.failing_rows == 1 and r.samples == ["XX"]


def test_invalid_regex_is_an_error_not_a_crash(make):
    r = one(make, 'type="regex"\ntable="users"\ncolumn="email"\npattern="("')
    assert r.status == "error"


def test_accepted_values(make):
    r = one(make, 'type="accepted_values"\ntable="users"\ncolumn="country"\nvalues=["ES","IE"]')
    assert r.failing_rows == 1 and r.samples == ["XX"]


def test_relationships_anti_join(make):
    r = one(
        make,
        'type="relationships"\ntable="orders"\ncolumn="user_id"\nref_table="users"\nref_column="id"',
    )
    assert r.failing_rows == 1 and r.samples == ["99"]  # NULL user_id is not an orphan


def test_freshness_pass_and_fail(make):
    ok = one(make, 'type="freshness"\ntable="users"\ncolumn="seen"\nmax_age_days=1')
    assert ok.status == "pass"
    stale = one(make, 'type="freshness"\ntable="users"\ncolumn="seen"\nmax_age_days=0')
    assert stale.status == "fail" and "1 days old" in stale.message


def test_freshness_on_empty_table_fails(make):
    r = one(
        make, 'type="freshness"\ntable="e"\ncolumn="d"\nmax_age_days=1', "CREATE TABLE e(d DATE);"
    )
    assert r.status == "fail"


def test_row_count(make):
    assert one(make, 'type="row_count"\ntable="users"\nmin=5').status == "pass"
    assert one(make, 'type="row_count"\ntable="users"\nmin=6').status == "fail"
    assert one(make, 'type="row_count"\ntable="users"\nmax=4').status == "fail"


def test_expression_treats_null_as_violation(make):
    r = one(make, 'type="expression"\ntable="users"\nexpression="age >= 0"')
    assert r.failing_rows == 2  # -5 is negative, NULL is unknown; 200 satisfies the expression


def test_missing_table_column_are_errors(make):
    assert one(make, 'type="not_null"\ntable="ghost"\ncolumn="id"').status == "error"
    assert one(make, 'type="not_null"\ntable="users"\ncolumn="ghost"').status == "error"
    assert (
        one(
            make,
            'type="relationships"\ntable="orders"\ncolumn="user_id"\nref_table="users"\nref_column="ghost"',
        ).status
        == "error"
    )


def test_sql_error_in_expression_is_contained(make):
    r = one(make, 'type="expression"\ntable="users"\nexpression="nonexistent_col > 1"')
    assert r.status == "error"


def test_pii_samples_are_hidden(make):
    body = '[[table]]\nname="users"\n[table.columns.email]\npii=true\n[[check]]\ntype="regex"\ntable="users"\ncolumn="email"\npattern=".+@.+"\n'
    _, results, _ = make(body, SQL)
    assert results[0].failing_rows == 1
    assert results[0].samples == ["(hidden: PII)"]
    assert "not-an-email" not in str(results[0].samples)


def _freshness_message(make, pii: bool) -> str:
    meta = '[[table]]\nname="users"\n[table.columns.seen]\npii=true\n' if pii else ""
    body = meta + '[[check]]\ntype="freshness"\ntable="users"\ncolumn="seen"\nmax_age_days=0\n'
    _, results, _ = make(body, SQL)
    assert results[0].status == "fail"
    return results[0].message


def test_freshness_message_hides_the_date_of_a_pii_column(make):
    assert "2025-03-31" not in _freshness_message(make, pii=True)
    assert "1 days old" in _freshness_message(make, pii=True)  # the age is still useful
    assert "2025-03-31" in _freshness_message(make, pii=False)  # negative control


def test_engine_error_on_pii_data_does_not_quote_the_value(make):
    # The error text of the engine would contain the value 'a@x.com'.
    r = one(make, 'type="expression"\ntable="users"\nexpression="CAST(email AS INTEGER) > 1"')
    assert r.status == "error" and "a@x.com" not in r.message and "hidden" in r.message
    # negative control: a table without PII keeps the engine message
    r = one(make, 'type="expression"\ntable="orders"\nexpression="CAST(\'zzz\' AS INTEGER) > 1"')
    assert r.status == "error" and "zzz" in r.message


def _suspected(make, values: list[str]) -> str | None:
    rows = ",".join(f"('{v}')" for v in values)
    _, _, profiles = make("", f"CREATE TABLE t(handle VARCHAR); INSERT INTO t VALUES {rows};")
    return profiles[0].columns[0].pii


def test_pii_is_suspected_from_values_not_only_from_names(make):
    emails = [f"u{i}@example.org" for i in range(6)]
    assert _suspected(make, emails) == "suspected"  # the column name "handle" says nothing
    assert _suspected(make, ["+34 600 111 222", *["+353 1 234 5678"] * 5]) == "suspected"
    assert _suspected(make, ["alpha", "beta", "gamma", "delta", "epsilon", "zeta"]) is None
    assert _suspected(make, emails[:4]) is None  # too few values to judge
