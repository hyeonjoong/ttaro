import asyncio
import json
import sys
import threading
import urllib.error
import urllib.request

import pytest

from ttaro import Desk, DeskError, stats
from ttaro import items as reader
from ttaro.cli import main, text
from ttaro.web import serve

ITEMS = [{"title": f"Paper {i}"} for i in range(1, 7)]


def desk(tmp_path, items=ITEMS, **k):
    return Desk.create(tmp_path, items, ["include", "exclude", "unsure"], "Is it a trial?", **k)


def work(d, name, label, family=""):
    """Rate until nothing is left. ``label`` maps an item id to a label."""
    d.join(name, family)
    seen = []
    while i := d.next(name):
        d.rate(name, i["item"], label(i["item"]) if callable(label) else label, f"note by {name}")
        seen.append(i["item"])
    return seen


# Statistics, against published or hand-worked values


def test_krippendorff_published_example():
    """Krippendorff (2011), Computing Krippendorff's Alpha-Reliability: four observers, twelve units, nominal alpha 0.743."""
    o = None
    rows = [[1, 2, 3, 3, 2, 1, 4, 1, 2, o, o, o], [1, 2, 3, 3, 2, 2, 4, 1, 2, 5, o, 3], [o, 3, 3, 3, 2, 3, 4, 2, 2, 5, 1, o], [1, 2, 3, 3, 2, 4, 4, 1, 2, 5, 1, o]]
    assert stats.alpha([[x for x in c if x is not None] for c in zip(*rows, strict=True)]) == pytest.approx(0.743, abs=0.0005)


def test_two_by_two_by_hand():
    pairs = [("y", "y")] * 20 + [("y", "n")] * 5 + [("n", "y")] * 10 + [("n", "n")] * 15
    assert stats.agreement(pairs) == pytest.approx(0.7)
    assert stats.kappa(pairs) == pytest.approx(0.4)
    assert stats.ac1(pairs, 2) == pytest.approx((0.7 - 0.495) / 0.505)


def test_edges():
    same = [("y", "y")] * 5
    assert stats.kappa(same) is None and stats.alpha(same) is None and stats.ac1(same, 2) == 1
    assert stats.kappa([]) is None and stats.agreement([]) is None
    assert stats.summary([], 2)["alpha"]["value"] is None
    s = stats.summary([("y", "y")] * 30 + [("y", "n")] * 10 + [("n", "n")] * 20, 2)
    assert all(s[k]["low"] < s[k]["value"] < s[k]["high"] for k in ("agreement", "alpha", "ac1"))
    assert stats.wilson(0, 0) == (0.0, 1.0)
    assert stats.wilson(8, 10) == pytest.approx((0.490, 0.943), abs=0.001)


# The desk


def test_two_raters_agree_and_disagree(tmp_path):
    d = desk(tmp_path)
    a = work(d, "ann", "include")
    b = work(d, "scout", lambda i: "exclude" if i == "3" else "include", "claude")
    assert sorted(a) == sorted(b) == list("123456") and a != b
    s = d.status()
    assert (s["settled"], s["waiting_for_a_decision"], s["waiting_for_ratings"]) == (5, 1, 0)
    with pytest.raises(DeskError, match="1 items are not settled"):
        d.export()
    q = d.next_dispute("bob")
    assert q["item"] == "3" and {r["label"] for r in q["ratings"]} == {"include", "exclude"}
    assert "ann" not in str([r["rater"] for r in q["ratings"]])
    assert d.next_dispute("ann") is None
    with pytest.raises(DeskError, match="someone else"):
        d.settle("ann", "3", "include", "because I said so")
    with pytest.raises(DeskError, match="reason"):
        d.settle("bob", "3", "include", "")
    d.settle("bob", "3", "exclude", "not a trial")
    with pytest.raises(DeskError, match="not waiting"):
        d.settle("bob", "3", "include", "changed my mind")
    rows = d.export()
    assert len(rows) == 6 and rows[2]["decided_by"] == "bob" and rows[2]["ratings"] == {"ann": "include", "scout": "exclude"}


def test_raters_learn_nothing_about_each_other(tmp_path):
    d = desk(tmp_path)
    work(d, "ann", "unsure")
    d.join("bob")
    i = d.next("bob")
    assert set(i) == {"item", "content", "question", "labels", "done_by_you"}
    assert "ann" not in json.dumps(i) and d.next_dispute("bob") is None
    with pytest.raises(DeskError, match="not settled"):
        d.export()
    assert d.export(partial=True) == []


