"""CASH-11A: one judgment of what a book says of its own runs, for the read-only summary, for the audit before an entry and for
the entry as it registers a run. Offline: made-up machines, books in a temporary directory, nothing let by of the judgment."""

import ast
import json
import re
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from training import (
    book_judgment,
    book_rows,
    copy_evidence,
    ledger_audit,
    t0_entry,
    trial_guard,
)
from training.ledger_audit import Earlier, audit
from training.trial_guard import Outcome, TrialBook

from .test_run_material import (
    DEP,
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


def audited(made, whole=True, history=()):
    book = TrialBook(made.path)
    try:
        return audit(book, history, whole=whole)
    finally:
        book.close()


def entry_says(made, run, history=()):
    """What the audit says before a run of this name is asked for."""
    book, label = TrialBook(made.path), Script()
    label.run_id = run
    try:
        plan = t0_entry.Plan("speed", "earlier", OTHER, run, made.path, (SHA,), ("x",), enabled=True)
        return ledger_audit.entry_error(plan, book, run, trial_guard.Budget(61, 3), label, history)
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


NOT_KNOWN = {  # the call, and this process's, the children's and the clock's share at the reading after it; what is booked; what is certain of it
    "a millisecond past the budget": (Turn(1, how="group", used=2_000_000, took=60_001_000), (58_001_000, 0, 60_001_000), 60_001, 60_001),
    "past it, the group's in the children's count too": (Turn(1, how="group", used=2_000_000, took=60_001_000, seen=True), (58_001_000, 2_000_000, 60_001_000), 60_001, 60_001),
    "past it, and the group not waited for yet": (Turn(1, how="not_yet", used=2_000_000, took=60_001_000), (57_001_000, 1_000_000, 60_001_000), 60_001, 60_001),
    "past it, and no answer": (Turn(1, how="fails", used=2_000_000, took=60_001_000), (58_001_000, 0, 60_001_000), 60_001, 60_001),
    "past it, no answer, and the children's count rose": (Turn(1, how="fails", used=2_000_000, took=60_001_000), (58_001_000, 1_000_000, 60_001_000), 60_001, 60_001),
    "just the budget": (Turn(1, how="group", used=2_000_000, took=60_000_000), (58_000_000, 0, 60_000_000), 60_000, 2_000),
    "less than it": (Turn(1, how="group", used=2_000_000, took=40_000_000), (30_000_000, 0, 40_000_000), 60_000, 2_000),
    "less than it, the group's in the children's count too": (Turn(1, how="group", used=2_000_000, took=40_000_000, seen=True), (30_000_000, 2_000_000, 40_000_000), 60_000, 2_000),
}


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("what", list(NOT_KNOWN))
def test_what_the_guard_measured_of_a_run_that_is_not_known_to_be_over_is_counted_and_what_it_only_kept_is_not(made, journal, what):
    """Review 8306994050 (1): 58001 ms of its own and two seconds of a group that may go on; the audit said two seconds. The budget that is booked where
    less was measured is no measure: the line's use is what is left that is certain. Whoever comes next, by the same name or another, adds nothing."""
    turn, cost, booked, certain = NOT_KNOWN[what]
    script = Script((turn,), {2: cost})
    record, = in_turn(made, ("speed", "a", script))
    changed_to(made, journal)
    there = rows(made.path)
    assert record.halted is True and [(row[1], row[-1]) for row in there["trial"]] == [("unknown", booked)]
    for run in ("a", "b"):
        for history in ((), (Earlier("speed", "earlier", OTHER, "a", certain, True, (DEP,), ("x",)),), (Earlier("speed", "earlier", OTHER, "a", certain + 7, False, (DEP,), ("x",)),)):
            found = audited(made, history=history)
            assert found.stops and set(found.left_ms.values()) == {None}
            assert found.used_ms == {"speed": certain + 7 * (len(history) and not history[0].complete), "cash": 0, "mtt": 0}
        assert entry_says(made, run).startswith("halted:") and not [one for one in balances(made) if "left:" in one]
        script, was = using(), script
        record, = in_turn(made, ("speed", run, script), before=was)
        assert (record.outcome.status, record.outcome.hands, record.halted) == ("refused", 0, True) and len(script.made) == 0
        assert all(rows(made.path)[name] == there[name] for name in ("run", "trial", "call", "tail"))


WITH_NO_RUN = {
    "a run that is not there was begun": (("CREATE TABLE begun (run_id TEXT PRIMARY KEY, own REAL NOT NULL, children REAL NOT NULL)", ()), ("INSERT INTO begun VALUES ('ghost', 1, 1)", ())),
    "a table of what was begun that lacks a column": (("CREATE TABLE begun (run_id TEXT PRIMARY KEY, own REAL NOT NULL)", ()),),
    "a highest reading that lacks a column": (("CREATE TABLE highest (one INTEGER PRIMARY KEY, own REAL NOT NULL)", ()),),
}


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("what", [*WITH_NO_RUN, "nothing"])
def test_a_book_with_no_run_and_no_call_is_judged_like_any_other(made, journal, what):
    """Review 8306994050 (2): without those two tables it was not asked, and there was a whole balance of each share; and a new book has one."""
    TrialBook(made.path).close()
    changed_to(made, journal)
    if what == "nothing":
        assert (audited(made).stops, audited(made).left_ms) == ((), {"speed": SPEED, "cash": CASH, "mtt": MTT}) and entry_says(made, "a") is None
        record, = in_turn(made, ("speed", "a", using()))
        assert record.outcome.code == "hand_limit" and audited(made).stops == ()
        return
    db = sqlite3.connect(made.path)
    with db:
        for sql, given in WITH_NO_RUN[what]:
            db.execute(sql, given)
    db.close()
    for run in ("ghost", "b"):
        assert audited(made).stops and set(audited(made).left_ms.values()) == {None} and entry_says(made, run).startswith("halted:")
        assert not [one for one in balances(made) if "left:" in one]
        script = using()
        record, = in_turn(made, ("speed", run, script))
        assert (record.outcome.status, record.outcome.hands, len(script.made)) == ("refused", 0, 0) and rows(made.path).get("run", []) == rows(made.path)["trial"] == []


ENDED = {"as it was": None, "a millisecond less": lambda text: text.replace("60000", "59999"), "a millisecond more": lambda text: text.replace("60000", "60001"),
         "nothing": lambda _: "[]", "no list": lambda _: "7", "nested too deep": lambda _: "[" * 100_000 + "]" * 100_000}


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("record", [None, 60_000, 59_000, 70_000])
@pytest.mark.parametrize("what", list(ENDED))
def test_a_run_that_is_on_record_as_well_is_counted_once_whatever_its_own_row_says(made, journal, record, what):
    """Review 8306994050 (3): what the record said beyond the run's own row was added to what the trial's says: 60001, 120000 - or nothing was said at
    all. It is one run: the more of the two is counted, once."""
    before = stopped(made, journal)
    history = () if record is None else (Earlier("speed", "earlier", OTHER, "late", record, True, (DEP,), ("x",)),)
    if ENDED[what] is not None:
        (ended,), = [(row[-1],) for row in rows(made.path)["run"]]
        changed(made, ("UPDATE run SET ended = ?", (ENDED[what](ended),)))
    there, found = rows(made.path), audited(made, history=history)
    assert found.used_ms["speed"] == max(record or 0, 60_000)
    well = what == "as it was" and record in (None, 60_000)
    assert (found.stops == ()) is well and set(found.left_ms.values()) == ({SPEED - 60_000, CASH, MTT} if well else {None})
    assert entry_says(made, "b", history) == (None if well else f"halted:{found.stops[0][0]}")
    if ENDED[what] is not None:
        assert not [one for one in balances(made) if "left:" in one]
        for run in ("late", "b"):
            script = using()
            again, = in_turn(made, ("speed", run, script), before=before)
            assert (again.outcome.status, again.halted, len(script.made)) == ("refused", True, 0)
            before = script
        assert all(rows(made.path)[name] == there[name] for name in ("run", "trial", "call", "tail", "handover"))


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


def test_what_judges_a_book_imports_nobody_who_asks_it():
    """Review 8306994050: the entry asks it, and it took the rows' readers from the entry. What both need stands under the two."""
    of = {module: {name for node in ast.walk(ast.parse(Path(module.__file__).read_text())) if isinstance(node, ast.ImportFrom | ast.Import)
                   for name in ([node.module] if isinstance(node, ast.ImportFrom) else [one.name for one in node.names])} for module in (book_judgment, book_rows, trial_guard)}
    ours = {module: {name for name in names if name not in sys.stdlib_module_names} for module, names in of.items()}
    assert ours == {book_judgment: {"book_rows", "trial_guard"}, book_rows: {"trial_guard"}, trial_guard: set()}


def test_each_run_is_gone_through_only_in_a_book_that_is_not_to_be_gone_by(made, monkeypatch):
    """Not at the looks an entry takes in the midst of its own run, with records bound or without."""
    before, asked = stopped(made, "DELETE"), []
    real = ledger_audit._Certain
    monkeypatch.setattr(ledger_audit, "_Certain", lambda book: asked.append(1) or real(book))
    in_turn(made, ("speed", "next", using()), before=before)
    well = (Earlier("speed", "earlier", OTHER, "late", 60_000, True, (DEP,), ("x",)), Earlier("speed", "another", OTHER, "outside", 5, True, (DEP,), ("x",)))
    assert audited(made, whole=False, history=well).stops == audited(made, history=well).stops == () and asked == []
    assert audited(made, history=well).used_ms["speed"] == audited(made).used_ms["speed"] + 5
    more = tuple(Earlier("speed", "earlier", OTHER, run, 70_000, True, (DEP,), ("x",)) for run in ("late", "next"))
    assert audited(made, history=more).used_ms["speed"] == 140_000 and asked


def columns_of(made):
    db = sqlite3.connect(":memory:")
    try:
        db.execute(f"CREATE TABLE one {made}")
        return [name for name, in db.execute("SELECT name FROM pragma_table_info('one') ORDER BY cid")]
    finally:
        db.close()


COLUMNS = {table: columns_of(made) for table, made in book_rows._TABLES.items()}


def booked_of(made, *runs):
    machine = Clockwork(made.path)
    try:
        for kind, name, script in runs:
            machine.run(kind, name, 60, 3, script)
    finally:
        machine.book.close()
    there = rows(made.path)
    after = {run: ms for run, ms, *_ in there["tail"]}
    return {row[0].split(":")[1]: (row[-1], after[row[0].split(":")[1]]) for row in there["trial"]}


def unstrict(table, *then):
    """The table made again as it is, but that it takes any value and holds none to be its only one; and what is then done to it."""
    return (f"CREATE TABLE again AS SELECT * FROM {table}", f"DROP TABLE {table}", f"ALTER TABLE again RENAME TO {table}", *then)


ALSO = "INSERT INTO trial VALUES ('speed:u', 'unknown', 'usage_unknown', 60, 3, 3, 60000)"
RECORD = {"a": ("speed", 40_000), "a more": ("speed", 50_000), "a cash": ("cash", 70_000)}
# what was done to the book of a, c (speed) and m (cash); the records; what of (a's trial, c's, c's tail) is still certain to have been used, and more
ALTERED = {
    "a state that is none": (("UPDATE trial SET state = 'zz' WHERE trial_id = 'speed:a'",), (), (1, 1, 1), 0),
    "... and a cost that is only held": (("UPDATE trial SET state = 'zz' WHERE trial_id = 'speed:a'", "UPDATE tail SET ms = 56000, held = 1 WHERE run_id = 'c'"), (), (1, 1, 0), 0),
    "... and on record": (("UPDATE trial SET state = 'zz' WHERE trial_id = 'speed:a'",), ("a",), (1, 1, 1), 0),
    "the run's row is gone": (("DELETE FROM run WHERE run_id = 'a'",), (), (1, 1, 1), 0),
    "the run's row is gone, and on record": (("DELETE FROM run WHERE run_id = 'a'",), ("a",), (1, 1, 1), 0),
    "the run's row is gone, and more on record": (("DELETE FROM run WHERE run_id = 'a'",), ("a more",), (1, 1, 1), "more"),
    "the run's row and its calls are gone, and on record": (("DELETE FROM run WHERE run_id = 'a'", "DELETE FROM call WHERE run_id = 'a'"), ("a",), (1, 1, 1), 0),
    "the trial's row is gone": (("DELETE FROM trial WHERE trial_id = 'speed:a'",), (), (1, 1, 1), 0),
    "the run's row is gone, beside one not known": (("DELETE FROM run WHERE run_id = 'a'", ALSO), (), (1, 1, 1), 0),
    "two runs of one trial, beside one not known": (("UPDATE run SET trial_id = 'speed:a' WHERE run_id = 'c'", ALSO), (), (1, 1, 1), 0),
    "a budget of hands that is none": (("UPDATE trial SET budget_hands = -1 WHERE trial_id = 'speed:a'",), (), (1, 1, 1), 0),
    "no runs": (("DROP TABLE run",), (), (1, 1, 1), 0),
    "a cost that is none": (("UPDATE tail SET ms = -1 WHERE run_id = 'a'",), (), (1, 1, 1), 0),
    "on record as of two shares": ((), ("a more", "a cash"), (1, 1, 1), "more"),
    "a budget that is a text": (unstrict("trial", "UPDATE trial SET budget_cpu_seconds = '60' WHERE trial_id = 'speed:a'"), (), (1, 1, 1), 0),
    "a budget that is nothing": (unstrict("trial", "UPDATE trial SET budget_cpu_seconds = NULL, state = 'unknown' WHERE trial_id = 'speed:a'"), (), (1, 1, 1), 0),  # its run's row says the same use, and that it was closed with it
    "a run of a trial that is none": (("UPDATE run SET trial_id = 'speed:zz' WHERE run_id = 'a'",), ("a",), (1, 1, 1), 0),
    "... and no calls": (("UPDATE run SET trial_id = 'speed:zz' WHERE run_id = 'a'", "DELETE FROM call"), ("a",), (1, 1, 1), 0),
    "a run of a trial of another share": (("UPDATE run SET trial_id = 'cash:a' WHERE run_id = 'a'",), ("a more",), (1, 1, 1), "more"),
    "a run of another's trial, of another share, and no calls": (("UPDATE run SET trial_id = 'cash:m' WHERE run_id = 'a'", "DELETE FROM call"), ("a",), (1, 1, 1), 0),
    "a trial of another name": (("UPDATE trial SET trial_id = 'speed:zz' WHERE trial_id = 'speed:a'",), ("a",), (1, 1, 1), 0),
    "a trial of another share": (("UPDATE trial SET trial_id = 'cash:a' WHERE trial_id = 'speed:a'",), (), (1, 1, 1), 0),
    "a run of another name": (("UPDATE run SET run_id = 'zz' WHERE run_id = 'a'",), ("a",), (1, 1, 1), 0),
    "a run that is there twice": (("INSERT INTO run SELECT 'zz', task, version, kind, first, depends_on, inputs, trial_id, state, ended FROM run WHERE run_id = 'a'",), ("a",), (1, 1, 1), 0),
    "a run of another share, and more on record": (("UPDATE run SET kind = 'cash' WHERE run_id = 'a'",), ("a more",), (1, 1, 1), "more"),
    "a run of no share, and more on record": (("UPDATE run SET kind = 'zz' WHERE run_id = 'a'",), ("a more",), (1, 1, 1), "more"),
    "a run of another's trial, and more on record": (("UPDATE run SET trial_id = 'speed:c' WHERE run_id = 'a'",), ("a more",), (1, 1, 1), "more"),
    "a call of another's trial": (("UPDATE call SET trial_id = 'speed:c' WHERE run_id = 'a'",), (), (1, 1, 1), 0),
    "a call that is there twice": ((*unstrict("call", "INSERT INTO call SELECT * FROM call WHERE run_id = 'a'"), "UPDATE trial SET state = 'unknown', cpu_ms = 60000 WHERE trial_id = 'speed:a'"), (), (1, 1, 1), 0),
    "a cost marked as nothing marks it": (("UPDATE tail SET ms = 56000, held = 'x' WHERE run_id = 'c'",), (), (1, 1, 0), 0),
    "two costs of one run": (unstrict("tail", "INSERT INTO tail SELECT run_id, 5000000, over, held FROM tail WHERE run_id = 'a'", "INSERT INTO tail VALUES ('a', 1, 0, 0)"), (), (1, 1, 1), "two"),
}


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("what", list(ALTERED))
def test_what_is_certain_to_be_used_is_counted_once_whatever_else_of_the_book_cannot_be_read(made, journal, what):
    """Our own review of the repair: one row amiss, and the use of all the others was not counted, or what was only held for one was; a run whose
    own row was gone was counted by its trial and by its record. Nothing of it raises, and nothing can be begun."""
    of = booked_of(made, ("speed", "a", using(20_000_000, 0, 20_000_000)), ("speed", "c", using(5_000_000)), ("cash", "m", using(7_000_000)))
    assert [of[run][0] for run in "acm"] == [40_000, 5_000, 7_000]
    changed_to(made, journal)
    sqls, records, (a, c, tail), more = ALTERED[what]
    db = sqlite3.connect(made.path)
    with db:
        for sql in sqls:
            db.execute(sql)
    db.close()
    history = tuple(Earlier(kind, "earlier", OTHER, "a", ms, True, (DEP,), ("x",)) for kind, ms in map(RECORD.get, records))
    there, found = rows(made.path), audited(made, history=history)
    least = a * 40_000 + c * 5_000
    after = of["a"][1] + tail * of["c"][1]
    if more == "two":
        least, more = least + 5_000_000, 0
    elif more == "more":  # the record is of the run as a whole
        least, more = least + 10_000, 0
    assert least + more <= found.used_ms["speed"] <= least + more + after and 7_000 <= found.used_ms["cash"] <= 7_000 + of["m"][1]
    assert found.stops and set(found.left_ms.values()) == {None} and entry_says(made, "b", history).startswith("halted:")
    if sqls:
        assert not [one for one in balances(made) if "left:" in one]
        for run in ("a", "b"):
            script = using()
            script.count, script.now = [90_000_000, 90_000_000], script.now + 90_000_000_000
            record, = in_turn(made, ("speed", run, script))
            assert (record.outcome.status, record.halted, len(script.made)) == ("refused", True, 0)
        after = rows(made.path)
        assert all(after.get(name, []) == there.get(name, []) for name in ("run", "trial", "call", "tail"))


class Cut(Script):
    """Cut off at one of the readings of its meter."""

    def __init__(self, at, *given):
        super().__init__(*given)
        self.left = at

    def meter(self):
        self.left -= 1
        if self.left < 0:
            raise KeyboardInterrupt
        return super().meter()


def no_call(own):
    return Script((Turn(how="not_made"),), {0: (own, 0, 5)})


def not_over(took):
    return Script((Turn(1, how="group", used=2_000_000, took=took),), {2: (58_001_000 if took > 60_000_000 else 30_000_000, 0, took)})


FIRST = (("speed", "a", lambda: using(20_000_000, 0, 20_000_000), 3_000_000), ("cash", "m", lambda: using(0, 0, 7_000_000), 4_000_000), ("speed", "n", lambda: no_call(11_000_000), 2_000_000))
# the last run of the book, and what is certain to have been used by it
LAST = {
    "one that ended": (lambda: using(0, 0, 7_000_000), 7_000),
    "past its budget, and not known to be over": (lambda: not_over(60_001_000), 60_001),
    "not known to be over": (lambda: not_over(40_000_000), 2_000),
    "cut off before its trial": (lambda: Cut(3, (Turn(3, used=6_000_000, took=5),), {2: (9_000_000, 0, 5)}), 0),
    "cut off in its trial": (lambda: Cut(7, (Turn(3, used=6_000_000, took=5),), {2: (9_000_000, 0, 5)}), 0),
}


def altered(there):
    """Every row taken out, and every column of every row made another that says less or names another: [(what, sql, what it is given)]."""
    runs, trials = [row[0] for row in there["run"]], [row[0] for row in there["trial"]]
    names = {"run_id": [*runs, "zz"], "trial_id": [*trials, "speed:zz", "cash:zz", "zz:zz"], "kind": ["speed", "cash", "mtt", "zz"], "state": ["zz", "unknown", "open", "failed", "stopped", "completed", "pending", "ended", "cleared"], "code": ["zz", "usage_unknown", "group_not_stopped", "hand_limit"], "held": [1, -1, "x"],
             "ended": ["", "[]", "x"], "line": ["", "{}", "x"]}
    for table in ("run", "trial", "call", "tail", "begun"):
        columns = COLUMNS[table]
        for number, row in enumerate(there.get(table, ())):
            yield (table, number, "gone"), f"DELETE FROM {table} WHERE rowid = {number + 1}", ()
            if table in ("run", "call"):  # (a second trial, or a second cost, is one more that says it was used)
                for other in names[columns[0]]:
                    yield (table, number, "again as", other), f"INSERT INTO {table} SELECT ?, {', '.join(columns[1:])} FROM {table} WHERE rowid = {number + 1}", (other,)
            for column, was in zip(columns, row, strict=True):
                for value in names.get(column, [-1] if type(was) in (int, float) else ["zz"]):
                    if value != was:
                        yield (table, number, column, value), f"UPDATE {table} SET {column} = ? WHERE rowid = {number + 1}", (value,)
                for value in {max(was + by, 0) for by in (-1, 1, -was, 5_000, 70_000)} - {was} if (table, column) in (("trial", "cpu_ms"), ("tail", "ms")) else ():
                    yield (table, number, column, value), f"UPDATE {table} SET {column} = ? WHERE rowid = {number + 1}", (value,)
                if (table, column) in (("run", "ended"), ("call", "line")) and was:
                    said, at = json.loads(was), 3 if table == "run" else "cpu_us"
                    for value in {max(said[at] + by, 0) for by in (-1_000, 1_000, 1, -said[at], 70_000_000)} - {said[at]}:
                        text = json.dumps([*said[:at], value, *said[at + 1:]]) if table == "run" else json.dumps({**said, at: value}, sort_keys=True, separators=(",", ":"))
                        yield (table, number, column, value), f"UPDATE {table} SET {column} = ? WHERE rowid = {number + 1}", (text,)
                if type(was) is str:
                    yield (table, number, column, "no text"), f"UPDATE {table} SET {column} = CAST(x'ff' AS TEXT) WHERE rowid = {number + 1}", ()


@pytest.mark.parametrize("record", ["none", "the same", "more", "no run of it"])
@pytest.mark.parametrize("last", list(LAST))
def test_whatever_one_value_of_a_book_is_made_no_use_is_counted_twice(made, last, record):
    """Every one of them, where three rounds of our own review had each found some more: never more than what was used, in a share or in all, nothing is raised, and where
    the book is stopped there is no balance. How much less it may be is said of each kind of damage above."""
    script, certain = LAST[last]
    machine, of = Clockwork(made.path), {}
    try:
        for kind, name, its, after in (*FIRST, ("speed", "u", script, 0)):
            try:
                machine.run(kind, name, 60, 3, its())
            except KeyboardInterrupt:
                pass
            machine.went(after)
    finally:
        machine.book.close()
    there = rows(made.path)
    tails = {run: ms for run, ms, _, held in there["tail"] if held != 1}
    trials = {row[0].split(":")[1]: row[-1] for row in there["trial"]}
    of = {run: trials[run] + tails[run] for run in "amn"}
    of["u"] = certain + 2_000 + tails.get("u", 0)  # (what went by before it is in its own count, as it took the account over)
    shares = {"a": "speed", "m": "cash", "n": "speed", "u": "speed"}
    history = {"none": (), "no run of it": (Earlier("speed", "earlier", OTHER, "day before", 64_820, False, identified=False),)}.get(
        record, tuple(Earlier(shares[run], "earlier", OTHER, run, ms + 5_000 * (record == "more"), True, (DEP,), ("x",)) for run, ms in of.items()))
    truth = {kind: sum(ms + 5_000 * (record == "more") for run, ms in of.items() if shares[run] == kind) for kind in ("speed", "cash")}
    truth["speed"] += 64_820 * (record == "no run of it")
    source, wrong, seen = sqlite3.connect(made.path), [], 0
    edits = [(what, sql, given) for what, sql, given in altered(there)]
    other = SimpleNamespace(path=made.path + ".altered")
    for what, sql, given in edits:
        db = sqlite3.connect(other.path, isolation_level=None)
        source.backup(db)
        try:
            db.execute(sql, given)
        except sqlite3.IntegrityError:  # there is one of that name
            continue
        finally:
            db.close()
        found, seen = audited(other, history=history), seen + 1
        # (kept for a trial that is not over, where every row can be read and their names agree: it is charged, as it was)
        kept = 60_000 - certain if last.startswith(("cut off in", "not known")) else 0
        moved = what[2] == "kind" or (what[0], what[2]) in (("tail", "run_id"), ("trial", "trial_id"))  # it says that what was used was used of another share: no more in all
        over = {kind: found.used_ms[kind] - ms for kind, ms in truth.items() if found.used_ms[kind] > ms + kept * (kind == "speed")}
        # what stands in one place only is what that says: what was booked after a run, as long as the readings have room for it, and what one not known to be over was measured at
        only = what[2] == "ms" or what[:3] in (("trial", 3, "cpu_ms"), ("call", 2, "line")) and last != "one that ended"
        if only and type(what[3]) is int:
            continue
        if (over and not moved) or sum(found.used_ms.values()) > sum(truth.values()) + kept:
            wrong.append((what, over))
        # and none is lost that anything else in the book says: what a run cost after its trial stands in one place only, and so does what one
        # that was never known to be over was measured at; and the cost is not taken for spent where the run's row says that nobody has cleared it
        once = ("tail",) if last == "one that ended" else ("tail", "trial")
        between = what[2] in ("cpu_ms", "ended", "line") and type(what[3]) is int  # two sums, and a run of another share between the readings: the less
        if not between and last in ("one that ended", "past its budget, and not known to be over") and (what[0] not in once or what[0] == "trial" and what[1] < 3) \
                and not (what[:3:2] == ("run", "state") and what[3] in ("pending", "ended")) and sum(found.used_ms.values()) < sum(truth.values()):
            wrong.append((what, "lost", sum(truth.values()) - sum(found.used_ms.values())))
        assert not found.stops or set(found.left_ms.values()) == {None}, what
        assert found.stops == () or entry_says(other, "b", history).startswith("halted:"), what
    source.close()
    assert wrong == [] and seen > 200


@pytest.mark.parametrize("sql", [
    "UPDATE trial SET cpu_ms = -1 WHERE trial_id = 'speed:a'",  # its run's row says what it was
    "UPDATE trial SET hands = -1 WHERE trial_id = 'speed:a'",  # and no whole budget is taken for it
    "UPDATE trial SET trial_id = 'speed:zz' WHERE trial_id = 'speed:n'", "UPDATE run SET trial_id = 'speed:a' WHERE run_id = 'n'",
    "DELETE FROM run WHERE run_id = 'n'", "UPDATE run SET ended = CAST(x'ff' AS TEXT) WHERE run_id = 'n'", "UPDATE run SET run_id = 'zz' WHERE run_id = 'n'",
    "UPDATE call SET line = 'x' WHERE run_id = 'a'", "UPDATE call SET run_id = 'n' WHERE run_id = 'a'"])
@pytest.mark.parametrize("record", ["none", "the same", "no run of it"])
def test_what_is_certain_is_not_lost_to_one_value_that_is_amiss(made, sql, record):
    of = booked_of(made, *((kind, name, its()) for kind, name, its, _ in FIRST))
    assert of == {"a": (40_000, of["a"][1]), "m": (7_000, of["m"][1]), "n": (11_000, of["n"][1])}
    history = {"none": (), "no run of it": (Earlier("speed", "earlier", OTHER, "day before", 64_820, False, identified=False),)}.get(
        record, (Earlier("speed", "earlier", OTHER, "n", sum(of["n"]), True, (DEP,), ("x",)), Earlier("speed", "earlier", OTHER, "a", sum(of["a"]), True, (DEP,), ("x",))))
    db = sqlite3.connect(made.path)
    with db:
        db.execute(sql)
    db.close()
    found = audited(made, history=history)
    assert found.stops and set(found.left_ms.values()) == {None}
    assert found.used_ms == {"speed": sum(of["a"]) + sum(of["n"]) + 64_820 * (record == "no run of it"), "cash": sum(of["m"]), "mtt": 0}


def test_the_tables_are_held_to_what_a_book_is_made_with(made):
    stopped(made, "DELETE")
    db = sqlite3.connect(made.path)
    for sql in (t0_entry._HALT, t0_entry._ODD, t0_entry._BEGUN):
        db.execute(sql)
    db.commit()
    there = dict(db.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'").fetchall())
    assert book_rows._as_made(db)
    db.close()
    assert {name: book_rows._words(sql) for name, sql in there.items()} \
        == {name: book_rows._words(f"CREATE TABLE {name} {made}") for name, made in book_rows._TABLES.items()}


LACKING = [(ran, table, column) for table, columns in COLUMNS.items() for column in columns
           for ran in (False, True) if not ran or table in ("once", "unconfirmed", "anomaly", "halt")]  # (the others have rows by then)


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize(("ran", "table", "column"), LACKING)
def test_an_empty_table_that_is_another_is_told_before_a_run_is_registered(made, journal, ran, table, column):
    """Our own review: a table of trials with no code had no row, so it could be read; the audit had a whole balance, and the entry registered a
    run that it could then not open."""
    TrialBook(made.path).close()
    before = stopped(made, "DELETE") if ran else None
    changed_to(made, journal)
    db = sqlite3.connect(made.path)
    with db:
        db.execute(f"DROP TABLE IF EXISTS {table}")
        db.execute(f"CREATE TABLE {table} ({', '.join('x' if one == column else one for one in COLUMNS[table])})")
    db.close()
    there = rows(made.path)
    assert audited(made).stops and set(audited(made).left_ms.values()) == {None} and entry_says(made, "b").startswith("halted:")
    assert not [one for one in balances(made) if "left:" in one]
    for run in ("late", "b"):
        script = using()
        record, = in_turn(made, ("speed", run, script), before=before)
        before = script
        assert (record.outcome.status, record.halted, len(script.made)) == ("refused", True, 0)
        assert all(rows(made.path).get(name, []) == there.get(name, []) for name in ("run", "trial", "tail", "call"))


def refused_before_anything(made, before, *more):
    """All three say it, and there is no balance; then, each time the book is opened again, neither that run nor one of another name is registered, called or stopped."""
    there = rows(made.path)
    found = audited(made)
    assert found.stops and set(found.left_ms.values()) == {None} and entry_says(made, "next").startswith("halted:")
    assert not [one for one in balances(made) if "left:" in one]
    for run in ("next", "other", "next"):
        script = using()
        record, = in_turn(made, ("speed", run, script), before=before)
        before = script
        assert (record.outcome.status, record.halted, len(script.made), script.at) == ("refused", True, 0, None)
        # (what the meter shows is noted by whoever asks, also of one that is refused)
        assert all(rows(made.path).get(name, []) == there.get(name, []) for name in TABLES if name not in ("highest", "anomaly"))


def made_as(made, journal, ran, *sqls):
    TrialBook(made.path).close()
    before = stopped(made, "DELETE") if ran else None
    changed_to(made, journal)
    db = sqlite3.connect(made.path)
    with db:
        for sql in sqls:
            db.execute(sql)
    db.close()
    return before


OTHERS = {"TEXT": "INTEGER", "INTEGER": "TEXT", "REAL": "TEXT"}
MADE_OTHER = [(table, f"{column} {was}", f"{column} {OTHERS[was]}") for table, made in book_rows._TABLES.items() for column, was in re.findall(r"(\w+) (TEXT|INTEGER|REAL)\b", made) if column != "seq"] \
    + [(table, was, was.replace(" ", chr(0xA0))) for table, made in book_rows._TABLES.items() for was in ("PRIMARY KEY", "NOT NULL", "own REAL") if was in made and "STRICT" not in made and "AUTO" not in made + was] \
    + [(table, was, other) for table, made in book_rows._TABLES.items() for was, other in ((" STRICT", ""), (" NOT NULL", ""), (" NOT NULL", " NOT NULL UNIQUE"), (" NOT NULL", " NOT NULL CHECK (0)")) if was in made]


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize(("table", "was", "other"), MADE_OTHER)
def test_an_empty_table_that_takes_other_values_is_told_before_a_run_is_registered(made, journal, table, was, other):
    """P1 (review 8309429396): of the calls, a `line` that was no text: three hands were played before anything could be written; and of the trials, a name that was none."""
    sql = book_rows._TABLES[table].replace(was, other, 1)
    before = made_as(made, journal, table in ("anomaly", "halt"), f"DROP TABLE IF EXISTS {table}", f"CREATE TABLE {table} {sql}")
    refused_before_anything(made, before)


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("table", list(book_rows._TABLES))
def test_a_table_under_its_name_in_capitals_is_that_table(made, journal, table):
    """P1 (review 8309429396): `Begun` was read by SQLite and not there for us, so that what it held was not told."""
    before = made_as(made, journal, table in ("anomaly", "halt", "tail", "run", "handover"), f"DROP TABLE IF EXISTS {table}", f"CREATE TABLE {table.capitalize()} {book_rows._TABLES[table]}")
    refused_before_anything(made, before)


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("name", ["begun", "Begun"])
def test_what_a_run_that_is_not_there_began_is_told_by_whatever_name(made, journal, name):
    before = made_as(made, journal, False, t0_entry._BEGUN.replace("begun", name), f"INSERT INTO {name} VALUES ('ghost', 1, 1)")
    refused_before_anything(made, before)


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("sql", ["CREATE VIEW halt AS SELECT 1 AS trial_id, 2 AS reason WHERE 0", "CREATE VIEW Begun AS SELECT 1 AS run_id, 2 AS own, 3 AS children WHERE 0",
                                 "CREATE UNIQUE INDEX one ON trial (state)", "CREATE INDEX begun ON trial (state)", "CREATE INDEX one ON Call (line)"])
def test_what_is_no_table_of_a_book_is_told_too(made, journal, sql):
    TrialBook(made.path).close()
    before = made_as(made, journal, False, trial_guard._CALLS, sql)
    refused_before_anything(made, before)


@pytest.mark.parametrize("table", list(book_rows._TABLES))
def test_a_column_that_was_renamed_and_has_its_name_again_is_the_same(made, table):
    """SQLite writes it in quotes then. A word of the table's own making in quotes is another thing: the name of a type."""
    db = sqlite3.connect(":memory:")
    db.execute(f"CREATE TABLE {table} {book_rows._TABLES[table]}")
    for column in COLUMNS[table]:
        db.execute(f"ALTER TABLE {table} RENAME COLUMN {column} TO other")
        assert not book_rows._as_made(db)
        db.execute(f"ALTER TABLE {table} RENAME COLUMN other TO {column}")
        assert book_rows._as_made(db)
    db.close()
    for word in ("PRIMARY", "NOT"):
        sql = book_rows._TABLES[table].replace(f"{word} ", f'"{word}" ', 1)
        db = sqlite3.connect(":memory:")
        try:
            db.execute(f"CREATE TABLE {table} {sql}")
        except sqlite3.OperationalError:
            continue
        finally:
            there = book_rows._as_made(db)
            db.close()
        assert not there or sql == book_rows._TABLES[table]


@pytest.mark.parametrize("journal", JOURNALS)
def test_a_book_of_empty_tables_as_they_are_made_is_an_empty_book(made, journal):
    made_as(made, journal, False, *(f"CREATE TABLE IF NOT EXISTS {table} {sql}" for table, sql in book_rows._TABLES.items()))
    found = audited(made)
    assert found.stops == () and found.left_ms == {"speed": SPEED, "cash": CASH, "mtt": MTT} and entry_says(made, "next") is None
    script = using()
    record, = in_turn(made, ("speed", "next", script))
    assert record.outcome.status == "stopped" and len(script.made) == 1


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("sql", ["UPDATE run SET ended = '[\"failed\",\"group_not_stopped\",3,60000,3]'", "a person", "UPDATE trial SET state = 'failed'", "UPDATE trial SET state = 'stopped'", "UPDATE trial SET state = 'completed'"])
def test_what_is_kept_for_a_trial_not_known_to_be_over_is_no_use_whatever_says_it_ended(made, journal, sql):
    """Our own review of the repair: the run's row says the same sum where a person cleared it, and that is the budget all the same. Its trial's code says so."""
    machine = Clockwork(made.path)
    ran = machine.run("speed", "u", 60, 3, not_over(40_000_000))
    if sql == "a person":
        machine.looked_into(ran, 0)
    machine.book.close()
    changed_to(made, journal)
    if sql != "a person":
        db = sqlite3.connect(made.path)
        with db:
            db.execute(sql)
        db.close()
    used = audited(made).used_ms["speed"]
    assert used == (2_000 if sql != "a person" else used) and used < 60_000 and set(audited(made).left_ms.values()) == {None}


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("record", ["none", "the same"])
@pytest.mark.parametrize("where", ["the trial's row", "the run's row"])
@pytest.mark.parametrize("by", [-1, 1, None, 5_000, 48_998])
@pytest.mark.parametrize(("its", "used"), [(lambda: no_call(11_000_000), 11_002), (lambda: using(20_000_000, 0, 20_000_000), 40_002), (lambda: using(1_000, 7_000_000), 7_003)])
def test_which_of_two_sums_it_was_is_what_the_readings_of_the_run_bear_out(made, journal, record, where, by, its, used):
    """P1 (review 8310543213): a wrong sum that is a count was taken for what was used, though the run's own row, the two readings it began and ended at and its
    call's line all said the other - and the wrong one of its row was not."""
    script = its()
    in_turn(made, ("speed", "one", using()), ("speed", "two", script))
    there = rows(made.path)
    assert [(row[0], row[6]) for row in there["trial"]] == [("speed:one", 0), ("speed:two", used)] and [row[1] for row in there["tail"]] == [0, 0]
    changed_to(made, journal)
    wrong = 0 if by is None else used + by
    db = sqlite3.connect(made.path)
    with db:
        if where == "the trial's row":
            db.execute("UPDATE trial SET cpu_ms = ? WHERE trial_id = 'speed:two'", (wrong,))
        else:
            ended = json.loads({row[0]: row[9] for row in there["run"]}["two"])
            db.execute("UPDATE run SET ended = ? WHERE run_id = 'two'", (json.dumps([*ended[:3], wrong, ended[4]]),))
    db.close()
    history = () if record == "none" else (Earlier("speed", "earlier", OTHER, "two", used, True, (DEP,), ("x",)),)
    assert audited(made, history=history).used_ms == {"speed": used, "cash": 0, "mtt": 0}
    refused_before_anything(made, script)


@pytest.mark.parametrize("more", [5_000, 70_000])
@pytest.mark.parametrize("its", [lambda: no_call(11_000_000), lambda: using(1_000, 7_000_000)])
def test_what_is_booked_after_a_run_is_no_more_than_its_readings_have_room_for(made, more, its):
    script = its()
    in_turn(made, ("speed", "one", using()), ("speed", "two", script))
    used = rows(made.path)["trial"][1][-1]
    db = sqlite3.connect(made.path)
    with db:
        db.execute("UPDATE tail SET ms = ? WHERE run_id = 'two'", (more,))
    db.close()
    assert audited(made).used_ms["speed"] == used
    refused_before_anything(made, script)


@pytest.mark.parametrize("by", [-1, 1, -11_000, 5_000])
@pytest.mark.parametrize("left", ["the highest reading", "the last reading", "both"])
def test_of_two_sums_nothing_bears_out_no_more_than_the_less_is_certain(made, by, left):
    """Where it began is not there, or a run of another share stands between: then the meter does not say what this one used."""
    of = booked_of(made, *((kind, name, its()) for kind, name, its, _ in FIRST))
    db = sqlite3.connect(made.path)
    with db:
        db.execute("UPDATE trial SET cpu_ms = cpu_ms + ? WHERE trial_id = 'speed:n'", (by,))
        db.execute({"the highest reading": "DELETE FROM highest", "the last reading": "DELETE FROM handover", "both": "DROP TABLE handover"}[left])
    db.close()
    used = audited(made).used_ms["speed"]
    assert sum(of["a"]) + of["n"][1] + min(of["n"][0], of["n"][0] + by) <= used <= sum(of["a"]) + sum(of["n"])


@pytest.mark.parametrize("sqls", [
    ("UPDATE trial SET state = 'unknown' WHERE trial_id = 'speed:n'", "UPDATE run SET trial_id = 'speed:a' WHERE run_id = 'n'"),
    ("UPDATE trial SET state = 'unknown' WHERE trial_id = 'speed:a'", "UPDATE run SET kind = CAST(x'ff' AS TEXT) WHERE run_id = 'a'"),
    ("UPDATE trial SET state = 'unknown' WHERE trial_id = 'speed:a'", "UPDATE run SET state = CAST(x'ff' AS TEXT) WHERE run_id = 'a'"),
    ("UPDATE trial SET state = 'unknown' WHERE trial_id = 'speed:n'", "UPDATE trial SET code = CAST(x'ff' AS TEXT) WHERE trial_id = 'speed:n'")])
def test_a_use_two_rows_agree_on_is_counted_where_a_second_value_is_amiss(made, sqls):
    of = booked_of(made, *((kind, name, its()) for kind, name, its, _ in FIRST))
    db = sqlite3.connect(made.path)
    with db:
        for sql in sqls:
            db.execute(sql)
    db.close()
    assert audited(made).used_ms == {"speed": sum(of["a"]) + sum(of["n"]), "cash": sum(of["m"]), "mtt": 0}


@pytest.mark.parametrize("ended", ["", "x", "[]"])
def test_a_trial_that_is_open_again_keeps_nothing_where_its_run_has_ended(made, ended):
    of = booked_of(made, *((kind, name, its()) for kind, name, its, _ in FIRST))
    db = sqlite3.connect(made.path)
    with db:
        db.execute("UPDATE trial SET state = 'open' WHERE trial_id = 'speed:n'")
        db.execute("UPDATE run SET ended = ? WHERE run_id = 'n'", (ended,))
    db.close()
    assert audited(made).used_ms["speed"] <= sum(of["a"]) + sum(of["n"])


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("state", ["unknown", "open", "zz"])
@pytest.mark.parametrize("record", ["none", "the same", "less", "more"])
@pytest.mark.parametrize(("its", "used"), [(lambda: no_call(11_000_000), 11_000), (lambda: using(20_000_000, 0, 20_000_000), 40_000)])
def test_a_use_two_rows_agree_on_is_counted_whatever_state_the_trial_s_is_in(made, journal, state, record, its, used):
    """P1 (review 8309429396): with nothing but the state of the trial's row another, the eleven seconds of a run with no call were none and half of the other's were lost."""
    script = its()
    in_turn(made, ("speed", "speed", script))
    after, = [row[1] for row in rows(made.path)["tail"]]
    changed_to(made, journal)
    db = sqlite3.connect(made.path)
    with db:
        db.execute("UPDATE trial SET state = ?", (state,))
    db.close()
    said = {"none": None, "the same": used + after, "less": used - 1_000, "more": used + after + 5_000}[record]
    history = () if said is None else (Earlier("speed", "earlier", OTHER, "speed", said, True, (DEP,), ("x",)),)
    found = audited(made, history=history)
    assert found.used_ms == {"speed": max(used + after, said or 0), "cash": 0, "mtt": 0}
    refused_before_anything(made, script)


def test_a_highest_reading_no_meter_has_is_refused_and_not_raised(made):
    last_cleared(made)
    db = sqlite3.connect(made.path)
    with db:
        db.execute("INSERT INTO run SELECT 'p', task, version, 'speed', 0, depends_on, inputs, 'speed:p', 'pending', '[]' FROM run WHERE run_id = 'a'")
        db.execute(t0_entry._BEGUN)
        db.execute("INSERT INTO begun VALUES ('p', 5, 0)")
        db.execute("UPDATE highest SET own = 1e308")
    db.close()
    assert audited(made).stops and audited(made).used_ms["speed"] >= 9_000 and set(audited(made).left_ms.values()) == {None} and entry_says(made, "b").startswith("halted:")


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
    """The line of one run says something that is no count: the other's seven seconds are still counted, and nothing is counted back. That one's
    own is what its row and its trial's both say."""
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
    assert found.stops and found.used_ms["speed"] == 8_000 and set(found.left_ms.values()) == {None}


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
