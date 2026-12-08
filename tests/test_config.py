from __future__ import annotations

import json

import pytest

from dcq.config import ConfigError, load

from .conftest import write_cfg


def _load(tmp_path, body, **kw):
    return load(write_cfg(tmp_path, body, **kw))


def test_valid_config(tmp_path):
    cfg = _load(
        tmp_path,
        """
        [[check]]
        type = "not_null"
        table = "t"
        column = "c"
        [[lineage]]
        from = "a"
        to = "b"
        """,
    )
    assert cfg.checks[0].severity == "error"
    assert cfg.lineage == [("a", "b")]
    assert cfg.source_path == (tmp_path / "data").resolve()


@pytest.mark.parametrize(
    "body",
    [
        '[[check]]\ntype = "nope"\ntable = "t"\ncolumn = "c"',  # unknown type
        '[[check]]\ntype = "not_null"\ntable = "t"',  # missing column
        '[[check]]\ntype = "not_null"\ntable = "t"\ncolumn = "c"\nseverity = "fatal"',
        '[[check]]\ntype = "range"\ntable = "t"\ncolumn = "c"',  # no min/max
        '[[check]]\ntype = "accepted_values"\ntable = "t"\ncolumn = "c"\nvalues = "ES"',
        '[[check]]\ntype = "freshness"\ntable = "t"\ncolumn = "c"\nmax_age_days = -1',
        '[[lineage]]\nfrom = "a"\nto = "a"',  # self loop
        '[[lineage]]\nfrom = "a"\nto = "b"\n[[lineage]]\nfrom = "b"\nto = "a"',  # cycle
    ],
)
def test_invalid_configs_are_rejected(tmp_path, body):
    with pytest.raises(ConfigError):
        _load(tmp_path, body)


@pytest.mark.parametrize(
    "body",
    [
        '[[check]]\ntype = "not_null"\ntable = "t"\ncolumn = "c"\nsevrity = "warn"',  # typo
        '[[check]]\ntype = "not_null"\ntable = "t"\ncolumn = "c"\nmin = 1',  # key of another type
        '[[check]]\ntype = "row_count"\ntable = "t"\nmin = "many"',
        '[[check]]\ntype = "row_count"\ntable = "t"\nmin = -1',
        '[[check]]\ntype = "row_count"\ntable = "t"\nmax = true',
        '[[check]]\ntype = "range"\ntable = "t"\ncolumn = "c"\nmin = [1]',
        '[[check]]\ntype = "regex"\ntable = "t"\ncolumn = "c"\npattern = 5',
        '[[check]]\ntype = "expression"\ntable = "t"\nexpression = 1',
        '[[check]]\ntype = "accepted_values"\ntable = "t"\ncolumn = "c"\nvalues = [[1]]',
        '[[check]]\ntype = "freshness"\ntable = "t"\ncolumn = "c"\nmax_age_days = true',
        '[[table]]\nname = "t"\n[[table]]\nname = "t"',  # declared twice
        '[[table]]\nname = "t"\nowner_name = "x"',  # unknown key
        '[[table]]\nname = "t"\n[table.columns.c]\npii_flag = true',
        '[check]\ntype = "not_null"\ntable = "t"\ncolumn = "c"',  # a table, not an array
        "[checks]\nx = 1",  # misspelled section
        '[[lineage]]\nfrom = "a"\nto = "b"\nweight = 2',
    ],
)
def test_strict_validation_rejects_typos_and_wrong_types(tmp_path, body):
    with pytest.raises(ConfigError):
        _load(tmp_path, body)


def test_unknown_source_and_run_keys_are_rejected(tmp_path):
    with pytest.raises(ConfigError, match=r"\[source\]"):
        _load(tmp_path, "", source='type = "csv_dir"\npath = "data"\nextra = 1')
    with pytest.raises(ConfigError, match=r"\[run\]"):
        load(_write_run_title(tmp_path))


def _write_run_title(tmp_path):
    path = tmp_path / "dcq.toml"
    path.write_text(
        '[source]\ntype = "csv_dir"\npath = "data"\n[run]\ntitle = "x"\n', encoding="utf-8"
    )
    return path


def test_valid_bounds_are_accepted(tmp_path):
    cfg = _load(
        tmp_path,
        """
        [[check]]
        type = "range"
        table = "t"
        column = "d"
        min = 2025-01-01
        max = "2025-12-31"
        [[check]]
        type = "range"
        table = "t"
        column = "p"
        min = 0
        max = 9.5
        [[check]]
        type = "row_count"
        table = "t"
        min = 1
        """,
    )
    assert [c.type for c in cfg.checks] == ["range", "range", "row_count"]


@pytest.mark.parametrize(
    "bad",
    ['a"; DROP TABLE x; --', "a b", "1abc", "t.c", "", "a-b"],
)
def test_identifier_injection_is_rejected(tmp_path, bad):
    body = f'[[check]]\ntype = "not_null"\ntable = "t"\ncolumn = {json.dumps(bad)}'
    with pytest.raises(ConfigError):
        _load(tmp_path, body)


def test_bad_source_and_date(tmp_path):
    with pytest.raises(ConfigError):
        _load(tmp_path, "", source='type = "ftp"\npath = "x"')
    p = tmp_path / "bad.toml"
    p.write_text(
        '[source]\ntype = "csv_dir"\npath = "d"\n[run]\nreference_date = "yesterday"\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigError):
        load(p)


def test_missing_and_malformed_file(tmp_path):
    with pytest.raises(ConfigError):
        load(tmp_path / "missing.toml")
    p = tmp_path / "x.toml"
    p.write_text("not = [valid", encoding="utf-8")
    with pytest.raises(ConfigError):
        load(p)
