"""Who rates what, and who may see what."""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import time
import unicodedata
from collections import Counter
from contextlib import contextmanager
from itertools import combinations
from pathlib import Path

from . import stats

FOLDER = ".ttaro"
HOLD = 1800  # seconds an item stays reserved for the rater who was given it


class DeskError(RuntimeError):
    """The desk refused. The message says why."""


def _key(name: str) -> str:
    """Kim, kim and " kim" are taken for one rater."""
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


def _note(text: str) -> str:
    text = " ".join((text or "").split())
    if len(text) > 2000:
        raise DeskError(f"Keep the text under 2,000 characters. This one has {len(text):,}.")
    return text


class Desk:
    def __init__(self, start="."):
        here = Path(start).resolve()
        self.root = next((p for p in (here, *here.parents) if (p / FOLDER / "desk.db").is_file()), None)
        if self.root is None:
            raise DeskError("There is no desk here. Make one with: ttaro init ITEMS --labels a,b")
        self.file = self.root / FOLDER / "desk.db"
        with self._db() as db:
            self.setup = json.loads(db.execute("select v from setup").fetchone()["v"])
        self.labels, self.k = self.setup["labels"], self.setup["raters"]

    @classmethod
    def create(cls, start, items: list[dict], labels: list[str], question: str = "", raters: int = 2, id_field: str | None = None, answer_field: str | None = None, mixed: bool = False) -> Desk:
        """``answer_field`` holds known answers. Items that have one go to every rater, as a check."""
        root = Path(start).resolve()
        if (root / FOLDER / "desk.db").exists():
            raise DeskError(f"There is already a desk in {root}.")
        labels = [x.strip() for x in labels]
        if len(labels) < 2 or len(set(labels)) != len(labels) or not all(labels):
            raise DeskError("Give at least two different labels.")
        if not 2 <= raters <= 20:
            raise DeskError("Each item needs 2 to 20 raters.")
        rows, seen = [], set()
        for n, r in enumerate(items, 1):
            d = {str(k): v for k, v in r.items() if k != answer_field}
            answer = r.get(answer_field) if answer_field else None
            answer = str(answer).strip() if answer not in (None, "") else None
            if answer is not None and answer not in labels:
                raise DeskError(f"Item {n} has the known answer {answer!r}, which is not one of the labels.")
            key = str(r.get(id_field) if id_field else n)
            if (id_field and id_field not in r) or key in seen:
                raise DeskError(f"Item {n} has no {id_field}, or shares it with another item.")
            if not {k for k in d if k != id_field}:
                raise DeskError(f"Item {n} has nothing to rate.")
            seen.add(key)
            data = json.dumps(d, ensure_ascii=False)
            try:
                data.encode()
            except UnicodeEncodeError:
                raise DeskError(f"Item {n} has a broken character, such as half of an emoji. Remove it and try again.") from None
            rows.append((key, data, answer))
        if answer_field and not any(a is not None for _, _, a in rows):
            raise DeskError(f"No item has a known answer in {answer_field!r}. Check the name of the field.")
        if all(a is not None for _, _, a in rows):
            raise DeskError("Every item has a known answer, so there is nothing left to rate.")
        (root / FOLDER).mkdir(exist_ok=True)
        (root / FOLDER / ".gitignore").write_text("*\n", encoding="utf-8")
        setup = {"labels": labels, "question": question.strip(), "raters": raters, "mixed": mixed, "seed": secrets.token_hex(8), "id_field": id_field}
        # Built under another name, so that a failure does not leave half a desk.
        new = root / FOLDER / f"new-{secrets.token_hex(4)}.db"
        db = sqlite3.connect(new)
        try:
            db.executescript(
                """create table item(id text primary key, n integer, data text, answer text, final text, by text, reason text);
                   create table rater(name text primary key, family text);
                   create table rating(item text, rater text, label text, note text, at real, primary key(item, rater));
                   create table hold(item text, rater text, until real, primary key(item, rater));
                   create table setup(v text);"""
            )
            db.executemany("insert into item(id, n, data, answer) values (?,?,?,?)", [(k, n, d, a) for n, (k, d, a) in enumerate(rows)])
            db.execute("insert into setup values (?)", (json.dumps(setup, ensure_ascii=False),))
            db.commit()
            db.close()
            if (root / FOLDER / "desk.db").exists():
                raise DeskError(f"There is already a desk in {root}.")
            new.rename(root / FOLDER / "desk.db")
        except BaseException:
            db.close()
            new.unlink(missing_ok=True)
            raise
        return cls(root)

    @contextmanager
    def _db(self, write: bool = False):
        db = sqlite3.connect(self.file, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            if write:
                db.execute("begin immediate")
            yield db
            if write:
                db.execute("commit")
        except BaseException:
            if db.in_transaction:
                db.execute("rollback")
            raise
        finally:
            db.close()

    # Rating

    def join(self, name: str, family: str = "") -> str:
        """``family`` is the model family of an agent. Leave it empty for a person. Returns the name to use from here on."""
        name, family = name.strip(), family.strip().lower()
        if not 1 <= len(name) <= 60 or not name.isprintable():
            raise DeskError("A rater needs a name of 1 to 60 characters.")
        with self._db(True) as db:
            r = db.execute("select family from rater where name = ?", (name,)).fetchone()
            if r and r["family"] != family:
                raise DeskError(f"{name} is already a rater, as {r['family'] or 'a person'}. Use another name.")
            if not r and (twin := next((x["name"] for x in db.execute("select name from rater") if _key(x["name"]) == _key(name)), None)):
                raise DeskError(f"{twin} is already a rater. Type the name exactly like that, or use a clearly different one.")
            db.execute("insert or ignore into rater values (?,?)", (name, family))
        return name

    def _rater(self, db, name: str) -> sqlite3.Row:
        r = db.execute("select * from rater where name = ?", (name,)).fetchone()
        if r is None:
            raise DeskError(f"{name} has not joined this desk.")
        return r

    def _order(self, rater: str, item: str) -> str:
        return hashlib.sha256(f"{self.setup['seed']}\0{rater}\0{item}".encode()).hexdigest()

    def _open(self, db, me: sqlite3.Row, item: sqlite3.Row, others: list[tuple[str, str]]) -> bool:
        """Whether this rater may take this item. ``others`` are (name, family) of those who have or hold it."""
        if item["answer"] is not None:
            return True
        if len(others) >= self.k:
            return False
        return not (self.setup["mixed"] and me["family"] and me["family"] in {f for _, f in others})

    def next(self, rater: str) -> dict | None:
        """The next item for this rater, in an order of their own, or None. Says nothing about other raters."""
        now = time.time()
        with self._db(True) as db:
            me = self._rater(db, rater)
            db.execute("delete from hold where until < ?", (now,))
            taken: dict[str, dict[str, str]] = {}
            for t in ("rating", "hold"):
                for r in db.execute(f"select t.item, t.rater, r.family from {t} t join rater r on r.name = t.rater"):
                    taken.setdefault(r["item"], {})[r["rater"]] = r["family"]
            mine = {r["item"] for r in db.execute("select item from rating where rater = ?", (rater,))}
            held = {r["item"] for r in db.execute("select item from hold where rater = ?", (rater,))}
            best = None
            for i in db.execute("select * from item where final is null"):
                others = [(a, f) for a, f in taken.get(i["id"], {}).items() if a != rater]
                if i["id"] not in mine and self._open(db, me, i, others):
                    rank = (i["id"] not in held, self._order(rater, i["id"]))
                    if best is None or rank < best[0]:
                        best = (rank, i)
            if best is None:
                return None
            i = best[1]
            db.execute("insert or replace into hold values (?,?,?)", (i["id"], rater, now + HOLD))
        return {"item": i["id"], "content": json.loads(i["data"]), "question": self.setup["question"], "labels": self.labels, "done_by_you": len(mine)}

    def rate(self, rater: str, item: str, label: str, note: str = "") -> None:
        """Give or change your own label. It can be changed until the item has all its ratings."""
        if label not in self.labels:
            raise DeskError(f"The label must be one of: {', '.join(self.labels)}.")
        note = _note(note)
        with self._db(True) as db:
            me = self._rater(db, rater)
            i = db.execute("select * from item where id = ?", (str(item),)).fetchone()
            if i is None:
                raise DeskError(f"There is no item {item}.")
            rated = db.execute("select t.rater, r.family from rating t join rater r on r.name = t.rater where t.item = ?", (i["id"],)).fetchall()
            before = any(r["rater"] == rater for r in rated)
            if i["answer"] is None and (len(rated) >= self.k or i["final"] is not None):
                raise DeskError("This item already has all its ratings, so labels can no longer change.")
            if not before:
                held = db.execute("select 1 from hold where item = ? and rater = ? and until >= ?", (i["id"], rater, time.time())).fetchone()
                if not held:
                    raise DeskError("This item is not reserved for you, or the 30 minutes are over. Ask for the next item, or reload the page.")
            db.execute("insert or replace into rating values (?,?,?,?,?)", (i["id"], me["name"], label, note, time.time()))
            db.execute("delete from hold where item = ? and rater = ?", (i["id"], rater))
            if i["answer"] is None:
                labels = [r["label"] for r in db.execute("select label from rating where item = ?", (i["id"],))]
                if len(labels) == self.k and len(set(labels)) == 1:
                    db.execute("update item set final = ?, by = 'agreement' where id = ?", (labels[0], i["id"]))

    # Settling disagreements

    def next_dispute(self, judge: str) -> dict | None:
        """An item whose raters disagree and that the judge did not rate. Names are left out."""
        with self._db() as db:
            names = [r["name"] for r in db.execute("select name from rater") if _key(r["name"]) == _key(judge)]
            rows = db.execute(
                f"""select i.* from item i where i.final is null and i.answer is null
                   and (select count(*) from rating where item = i.id) >= ? and not exists (select 1 from rating where item = i.id and rater in ({",".join("?" * len(names))})) order by i.n""", (self.k, *names)).fetchall()
            if not rows:
                return None
            i = rows[0]
            given = db.execute("select * from rating where item = ?", (i["id"],)).fetchall()
        given.sort(key=lambda r: self._order(r["rater"], "dispute" + i["id"]))
        return {"item": i["id"], "content": json.loads(i["data"]), "question": self.setup["question"], "labels": self.labels,
                "ratings": [{"rater": f"rater {n}", "label": r["label"], "note": r["note"]} for n, r in enumerate(given, 1)], "left": len(rows)}

    def settle(self, judge: str, item: str, label: str, reason: str) -> None:
        judge = judge.strip()
        if not judge:
            raise DeskError("Say who decides.")
        if label not in self.labels:
            raise DeskError(f"The label must be one of: {', '.join(self.labels)}.")
        reason = _note(reason)
        if len(reason) < 3:
            raise DeskError("Give a reason for the decision.")
        with self._db(True) as db:
            i = db.execute("select * from item where id = ?", (str(item),)).fetchone()
            who = [r["rater"] for r in db.execute("select rater from rating where item = ?", (str(item),))]
            if i is None or i["final"] is not None or i["answer"] is not None or len(who) < self.k:
                raise DeskError(f"Item {item} is not waiting for a decision.")
            if _key(judge) in {_key(w) for w in who}:
                raise DeskError(f"{judge} rated this item, so someone else has to decide.")
            db.execute("update item set final = ?, by = ?, reason = ? where id = ?", (label, judge, reason, i["id"]))

    # Results

    def status(self) -> dict:
        with self._db() as db:
            items = db.execute("select i.*, (select count(*) from rating where item = i.id) as c from item i where answer is null").fetchall()
            raters = db.execute("select r.name, r.family, (select count(*) from rating where rater = r.name) as c from rater r order by r.rowid").fetchall()
            checks = db.execute("select count(*) as c from item where answer is not null").fetchone()["c"]
        return {
            "items": len(items), "settled": sum(i["final"] is not None for i in items), "waiting_for_a_decision": sum(i["final"] is None and i["c"] >= self.k for i in items),
            "waiting_for_ratings": sum(i["c"] < self.k for i in items), "check_items": checks, "ratings_per_item": self.k,
            "raters": [{"name": r["name"], "is": r["family"] or "person", "ratings": r["c"]} for r in raters]}

    def report(self) -> dict:
        """Agreement on finished items. No single item can be read off it."""
        with self._db() as db:
            fam = {r["name"]: r["family"] for r in db.execute("select * from rater")}
            items = {i["id"]: i for i in db.execute("select * from item")}
            by: dict[str, dict[str, str]] = {}
            for r in db.execute("select * from rating order by rater"):
                by.setdefault(r["item"], {})[r["rater"]] = r["label"]
        done = {k: v for k, v in by.items() if items[k]["answer"] is None and len(v) >= self.k}
        pairs: dict[tuple[str, str], list[tuple[str, str]]] = {}
        for v in done.values():
            for a, b in combinations(sorted(v), 2):
                pairs.setdefault((a, b), []).append((v[a], v[b]))
        shared = sum(1 for v in done.values() if any(n > 1 for f, n in Counter(fam[r] for r in v).items() if f))
        checks = {k: i["answer"] for k, i in items.items() if i["answer"] is not None}
        raters = []
        for r in fam:
            given = [(k, v[r]) for k, v in by.items() if r in v]
            hits = [checks[k] == x for k, x in given if k in checks]
            raters.append({"name": r, "is": fam[r] or "person", "ratings": len(given), "labels": dict(Counter(x for k, x in given if k not in checks)),
                           "checks_right": sum(hits), "checks": len(hits), "check_interval": stats.wilson(sum(hits), len(hits)) if hits else None})
        both_wrong = same_wrong = 0
        for k, answer in checks.items():
            agents = [x for r, x in by.get(k, {}).items() if fam[r]]
            for a, b in combinations(agents, 2):
                if a != answer and b != answer:
                    both_wrong += 1
                    same_wrong += a == b
        finals = Counter(i["final"] for i in items.values() if i["final"] is not None)
        return self.status() | {
            "agreement": stats.summary([list(v.values()) for v in done.values()], len(self.labels)),
            "pairs": [{"raters": p, "same_family": bool(fam[p[0]]) and fam[p[0]] == fam[p[1]], "items": len(x), "agreement": sum(a == b for a, b in x) / len(x), "kappa": stats.kappa(x)} for p, x in sorted(pairs.items())],
            "rater_detail": raters, "final_labels": {x: finals[x] for x in self.labels}, "items_rated_within_one_family": shared, "finished": len(done),
            "agents_both_wrong": both_wrong, "agents_both_wrong_same_answer": same_wrong}

    def export(self, partial: bool = False) -> list[dict]:
        """Every item with its final label and who said what. Refused while ratings are still coming in."""
        s = self.status()
        if not partial and s["settled"] < s["items"]:
            raise DeskError(f"{s['items'] - s['settled']} items are not settled yet. Use --partial to export the settled ones.")
        out = []
        with self._db() as db:
            for i in db.execute("select * from item where final is not null order by n").fetchall():
                rs = db.execute("select * from rating where item = ? order by rater", (i["id"],)).fetchall()
                out.append({"item": i["id"], "final": i["final"], "decided_by": i["by"], "reason": i["reason"] or "", "ratings": {r["rater"]: r["label"] for r in rs},
                            "notes": {r["rater"]: r["note"] for r in rs if r["note"]}, "content": json.loads(i["data"])})
        return out