def test_no_more_ratings_than_needed(tmp_path):
    d = desk(tmp_path)
    for n in ("a", "b", "c"):
        d.join(n)
    held = [d.next(n) for n in ("a", "b", "c") for _ in range(1)]
    assert all(held)
    for n in ("a", "b", "c"):
        work(d, n, "include")
    assert sum(r["ratings"] for r in d.status()["raters"]) == 12 and d.status()["settled"] == 6


def test_reservation_and_changes(tmp_path, monkeypatch):
    d = desk(tmp_path, ITEMS[:1])
    for n in ("a", "b", "c"):
        d.join(n)
    assert d.next("a")["item"] == d.next("a")["item"] == "1"
    d.next("b")
    assert d.next("c") is None
    with pytest.raises(DeskError, match="not reserved"):
        d.rate("c", "1", "include")
    d.rate("a", "1", "include")
    d.rate("a", "1", "exclude")
    import ttaro.desk as m

    now = m.time.time()
    monkeypatch.setattr(m.time, "time", lambda: now + m.HOLD + 1)
    with pytest.raises(DeskError, match="30 minutes"):
        d.rate("b", "1", "exclude")
    assert d.next("c")["item"] == "1"
    d.rate("c", "1", "exclude")
    with pytest.raises(DeskError, match="no longer change"):
        d.rate("a", "1", "include")
    assert d.export()[0]["final"] == "exclude"


def test_report_numbers_match_a_hand_count(tmp_path):
    d = desk(tmp_path, raters=3)
    work(d, "a", lambda i: "include" if i < "4" else "exclude")
    work(d, "b", lambda i: "include" if i < "4" else "exclude")
    work(d, "c", lambda i: "include" if i < "5" else "exclude")
    r = d.report()
    units = [["include"] * 3] * 3 + [["exclude", "exclude", "include"]] + [["exclude"] * 3] * 2
    # Five items agree fully, one has 1 of 3 pairs in agreement.
    assert r["agreement"]["agreement"]["value"] == pytest.approx((5 + 1 / 3) / 6)
    assert r["agreement"]["alpha"]["value"] == pytest.approx(stats.alpha(units)) == pytest.approx(1 - 17 * 2 / (2 * 10 * 8))
    assert {p["raters"]: round(p["agreement"], 3) for p in r["pairs"]} == {("a", "b"): 1.0, ("a", "c"): 0.833, ("b", "c"): 0.833}


def test_mixed_keeps_families_apart(tmp_path):
    d = desk(tmp_path, mixed=True)
    assert len(work(d, "c1", "include", "Claude")) == 6
    assert work(d, "c2", "include", "claude") == []
    assert len(work(d, "g1", "include", "gpt")) == 6
    assert d.report()["items_rated_within_one_family"] == 0


def test_same_family_is_pointed_out(tmp_path):
    d = desk(tmp_path)
    work(d, "c1", lambda i: "include" if i < "4" else "exclude", "claude")
    work(d, "c2", lambda i: "include" if i < "4" else "exclude", "claude")
    r = d.report()
    assert r["items_rated_within_one_family"] == 6 and r["pairs"][0]["same_family"] and r["pairs"][0]["kappa"] == 1
    assert "same model family" in text(r)


def test_two_people_are_not_a_family(tmp_path):
    d = desk(tmp_path, mixed=True)
    work(d, "ann", "include")
    work(d, "bob", "include")
    assert d.report()["items_rated_within_one_family"] == 0 and d.status()["settled"] == 6


def test_check_items(tmp_path):
    items = [*ITEMS, {"title": "Known 1", "truth": "include"}, {"title": "Known 2", "truth": "exclude"}]
    d = desk(tmp_path, items, answer_field="truth")
    d.join("x", "m")
    assert "truth" not in json.dumps(d.next("x"))
    for n, lab in (("a", "include"), ("b", "include"), ("c", "unsure")):
        work(d, n, lab, "m" if n != "a" else "")
    r = d.report()
    by = {x["name"]: x for x in r["rater_detail"]}
    assert (by["a"]["checks_right"], by["a"]["checks"], by["c"]["checks_right"]) == (1, 2, 0)
    assert r["items"] == 6 and r["agreement"]["items"] <= 6
    assert (r["agents_both_wrong"], r["agents_both_wrong_same_answer"]) == (1, 0)
    assert all(e["content"]["title"].startswith("Paper") for e in d.export(partial=True))


