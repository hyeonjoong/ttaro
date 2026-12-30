"""Reading items from CSV, TSV, JSONL and RIS files."""

from __future__ import annotations

import csv
import json
import re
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
        if tag == "ER":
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


def read(path) -> list[dict]:
    path = Path(path)
    kind = path.suffix.lower()
    text = path.read_text(encoding="utf-8-sig")
    if kind in (".csv", ".tsv"):
        rows = list(csv.DictReader(text.splitlines(keepends=True), delimiter="\t" if kind == ".tsv" else ","))
        if any(None in r for r in rows):
            raise ValueError(f"{path.name} has a row with more cells than the header.")
        rows = [{k: v for k, v in r.items() if v not in (None, "")} for r in rows]
    elif kind == ".jsonl":
        rows = [json.loads(line) for line in text.splitlines() if line.strip()]
    elif kind == ".ris":
        rows = _ris(text)
    else:
        raise ValueError("Items can be .csv, .tsv, .jsonl or .ris.")
    if not rows or not all(isinstance(r, dict) and r for r in rows):
        raise ValueError(f"{path.name} has no items, or some are empty.")
    return rows
