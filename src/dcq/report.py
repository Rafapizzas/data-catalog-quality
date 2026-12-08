"""Self-contained HTML catalog report, SVG badge and JSON results.

No external resources: a restrictive CSP forbids network loads, all text is HTML-escaped, and PII columns
never have values in the profile.
"""

from __future__ import annotations

import json
from html import escape as esc

from .checks import CheckResult, score
from .config import Config
from .introspect import ColumnProfile, TableProfile
from .lineage import render_svg


def table_status(results: list[CheckResult]) -> str:
    if not results:
        return "none"
    if any(r.status != "pass" and r.check.severity == "error" for r in results):
        return "fail"
    if any(r.status != "pass" for r in results):
        return "warn"
    return "pass"


def badge_color(value: float | None) -> str:
    if value is None:
        return "#8a8f98"
    return "#2e8b57" if value >= 90 else "#d9a400" if value >= 75 else "#c0392b"


def badge_svg(value: float | None) -> str:
    text = "n/a" if value is None else f"{value:g}%"
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="150" height="20" role="img" '
        f'aria-label="data quality: {esc(text)}"><rect width="95" height="20" fill="#555"/>'
        f'<rect x="95" width="55" height="20" fill="{badge_color(value)}"/>'
        '<g fill="#fff" font-family="Verdana,sans-serif" font-size="11" text-anchor="middle">'
        f'<text x="47" y="14">data quality</text><text x="122" y="14">{esc(text)}</text></g></svg>'
    )


def _pii_tag(col: ColumnProfile) -> str:
    return f' <span class="tag pii">PII {esc(col.pii)}</span>' if col.pii else ""


def _col_row(col: ColumnProfile) -> str:
    if col.pii:
        stats = '<span class="muted">values hidden</span>'
    else:
        top = ", ".join(f"{esc(v)} ({c})" for v, c in col.top)
        rng = f"{esc(col.min or '')} &rarr; {esc(col.max or '')}" if col.min is not None else ""
        stats = esc("") + (rng + (f"<br><small>{top}</small>" if top else ""))
    return (
        f"<tr><td><b>{esc(col.name)}</b>{_pii_tag(col)}<br><small>{esc(col.description)}</small></td>"
        f"<td>{esc(col.type)}</td><td>{col.null_pct}%</td><td>{col.distinct}</td><td>{stats}</td></tr>"
    )


def _check_row(r: CheckResult) -> str:
    samples = f"<br><small>e.g. {esc(', '.join(r.samples))}</small>" if r.samples else ""
    return (
        f'<tr class="{esc(r.status)}"><td><span class="pill {esc(r.status)}">{esc(r.status.upper())}</span></td>'
        f"<td>{esc(r.label)}</td><td>{esc(r.check.severity)}</td>"
        f"<td>{esc(r.message)}{samples}</td></tr>"
    )


def _card(t: TableProfile, results: list[CheckResult], suspected_undeclared: list[str]) -> str:
    sc = score(results)
    sc_text = "no checks" if sc is None else f"{sc:g}%"
    warn = ""
    if suspected_undeclared:
        names = ", ".join(esc(n) for n in suspected_undeclared)
        warn = f'<p class="alert">Suspected PII not declared in the config: {names}. Values are hidden.</p>'
    if not results:
        warn += '<p class="alert">This table has no quality checks.</p>'
    search = " ".join([t.name, t.description, t.owner, *[c.name for c in t.columns]]).lower()
    checks = (
        "<table><thead><tr><th>Status</th><th>Check</th><th>Severity</th><th>Detail</th></tr></thead><tbody>"
        + "".join(_check_row(r) for r in results)
        + "</tbody></table>"
        if results
        else ""
    )
    return (
        f'<section class="card" id="t-{esc(t.name)}" data-search="{esc(search)}">'
        f'<h3>{esc(t.name)} <span class="pill {table_status(results)}">{esc(sc_text)}</span></h3>'
        f'<p>{esc(t.description)} <span class="muted">Owner: {esc(t.owner or "unassigned")} &middot; '
        f"{t.rows} rows &middot; {len(t.columns)} columns</span></p>{warn}{checks}"
        "<details><summary>Columns</summary><table><thead><tr><th>Column</th><th>Type</th><th>Nulls</th>"
        "<th>Distinct</th><th>Profile</th></tr></thead><tbody>"
        + "".join(_col_row(c) for c in t.columns)
        + "</tbody></table></details></section>"
    )


