"""Lineage layout (longest-path layering) and SVG rendering."""

from __future__ import annotations

from html import escape

NODE_W, NODE_H, GAP_X, GAP_Y, PAD = 150, 34, 90, 20, 16
COLORS = {"pass": "#2e8b57", "warn": "#d9a400", "fail": "#c0392b", "none": "#8a8f98"}


def layers(edges: list[tuple[str, str]]) -> dict[str, int]:
    """Layer of each node = length of the longest path from any source (acyclic input assumed)."""
    nodes = sorted({n for e in edges for n in e})
    layer = dict.fromkeys(nodes, 0)
    for _ in range(len(nodes)):  # relax at most |V| times
        changed = False
        for src, dst in edges:
            if layer[dst] < layer[src] + 1:
                layer[dst] = layer[src] + 1
                changed = True
        if not changed:
            break
    return layer


def render_svg(edges: list[tuple[str, str]], status: dict[str, str]) -> str:
    """``status`` maps node -> pass | warn | fail | none. All text is HTML-escaped."""
    if not edges:
        return ""
    layer = layers(edges)
    columns: dict[int, list[str]] = {}
    for node, lv in sorted(layer.items()):
        columns.setdefault(lv, []).append(node)
    pos: dict[str, tuple[int, int]] = {}
    for lv, names in columns.items():
        for i, name in enumerate(names):
            pos[name] = (PAD + lv * (NODE_W + GAP_X), PAD + i * (NODE_H + GAP_Y))
    width = PAD * 2 + (max(columns) + 1) * NODE_W + max(columns) * GAP_X
    height = PAD * 2 + max(len(v) for v in columns.values()) * (NODE_H + GAP_Y) - GAP_Y

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" '
        f'height="{height}" role="img" aria-label="Data lineage">',
        '<defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
        'orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="#6b7280"/></marker></defs>',
    ]
    for src, dst in edges:
        x1, y1 = pos[src][0] + NODE_W, pos[src][1] + NODE_H // 2
        x2, y2 = pos[dst][0], pos[dst][1] + NODE_H // 2
        mid = (x1 + x2) // 2
        parts.append(
            f'<path d="M{x1},{y1} C{mid},{y1} {mid},{y2} {x2},{y2}" fill="none" stroke="#6b7280" '
            'stroke-width="1.5" marker-end="url(#arrow)"/>'
        )
    for node, (x, y) in pos.items():
        color = COLORS.get(status.get(node, "none"), COLORS["none"])
        label = escape(node)
        parts.append(
            f"<g><title>{label}: {escape(status.get(node, 'none'))}</title>"
            f'<rect x="{x}" y="{y}" width="{NODE_W}" height="{NODE_H}" rx="6" fill="#ffffff" '
            f'stroke="{color}" stroke-width="2.5"/>'
            f'<text x="{x + NODE_W // 2}" y="{y + NODE_H // 2 + 4}" text-anchor="middle" '
            f'font-size="13" fill="#1f2937">{label}</text></g>'
        )
    parts.append("</svg>")
    return "".join(parts)