def test_bad_setups(tmp_path):
    for k, words in [({"raters": 1}, "2 to 20"), ({"id_field": "nope"}, "no nope"), ({"answer_field": "title"}, "not one of the labels")]:
        with pytest.raises(DeskError, match=words):
            desk(tmp_path, **k)
    with pytest.raises(DeskError, match="two different"):
        Desk.create(tmp_path, ITEMS, ["a", "a"])
    with pytest.raises(DeskError, match="nothing left"):
        Desk.create(tmp_path, [{"t": "x", "a": "y"}], ["y", "n"], answer_field="a")
    with pytest.raises(DeskError, match="ttaro init"):
        Desk(tmp_path)
    d = desk(tmp_path)
    with pytest.raises(DeskError, match="already a desk"):
        desk(tmp_path)
    d.join("ann")
    with pytest.raises(DeskError, match="another name"):
        d.join("ann", "claude")
    with pytest.raises(DeskError, match="not joined"):
        d.next("zed")
    d.next("ann")
    with pytest.raises(DeskError, match="must be one of"):
        d.rate("ann", "1", "maybe")
    with pytest.raises(DeskError, match="no item"):
        d.rate("ann", "99", "include")


def test_parallel_raters(tmp_path):
    d = desk(tmp_path, [{"t": str(i)} for i in range(40)], raters=3)
    ts = [threading.Thread(target=work, args=(Desk(tmp_path), f"r{i}", "include")) for i in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    # A rater can stop while others still hold items, so finish what is left.
    for i in range(6):
        work(d, f"r{i}", "include")
    s = d.status()
    assert s["settled"] == 40 and sum(r["ratings"] for r in s["raters"]) == 120


# Files


def test_files(tmp_path):
    (tmp_path / "a.csv").write_text('id,title,note\n1,"Two\nlines",\n2,B,x\n', encoding="utf-8-sig")
    assert reader.read(tmp_path / "a.csv") == [{"id": "1", "title": "Two\nlines"}, {"id": "2", "title": "B", "note": "x"}]
    (tmp_path / "a.ris").write_text("TY  - JOUR\nTI  - Sound and\n sleep\nAU  - Kim\nAU  - Lee\nPY  - 2020\nN2  - An abstract.\nER  - \n\nTY  - JOUR\nT1  - Second\nER  -\n", encoding="utf-8")
    assert reader.read(tmp_path / "a.ris") == [{"title": "Sound and sleep", "authors": "Kim; Lee", "year": "2020", "abstract": "An abstract."}, {"title": "Second"}]
    (tmp_path / "a.jsonl").write_text('{"t": 1}\n\n{"t": 2}\n', encoding="utf-8")
    assert len(reader.read(tmp_path / "a.jsonl")) == 2
    (tmp_path / "bad.csv").write_text("a,b\n1,2,3\n", encoding="utf-8")
    (tmp_path / "empty.csv").write_text("a,b\n", encoding="utf-8")
    for f in ("bad.csv", "empty.csv", "a.txt"):
        (tmp_path / "a.txt").touch()
        with pytest.raises(ValueError):
            reader.read(tmp_path / f)


def test_cli(tmp_path, capsys):
    (tmp_path / "in.csv").write_text("pmid,title,known\n" + "".join(f"{i},Paper {i},\n" for i in range(5)) + "9,=SUM(A1),\n10,Known,include\n", encoding="utf-8")
    (tmp_path / "q.txt").write_text("Include randomized trials.", encoding="utf-8")
    D = ["--dir", str(tmp_path)]
    assert main([*D, "init", str(tmp_path / "in.csv"), "--labels", "include, exclude", "--question", str(tmp_path / "q.txt"), "--id", "pmid", "--answers", "known"]) == 0
    assert main([*D, "report"]) == 0
    d = Desk(tmp_path)
    assert d.setup["question"] == "Include randomized trials."
    work(d, "ann", "include")
    work(d, "bot", lambda i: "exclude" if i == "9" else "include", "claude")
    d.settle("cho", "9", "exclude", "=not a trial")
    for c in (["status"], ["report"], ["report", "--json"], ["export", str(tmp_path / "o.csv")], ["export", str(tmp_path / "o.jsonl")]):
        assert main([*D, *c]) == 0
    assert main([*D, "export", str(tmp_path / "o.csv")]) == main([*D, "export", str(tmp_path / "o.txt")]) == 1
    out = (tmp_path / "o.csv").read_text(encoding="utf-8-sig")
    assert "'=SUM(A1)" in out and "'=not a trial" in out and "rating: ann" in out
    shown = capsys.readouterr().out
    assert "checks 1 of 1 right" in shown and "Gwet's AC1" in shown


# Seats


def test_web(tmp_path):
    d = desk(tmp_path, ITEMS[:2])
    d.join("ann")
    s, url = serve(d, "ann")
    threading.Thread(target=s.serve_forever, daemon=True).start()

    def call(path, body=None, **h):
        r = urllib.request.Request(url + path, data=None if body is None else json.dumps(body).encode(), headers={"Content-Type": "application/json", **h})
        return urllib.request.urlopen(r, timeout=5)

    try:
        assert b"ttaro" in call("").read()
        i = json.load(call("next"))["item"]
        call("rate", {"item": i["item"], "label": "include", "note": "x"})
        assert json.load(call("next"))["item"]["item"] != i["item"]
        for path, body, h, code in [("rate", {"item": "1", "label": "zzz"}, {}, 409), ("rate", {"no": 1}, {}, 400), ("rate", {"item": "1", "label": "include"}, {"Content-Type": "text/plain"}, 400),
                                    ("next", None, {"Host": "evil.example"}, 404), ("other", None, {}, 404)]:
            with pytest.raises(urllib.error.HTTPError) as e:
                call(path, body, **h)
            assert e.value.code == code
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(f"http://127.0.0.1:{s.server_port}/next", timeout=5)
    finally:
        s.shutdown()
        s.server_close()


def test_mcp(tmp_path):
    pytest.importorskip("mcp")
    from mcp import Client, StdioServerParameters

    d = desk(tmp_path, ITEMS[:2])

    async def seat(*args):
        return Client(StdioServerParameters(command=sys.executable, args=["-m", "ttaro", "--dir", str(tmp_path), "serve", *args]))

    async def go():
        async def call(c, name, **a):
            return (await c.call_tool(name, a)).structured_content

        for name, label in (("a", "include"), ("b", "exclude")):
            async with await seat("--as", name, "--family", "claude") as c:
                assert {t.name for t in (await c.list_tools()).tools} == {"next_item", "rate_item"}
                while "item" in (i := await call(c, "next_item")):
                    assert "refused" in await call(c, "rate_item", item=i["item"], label="?", note="")
                    assert await call(c, "rate_item", item=i["item"], label=label, note="n") == {"saved": i["item"]}
                assert i == {"nothing_left": True}
        async with await seat("--as", "judge", "--family", "gpt", "--settle") as c:
            assert {t.name for t in (await c.list_tools()).tools} == {"next_dispute", "settle_item"}
            i = await call(c, "next_dispute")
            assert i["left"] == 2 and await call(c, "settle_item", item=i["item"], label="include", reason="it is a trial") == {"settled": i["item"]}

    asyncio.run(go())
    assert d.status()["settled"] == 1


# Wrong results found after 0.1.0


def test_no_interval_when_every_item_agrees(tmp_path):
    d = desk(tmp_path)
    for n in ("a", "b"):
        work(d, n, lambda i: "include" if i < "4" else "exclude")
    a = d.report()["agreement"]
    assert [(a[k]["value"], a[k]["low"], a[k]["high"]) for k in ("agreement", "alpha", "ac1")] == [(1, None, None)] * 3
    shown = text(d.report())
    assert "raw agreement         1.00\n" in shown and "No interval" in shown


def test_one_person_is_one_rater(tmp_path):
    d = desk(tmp_path)
    work(d, "Kim", "include")
    with pytest.raises(DeskError, match="Kim is already a rater"):
        d.join("kim")
    assert d.join(" Kim ") == "Kim"
    work(d, "lee", "exclude")
    assert d.next_dispute("kim") is None and d.next_dispute("KIM ") is None and d.next_dispute("cho")["left"] == 6
    with pytest.raises(DeskError, match="someone else"):
        d.settle("kim", "1", "include", "I was right")


def test_init_refuses_what_would_mislead_raters(tmp_path, capsys):
    (tmp_path / "in.csv").write_text("title,known\nA,\nB,include\n", encoding="utf-8")
    init = ["--dir", str(tmp_path), "init", str(tmp_path / "in.csv"), "--labels", "include,exclude"]
    assert main([*init, "--answers", "knwon"]) == 1
    assert "No item has a known answer in 'knwon'" in capsys.readouterr().err
    assert main([*init, "--question", "no such criteria.txt"]) == 1
    assert "There is no file no such criteria.txt" in capsys.readouterr().err
    q = tmp_path / "q.txt"
    q.write_text("Is it?", encoding="utf-8-sig")
    assert main([*init, "--answers", "known", "--question", str(q)]) == 0
    assert Desk(tmp_path).setup["question"] == "Is it?"


def test_long_question_is_not_a_path(tmp_path):
    (tmp_path / "in.csv").write_text("title\nA\n", encoding="utf-8")
    q = "\uac00" * 290
    assert main(["--dir", str(tmp_path), "init", str(tmp_path / "in.csv"), "--labels", "a,b", "--question", q]) == 0
    assert Desk(tmp_path).setup["question"] == q


def test_numbers_survive_the_csv_export(tmp_path):
    d = Desk.create(tmp_path, [{"t": "-0.5", "u": "-1+cmd"}], ["-1", "0", "+1"])
    for n in ("a", "b"):
        work(d, n, "-1")
    assert main(["--dir", str(tmp_path), "export", str(tmp_path / "o.csv")]) == 0
    row = (tmp_path / "o.csv").read_text(encoding="utf-8-sig").splitlines()[1]
    assert row == "1,-1,agreement,,-1,-1,note by a,note by b,-0.5,'-1+cmd"


def test_awkward_files(tmp_path):
    def read(name, content, **k):
        (tmp_path / name).write_text(content, **{"encoding": "utf-8"} | k)
        return reader.read(tmp_path / name)

    assert read("a.csv", "t,x\nA\u2028b,1\n,\n,\nC,2\n") == [{"t": "A\u2028b", "x": "1"}, {"t": "C", "x": "2"}]
    assert read("a.jsonl", '{"t": "a\u2028b"}\n') == [{"t": "a\u2028b"}]
    assert read("a.ris", "TY  - JOUR\nTI  - One\nTY  - JOUR\nTI  - Two\nER  - \n") == [{"title": "One"}, {"title": "Two"}]
    assert len(read("long.csv", "t\n" + "x" * 200_000 + "\n")[0]["t"]) == 200_000
    for name, content, k, words in [("b.csv", "t,note,note\nA,1,2\n", {}, "more than one column called note"), ("k.csv", "\uc81c\ubaa9\nA\n", {"encoding": "cp949"}, "not UTF-8"),
                                    ("b.jsonl", '{"t": 1}\n{"t": \n', {}, "line 2")]:
        with pytest.raises(ValueError, match=words):
            read(name, content, **k)


def test_failed_setup_leaves_no_desk(tmp_path):
    with pytest.raises(DeskError, match="Item 2 has a broken character"):
        desk(tmp_path, [{"t": "fine"}, {"t": "half \ud83d"}])
    with pytest.raises(UnicodeEncodeError):
        Desk.create(tmp_path, ITEMS, ["a", "b"], question="half \ud83d")
    assert [p.name for p in (tmp_path / ".ttaro").iterdir()] == [".gitignore"]
    desk(tmp_path)
    assert Desk(tmp_path).status()["items"] == 6


def test_long_notes_are_refused_not_cut(tmp_path):
    d = desk(tmp_path, ITEMS[:1])
    d.join("a")
    d.next("a")
    with pytest.raises(DeskError, match="2,001"):
        d.rate("a", "1", "include", "x" * 2001)
    d.rate("a", "1", "include", "x" * 2000)
    work(d, "b", "exclude")
    assert {len(r["note"]) for r in d.next_dispute("c")["ratings"]} == {len("note by b"), 2000}
    with pytest.raises(DeskError, match="2,001"):
        d.settle("c", "1", "include", "x" * 2001)


def test_page_answers_when_the_desk_refuses(tmp_path):
    s, url = serve(desk(tmp_path), "nobody")
    threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(url + "next", timeout=5)
        assert e.value.code == 409 and "has not joined" in json.load(e.value)["error"]
    finally:
        s.shutdown()
        s.server_close()


def test_an_agent_needs_a_family(tmp_path):
    pytest.importorskip("mcp")
    from ttaro.mcp_server import build

    desk(tmp_path)
    with pytest.raises(DeskError, match="model family"):
        build(tmp_path, "scout", " ")
    build(tmp_path, "scout ", "gpt")
    assert Desk(tmp_path).status()["raters"] == [{"name": "scout", "is": "gpt", "ratings": 0}]
