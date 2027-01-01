"""CASH-10D: what 10D reads of a book the entries have stopped, on the joint copy (Issue #1, plan 8214497449). Made-up machine and clock."""

import sqlite3
from types import SimpleNamespace

import pytest

pytest.importorskip("training.linux_ops", reason="this branch alone is not the joint copy")

from training import run_material

from . import test_last_reading_store as last

_the_project_s_group = last._the_project_s_group  # a fixture


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("entry", ["the timing", "the trial"])
@pytest.mark.parametrize("fault", ["the row gone", "gone with the reading left"])
def test_a_book_whose_highest_reading_was_lost_is_read_here_as_the_entries_read_it(tmp_path, monkeypatch, entry, fault, journal):
    """Reviews 8280583570, 8281168983: the one row gone by the entry's own raising, and neither a mark nor a note taken. The entry turns everyone
    away, the account says it is halted, and here the last run's reading is not its own: none of the three goes on with it."""
    base, run_id = last.BASE[entry], last.LAST[entry]
    last.made_before(monkeypatch, tmp_path, entry, journal, (last.t0_entry._OVER,), ("CREATE TRIGGER lost " + last.LOST[fault].format(when=f"NEW.children > {base + 0.05}") if fault in last.LOST else last.LATER_LOST[fault].format(most=1.0 + base + 0.05),), last.NO_MARK, last.NO_NOTE)
    last.shown_last(monkeypatch, 0.0, 0.125)
    host, paths = last.machine() if entry == "the timing" else last.OnLinux(piece=4096), last.opened(monkeypatch)
    found, *_ = (last.timing if entry == "the timing" else last.trial)(tmp_path, host, journal=journal)
    path = str(tmp_path / "t0.db") if entry == "the timing" else paths[0]
    assert last.no_result(found, entry) and last.said_of(path)[0] != ()
    db = sqlite3.connect(path)
    (tails, left, _, begun, top), runs = run_material._after(db), {row[0]: row for row in db.execute("SELECT * FROM run ORDER BY rowid").fetchall()}
    db.close()
    assert last.said_of(path)[0] == (("halted", ""),) and tails[run_id][1] == 2 and top == pytest.approx((1.0, base) if fault in last.LOST else (0.0, 0.0)) and left[run_id][0] == pytest.approx((1.0, base + 0.125))
    assert set(run_material._taken_over(SimpleNamespace(runs=runs, begun=begun, left=left, top=top))) == {(run_id, "not_its_reading")}  # (of where it began and of what it left)
    for reading in (1.0, 2.0, 90.0):
        assert last.later(path, reading, reading, ("mtt", "run-9", "z", False))[:2] == ("refused", 0)


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("how", ["ROLLBACK, 'no'", "ABORT, 'no'", "IGNORE", None])
@pytest.mark.parametrize("entry", ["the timing", "the trial"])
def test_a_book_with_a_charge_that_was_taken_back_is_not_held_here(tmp_path, monkeypatch, entry, how, journal):
    """Review 8282097902: of a charge that was taken back whole no row says anything: what was used and what was left agree, as before
    it. That it was under way does, in the book as it failed and as it was left: here the book is not held for it, by the words the account
    has for it. Without the fault it is."""
    if entry == "the trial" and how not in ("ROLLBACK, 'no'", None):
        pytest.skip("the same way as the timing's, and each of these takes long")
    base = last.BASE[entry]
    fault = (f"CREATE TRIGGER lost BEFORE UPDATE ON highest WHEN NEW.children > {base + 0.05} BEGIN SELECT RAISE({how}); END",) if how else ()
    last.made_before(monkeypatch, tmp_path, entry, journal, (last.t0_entry._OVER,), *[(one,) for one in fault])
    last.shown_last(monkeypatch, 0.0, 0.125)
    host, paths, at, stop = last.machine() if entry == "the timing" else last.OnLinux(piece=4096), last.opened(monkeypatch), str(tmp_path / "as-it-failed.db"), last.t0_entry.Accounts.stop

    def stopped(one, *given, **more):
        with sqlite3.connect(one._book._path) as db, sqlite3.connect(at) as to:
            db.backup(to)
        return stop(one, *given, **more)

    monkeypatch.setattr(last.t0_entry.Accounts, "stop", stopped)
    found, *_ = (last.timing if entry == "the timing" else last.trial)(tmp_path, host, journal=journal)
    path = str(tmp_path / "t0.db") if entry == "the timing" else paths[0]
    stages = (SimpleNamespace(plan=SimpleNamespace(book_path=path)),)
    books = [path, at] if (tmp_path / "as-it-failed.db").exists() else [path]
    assert (len(books) == 2 or how != "ROLLBACK, 'no'") and (len(books) == 1 or how is not None) and last.no_result(found, entry) == (how is not None)
    for one in books:
        last.last_look.changed(one, (f"PRAGMA journal_mode = {journal}",))
        stages[0].plan.book_path = one
        seen = run_material._looked_at([(stages, SimpleNamespace(joint=None))], SimpleNamespace(given=()), True)
        assert seen.read and seen.why is None
        line = next(iter(run_material._booked(stages, seen)))
        stops = tuple(dict.fromkeys(code for code, _ in last.said_of(one)[0]))
        assert seen.stops == stops and (stops == ()) == (how is None)
        assert line[:3] == ("taking_away", "book", run_material.GAP if how else run_material.HELD) and (how is None or line[3] == ",".join(stops))
        if how:
            assert stops[0] == "settle_unconfirmed"
            for reading in (1.0, 2.0, 90.0):
                assert last.later(one, reading, reading, ("mtt", "run-9", "z", False))[:2] == ("refused", 0)


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("what", ["another run changed at the last charge alone", "the counter as well", "broken off", "broken off at the clock right after the reading", None])
@pytest.mark.parametrize("entry", ["the timing", "the trial"])
def test_a_book_of_which_a_charge_changed_more_or_was_broken_off_is_not_held_here(tmp_path, monkeypatch, entry, what, journal):
    """Review 8283595865: another run's 7 ms more, and 125 ms the meter had shown and nobody was charged, were in a book that was held."""
    if entry == "the trial" and (what in ("the counter as well", None) or journal == "DELETE"):
        pytest.skip("the same way as the timing's, and each of these takes long")
    first, entries = "speed-a" if entry == "the timing" else "run-t", last.t0_entry
    hits = (*last.HITS, last.BUMP.format(last=last.LAST[entry], first=first, nth=2)) if what == "the counter as well" else ()
    last.made_before(monkeypatch, tmp_path, entry, journal, (entries._OVER,), (entries._TAIL,), *[(one,) for one in hits])
    last.shown_last(monkeypatch, 0.0, 0.125)
    puts, put_there, real = [], entries._Open._put, entries.Accounts.booked

    def more(one, way):
        there = put_there(one, way)
        puts.append(one.run_id)
        if one.run_id == last.LAST[entry] and puts.count(one.run_id) == 2:
            one.db.execute("UPDATE tail SET ms = ms + 7 WHERE run_id = ?", (first,))
        return there

    def booked(one, over=False, also=0):
        def broken():
            raise KeyboardInterrupt

        return real(one, broken, also)

    if what == "another run changed at the last charge alone":
        monkeypatch.setattr(entries._Open, "_put", more)
    def cut():
        raise KeyboardInterrupt

    past, off = entries.Accounts.past, what in ("broken off", "broken off at the clock right after the reading")  # (the latter: review 8285079439)
    if what == "broken off":
        monkeypatch.setattr(entries.Accounts, "booked", booked)
    elif off:
        monkeypatch.setattr(entries.Accounts, "past", lambda one, meter, late, *given: past(one, meter, cut, *given))
    host, paths = last.machine() if entry == "the timing" else last.OnLinux(piece=4096), last.opened(monkeypatch)
    run = last.timing if entry == "the timing" else last.trial
    if off:
        with pytest.raises(KeyboardInterrupt):
            run(tmp_path, host, journal=journal)
    else:
        found, *_ = run(tmp_path, host, journal=journal)
        assert last.no_result(found, entry) == (what is not None)
    path = str(tmp_path / "t0.db") if entry == "the timing" else paths[0]
    last.last_look.changed(path, (f"PRAGMA journal_mode = {journal}",))
    stages = (SimpleNamespace(plan=SimpleNamespace(book_path=path)),)
    seen = run_material._looked_at([(stages, SimpleNamespace(joint=None))], SimpleNamespace(given=()), True)
    line = next(iter(run_material._booked(stages, seen)))
    assert seen.read and seen.why is None and line[:3] == ("taking_away", "book", run_material.GAP if what else run_material.HELD)
    assert what is None or line[3] == "settle_unconfirmed"
    for reading in (1.0, 2.0, 90.0) if what else ():
        assert last.later(path, reading, reading, ("mtt", "run-9", "z", False))[:2] == ("refused", 0)
