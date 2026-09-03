"""Summarize completed tree-search sessions into one table.

Scans workspace/sessions/*/session_summary.json and prints, per session, the
design/platform/backbone, iteration counts, the node-0 (ORFS-default)
baseline WNS, the best WNS found, and the improvement. Optional
name filters restrict the listing:

    python3 scripts/summarize_sessions.py            # everything
    python3 scripts/summarize_sessions.py gcd ibex   # substring filters
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SESSIONS = ROOT / "workspace" / "sessions"


def fmt(x: float | None) -> str:
    return "-" if x is None else f"{x:+.4f}"


def main() -> None:
    filters = sys.argv[1:]
    rows = []
    for summary_file in sorted(SESSIONS.glob("*/session_summary.json")):
        name = summary_file.parent.name
        if filters and not any(f in name for f in filters):
            continue
        s = json.loads(summary_file.read_text())
        nodes = s.get("nodes") or []
        baseline = nodes[0].get("post_route_wns") if nodes else None
        # search objective (GR WNS under the default GR-proxy protocol);
        # older summaries only carry best_post_route_wns
        best = s.get("best_search_wns", s.get("best_post_route_wns"))
        post_dr = s.get("best_post_route_wns")
        improvement = (best - baseline
                       if isinstance(best, (int, float))
                       and isinstance(baseline, (int, float)) else None)
        rows.append((
            name,
            s.get("design", "?"),
            s.get("platform", "?"),
            s.get("backbone", "?"),
            f"{s.get('num_iterations', '?')}/{s.get('num_failed', '?')}",
            fmt(baseline),
            fmt(best),
            fmt(improvement),
            fmt(post_dr),
            s.get("best_node", "?"),
        ))

    if not rows:
        print(f"no completed sessions under {SESSIONS}"
              + (f" matching {filters}" if filters else ""))
        return

    headers = ("session", "design", "pdk", "backbone", "iters/fail",
               "node0 WNS", "best WNS", "delta", "post-DR", "best node")
    widths = [max(len(h), *(len(str(r[i])) for r in rows))
              for i, h in enumerate(headers)]
    line = "  ".join(h.ljust(w) for h, w in zip(headers, widths))
    print(line)
    print("-" * len(line))
    for r in rows:
        print("  ".join(str(c).ljust(w) for c, w in zip(r, widths)))
    print(f"\n{len(rows)} session(s). WNS: less negative / more positive = "
          "better; delta = best - node0 (in-search values); post-DR = final "
          "signoff WNS of the incumbent.")


if __name__ == "__main__":
    main()
