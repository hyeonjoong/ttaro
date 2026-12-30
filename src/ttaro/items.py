"""Reading items from CSV, TSV, JSONL and RIS files."""

from __future__ import annotations

import csv
import io
import json
import re
from collections import Counter
from pathlib import Path

RIS = {"TI": "title", "T1": "title", "AB": "abstract", "N2": "abstract", "AU": "authors", "A1": "authors", "PY": "year", "Y1": "year", "JO": "journal", "T2": "journal", "JF": "journal",
       "DO": "doi", "KW": "keywords", "ID": "id", "AN": "accession"}


def _ris(text: str) -> list[dict]:
    out, now, last = [], {}, None
    for line in text.splitlines():
        m = re.match(r"([A-Z][A-Z0-9])  - ?(.*)$", line)
        if not m:
            if last and line.strip():
                now[last] += " " + line.strip()
            continue
        tag, value = m[1], m[2].strip()
        if tag in ("ER", "TY"):  # some files leave out ER
            if now:
                out.append(now)
            now, last = {}, None
            continue
        last = RIS.get(tag)
        if not last or not value:
            last = None
        elif last in ("authors", "keywords") and last in now:
            now[last] += "; " + value
        elif last in now:
            last = None  # the first title or journal wins
        else:
            now[last] = value
    return out + ([now] if now else [])


def load(path) -> str:
    try:
        return Path(path).read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError(f"{Path(path).name} is not UTF-8 text. Save it as UTF-8 and try again.") from None


def _jsonl(name: str, text: str) -> list:
    out = []
    for n, line in enumerate(text.split("\n"), 1):
        if line.strip():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError as e:
                raise ValueError(f"{name}, line {n} is not valid JSON: {e.msg}.") from None
    return out


def read(path) -> list[dict]:
    path = Path(path)
    kind = path.suffix.lower()
    text = load(path)
    if kind in (".csv", ".tsv"):
        csv.field_size_limit(10**9)  # the default refuses a full text
        # Not splitlines: it would also split a cell at characters such as U+2028.
        table = csv.DictReader(io.StringIO(text, newline=""), delimiter="\t" if kind == ".tsv" else ",")
        rows = list(table)
        if twice := [k for k, n in Counter(table.fieldnames or []).items() if n > 1 and k]:
            raise ValueError(f"{path.name} has more than one column called {twice[0]}. Rename one, or its content is lost.")
        if any(None in r for r in rows):
            raise ValueError(f"{path.name} has a row with more cells than the header.")
        rows = [{k: v for k, v in r.items() if v not in (None, "")} for r in rows]
        rows = [r for r in rows if r]  # spreadsheets leave rows of empty cells at the end
    elif kind == ".jsonl":
        rows = _jsonl(path.name, text)
    elif kind == ".ris":
        rows = _ris(text)
    else:
        raise ValueError("Items can be .csv, .tsv, .jsonl or .ris.")
    if not rows or not all(isinstance(r, dict) and r for r in rows):
        raise ValueError(f"{path.name} has no items, or some are empty.")
    return rows
