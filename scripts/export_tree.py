"""Export a session's search tree — ASCII to stdout, optionally Graphviz DOT.

Reads workspace/sessions/<session>/node_*/node.json and renders the tree the
Judge actually grew: which node each child branched from, at which stage,
what parameters it changed, and the WNS it achieved. The best node is
marked with '*'; failed nodes with 'x'.

    python3 scripts/export_tree.py <session_name>
    python3 scripts/export_tree.py <session_name> --dot tree.dot
    dot -Tpdf tree.dot -o tree.pdf     # render (needs graphviz)
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SESSIONS = ROOT / "workspace" / "sessions"


def load_nodes(session_dir: Path) -> dict[str, dict]:
    nodes = {}
    for f in sorted(session_dir.glob("node_*/node.json")):
        n = json.loads(f.read_text())
        nodes[n["node_id"]] = n
    return nodes


def label(n: dict, best_id: str | None) -> str:
    wns = n.get("post_route_wns")
    mark = "*" if n["node_id"] == best_id else ("x" if n.get("error") else " ")
    changed = ", ".join(
        f"{k}={v}"
        for params in (n.get("stage_params_decided") or {}).values()
        for k, v in params.items()) or "ORFS defaults"
    stage = n.get("branch_stage") or "full flow"
    wns_s = f"{wns:+.4f}" if isinstance(wns, (int, float)) else "FAILED"
    return f"{mark} {n['node_id']} [{stage}] WNS={wns_s}  ({changed})"


def print_ascii(nodes: dict[str, dict], best_id: str | None) -> None:
    children: dict[str | None, list[str]] = {}
    for nid, n in nodes.items():
        children.setdefault(n.get("parent_id"), []).append(nid)

    def walk(nid: str, prefix: str, is_last: bool) -> None:
        branch = "`-- " if is_last else "|-- "
        print(prefix + branch + label(nodes[nid], best_id))
        kids = children.get(nid, [])
        ext = "    " if is_last else "|   "
        for i, kid in enumerate(kids):
            walk(kid, prefix + ext, i == len(kids) - 1)

    for i, root in enumerate(children.get(None, [])):
        print(label(nodes[root], best_id))
        kids = children.get(root, [])
        for j, kid in enumerate(kids):
            walk(kid, "", j == len(kids) - 1)


def write_dot(nodes: dict[str, dict], best_id: str | None, out: Path) -> None:
    lines = ["digraph agenticpd_tree {",
             '  rankdir=TB; node [shape=box, fontname="monospace"];']
    for nid, n in nodes.items():
        wns = n.get("post_route_wns")
        wns_s = f"{wns:+.4f}" if isinstance(wns, (int, float)) else "FAILED"
        color = ("green" if nid == best_id
                 else "red" if n.get("error") else "black")
        lines.append(
            f'  "{nid}" [label="{nid}\\n{n.get("branch_stage") or "full flow"}'
            f'\\nWNS {wns_s}", color={color}];')
        if n.get("parent_id"):
            stage = n.get("branch_stage") or ""
            lines.append(f'  "{n["parent_id"]}" -> "{nid}" [label="{stage}"];')
    lines.append("}")
    out.write_text("\n".join(lines) + "\n")
    print(f"wrote {out}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("session_name")
    ap.add_argument("--dot", type=Path, default=None,
                    help="also write a Graphviz DOT file here")
    args = ap.parse_args()

    session_dir = SESSIONS / args.session_name
    nodes = load_nodes(session_dir)
    if not nodes:
        raise SystemExit(f"no node_*/node.json under {session_dir}")

    summary = session_dir / "session_summary.json"
    best_id = (json.loads(summary.read_text()).get("best_node")
               if summary.exists() else None)

    print_ascii(nodes, best_id)
    n_ok = sum(1 for n in nodes.values() if not n.get("error"))
    print(f"\n{len(nodes)} nodes ({n_ok} ok), best = {best_id or '?'}")
    if args.dot:
        write_dot(nodes, best_id, args.dot)


if __name__ == "__main__":
    main()