_CSS = """
body{font:15px/1.5 system-ui,Segoe UI,Arial,sans-serif;margin:0;background:#f5f6f8;color:#1f2937}
header{background:#111827;color:#fff;padding:20px 28px}header h1{margin:0 0 4px;font-size:22px}
main{max-width:1100px;margin:0 auto;padding:20px}
.kpis{display:flex;gap:12px;flex-wrap:wrap;margin:16px 0}
.kpi{background:#fff;border-radius:8px;padding:12px 18px;box-shadow:0 1px 3px #0002}
.kpi b{display:block;font-size:24px}
.card{background:#fff;border-radius:8px;padding:6px 20px 14px;margin:14px 0;box-shadow:0 1px 3px #0002}
table{border-collapse:collapse;width:100%;margin:8px 0}th,td{text-align:left;padding:6px 8px;
border-bottom:1px solid #e5e7eb;vertical-align:top}th{font-size:12px;text-transform:uppercase;color:#6b7280}
.pill{padding:2px 8px;border-radius:10px;color:#fff;font-size:12px;font-weight:600}
.pill.pass{background:#2e8b57}.pill.fail{background:#c0392b}.pill.error{background:#7d3c98}
.pill.warn{background:#d9a400}.pill.none{background:#8a8f98}
.tag.pii{background:#fde8e8;color:#9b1c1c;border-radius:4px;padding:1px 6px;font-size:11px}
.muted,small{color:#6b7280}.alert{background:#fff7e0;border-left:4px solid #d9a400;padding:6px 10px}
#q{width:100%;padding:10px;font-size:15px;border:1px solid #cbd5e1;border-radius:6px;box-sizing:border-box}
.svgwrap{background:#fff;border-radius:8px;padding:10px;overflow:auto;box-shadow:0 1px 3px #0002}
"""

_JS = """
const q=document.getElementById('q');
q.addEventListener('input',()=>{const v=q.value.trim().toLowerCase();
document.querySelectorAll('.card').forEach(c=>{c.hidden=v&&!c.dataset.search.includes(v)})});
"""


def render_html(
    cfg: Config, profiles: list[TableProfile], results: list[CheckResult], skipped: list[str]
) -> str:
    by_table: dict[str, list[CheckResult]] = {}
    for r in results:
        by_table.setdefault(r.check.table, []).append(r)

    overall = score(results)
    failed = sum(r.status != "pass" for r in results)
    undeclared_total = 0
    cards = []
    for t in profiles:
        undeclared = [c.name for c in t.columns if c.pii == "suspected"]
        undeclared_total += len(undeclared)
        cards.append(_card(t, by_table.get(t.name, []), undeclared))

    status = {t.name: table_status(by_table.get(t.name, [])) for t in profiles}
    svg = render_svg(cfg.lineage, status)
    lineage = f'<h2>Lineage</h2><div class="svgwrap">{svg}</div>' if svg else ""
    skipped_note = (
        f'<p class="alert">Skipped files with unsafe names: {esc(", ".join(skipped))}</p>'
        if skipped
        else ""
    )
    kpis = [
        ("Quality score", "n/a" if overall is None else f"{overall:g}%"),
        ("Tables", str(len(profiles))),
        ("Columns", str(sum(len(t.columns) for t in profiles))),
        ("Checks failed", f"{failed} / {len(results)}"),
        ("Suspected PII (undeclared)", str(undeclared_total)),
    ]
    kpi_html = "".join(f'<div class="kpi"><b>{esc(v)}</b>{esc(k)}</div>' for k, v in kpis)
    csp = "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:"
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        f'<meta http-equiv="Content-Security-Policy" content="{csp}">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{esc(cfg.title)}</title><style>{_CSS}</style></head><body>"
        f"<header><h1>{esc(cfg.title)}</h1>"
        f"<div>Reference date {esc(cfg.reference_date.isoformat())} &middot; synthetic demo data</div></header>"
        f'<main><div class="kpis">{kpi_html}</div>{skipped_note}{lineage}'
        '<h2>Catalog</h2><input id="q" type="search" placeholder="Search tables, columns, owners..." '
        'aria-label="Search the catalog">'
        + "".join(cards)
        + f"</main><script>{_JS}</script></body></html>"
    )


def results_json(profiles: list[TableProfile], results: list[CheckResult]) -> str:
    """Machine-readable output. PII columns carry no values."""
    return json.dumps(
        {
            "score": score(results),
            "checks": [
                {
                    "table": r.check.table,
                    "column": r.check.column,
                    "type": r.check.type,
                    "severity": r.check.severity,
                    "status": r.status,
                    "failing_rows": r.failing_rows,
                    "total_rows": r.total_rows,
                    "message": r.message,
                }
                for r in results
            ],
            "tables": [
                {
                    "name": t.name,
                    "rows": t.rows,
                    "columns": [
                        {
                            "name": c.name,
                            "type": c.type,
                            "null_pct": c.null_pct,
                            "distinct": c.distinct,
                            "pii": c.pii,
                        }
                        for c in t.columns
                    ],
                }
                for t in profiles
            ],
        },
        indent=2,
    )
