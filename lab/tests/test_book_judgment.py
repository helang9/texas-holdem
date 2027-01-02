"""CASH-11A: one judgment of what a book says of its own runs, for the read-only summary, for the audit before an entry and for
the entry as it registers a run. Offline: made-up machines, books in a temporary directory, nothing let by of the judgment."""

import json
import sqlite3

import pytest

from training import book_judgment, copy_evidence, ledger_audit, t0_entry, trial_guard
from training.ledger_audit import Earlier, audit
from training.trial_guard import Outcome, TrialBook

from .test_run_material import (
    JOURNALS,
    OTHER,
    ROLES,
    SHA,
    Clockwork,
    Made,
    Script,
    Turn,
    changed,
    changed_to,
    entered,
    in_turn,
    one_of_each,
    scripts,
    seen_of,
    using,
)
from .test_run_material import ledger as ledger  # noqa: PLC0414 - a fixture

SPEED, CASH, MTT = 7_200_000, 43_200_000, 36_000_000
TABLES = ("run", "trial", "call", "tail", "handover", "begun", "highest", "anomaly", "once", "unconfirmed")


@pytest.fixture
def made(tmp_path, monkeypatch):
    monkeypatch.setattr(copy_evidence, "named", lambda given: given)
    return Made(tmp_path)


def stopped(made, journal):
    """Codex's book (plan 8301498767): one run of a minute stopped at its limit, whose call used 59 of the seconds by its group."""
    script = Script((Turn(1, how="stopped", used=59_000_000, took=60_000_000),), {2: (1_000_000, 0, 60_000_000)})
    found, state, _, left = entered(made, journal, script, 60, 3)
    assert (state, left.ms, left.booked) == ("ended", 60_000, 3) and found.kind_left_ms == SPEED - 60_000
    return script


