from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sqlite3
import sys
import webbrowser
from pathlib import Path

from . import __version__, items
from .desk import FOLDER, Desk, DeskError


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="ttaro", description="Independent double rating by people and AI agents.")
    ap.add_argument("--version", action="version", version=__version__)
    ap.add_argument("--dir", default=".", help="the folder with the desk (default: here)")
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="COMMAND")

    def cmd(name, text):
        return sub.add_parser(name, help=text, description=text)

    p = cmd("init", "make a desk from a file of items")
    p.add_argument("items", type=Path, help=".csv, .tsv, .jsonl or .ris")
    p.add_argument("--labels", required=True, help="separated by commas, such as include,exclude")
    p.add_argument("--question", default="", help="what raters decide, or a path to a text file with the criteria")
    p.add_argument("--raters", type=int, default=2, help="ratings per item (default: 2)")
    p.add_argument("--id", help="the field that identifies an item (default: numbered)")
    p.add_argument("--answers", metavar="FIELD", help="a field with known answers. Raters do not see it. Items that have one go to every rater, as a check")
    p.add_argument("--mixed", action="store_true", help="never give one item to two agents of the same model family")
    p = cmd("rate", "rate in the browser, as a person")
    p.add_argument("--as", dest="name", required=True)
    p.add_argument("--no-browser", action="store_true", help="only print the address")
    p = cmd("settle", "decide the items on which raters disagree, in the browser")
    p.add_argument("--as", dest="name", required=True)
    p.add_argument("--no-browser", action="store_true", help="only print the address")
    p = cmd("serve", "give one agent a seat over MCP")
    p.add_argument("--as", dest="name", required=True)
    p.add_argument("--family", required=True, help="model family, such as claude or gpt")
    p.add_argument("--settle", action="store_true", help="this agent settles disagreements instead of rating")
    cmd("status", "show progress")
    cmd("report", "show agreement and checks").add_argument("--json", action="store_true")
    p = cmd("export", "write final labels with every rating")
    p.add_argument("file", type=Path, help=".csv or .jsonl")
    p.add_argument("--partial", action="store_true", help="only the items settled so far")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    try:
        return go(a)
    except (DeskError, OSError, ValueError, csv.Error, sqlite3.Error) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


def _n(x) -> str:
    return "not defined" if x is None else f"{x:.2f}"


def _cell(c):
    """A spreadsheet would run a cell that starts like a formula. Numbers such as -1 stay as they are."""
    risky = isinstance(c, str) and c[:1] in "=+-@" and c[1:2] and not re.fullmatch(r"[+-]\d[\d.,]*%?", c)
    return "'" + c if risky else c


def text(r: dict) -> str:
    s, out = r["agreement"], []
    out.append(f"{r['finished']} of {r['items']} items have all {r['ratings_per_item']} ratings. {r['waiting_for_a_decision']} wait for a decision, {r['settled']} are settled.")
    if s["items"]:
        out += ["", "Agreement before settling, with 95% intervals"]
        for k, name in (("agreement", "raw agreement"), ("alpha", "Krippendorff's alpha"), ("ac1", "Gwet's AC1")):
            v = s[k]
            out.append(f"  {name:<22}{_n(v['value'])}" + (f"  ({v['low']:.2f} to {v['high']:.2f})" if v["low"] is not None else ""))
        if s["agreement"]["low"] is None:
            out.append("  No interval: it needs items that differ in how far raters agree. With few items, the true value can be quite different.")
        if s["alpha"]["value"] is None:
            out.append("  Alpha needs at least two labels in use.")
        elif s["ac1"]["value"] - s["alpha"]["value"] > 0.2:
            out.append("  Alpha is well below AC1, which happens when one label is much more common. Report both.")
        out += ["", "Pairs"]
        for p in r["pairs"]:
            out.append(f"  {' and '.join(p['raters'])}: {p['agreement']:.0%} agree on {p['items']}, Cohen's kappa {_n(p['kappa'])}" + (", same model family" if p["same_family"] else ""))
    out += ["", "Raters"]
    for x in r["rater_detail"]:
        c = f", checks {x['checks_right']} of {x['checks']} right ({x['check_interval'][0]:.0%} to {x['check_interval'][1]:.0%})" if x["checks"] else ""
        out.append(f"  {x['name']} ({x['is']}): {x['ratings']} ratings, " + (", ".join(f"{k} {v}" for k, v in x["labels"].items()) or "none on normal items") + c)
    if any(r["final_labels"].values()):
        out += ["", "Final labels: " + ", ".join(f"{k} {v}" for k, v in r["final_labels"].items())]
    if r["items_rated_within_one_family"]:
        out += ["", f"Warning: {r['items_rated_within_one_family']} items were rated by agents of the same model family. They tend to make the same mistakes,",
                "so their agreement can look better than it is. Add a person, or at least use --mixed."]
    if r["agents_both_wrong"]:
        out += ["", f"On check items, two agents were both wrong {r['agents_both_wrong']} times and gave the same wrong answer in {r['agents_both_wrong_same_answer']}."]
    return "\n".join(out)


