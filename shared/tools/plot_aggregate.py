#!/usr/bin/env python3
"""Render static experiment figures directly from aggregate CSV/JSON rows.

No performance values are hard-coded.  Each figure embeds the aggregate source
filename and SHA-256 in its footer so the plotted data remain auditable.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
from collections import defaultdict
from pathlib import Path

SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600"]
INK = "#191919"
SECONDARY = "#666666"
GRID = "#e7e7e7"
SURFACE = "#ffffff"


def esc(value) -> str:
    return html.escape(str(value), quote=True)


def read_rows(path: Path) -> tuple[list[dict], str]:
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if path.suffix == ".json":
        payload = json.loads(raw)
        rows = payload.get("runs", payload.get("rows", [])) if isinstance(payload, dict) else payload
    else:
        with path.open(newline="") as stream:
            rows = list(csv.DictReader(stream))
    if not rows:
        raise ValueError(f"aggregate has no rows: {path}")
    return rows, digest


def numeric(value):
    if value in (None, "", "NA", "N/A"):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def fmt(value) -> str:
    if value is None:
        return "—"
    number = numeric(value)
    if number is None:
        return str(value)
    magnitude = abs(number)
    if magnitude and (magnitude >= 10000 or magnitude < 0.01):
        return f"{number:.3g}"
    return f"{number:.3f}".rstrip("0").rstrip(".")


def page(title: str, subtitle: str, body: str, width=900, height=560) -> str:
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-labelledby="title desc">
<title id="title">{esc(title)}</title><desc id="desc">{esc(subtitle)}</desc>
<rect width="100%" height="100%" fill="{SURFACE}"/>
<g font-family="system-ui, -apple-system, 'Segoe UI', sans-serif" fill="{INK}">
<text x="42" y="42" font-size="22" font-weight="600">{esc(title)}</text>
<text x="42" y="67" font-size="13" fill="{SECONDARY}">{esc(subtitle)}</text>
{body}
</g></svg>'''


def line_chart(rows: list[dict], x_field: str, y_field: str, group_field: str,
               title: str, x_label: str, y_label: str, source: str, digest: str) -> str:
    groups = defaultdict(list)
    for row in rows:
        x, y, group = numeric(row.get(x_field)), numeric(row.get(y_field)), row.get(group_field, "all")
        if x is not None and y is not None:
            groups[str(group)].append((x, y, row))
    if not groups:
        raise ValueError(f"no numeric points for {x_field} vs {y_field}")
    width, height = 900, 560
    left, right, top, bottom = 88, 190, 105, 100
    plot_w, plot_h = width - left - right, height - top - bottom
    xs = [point[0] for points in groups.values() for point in points]
    ys = [point[1] for points in groups.values() for point in points]
    xmin, xmax = min(xs), max(xs)
    ymin, ymax = min(ys), max(ys)
    if xmin == xmax:
        xmin, xmax = xmin - 0.5, xmax + 0.5
    if ymin == ymax:
        ymin, ymax = ymin * 0.9, ymax * 1.1 or 1
    else:
        pad = (ymax - ymin) * 0.08
        ymin, ymax = ymin - pad, ymax + pad
    px = lambda x: left + (x - xmin) / (xmax - xmin) * plot_w
    py = lambda y: top + plot_h - (y - ymin) / (ymax - ymin) * plot_h
    body = []
    for index in range(6):
        y = ymin + (ymax - ymin) * index / 5
        body.append(f'<line x1="{left}" y1="{py(y):.2f}" x2="{left+plot_w}" y2="{py(y):.2f}" stroke="{GRID}" stroke-width="1"/>')
        body.append(f'<text x="{left-12}" y="{py(y)+4:.2f}" text-anchor="end" font-size="12" fill="{SECONDARY}">{fmt(y)}</text>')
    for index in range(6):
        x = xmin + (xmax - xmin) * index / 5
        body.append(f'<text x="{px(x):.2f}" y="{top+plot_h+24}" text-anchor="middle" font-size="12" fill="{SECONDARY}">{fmt(x)}</text>')
    body.append(f'<text x="{left+plot_w/2:.2f}" y="{height-40}" text-anchor="middle" font-size="14">{esc(x_label)}</text>')
    body.append(f'<text x="24" y="{top+plot_h/2:.2f}" text-anchor="middle" transform="rotate(-90 24 {top+plot_h/2:.2f})" font-size="14">{esc(y_label)}</text>')
    # More than four groups are not assigned new hues: use small multiples in
    # the aggregate/table instead of an unreadable rainbow.
    if len(groups) > len(SERIES):
        raise ValueError(f"{len(groups)} series exceeds four-slot limit; split the figure")
    for slot, (group, points) in enumerate(sorted(groups.items())):
        points.sort(key=lambda point: point[0])
        color = SERIES[slot]
        coordinates = " ".join(f"{px(x):.2f},{py(y):.2f}" for x, y, _ in points)
        body.append(f'<polyline points="{coordinates}" fill="none" stroke="{color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>')
        for x, y, row in points:
            label = row.get("run_id") or row.get("case_id") or ""
            body.append(f'<g><circle cx="{px(x):.2f}" cy="{py(y):.2f}" r="4" fill="{color}" stroke="{SURFACE}" stroke-width="2"><title>{esc(label)}: {esc(x_field)}={fmt(x)}, {esc(y_field)}={fmt(y)}</title></circle></g>')
        last_x, last_y, _ = points[-1]
        body.append(f'<text x="{px(last_x)+10:.2f}" y="{py(last_y)+4:.2f}" font-size="12" fill="{INK}">{esc(group)}</text>')
    body.append(f'<text x="{left}" y="{height-12}" font-size="10" fill="{SECONDARY}">Source: {esc(source)} · SHA-256 {digest[:16]}… · static SVG; values are in aggregate/table</text>')
    return page(title, "Model/measurement boundary is defined by the source aggregate; no interpolation or synthetic points.", "".join(body))


def bar_chart(rows: list[dict], category_field: str, value_field: str,
              title: str, x_label: str, y_label: str, source: str, digest: str) -> str:
    points = [(str(row.get(category_field, "")), numeric(row.get(value_field)), row) for row in rows]
    points = [(label, value, row) for label, value, row in points if value is not None]
    if not points:
        raise ValueError(f"no numeric values for {value_field}")
    points.sort(key=lambda point: point[1])
    width = max(900, 220 + len(points) * 90)
    height = 560
    left, right, top, bottom = 210, 70, 100, 100
    plot_w, plot_h = width - left - right, height - top - bottom
    minimum = min(0, min(value for _, value, _ in points))
    maximum = max(value for _, value, _ in points)
    if minimum == maximum:
        maximum = minimum + 1
    px = lambda value: left + (value - minimum) / (maximum - minimum) * plot_w
    zero = px(0)
    body = []
    for index in range(6):
        value = minimum + (maximum - minimum) * index / 5
        body.append(f'<line x1="{px(value):.2f}" y1="{top}" x2="{px(value):.2f}" y2="{top+plot_h}" stroke="{GRID}"/>')
        body.append(f'<text x="{px(value):.2f}" y="{top+plot_h+24}" text-anchor="middle" font-size="12" fill="{SECONDARY}">{fmt(value)}</text>')
    row_h = plot_h / len(points)
    for index, (label, value, row) in enumerate(points):
        bar_h = min(24, row_h * 0.56)
        y = top + index * row_h + (row_h - bar_h) / 2
        end = px(value)
        x = min(zero, end)
        w = max(abs(end - zero), 0.5)
        run_id = row.get("run_id") or row.get("case_id") or ""
        # Rounded data-end, square baseline.  A path avoids rounding both ends
        # and keeps negative bars growing leftward from the zero baseline.
        radius = min(4, w / 2)
        if value >= 0:
            shape = (f'M {zero:.2f} {y:.2f} H {end-radius:.2f} '
                     f'Q {end:.2f} {y:.2f} {end:.2f} {y+radius:.2f} '
                     f'V {y+bar_h-radius:.2f} Q {end:.2f} {y+bar_h:.2f} '
                     f'{end-radius:.2f} {y+bar_h:.2f} H {zero:.2f} Z')
        else:
            shape = (f'M {zero:.2f} {y:.2f} H {end+radius:.2f} '
                     f'Q {end:.2f} {y:.2f} {end:.2f} {y+radius:.2f} '
                     f'V {y+bar_h-radius:.2f} Q {end:.2f} {y+bar_h:.2f} '
                     f'{end+radius:.2f} {y+bar_h:.2f} H {zero:.2f} Z')
        body.append(f'<path d="{shape}" fill="{SERIES[0]}"><title>{esc(label)} · {esc(run_id)}: {fmt(value)}</title></path>')
        body.append(f'<text x="{left-12}" y="{y+bar_h/2+4:.2f}" text-anchor="end" font-size="12">{esc(label)}</text>')
        body.append(f'<text x="{end+8 if value >= 0 else end-8:.2f}" y="{y+bar_h/2+4:.2f}" text-anchor="{"start" if value >= 0 else "end"}" font-size="12">{fmt(value)}</text>')
    body.append(f'<text x="{left+plot_w/2}" y="{height-40}" text-anchor="middle" font-size="14">{esc(x_label)}</text>')
    body.append(f'<text x="24" y="{top+plot_h/2}" text-anchor="middle" transform="rotate(-90 24 {top+plot_h/2})" font-size="14">{esc(y_label)}</text>')
    body.append(f'<text x="{left}" y="{height-12}" font-size="10" fill="{SECONDARY}">Source: {esc(source)} · SHA-256 {digest[:16]}… · direct labels provide the table view</text>')
    return page(title, f"{y_label} by {x_label}; one hue because categories are nominal.", "".join(body), width=width)


def render_svg(svg: str, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(svg)
    # SVG is the primary auditable artifact.  PNG rendering is optional and
    # deliberately not delegated to a browser with reduced sandbox settings.


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aggregate", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--kind", choices=["line", "bar"], required=True)
    parser.add_argument("--x", required=True)
    parser.add_argument("--y", required=True)
    parser.add_argument("--group", default="variant")
    parser.add_argument("--title", required=True)
    parser.add_argument("--x-label")
    parser.add_argument("--y-label")
    args = parser.parse_args()
    rows, digest = read_rows(args.aggregate)
    source = args.aggregate.name
    if args.kind == "line":
        svg = line_chart(rows, args.x, args.y, args.group, args.title,
                         args.x_label or args.x, args.y_label or args.y, source, digest)
    else:
        svg = bar_chart(rows, args.x, args.y, args.title,
                        args.x_label or args.x, args.y_label or args.y, source, digest)
    render_svg(svg, args.output)
    print(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
