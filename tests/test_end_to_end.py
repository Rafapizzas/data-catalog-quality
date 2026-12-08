from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from dcq import cli
from dcq.checks import run_checks, score
from dcq.config import ConfigError, load
from dcq.introspect import open_source, profile
from dcq.lineage import layers, render_svg
from dcq.report import badge_color, badge_svg, render_html, results_json, table_status
from dcq.sample import generate

from .conftest import write_cfg

CHECK_BY_LABEL = {
    "unique on customers.customer_id": "dup_customer_ids",
    "not_null on customers.email": "null_emails",
    "regex on customers.email": "bad_emails",
    "accepted_values on customers.country": "invalid_country",
    "range on customers.signup_date": "future_signups",
    "range on products.list_price": "negative_price",
    "relationships on orders.customer_id": "orphan_orders",
    "range on orders.qty": "bad_qty",
    "expression on orders": "revenue_mismatch",
    "freshness on daily_sales.ds": "stale_daily_sales",
}
EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "lumen" / "dcq.toml"


@pytest.fixture(scope="module")
def lumen(tmp_path_factory):
    """Generate the synthetic data in a temp dir and run the real example config against it."""
    root = tmp_path_factory.mktemp("lumen")
    truth = generate(root / "data")
    toml = EXAMPLE.read_text(encoding="utf-8")
    (root / "dcq.toml").write_text(toml, encoding="utf-8")
    cfg = load(root / "dcq.toml")
    con, skipped = open_source(cfg)
    profiles = profile(con, cfg)
    return cfg, profiles, run_checks(con, cfg, profiles), skipped, truth, root


def test_checks_find_exactly_the_injected_defects(lumen):
    _, _, results, _, truth, _ = lumen
    found = {r.label: r.failing_rows for r in results if r.status != "pass"}
    expected = {label: truth[key] for label, key in CHECK_BY_LABEL.items()}
    assert found == expected  # no misses and no false alarms


def test_generator_is_deterministic(tmp_path):
    generate(tmp_path / "a", seed=3)
    generate(tmp_path / "b", seed=3)
    for f in (tmp_path / "a").glob("*.csv"):
        assert f.read_bytes() == (tmp_path / "b" / f.name).read_bytes()


def test_score_is_weighted(lumen):
    _, _, results, *_ = lumen
    assert score(results) == 40.9
    assert score([]) is None


def test_pii_values_never_reach_outputs(lumen):
    cfg, profiles, results, skipped, _, root = lumen
    emails = {
        l.split(",")[3] for l in (root / "data" / "customers.csv").read_text().splitlines()[1:]
    }
    names = {"Ana", "Liam", "Sofia", "Pablo", "Aoife", "Carlos", "Niamh", "Lucia"}
    outputs = render_html(cfg, profiles, results, skipped) + results_json(profiles, results)
    leaked = [e for e in emails if "@" in e and e in outputs]
    assert leaked == []
    # first_name is declared PII: its values must not appear in the profile cell either
    first = next(
        c
        for c in next(t for t in profiles if t.name == "customers").columns
        if c.name == "first_name"
    )
    assert first.top == [] and first.min is None
    assert not any(f"{n} (" in outputs for n in names)


def test_undeclared_phone_is_flagged_and_hidden(lumen):
    _, profiles, *_ = lumen
    phone = next(
        c for c in next(t for t in profiles if t.name == "customers").columns if c.name == "phone"
    )
    assert phone.pii == "suspected" and phone.min is None and phone.top == []
    country = next(
        c for c in next(t for t in profiles if t.name == "customers").columns if c.name == "country"
    )
    assert country.pii is None and country.top  # negative control: non-PII keeps its profile


def test_html_is_self_contained_and_escaped(lumen, tmp_path):
    cfg, profiles, results, skipped, *_ = lumen
    html = render_html(cfg, profiles, results, skipped)
    assert "Content-Security-Policy" in html and "default-src 'none'" in html
    assert not re.search(r'(src|href)\s*=\s*["\']?https?://', html)
    assert "<svg" in html and "customer_value" in html and 'id="q"' in html


def test_html_escapes_hostile_metadata(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "t.csv").write_text("a\n1\n", encoding="utf-8")
    body = """
    [[table]]
    name = "t"
    description = "<script>alert(1)</script>"
    owner = "<img src=x onerror=alert(1)>"
    [[check]]
    type = "expression"
    table = "t"
    expression = "a > 5 AND '<b>' = '<b>'"
    """
    p = write_cfg(tmp_path, body)
    cfg = load(p)
    con, skipped = open_source(cfg)
    profiles = profile(con, cfg)
    html = render_html(cfg, profiles, run_checks(con, cfg, profiles), skipped)
    assert "<script>alert(1)</script>" not in html and "<img src=x" not in html
    assert "&lt;script&gt;" in html and "&lt;b&gt;" in html


def test_checks_cannot_read_other_files(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "t.csv").write_text("a\n1\n", encoding="utf-8")
    secret = tmp_path / "secret.csv"
    secret.write_text("x\n42\n", encoding="utf-8")
    body = f"""
    [[check]]
    type = "expression"
    table = "t"
    expression = "a IN (SELECT x FROM read_csv_auto('{secret.as_posix()}'))"
    """
    cfg = load(write_cfg(tmp_path, body))
    con, _ = open_source(cfg)
    profiles = profile(con, cfg)
    (res,) = run_checks(con, cfg, profiles)
    assert res.status == "error"


