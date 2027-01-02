"""CASH-10D: what 10D reads of a book the entries have stopped, on the joint copy (Issue #1, plan 8214497449). Made-up machine and clock."""

import sqlite3
from types import SimpleNamespace

import pytest

pytest.importorskip("training.linux_ops", reason="this branch alone is not the joint copy")

from training import book_judgment, run_material
from training.trial_guard import TrialBook

from . import test_last_reading_store as last
from .test_t0_entry import NOT_TAKEN, failing, unread  # noqa: F401 - `failing` is a fixture

_the_project_s_group = last._the_project_s_group  # a fixture


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("entry", ["the timing", "the trial"])
@pytest.mark.parametrize("fault", ["the row gone", "gone with the reading left"])
def test_a_book_whose_highest_reading_was_lost_is_read_here_as_the_entries_read_it(tmp_path, monkeypatch, entry, fault, journal):
    """Reviews 8280583570, 8281168983: the one row gone by the entry's own raising, and neither a mark nor a note taken. The entry turns everyone
    away, the account says it is halted and why it would be without that (CASH-11A), and here the last run's reading is not its own: none of the three goes on with it."""
    base, run_id = last.BASE[entry], last.LAST[entry]
    last.made_before(monkeypatch, tmp_path, entry, journal, (last.t0_entry._OVER,), ("CREATE TRIGGER lost " + last.LOST[fault].format(when=f"NEW.children > {base + 0.05}") if fault in last.LOST else last.LATER_LOST[fault].format(most=1.0 + base + 0.05),), last.NO_MARK, last.NO_NOTE)
    last.shown_last(monkeypatch, 0.0, 0.125)
    host, paths = last.machine() if entry == "the timing" else last.OnLinux(piece=4096), last.opened(monkeypatch)
    found, *_ = (last.timing if entry == "the timing" else last.trial)(tmp_path, host, journal=journal)
    path = str(tmp_path / "t0.db") if entry == "the timing" else paths[0]
    assert last.no_result(found, entry) and last.said_of(path)[0] != ()
    db = sqlite3.connect(path)
    (tails, left, _, begun, top), runs = book_judgment._after(db), {row[0]: row for row in db.execute("SELECT * FROM run ORDER BY rowid").fetchall()}
    db.close()
    assert last.said_of(path)[0] == (("halted", ""), ("calls_in_doubt", f"{run_id}:not_its_reading")) and tails[run_id][1] == 2 and top == pytest.approx((1.0, base) if fault in last.LOST else (0.0, 0.0)) and left[run_id][0] == pytest.approx((1.0, base + 0.125))
    assert set(book_judgment._taken_over(SimpleNamespace(runs=runs, begun=begun, left=left, top=top))) == {(run_id, "not_its_reading")}  # (of where it began and of what it left)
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
        stops = tuple(dict.fromkeys(code for code, _ in last.said_of(one)[0] if code != "calls_in_doubt"))  # (that one is said here with the run and the word: `doubts`)
        assert bool(seen.doubts) == any(code == "calls_in_doubt" for code, _ in last.said_of(one)[0])
        assert seen.stops == stops and (stops == ()) == (how is None)
        assert line[:3] == ("taking_away", "book", run_material.GAP if how else run_material.HELD) and (how is None or line[3] == ",".join(stops))
        if how:
            assert stops[0] == "settle_unconfirmed"
            for reading in (1.0, 2.0, 90.0):
                assert last.later(one, reading, reading, ("mtt", "run-9", "z", False))[:2] == ("refused", 0)


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("what", ["another run changed at the last charge alone", "the counter as well", "broken off", "broken off at the clock right after the reading", "broken off there with one count that is none", None])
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

    past, off = entries.Accounts.past, what is not None and what.startswith("broken off")  # (at the clock: reviews 8285079439, 8287718664)
    if what == "broken off":
        monkeypatch.setattr(entries.Accounts, "booked", booked)
    elif off:
        none = "none" in what
        monkeypatch.setattr(entries.Accounts, "past", lambda one, meter, late, *given: past(one, (lambda: (float("nan"), meter()[1])) if none else meter, cut, *given))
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


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("taken", [False, True])
@pytest.mark.parametrize("less", ["speed-a", "speed-b"])
def test_a_charge_refused_with_nothing_to_stop_the_book_leaves_it_held_here_as_it_was(tmp_path, monkeypatch, journal, taken, less):
    """Review 8287718664: refused before the meter was asked, a charge changed 7 ms of a run by marking its own over, and the book was held. Nothing
    is changed now: it is held as it was. Where the book can be stopped the same is a gap."""
    entries = last.t0_entry
    last.made_before(monkeypatch, tmp_path, "the timing", journal, (entries._OVER,), (entries._TAIL,))
    last.shown_last(monkeypatch, 0.0, 0.125)
    last.opened(monkeypatch)
    last.timing(tmp_path, last.machine(), journal=journal)
    path, asked = str(tmp_path / "t0.db"), []
    last.last_look.changed(path, (f"PRAGMA journal_mode = {journal}",))

    def held():
        stages = (SimpleNamespace(plan=SimpleNamespace(book_path=path)),)
        seen = run_material._looked_at([(stages, SimpleNamespace(joint=None))], SimpleNamespace(given=()), True)
        return next(iter(run_material._booked(stages, seen)))

    was, rows = held(), last.rows(path)
    assert was[:3] == ("taking_away", "book", run_material.HELD)
    refused = () if taken else tuple(one for one in NOT_TAKEN if not one.startswith("CREATE TABLE"))
    seven = f"CREATE TRIGGER seven AFTER UPDATE OF over ON tail WHEN NEW.run_id = 'speed-b' BEGIN UPDATE tail SET ms = ms - 7 WHERE run_id = '{less}'; END"
    last.last_look.changed(path, *[(one,) for one in (entries._HALT, entries._ODD, *refused, seven)])
    book = TrialBook(path)
    assert entries.charge_after(book, "speed-b", lambda: asked.append(1)) is None and asked == [1][:taken]
    book.close()
    now = last.rows(path)
    assert all(now[name] == rows[name] for name in ("run", "trial", "tail", "handover", "highest"))
    last.last_look.changed(path, ("DROP TRIGGER seven",))
    assert held()[2] == run_material.GAP if taken else held() == was
    if taken:
        assert last.later(path, 9.0, 9.0, ("mtt", "run-9", "z", False))[:2] == ("refused", 0)


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("fails", [True, False])
@pytest.mark.parametrize("more", [(0.0, 0.0), (0.0, 0.125), (0.125, 0.0)])
def test_a_reading_left_that_cannot_be_read_once_does_not_make_the_book_held_here(tmp_path, monkeypatch, failing, more, fails, journal):  # noqa: F811
    """Review 8289946553: 7 ms more of the first arm's, said by nothing but the highest as it was. One reading that failed as the next charge was made,
    of 0 ms too, and the highest was raised: the book was held, and another task's run began. Nor is it held whichever reading fails here."""
    entries = last.t0_entry
    last.made_before(monkeypatch, tmp_path, "the timing", journal, (entries._OVER,), (entries._TAIL,))
    last.shown_last(monkeypatch, 0.0, 0.125)
    last.opened(monkeypatch)
    last.timing(tmp_path, last.machine(), journal=journal)
    path = str(tmp_path / "t0.db")

    def line():
        stages = (SimpleNamespace(plan=SimpleNamespace(book_path=path)),)
        seen = run_material._looked_at([(stages, SimpleNamespace(joint=None))], SimpleNamespace(given=()), True)
        return next(iter(run_material._booked(stages, seen)))

    refused = [NOT_TAKEN[n] for n in (1, 3, 4)]
    seven = "CREATE TRIGGER seven AFTER UPDATE ON handover WHEN NEW.run_id = 'speed-b' BEGIN UPDATE tail SET ms = ms + 7 WHERE run_id = 'speed-a'; END"
    last.last_look.changed(path, *[(one,) for one in (entries._HALT, entries._ODD, *refused, seven)])
    book = TrialBook(path)
    assert entries.charge_after(book, "speed-b", lambda: (1.0, 1.25)) == (125, True)
    book.close()
    last.last_look.changed(path, *[(f"DROP TRIGGER {one.split()[2]}",) for one in (*refused, seven)], (f"PRAGMA journal_mode = {journal}",))
    assert line()[2] == run_material.GAP and sum(last.said_of(path)[1:]) == 1257
    book = TrialBook(path)

    def meter():
        if fails:
            unread(book, "handover", "run_id")
        return 1.0 + more[0], 1.25 + more[1]

    gained = round(1000 * sum(more))
    assert entries.charge_after(book, "speed-b", meter) == (gained, True)
    book._db.set_authorizer(None)
    book.close()
    last.last_look.changed(path, (f"PRAGMA journal_mode = {journal}",))
    assert line()[:4] == ("taking_away", "book", run_material.GAP, "meter_went_back")
    assert sum(last.said_of(path)[1:]) == 1257 + gained and last.rows(path)["highest"][0][-2:] == (1.0, 1.125)
    for reading in ((1.0, 1.125), (1.0, 1.25), (1.0 + more[0], 1.25 + more[1]), (1.0, 1.375), (9.0, 9.0)):
        for run in (("mtt", "run-9", "z", False), ("cash", "run-8", "z", False)):
            assert last.later(path, *reading, run)[:2] == ("refused", 0)
    if more == (0.0, 0.0) and not fails:
        def looked(number, asked):
            found = asked(line)
            assert found is None or found[2] != run_material.HELD, number

        assert failing(looked) > 20 and failing(looked, True) > 20


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("entry", ["the timing", "the trial"])
@pytest.mark.parametrize("runs, how", [(1, "broken off before it"), (1, "broken off after it"), (1, "not at all"), (2, "broken off before it"), (2, "failed")])
def test_a_book_with_a_change_that_was_found_is_not_held_here_though_the_writing_of_that_went_wrong_once(tmp_path, monkeypatch, entry, runs, how, journal):
    """Review 8292611662: the same book the entry left was held here, and another task's run began on it."""
    path = last.found_and_written_once(tmp_path, monkeypatch, entry, runs, how, journal)
    last.last_look.changed(path, (f"PRAGMA journal_mode = {journal}",))
    stages = (SimpleNamespace(plan=SimpleNamespace(book_path=path)),)
    seen = run_material._looked_at([(stages, SimpleNamespace(joint=None))], SimpleNamespace(given=()), True)
    assert seen.read and next(iter(run_material._booked(stages, seen)))[:4] == ("taking_away", "book", run_material.GAP, "settle_unconfirmed")
    for who in (("mtt", "run-9", "z", False), ("speed", last.FIRST[entry], "z", False)):
        assert last.later(path, 9.0, 9.0, who)[:2] == ("refused", 0)


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("entry", ["the timing", "the trial"])
@last.BY_METER
def test_a_book_charged_by_a_meter_that_is_not_to_be_trusted_is_not_held_here_from_that_commit_on(tmp_path, monkeypatch, entry, what, cut, journal):
    """Review 8293711602: as its commit left it the book was held here, and another task's run began on it. With a sound meter it is held."""
    for path in last.charged_by_a_meter_that(what, tmp_path, monkeypatch, entry, cut, journal):
        stages = (SimpleNamespace(plan=SimpleNamespace(book_path=path)),)
        seen = run_material._looked_at([(stages, SimpleNamespace(joint=None))], SimpleNamespace(given=()), True)
        line = next(iter(run_material._booked(stages, seen)))
        assert seen.read and line[:3] == ("taking_away", "book", run_material.HELD if what == "sound" else run_material.GAP), line
        if what != "sound":
            assert "meter_went_back" in line[3] and last.later(path, 9.0, 9.0, ("mtt", "run-9", "z", False))[:2] == ("refused", 0)


