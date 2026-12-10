#!/usr/bin/env python3
"""Measure context cost: reading whole files vs Cartographer map + surgical reads.

Tokens are estimated as characters / 4 (a common rough ratio for code with English
identifiers). The same estimate is applied to both sides, so the ratio is what matters.
"""
import io
import contextlib
import os
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import map_workspace as m  # noqa: E402
import surgical_read as s  # noqa: E402

LIB = Path(os.path.dirname(os.__file__))


def run(mod, argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        mod.main(argv)
    return buf.getvalue()


def chars(path):
    return len(path.read_text(encoding="utf-8", errors="replace"))


TOTAL = [0, 0]  # whole-file tokens, Cartographer tokens, over all edit scenarios


def scenario(name, root, query, targets):
    """targets: list of (file, symbol) the agent must read/edit."""
    root = Path(root)
    # WITHOUT: list tree (approximated by the map's tree section cost is ignored -> favour baseline)
    # and open every file that contains a target, in full.
    files = sorted({root / f for f, _ in targets})
    baseline = sum(chars(f) for f in files)
    # WITH: one --query map + one surgical read per target symbol (default ±5 context).
    qmap = run(m, ["--path", str(root), "--query", query, "--engine", "python"])
    reads = "".join(run(s, ["--file", str(root / f), "--symbol", sym]) for f, sym in targets)
    ranked = re.findall(r"### \d+\. `([^`]+)`", qmap)
    hit = all(f in ranked for f, _ in targets)
    with_cost = len(qmap) + len(reads)
    TOTAL[0] += baseline
    TOTAL[1] += with_cost
    print(f"| {name} | {len(files)} file(s), {baseline // 4:,} | {with_cost // 4:,} "
          f"(map {len(qmap) // 4:,} + reads {len(reads) // 4:,}) | {100 * (1 - with_cost / baseline):.0f}% | "
          f"{'yes' if hit else 'NO'} |")


def exploration(name, root):
    root = Path(root)
    total = 0
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in m.DEFAULT_IGNORES]
        for f in files:
            if Path(f).suffix in (".py", ".md", ".rs", ".ts", ".js", ".go"):
                total += chars(Path(dirpath) / f)
    mp = run(m, ["--path", str(root), "--engine", "python", "--max-chars", "12000"])
    print(f"| {name} (read all source vs default map) | {total // 4:,} | {len(mp) // 4:,} | "
          f"{100 * (1 - len(mp) / total):.0f}% | n/a |")


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print("| Scenario | Without: whole files (≈tokens) | With Cartographer (≈tokens) | Saved | Target ranked in top 10 |")
    print("|---|---|---|---|---|")
    scenario("Fix JSON decoding of NaN (stdlib `json`)", LIB / "json", "decode json scanner number",
             [("decoder.py", "JSONObject")])
    scenario("Change HTTP cookie expiry parsing (stdlib `http`)", LIB / "http", "cookie expires parse",
             [("cookiejar.py", "http2time")])
    scenario("Edit email header folding (stdlib `email`)", LIB / "email", "header fold encode",
             # `--symbol Header` gives the big class's outline; the fold logic is in Header.encode.
             [("_header_value_parser.py", "_fold_as_ew"), ("header.py", "Header"), ("header.py", "Header.encode")])
    scenario("Fix argparse help formatting (stdlib, 1 big file)", LIB, "argparse help formatter",
             [("argparse.py", "HelpFormatter._format_usage")])
    print(f"| **All 4 edit tasks together** | {TOTAL[0] // 4:,} | {TOTAL[1] // 4:,} | "
          f"**{100 * (1 - TOTAL[1] / TOTAL[0]):.0f}%** | |")
    exploration("Explore stdlib `email` package", LIB / "email")
    exploration("Explore this repository", REPO)


if __name__ == "__main__":
    main()