def go(a) -> int:
    if a.cmd == "init":
        q = a.question
        if os.path.isfile(q):  # unlike Path.is_file, never fails on a long question
            q = items.load(q)
        elif q.strip().lower().endswith((".txt", ".md")):
            raise DeskError(f"There is no file {q}. Give the criteria as text, or a path to a text file.")
        d = Desk.create(a.dir, items.read(a.items), a.labels.split(","), q, a.raters, a.id, a.answers, a.mixed)
        s = d.status()
        print(f"The desk is in {d.root / FOLDER}: {s['items']} items, {a.raters} ratings each" + (f", plus {s['check_items']} check items for everyone." if s["check_items"] else "."))
        return 0
    if a.cmd == "serve":
        from .mcp_server import build

        build(a.dir, a.name, a.family, a.settle).run()
        return 0
    d = Desk(a.dir)
    if a.cmd in ("rate", "settle"):
        from .web import serve

        name = d.join(a.name) if a.cmd == "rate" else a.name.strip()
        s, url = serve(d, name, a.cmd == "settle")
        print(f"Open {url}\nPress Ctrl+C to stop. Everything is saved as you go.", flush=True)
        if not a.no_browser:
            webbrowser.open(url)
        try:
            s.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            s.server_close()
    elif a.cmd == "status":
        s = d.status()
        print(f"{s['settled']} of {s['items']} items settled. {s['waiting_for_ratings']} need ratings, {s['waiting_for_a_decision']} need a decision.")
        for r in s["raters"]:
            print(f"  {r['name']} ({r['is']}): {r['ratings']}")
    elif a.cmd == "report":
        r = d.report()
        print(json.dumps(r, indent=2, ensure_ascii=False) if a.json else text(r))
    elif a.cmd == "export":
        rows = d.export(a.partial)
        if a.file.exists():
            raise DeskError(f"{a.file} already exists.")
        if a.file.suffix == ".jsonl":
            a.file.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
        elif a.file.suffix == ".csv":
            names = sorted({n for r in rows for n in r["ratings"]})
            fields = list(dict.fromkeys(k for r in rows for k in r["content"]))
            with a.file.open("w", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f)
                w.writerow(["item", "final", "decided_by", "reason", *(f"rating: {n}" for n in names), *(f"note: {n}" for n in names), *(f"content: {k}" for k in fields)])
                for r in rows:
                    line = [r["item"], r["final"], r["decided_by"], r["reason"], *(r["ratings"].get(n, "") for n in names), *(r["notes"].get(n, "") for n in names), *(r["content"].get(k, "") for k in fields)]
                    w.writerow([_cell(c) for c in line])
        else:
            raise DeskError("Export to a .csv or .jsonl file.")
        print(f"Wrote {len(rows)} items to {a.file}.")
    return 0
