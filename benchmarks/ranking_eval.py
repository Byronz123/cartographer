#!/usr/bin/env python3
"""Measure how well `map_workspace.py --query` puts the right file on top.

Corpora: a Python standard library (site-packages excluded) and this repository.

The standard library changes between Python versions, so scores differ with it. The
reference numbers (README, CI gate) use CPython's `Lib/` at a pinned tag:

    git clone --depth 1 --branch v3.12.8 --filter=blob:none --sparse \
        https://github.com/python/cpython cpython && git -C cpython sparse-checkout set Lib
    python benchmarks/ranking_eval.py --stdlib cpython/Lib

Without --stdlib the running Python's own library is used, and a note says so.

    python benchmarks/ranking_eval.py                 # summary
    python benchmarks/ranking_eval.py --verbose       # every miss (holdout hidden)
    python benchmarks/ranking_eval.py --min-top1 0.8 --min-top5 0.95   # CI gate

Metrics: top-1 / top-5 = share of queries whose expected file is ranked first / in the
first five; MRR = mean reciprocal rank (0 when not in the top 10).
"""

import argparse
import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
os.environ.setdefault("CARTOGRAPHER_NO_CACHE", "1")
os.environ.setdefault("CARTOGRAPHER_NO_LOG", "1")
import map_workspace as m  # noqa: E402

TOP = 10
PINNED_TAG = "v3.12.8"
STDLIB = None  # set by --stdlib


def stdlib_root():
    return Path(STDLIB) if STDLIB else Path(os.path.dirname(os.__file__))


def corpus_infos(name):
    if name == "repo":
        root = REPO
        _, _, _, infos, _ = m.scan(root, m.UNLIMITED_DEPTH, "python")
        return infos
    root = stdlib_root()
    _, _, _, infos, _ = m.scan(root, m.UNLIMITED_DEPTH, "python")
    return {rel: info for rel, info in infos.items()
            if not rel.startswith(("site-packages/", "test/", "idlelib/", "lib2to3/", "tkinter/", "turtledemo/"))}


def evaluate(queries):
    cache = {}
    results = []
    for q in queries:
        infos = cache.get(q["corpus"])
        if infos is None:
            infos = cache[q["corpus"]] = corpus_infos(q["corpus"])
        expect = [e for e in q["expect"] if e in infos]
        if not expect:
            results.append((q, None, []))  # file absent in this Python version: not scored
            continue
        ranked, _terms = m.rank_files(infos, q["query"], TOP)
        files = [r[0] for r in ranked]
        rank = next((i + 1 for i, f in enumerate(files) if f in expect), 0)
        results.append((q, rank, files))
    return results


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--verbose", action="store_true", help="print every miss except holdout ones")
    ap.add_argument("--show-holdout", action="store_true",
                    help="with --verbose, also print holdout misses (never tune on them)")
    ap.add_argument("--min-top1", type=float, default=0.0)
    ap.add_argument("--min-top5", type=float, default=0.0)
    ap.add_argument("--stdlib", metavar="DIR",
                    help=f"CPython Lib/ folder to use as the stdlib corpus (reference: {PINNED_TAG})")
    args = ap.parse_args(argv)
    global STDLIB
    STDLIB = args.stdlib
    if STDLIB and not (Path(STDLIB) / "os.py").is_file():
        print(f"error: --stdlib {STDLIB} has no os.py; pass CPython's Lib/ folder", file=sys.stderr)
        return 2
    if STDLIB:
        print(f"stdlib corpus: {STDLIB}")
    else:
        print(f"stdlib corpus: this Python {sys.version.split()[0]} (unpinned; reference numbers use "
              f"CPython {PINNED_TAG}, see --stdlib)")
    queries = json.loads((REPO / "benchmarks" / "ranking_queries.json").read_text(encoding="utf-8"))["queries"]
    results = evaluate(queries)
    scored = [(q, r, f) for q, r, f in results if r is not None]
    n = len(scored) or 1
    top1 = sum(1 for _, r, _ in scored if r == 1) / n
    top5 = sum(1 for _, r, _ in scored if 1 <= r <= 5) / n
    mrr = sum(1.0 / r for _, r, _ in scored if r) / n
    for q, r, files in scored:
        if args.verbose and r != 1 and (args.show_holdout or q.get("kind") != "holdout"):
            got = ", ".join(files[:3]) or "(nothing)"
            print(f"  rank {r or '-':>2}  {q['query']!r} -> want {q['expect'][0]}; got {got}")
    skipped = len(results) - len(scored)
    print(f"queries={len(scored)} (skipped {skipped} absent in this Python)  "
          f"top-1={top1:.1%}  top-5={top5:.1%}  MRR={mrr:.3f}")
    for kind in sorted({q.get("kind", "named") for q, _, _ in scored}):
        sub = [r for q, r, _ in scored if q.get("kind", "named") == kind]
        k1 = sum(1 for r in sub if r == 1) / len(sub)
        k5 = sum(1 for r in sub if 1 <= r <= 5) / len(sub)
        print(f"  {kind:<8} n={len(sub):<3} top-1={k1:.1%}  top-5={k5:.1%}")
    if top1 < args.min_top1 or top5 < args.min_top5:
        print(f"FAIL: below gate (top-1 >= {args.min_top1:.0%}, top-5 >= {args.min_top5:.0%})")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