def test_unsafe_csv_name_is_skipped(tmp_path):
    d = tmp_path / "data"
    d.mkdir()
    (d / "good.csv").write_text("a\n1\n", encoding="utf-8")
    (d / "bad-name.csv").write_text("a\n1\n", encoding="utf-8")
    cfg = load(write_cfg(tmp_path, ""))
    con, skipped = open_source(cfg)
    assert skipped == ["bad-name.csv"]
    assert [t.name for t in profile(con, cfg)] == ["good"]


def test_missing_data_dir(tmp_path):
    cfg = load(write_cfg(tmp_path, ""))
    with pytest.raises(FileNotFoundError):
        open_source(cfg)


def test_lineage_layers_and_svg():
    edges = [("a", "c"), ("b", "c"), ("c", "d"), ("a", "d")]
    assert layers(edges) == {"a": 0, "b": 0, "c": 1, "d": 2}
    svg = render_svg(edges, {"a": "fail", "c": "pass"})
    assert svg.count("<rect") == 4 and svg.count("marker-end") == 4 and "#c0392b" in svg
    assert render_svg([], {}) == ""
    assert "&lt;x&gt;" in render_svg([("<x>", "y")], {})


def test_table_status_and_badge(lumen):
    _, _, results, *_ = lumen
    assert table_status([]) == "none"
    assert (
        table_status(
            [r for r in results if r.check.table == "orders" and r.check.type == "expression"]
        )
        == "warn"
    )
    assert (
        table_status([r for r in results if r.check.table == "orders" and r.check.type == "range"])
        == "fail"
    )
    assert (
        badge_color(95) == "#2e8b57"
        and badge_color(80) == "#d9a400"
        and badge_color(10) == "#c0392b"
    )
    assert "n/a" in badge_svg(None) and "40.9%" in badge_svg(40.9)


def test_cli_exit_codes_and_outputs(lumen, tmp_path, capsys):
    root = lumen[-1]
    out = tmp_path / "out"
    base = ["run", "--config", str(root / "dcq.toml"), "--out", str(out)]
    assert cli.main(base) == 1  # error-severity checks fail
    assert cli.main([*base, "--fail-on", "none"]) == 0
    assert (out / "report.html").exists() and (out / "badge.svg").exists()
    data = json.loads((out / "results.json").read_text(encoding="utf-8"))
    assert data["score"] == 40.9 and len(data["checks"]) == 16
    assert cli.main(["run", "--config", str(tmp_path / "nope.toml")]) == 2
    assert "error:" in capsys.readouterr().err


def test_cli_warn_only_failure_depends_on_fail_on(tmp_path):
    d = tmp_path / "data"
    d.mkdir()
    (d / "t.csv").write_text("a,b\n1,x\n,y\n", encoding="utf-8")
    body = '[[check]]\ntype = "not_null"\ntable = "t"\ncolumn = "a"\nseverity = "warn"\n'
    cfg = write_cfg(tmp_path, body)
    base = ["run", "--config", str(cfg), "--out", str(tmp_path / "o")]
    assert cli.main(base) == 0  # warn does not fail the default gate
    assert cli.main([*base, "--fail-on", "warn"]) == 1


def test_cli_sample(tmp_path, capsys):
    assert cli.main(["sample", "--out", str(tmp_path / "s")]) == 0
    assert (tmp_path / "s" / "orders.csv").exists()
    assert "injected defects" in capsys.readouterr().out


def test_config_error_type():
    assert issubclass(ConfigError, ValueError)


def test_duckdb_source_type_is_opened_read_only(tmp_path):
    import duckdb

    db = tmp_path / "w.duckdb"
    con = duckdb.connect(str(db))
    con.execute("CREATE TABLE t AS SELECT 1 AS a UNION ALL SELECT NULL")
    con.close()
    body = '[[check]]\ntype = "not_null"\ntable = "t"\ncolumn = "a"'
    cfg = load(write_cfg(tmp_path, body, source='type = "duckdb"\npath = "w.duckdb"'))
    con, skipped = open_source(cfg)
    (res,) = run_checks(con, cfg, profile(con, cfg))
    assert skipped == [] and (res.status, res.failing_rows) == ("fail", 1)
    with pytest.raises(duckdb.Error):
        con.execute("DROP TABLE t")  # negative control: the source cannot be modified


def test_cli_missing_duckdb_file_exits_2_without_traceback(tmp_path, capsys):
    cfg = write_cfg(tmp_path, "", source='type = "duckdb"\npath = "missing.duckdb"')
    assert cli.main(["run", "--config", str(cfg), "--out", str(tmp_path / "o")]) == 2
    assert capsys.readouterr().err.startswith("error:")


def test_cli_bad_config_value_exits_2(tmp_path, capsys):
    (tmp_path / "data").mkdir()
    body = '[[check]]\ntype = "row_count"\ntable = "t"\nmin = "many"'
    assert cli.main(["run", "--config", str(write_cfg(tmp_path, body))]) == 2
    assert "check #1 min" in capsys.readouterr().err
