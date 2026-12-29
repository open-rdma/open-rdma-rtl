"""Generate SVG E1 plots exclusively from validated aggregate rows.

Standard-library SVG output; no hand-copied values. Run after all selected run
validations pass. The plot data table is embedded as JSON in each SVG comment.
"""
from __future__ import annotations
import argparse, csv, hashlib, html, json
from collections import Counter
from pathlib import Path

COLORS = {"B0": "#257de0", "B1": "#f47230", "B2": "#00b894"}


def write_svg(path, title, x_label, y_label, series, x_values, y_max=None, aggregate_sha256=""):
    width, height = 960, 560
    left, right, top, bottom = 90, 30, 70, 90
    plot_w, plot_h = width-left-right, height-top-bottom
    all_y = [y for _, points in series for _, y in points if y is not None]
    # A combined line chart must not connect multiple service-rate points at
    # the same x coordinate. Facet those points instead of drawing a false line.
    if len(series) > 1:
        for _, points in series:
            counts = Counter(x for x, _ in points)
            if any(count > 1 for count in counts.values()):
                raise ValueError("combined chart has repeated x values; facet the series instead")
    ymax = y_max or max(all_y or [1]) * 1.1 or 1
    xmin, xmax = min(x_values), max(x_values)
    def sx(x): return left + (x-xmin)/(xmax-xmin or 1)*plot_w
    def sy(y): return top + plot_h - y/ymax*plot_h
    # One series per chart: direct path label acts as identity; the CSV is the
    # table view. Text uses neutral ink, never the series color.
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="white"/>',
        f'<text x="{width/2}" y="30" text-anchor="middle" font-family="sans-serif" font-size="20" fill="#191919">{html.escape(title)}</text>',
        f'<text x="{left+plot_w/2}" y="{height-25}" text-anchor="middle" font-family="sans-serif" font-size="14" fill="#191919">{html.escape(x_label)}</text>',
        f'<text x="25" y="{top+plot_h/2}" transform="rotate(-90 25 {top+plot_h/2})" text-anchor="middle" font-family="sans-serif" font-size="14" fill="#191919">{html.escape(y_label)}</text>']
    for i in range(6):
        y = ymax*i/5
        parts += [f'<line x1="{left}" y1="{sy(y)}" x2="{left+plot_w}" y2="{sy(y)}" stroke="#DDDDDD"/>',
                  f'<text x="{left-10}" y="{sy(y)+4}" text-anchor="end" font-family="sans-serif" font-size="11">{y:.3g}</text>']
    for x in x_values:
        parts += [f'<line x1="{sx(x)}" y1="{top}" x2="{sx(x)}" y2="{top+plot_h}" stroke="#EEEEEE"/>',
                  f'<text x="{sx(x)}" y="{top+plot_h+20}" text-anchor="middle" font-family="sans-serif" font-size="11">{x:g}</text>']
    for index, (label, points) in enumerate(series):
        color = COLORS.get(label.split("-o")[0].split(" ")[0], "#6a4ce2")
        d = " ".join(("M" if i == 0 else "L")+f"{sx(x):.2f},{sy(y):.2f}" for i, (x, y) in enumerate(points) if y is not None)
        parts.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="2"/>')
        for x, y in points:
            if y is not None:
                parts.append(f'<circle cx="{sx(x):.2f}" cy="{sy(y):.2f}" r="4" fill="{color}" stroke="white" stroke-width="1"/>')
        parts.append(f'<text x="{left+15+index*150}" y="{top-20}" font-family="sans-serif" font-size="13" fill="#191919">{html.escape(label)}</text>')
    parts.append('<!-- aggregate: submission-comparison.json sha256:'+aggregate_sha256+' -->')
    if len(series) > 1:
        legend_y = height - 65
        parts.append(f'<text x="{left}" y="{legend_y}" font-family="sans-serif" font-size="12" fill="#191919">Series:</text>')
        for index, (label, _) in enumerate(series):
            color = COLORS.get(label.split("-o")[0].split(" ")[0], "#6a4ce2")
            x = left + 60 + index * 240
            parts.append(f'<line x1="{x}" y1="{legend_y-4}" x2="{x+18}" y2="{legend_y-4}" stroke="{color}" stroke-width="2"/>')
            parts.append(f'<text x="{x+24}" y="{legend_y}" font-family="sans-serif" font-size="11" fill="#191919">{html.escape(label)}</text>')
    parts.append('<!-- data: '+html.escape(json.dumps(series, sort_keys=True))+' -->')
    parts.append('</svg>')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(parts)+"\n")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    args = parser.parse_args()
    root = Path(args.root)
    rows = json.loads((root/"submission-comparison.json").read_text())
    aggregate_sha256 = hashlib.sha256((root/"submission-comparison.json").read_bytes()).hexdigest()
    rows = [r for r in rows if r["status"] == "PASS"]
    # Control operations and bytes, normalized per request. Static SVGs use
    # direct black text labels plus the validated categorical mark color;
    # submission-comparison.csv is the accompanying table view.
    for path in ("B0", "B1", "B2"):
        candidates = [r for r in rows if r["path"] == path]
        if not candidates: continue
        r = candidates[0]
        operations = sum(v for k, v in r.items() if k.startswith("control_") and k.endswith("_count"))
        byte_count = sum(v for k, v in r.items() if k.startswith("control_") and k.endswith("_bytes"))
        write_svg(root/"plots"/f"control-operations-{path}.svg", f"{path} counted control operations",
            "request", "operations/request", [(path, [(1, operations/r["messages"])])], [0, 2], aggregate_sha256=aggregate_sha256)
        write_svg(root/"plots"/f"control-bytes-{path}.svg", f"{path} counted control bytes",
            "request", "bytes/request", [(path, [(1, byte_count/r["messages"])])], [0, 2], aggregate_sha256=aggregate_sha256)
    # DMA latency sweep at 1KiB, QP1, in-order, no stall, 32 messages.
    for path in ("B0", "B1", "B2"):
        for outstanding in (1, 2, 4, 8):
            points = []
            candidates = [r for r in rows if r["path"] == path and r["payload_size"] == 1024
                and r["qps"] == 1 and r["messages"] == 32 and r["dma_outstanding"] == outstanding
                and r["completion_order"] == "in_order" and r["stall"] == "none"]
            for latency in (0, 20, 100):
                match = next((r for r in candidates if r["dma_latency"] == latency), None)
                if match: points.append((latency, match["payload_goodput_bits_per_cycle"]))
            if points:
                write_svg(root/"plots"/f"dma-latency-goodput-{path}-o{outstanding}.svg",
                    f"{path}: DMA latency sensitivity (1KiB, QP1, 32 msg, outstanding={outstanding})",
                    "DMA latency (model cycles)", "payload goodput (bits/cycle)",
                    [(f"{path}-o{outstanding}", sorted(points))], [0, 20, 100], aggregate_sha256=aggregate_sha256)
    # Doorbell to last payload by message size.
    for path in ("B0", "B1", "B2"):
        points = []
        for r in rows:
            if not (r["path"] == path and r["messages"] == 32 and r["qps"] == 1
                    and r["dma_outstanding"] == 4 and r["dma_latency"] == 20
                    and r["completion_order"] == "in_order" and r["stall"] == "none"
                    and r["payload_size"] in (64, 1024, 4096, 16384)):
                continue
            value = r.get("doorbell_to_last_payload_mean_cycles")
            if value is not None:
                points.append((r["payload_size"], value))
        if points:
            write_svg(root/"plots"/f"submission-latency-{path}.svg", f"{path}: doorbell to last payload by size",
                "payload bytes", "mean model cycles", [(path, sorted(set(points)))], [64, 1024, 4096, 16384], aggregate_sha256=aggregate_sha256)
    # Combined comparisons keep the evidence-level distinction visible in the
    # title and direct labels. They never imply a hardware comparison.
    if any("evidence_level" in r for r in rows):
        levels = {r["path"]: r.get("evidence_level", "unknown") for r in rows}
        for metric, suffix, y_label in (("operations", "operations", "counted operations/request"),
                                        ("bytes", "bytes", "counted control bytes/request")):
            series = []
            for path in ("B0", "B1", "B2"):
                candidates = [r for r in rows if r["path"] == path]
                if not candidates:
                    continue
                r = candidates[0]
                values = [v for k, v in r.items() if k.startswith("control_") and k.endswith(f"_{suffix}")
                          and isinstance(v, (int, float))]
                if values:
                    series.append((f"{path} ({levels[path]})", [(1, sum(values) / r["messages"])]))
            if series:
                write_svg(root/"plots"/f"combined-control-{suffix}.svg",
                    f"Counted control work: B0/B1 model-only vs B2 RTL-only ({suffix})",
                    "request", y_label, series, [0, 2], aggregate_sha256=aggregate_sha256)
        series = []
        for path in ("B0", "B1", "B2"):
            points = []
            # Combined latency uses the frozen default NIC service point only;
            # service-rate sensitivity remains faceted in its own plots.
            for r in rows:
                if (r["path"] == path and r["messages"] == 32 and r["qps"] == 1
                        and r["dma_outstanding"] == 4 and r["dma_latency"] == 20
                        and r["completion_order"] == "in_order" and r["stall"] == "none"
                        and r["payload_size"] in (64, 1024, 4096, 16384)
                        and r.get("doorbell_to_last_payload_mean_cycles") is not None):
                    parameters = r.get("parameters") or {}
                    if path in {"B0", "B1"} and (
                            parameters.get("nic_wqe_fetch_bytes_per_cycle", 16) != 16
                            or parameters.get("nic_decode_cycles", 8) != 8):
                        continue
                    points.append((r["payload_size"], r["doorbell_to_last_payload_mean_cycles"]))
            if points:
                series.append((f"{path} ({levels[path]})", sorted(set(points))))
        if series:
            write_svg(root/"plots"/"combined-submission-latency.svg",
                "Doorbell to last payload: model-only B0/B1 vs RTL-only B2 (not hardware)",
                "payload bytes", "mean model cycles", series, [64, 1024, 4096, 16384], aggregate_sha256=aggregate_sha256)
    print("plots written from", len(rows), "validated rows")

if __name__ == "__main__": main()