def a_gap_for_its_meter(path, why="meter_went_back"):
    """The book at `path` is not held here, and neither name begins on it."""
    stages = (SimpleNamespace(plan=SimpleNamespace(book_path=path)),)
    seen = run_material._looked_at([(stages, SimpleNamespace(joint=None))], SimpleNamespace(given=()), True)
    line = next(iter(run_material._booked(stages, seen)))
    assert seen.read and line[:3] == ("taking_away", "book", run_material.GAP) and why in line[3], line
    for who in (("mtt", "run-9", "z", False), ("cash", "run-t", "first", True)):
        assert last.later(path, 9.0, 9.0, who)[:2] == ("refused", 0)


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("cut", [None, "before", "after"])
@last.RISEN
def test_a_book_charged_what_a_count_showed_after_it_went_back_is_not_held_here(tmp_path, monkeypatch, shown, used, cut, journal):
    """Review 8297579398: the same book, as each commit from that reading on left it and as the entry did; neither name begins on it."""
    for path in last.charged_after_it_rose(tmp_path, monkeypatch, shown, cut, journal):
        a_gap_for_its_meter(path)


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("cut", [None, "before", "after"])
@last.ORDER
@last.BOUND
def test_nor_one_charged_by_a_count_at_the_most_it_can_come_to(tmp_path, monkeypatch, i, high, more, first, cut, journal):
    """Review 8298778576, the same book."""
    shown, reason = last.at_the_bound(i, high, more, first)
    for path in last.charged_after_it_rose(tmp_path, monkeypatch, shown, cut, journal, reason):
        a_gap_for_its_meter(path, "settle_unconfirmed" if cut == "before" and first == "more" and more is not None else "meter_went_back")


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("entry", ["the timing", "the trial"])
@pytest.mark.parametrize("during", [1, 2])
@pytest.mark.parametrize("late, cut", [(False, None), (True, None), (True, "before"), (True, "after")])
def test_a_book_is_not_held_here_once_a_change_was_found_while_a_run_was_on(tmp_path, monkeypatch, entry, during, late, cut, journal):
    """As the commit that settled that run left it the book was held here, and another task's run began on it."""
    for path in last.books_with_a_change_found(tmp_path, monkeypatch, entry, during, (), journal, late, cut):
        stages = (SimpleNamespace(plan=SimpleNamespace(book_path=path)),)
        seen = run_material._looked_at([(stages, SimpleNamespace(joint=None))], SimpleNamespace(given=()), True)
        line = next(iter(run_material._booked(stages, seen)))
        assert seen.read and line[:3] == ("taking_away", "book", run_material.GAP), line
        assert last.later(path, 99.0, 99.0, ("mtt", "run-9", "z", False))[:2] == ("refused", 0)