def rows(path):
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        there = {name for name, in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        return {name: db.execute(f"SELECT * FROM {name} ORDER BY rowid").fetchall() for name in TABLES if name in there}
    finally:
        db.close()


def audited(made, whole=True):
    book = TrialBook(made.path)
    try:
        return audit(book, (), whole=whole)
    finally:
        book.close()


def balances(made):
    return {one[4] for one in made.asked().lines if one[2].endswith(":speed:balance")}


def said(made, **change):
    """The line of the one call, with something of it said otherwise."""
    line = json.loads(rows(made.path)["call"][0][-1])
    assert set(change) <= set(line)
    return ("UPDATE call SET line = ?", (json.dumps({**line, **change}, sort_keys=True, separators=(",", ":")),))


# what is said otherwise; the word of the summary for it
FAULTS = {
    "the charge a millisecond less": (lambda made: (("UPDATE trial SET cpu_ms = 59999", ()), ("UPDATE run SET ended = replace(ended, '60000', '59999')", ())),
                                      "calls_in_doubt", "not_its_charge"),
    "more in the children's count than the group used": (lambda made: (said(made, overlap_us=59_000_001),), "use_in_doubt", "overlap_unknown"),
    "no word of how much of it is in the children's count": (lambda made: (said(made, overlap_us=None),), "use_in_doubt", "overlap_unknown"),
    "the highest reading below what was left": (lambda made: (("UPDATE highest SET own = 0", ()),), "calls_in_doubt", "not_its_reading"),
    "the line gone": (lambda made: (("DELETE FROM call", ()),), "calls_in_doubt", "not_its_charge"),
    "the highest reading gone": (lambda made: (("DELETE FROM highest", ()),), "calls_in_doubt", "not_its_reading"),
    "the line gone, of a trial that had all its hands": (lambda made: (("DELETE FROM call", ()), ("UPDATE trial SET code = 'hand_limit'", ()),
        ("UPDATE run SET ended = ?", (json.dumps(["stopped", "hand_limit", 3, 60_000, 3]),))), "calls_in_doubt", "no_line"),
    "a trial of more than any budget": (lambda made: (("UPDATE trial SET budget_cpu_seconds = 9999", ()),), "calls_in_doubt", "not_its_budget"),
    "what it was given is no text of it": (lambda made: (("UPDATE run SET inputs = '{'", ()),), "book_inconsistent", "late"),
    "a line that is no record": (lambda made: (("UPDATE call SET line = '{}'", ()),), "book_inconsistent", "bad_line"),
}


@pytest.mark.parametrize("journal", JOURNALS)
def test_a_run_stopped_at_its_limit_has_one_balance_for_all_three_and_the_next_is_begun(made, journal):
    before = stopped(made, journal)
    found = audited(made)
    assert (found.stops, found.left_ms) == ((), {"speed": 7_140_000, "cash": CASH, "mtt": MTT}) and balances(made) == {"left:7140000ms"}
    record, = in_turn(made, ("speed", "next", using()), before=before)
    assert record.outcome == Outcome("stopped", "hand_limit", 3, 2) and [line[:2] for line in rows(made.path)["call"]] == [("late", 1), ("next", 1)]
    assert audited(made).stops == () and len(balances(made)) == 1


@pytest.mark.parametrize("kind, run", [("speed", "late"), ("speed", "next"), ("cash", "next"), ("mtt", "next")],
                         ids=["the same run again", "under another name", "of the cash share", "of another share"])
@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("fault", list(FAULTS))
def test_what_the_summary_refuses_the_audit_and_the_entry_refuse_and_nothing_is_begun(made, journal, fault, kind, run):
    """The table of the plan, with the original name and another: no balance from any of the three, no registration, no permit and
    no group - and what is known to be used is counted still."""
    before = stopped(made, journal)
    change, code, word = FAULTS[fault]
    changed(made, *change(made))
    there = rows(made.path)

    found = audited(made)
    assert code in {one for one, _ in found.stops} and set(found.left_ms.values()) == {None}
    assert any(what.endswith(word) for _, what in found.stops), found.stops
    assert found.used_ms["speed"] == there["trial"][0][-1]
    assert not [one for one in balances(made) if "left:" in one]  # (and the summary says it in its own way)
    plan = t0_entry.Plan(kind, "earlier", OTHER, "after", made.path, (SHA,), ("x",), enabled=True)
    book = TrialBook(made.path)
    try:
        label = Script()
        label.run_id = "after"
        assert ledger_audit.entry_error(plan, book, "after", trial_guard.Budget(61, 3), label, ()) == f"halted:{found.stops[0][0]}"
    finally:
        book.close()

    later = using()
    record, = in_turn(made, (kind, run, later), before=before)
    assert (record.outcome.status, record.outcome.hands, record.outcome.cpu_ms) == ("refused", 0, 0) and record.halted is True
    after = rows(made.path)
    assert {name: after[name] for name in ("run", "trial", "call", "tail", "handover")} == {name: there[name] for name in ("run", "trial", "call", "tail", "handover")}
    assert later.handed.records == () or len(later.handed.records) == 0
    assert set(audited(made).left_ms.values()) == {None}
    assert after["highest"] == there["highest"] and len(after["anomaly"]) == 1  # (nothing it was seen by is written over, and it is stopped)
    record, = in_turn(made, (kind, "again", using()), before=later)
    assert (record.outcome.status, record.outcome.hands, record.halted) == ("refused", 0, True) and rows(made.path)["run"] == there["run"]


def last_cleared(made, *more):
    """Two runs, the last of them cleared by a person: it left no reading, and the highest is all that says how far the meter went."""
    last = using(1_000_000, 0, 2_000_000)
    assert [one.halted for one in in_turn(made, ("speed", "a", using(9_000_000)), ("cash", "b", last))] == [False, False]
    changed(made, ("DELETE FROM handover", ()), ("UPDATE tail SET held = 0 WHERE held = 2", ()), ("UPDATE run SET state = 'cleared' WHERE state = 'ended'", ()), *more)
    return last


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("bound", [None, ()], ids=["no records bound", "records bound"])
def test_what_is_told_by_the_highest_reading_alone_is_not_put_out_of_sight_by_a_refusal(made, journal, bound):
    """A cost of more than the meter ever showed: whoever was refused raised the highest to what his own had shown, and the next was let by."""
    script = last_cleared(made)
    changed_to(made, journal)
    assert audited(made).stops == ()
    (ms, ended), = [(trial[-1], run[-1]) for trial, run in zip(rows(made.path)["trial"], rows(made.path)["run"]) if run[0] == "a"]
    changed(made, ("UPDATE trial SET cpu_ms = ? WHERE trial_id = 'speed:a'", (ms + 12_100,)),
            ("UPDATE run SET ended = ? WHERE run_id = 'a'", (ended.replace(str(ms), str(ms + 12_100)),)))
    there, said_first = rows(made.path), audited(made).stops
    assert any(what.startswith("a:") for _, what in said_first)
    book = TrialBook(made.path)
    try:
        for n in range(3):
            later = using()
            later.run_id, later.count, later.now = f"n{n}", [script.count[0] + 3_000_000, script.count[1]], script.now + 3_000_000
            plan = t0_entry.Plan("speed", "earlier", OTHER, f"n{n}", made.path, (SHA,), ("x",), enabled=True)
            record = t0_entry.run_t0(plan, book, f"n{n}", trial_guard.Budget(61, 3), ROLES, later.step, supervisor=later, meter=later.meter, outer_meter=later.meter,
                                     clock=later.clock, cores=lambda later=later: later.cores, chunk=3, with_held=later.held,
                                     **({} if bound is None else {"history": bound}))
            assert (record.outcome.status, record.halted) == ("refused", True)
    finally:
        book.close()
    after = rows(made.path)
    assert all(after[name] == there[name] for name in there if name != "anomaly") and set(said_first) <= set(audited(made).stops)


@pytest.mark.parametrize("journal", JOURNALS)
def test_what_is_known_to_be_used_is_counted_where_another_run_s_use_is_not_known(made, journal):
    """... and the summary does not hold a book that the audit stops."""
    in_turn(made, ("cash", "c", using(9_000_000)), ("speed", "s", using(0, 0, 2_000_000)))
    changed_to(made, journal)
    well = audited(made).used_ms
    assert well["cash"] >= 9_000
    changed(made, ("DELETE FROM handover", ()), ("UPDATE tail SET held = 0 WHERE held = 2", ()), ("UPDATE trial SET state = 'unknown', code = 'group_not_stopped' WHERE trial_id = 'speed:s'", ()),
            ("UPDATE run SET state = 'cleared', ended = replace(replace(ended, '\"stopped\"', '\"unknown\"'), 'hand_limit', 'group_not_stopped') WHERE run_id = 's'", ()))
    found = audited(made)
    assert ("use_in_doubt", "cash") in found.stops and set(found.left_ms.values()) == {None}
    assert found.used_ms["cash"] == well["cash"] and 2_000 <= found.used_ms["speed"] <= well["speed"]
    lines = made.asked().lines
    assert not [one for one in lines if one[2] == "taking_away" and one[3] == "book" and one[4] == "held"], lines


@pytest.mark.parametrize("journal", JOURNALS)
def test_the_audit_says_what_the_summary_says_of_each_book_the_entry_leaves(ledger, tmp_path, monkeypatch, journal):
    """One of each way out of the guard: a book that is well has its balance from both, and one that is not from neither."""
    monkeypatch.setattr(copy_evidence, "named", lambda given: given)
    came = set()
    for number, _ in one_of_each(ledger):
        (tmp_path / str(number)).mkdir()
        made = Made(tmp_path / str(number))
        ran, _, ended, _ = entered(made, journal, list(scripts(60, 3))[number], 60, 3)
        found = audited(made)
        came.add(bool(ended))
        assert (found.left_ms["speed"] == ran.kind_left_ms and found.stops == ()) if ended else set(found.left_ms.values()) == {None}
        assert balances(made) == ({f"left:{ran.kind_left_ms}ms"} if ended else balances(made)) and seen_of(made).doubts == []
        assert ended or not [one for one in balances(made) if "left:" in one]
    assert came == {True, False}


def test_it_is_asked_once_for_a_run_and_never_in_one(made, monkeypatch):
    """Not at a hand, nor after the last reading: what of the book is looked at then is as it was before this was asked."""
    asked, real = [], book_judgment.stops
    monkeypatch.setattr(book_judgment, "stops", lambda book: asked.append(book._db.in_transaction) or real(book))
    records = in_turn(made, *(("speed", f"t{number}", using(group=1)) for number in range(3)))
    assert [one.outcome.status for one in records] == ["stopped"] * 3 and asked == [True] * 3


def test_a_book_that_changed_under_a_run_that_was_let_by_is_refused_under_the_lock(made, monkeypatch):
    """The audit before was clear, and then somebody changed a line: what counts is what is there where nobody can write."""
    before = stopped(made, "WAL")
    assert audited(made).stops == ()
    real = t0_entry._Kept

    def kept(*given):
        changed(made, said(made, overlap_us=None))
        return real(*given)

    monkeypatch.setattr(t0_entry, "_Kept", kept)
    record, = in_turn(made, ("speed", "next", using()), before=before)
    assert record.outcome == Outcome("refused", "use_in_doubt", 0, 0) and record.halted is True and len(rows(made.path)["run"]) == 1


# ------------------------------------------------------------------------------------- what cannot be read is not empty


def unreadable(made):
    db = sqlite3.connect(made.path, isolation_level=None)
    db.execute("CREATE TABLE IF NOT EXISTS call (something TEXT)")
    db.close()


def test_lines_that_cannot_be_read_are_not_taken_for_none(made):
    book = TrialBook(made.path)
    try:
        assert book.called([("run", 1, "x")]) is False  # no table: there is no line
        unreadable(made)
        assert book.called([("run", 1, "x")]) is None and trial_guard.call_lines(book._db) is None
        assert book_judgment.stops(book) == (("book_unverifiable", ""),) and ("book_unverifiable", "") in audit(book, ()).stops
        assert set(audit(book, ()).left_ms.values()) == {None}
    finally:
        book.close()


def test_a_trial_is_not_closed_over_lines_that_cannot_be_read(made):
    """The closing and the lines are one commit: where what stands there is not known, neither is written, and the trial stays open."""
    book = TrialBook(made.path)
    try:
        assert book.open("speed:x", trial_guard.Budget(60, 3), trial_guard.Budget(7200, 10_000)) is None
        before = book.trials()
        unreadable(made)
        assert book.settle("speed:x", "stopped", "hand_limit", 3, 10, calls=[("x", 1, "{}")]) is not True
        assert book.trials() == before and book._db.in_transaction is False
    finally:
        book.close()


@pytest.mark.parametrize("unread", ["speed", "cash", "mtt"])
@pytest.mark.parametrize("code", ["use_in_doubt", "book_unverifiable"])
def test_where_what_one_share_used_is_not_known_by_this_book_no_share_has_a_balance(made, monkeypatch, unread, code):
    """It had been taken for a record that is short of it, as one of an earlier day can be; the other shares went on. That a row says so
    is one thing, and that it cannot be read another."""
    stopped(made, "DELETE")
    if code == "book_unverifiable":
        monkeypatch.setattr(book_judgment, "read", lambda book: None)
        monkeypatch.setattr(book_judgment, "stops", lambda book: ())  # (which would say it too)
    real = ledger_audit._used
    monkeypatch.setattr(ledger_audit, "_used", lambda book, kind: None if kind == unread else real(book, kind))
    found = audited(made)
    assert found.stops == ((code, unread),) and set(found.left_ms.values()) == {None}


def test_a_record_known_only_in_part_is_no_damage_of_this_book(made):
    """A lower bound of an earlier day: its share has no balance, and the others, and the book, go on."""
    stopped(made, "DELETE")
    book = TrialBook(made.path)
    try:
        found = audit(book, (Earlier("speed", "an earlier one", SHA, "before", 64_820, False),))
    finally:
        book.close()
    assert found.stops == () and found.left_ms == {"speed": None, "cash": CASH, "mtt": MTT} and found.used_ms["speed"] == 60_000 + 64_820


@pytest.mark.parametrize("used", ["5", [1], -9_000_000, 1.5, None, True])
def test_a_use_that_is_no_count_takes_nothing_from_what_is_known(made, used):
    """The line of one run says something that is no count: the other's seven seconds are still counted, and nothing is counted back."""
    machine = Clockwork(made.path)
    machine.run("speed", "a", 60, 3, using(7_000_000))
    machine.run("speed", "b", 60, 3, using(1_000_000))
    machine.book.close()
    db = sqlite3.connect(made.path)
    with db:
        line = json.loads(db.execute("SELECT line FROM call WHERE run_id = 'b'").fetchone()[0])
        db.execute("UPDATE call SET line = ? WHERE run_id = 'b'", (json.dumps({**line, "cpu_us": used}, sort_keys=True, separators=(",", ":")),))
        db.execute("UPDATE trial SET state = 'unknown', code = 'usage_unknown' WHERE trial_id = 'speed:b'")
    db.close()
    found = audited(made)
    assert found.stops and found.used_ms["speed"] == 7_000 and set(found.left_ms.values()) == {None}


@pytest.mark.parametrize("column", ["depends_on", "inputs", "ended"])
def test_a_text_nested_too_deep_to_be_read_is_told_by_all_three(made, column):
    machine = Clockwork(made.path)
    machine.run("speed", "a", 60, 3, using(7_000_000))
    machine.book.close()
    db = sqlite3.connect(made.path)
    with db:
        db.execute(f"UPDATE run SET {column} = ?", ("[" * 100_000 + "]" * 100_000,))
    db.close()
    assert audited(made).stops and balances(made) == {"not_known"}
    machine = Clockwork(made.path)
    try:
        machine.count = [60_000_000, 60_000_000]
        ran = machine.run("speed", "b", 60, 3, using())
        assert ran.outcome.status == "refused" and len(machine.rows()["run"]) == 1
    finally:
        machine.book.close()
