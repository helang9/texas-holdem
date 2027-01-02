"""CASH-02A: the entry for a measured run, on made-up groups and clocks. Nothing is started for real.

Issue #1, comment 8132134110.
"""

import contextlib
import json
import os
import shutil
import sqlite3
import sys
from dataclasses import replace
from types import SimpleNamespace

import pytest

from training import t0_entry
from training.ledger_audit import audit
from training.t0_entry import SHARES, Accounts, Plan, _beside, charge_after, note_back
from training.t0_entry import run_t0 as entry_t0
from training.trial_guard import _CALLS, Budget, Outcome, TrialBook, _KeptAlone

from .test_group_supervisor import ROLES, Sim, hand, supervisor

pytestmark = pytest.mark.usefixtures("stand_in_calls")

SHA, OTHER = "a" * 40, "b" * 40
def run_t0(*args, **more):
    """`run_t0` as these tests ask it. A test that gives a meter and says nothing of the outer start is given one
    of this fixture's own, apart from the meter - which is not asked for it: where the book's meter was left
    (the highest reading kept there, or handed over), and nothing in a book that has none."""
    if "meter" in more and "outer_meter" not in more and "outer_start" not in more:
        left = where_the_book_stands(getattr(args[0], "book_path", None))
        more["outer_meter"] = lambda: left
    return entry_t0(*args, **more)


def where_the_book_stands(path):
    import sqlite3

    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            left = db.execute("SELECT max(own), max(children) FROM (SELECT own, children FROM handover UNION ALL "
                              "SELECT own, children FROM highest)").fetchone()
        finally:
            db.close()
    except (sqlite3.Error, TypeError):
        return (0.0, 0.0)
    return (0.0, 0.0) if None in left else (float(left[0]), float(left[1]))


SMALL = Budget(2, 1)
JOURNALS = pytest.mark.parametrize("journal", ["delete", "wal"])


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "t0.db")


def earlier(book, trial_id, cpu_ms, ended=None, seconds=1800):
    """A run of an earlier day, cleared, with its trial: written straight into the book."""
    from training.t0_entry import _RUN, _TAIL

    book._db.execute(_RUN)
    book._db.execute(_TAIL)
    book._db.execute("INSERT INTO tail VALUES (?, 0, 0, 0)", ("old-" + trial_id,))
    book._db.execute("INSERT INTO trial VALUES (?, 'stopped', 'cpu_limit', ?, 1000, 0, ?)", (trial_id, seconds, cpu_ms))
    book._db.execute("INSERT INTO run VALUES (?, 't', ?, ?, 0, '[]', '[]', ?, 'cleared', ?)",
                     ("old-" + trial_id, SHA, trial_id.split(":")[0], trial_id,
                      json.dumps(ended or ["stopped", "cpu_limit", 0, cpu_ms, 0])))


def continued(path, meter):
    """`meter` as a stretch of the one cumulative meter of the book at `path`: it is never behind the highest reading
    kept there. (The sims of these tests each count from nothing; a book is measured by one meter.)"""
    import sqlite3

    base, last = [0.0, 0.0], [0.0, 0.0]

    def read():
        got = meter()
        if type(got) is not tuple or len(got) != 2 or any(type(x) not in (int, float) or not 0 <= x < float("inf") for x in got):
            return got  # no reading: it is passed on as it is
        db = None
        try:
            db = sqlite3.connect(path)
            left = db.execute("SELECT max(own), max(children) FROM (SELECT own, children FROM handover UNION ALL "
                              "SELECT own, children FROM highest)").fetchone()
        except sqlite3.Error:
            left = (None, None)
        finally:
            if db is not None:
                db.close()  # also when the tables are not there yet: a connection let go of unclosed keeps its locks
        if None not in left and all(now >= before for now, before in zip(got, last)):  # its own step back is left to be seen
            for i in (0, 1):
                base[i] = max(base[i], left[i] - got[i])
        last[:] = got
        return got[0] + base[0], got[1] + base[1]

    return read


def plan(path, **more):
    return Plan(**{"kind": "cash", "task": "CASH-02 T0", "version": SHA, "run_id": "run-1", "book_path": path,
                   "depends_on": (OTHER,), "inputs": ("fixture-60-61",), "enabled": True, **more})


def run(plan_, book, sim, name="a", budget=SMALL, meter=None, **labels):
    watcher = supervisor(sim, **{"task": plan_.task, "version": plan_.version, "run_id": plan_.run_id, **labels})
    one = continued(plan_.book_path, meter or sim.meter)
    return run_t0(plan_, book, name, budget, ROLES, lambda *args: 0, supervisor=watcher,
                  meter=one, outer_meter=lambda: one(), clock=sim.clock, cores=lambda: 1)


def test_it_is_off_unless_the_plan_says_so_and_a_plan_that_is_not_one_starts_nothing(path):
    book = TrialBook(path)
    for bad, code in ((replace(plan(path), enabled=False), "disabled"), (Plan("cash", "t", SHA, "r", path), "disabled"),
                      (replace(plan(path), enabled=1), "disabled"), (replace(plan(path), kind="sng"), "bad_plan"),
                      (replace(plan(path), version="abc"), "bad_plan"), (replace(plan(path), version=SHA[:39] + "G"), "bad_plan"),
                      (replace(plan(path), depends_on=("abc",)), "bad_plan"), (replace(plan(path), task=""), "bad_plan"),
                      (replace(plan(path), book_path="t0.db"), "bad_plan"), (replace(plan(path), inputs=["x"]), "bad_plan"),
                      (None, "bad_plan")):
        sim = Sim(hand(0.5))
        found = run(bad if bad is not None else plan(path), book, sim) if bad is not None else run_t0(None, book, "a", SMALL, ROLES, None)
        assert found.outcome == Outcome("refused", code) and sim.groups == [] and book.trials() == []
    for name in ("", "A", "a b", "../a", "a:b", None):
        sim = Sim(hand(0.5))
        assert run(plan(path), book, sim, name=name).outcome == Outcome("refused", "bad_name") and sim.groups == []
    book.close()


def test_another_book_another_version_another_task_or_another_run_starts_nothing(path, tmp_path):
    book, other = TrialBook(path), TrialBook(str(tmp_path / "other.db"))
    sim = Sim(hand(0.5))
    assert run(plan(path), other, sim).outcome == Outcome("refused", "book_mismatch")
    for labels in ({"version": OTHER}, {"task": "something else"}, {"run_id": "run-2"}):
        assert run(plan(path), book, sim, **labels).outcome == Outcome("refused", "version_mismatch")
    assert sim.groups == [] and book.trials() == [] and other.trials() == []
    book.close()
    other.close()


@pytest.mark.parametrize("script, status, code", [([("spend", 0.5, 0.5), ("return", 0)], "completed", "completed"),
                                                  ([("spend", 0.5, 0.5), ("raise",)], "failed", "step_failed")],
                         ids=["completed", "failed"])
def test_a_parent_s_200_ms_and_a_group_s_500_that_the_children_s_count_shows_too_are_700_also_when_it_fails(path, script, status, code):
    book = TrialBook(path)
    sim = Sim(script)

    def meter():  # this process has used 0.2 s since the start once the group has run; the group is in the children's count
        own, kids = sim.meter()
        return own + (0.2 if sim.groups and sim.groups[0].cpu else 0.0), kids

    found = run(plan(path), book, sim, meter=meter, budget=Budget(3, 1))
    assert found.outcome == Outcome(status, code, 0, 700) and found.halted is False
    assert found.kind_left_ms == SHARES["cash"] * 1000 - 700 and found.trial_id == "cash:a" and found.plan == plan(path)
    assert book.trials() == [("cash:a", status, code, 2, 1, 0, 700)]  # the trial has the budget less the reserved second
    book.close()


def test_the_three_shares_are_two_twelve_and_ten_hours_and_none_lends_to_another(path):
    assert SHARES == {"speed": 7200, "cash": 43200, "mtt": 36000} and sum(SHARES.values()) == 24 * 3600
    book = TrialBook(path)
    full = Budget(1800, 1000)
    for n in range(4):  # four half hours of speed tests: the two hours are gone
        sim = Sim([("spend", 5000.0, 5000.0)])
        found = run(plan(path, kind="speed", run_id=f"run-s{n}"), book, sim, name=f"s{n}", budget=full)
        # the trial stops a reserved second before the run's limit: 1799 of each half hour
        assert found.outcome == Outcome("stopped", "cpu_limit", 0, 1_799_000) and found.kind_left_ms == 7_200_000 - (n + 1) * 1_799_000
    sim = Sim(hand(0.5))
    found = run(plan(path, kind="speed", run_id="run-s4"), book, sim, name="s4", budget=Budget(5, 1))
    assert found.outcome == Outcome("refused", "share_exhausted") and found.kind_left_ms == 4000 and sim.groups == []  # not from cash
    for kind in ("cash", "mtt"):  # and the others have all of theirs
        sim = Sim(hand(0.5))
        found = run(plan(path, kind=kind, run_id="run-" + kind), book, sim, name="x")
        assert found.outcome.status == "stopped" and found.kind_left_ms == SHARES[kind] * 1000 - 500
    book.close()


def test_a_share_takes_exactly_what_fits_and_not_a_second_more(path):
    book = TrialBook(path)
    earlier(book, "speed:old", 7200 * 1000 - 2000)
    earlier(book, "cash:old", 123456)
    sim = Sim(hand(0.5))
    assert run(plan(path, kind="speed"), book, sim, name="a", budget=Budget(3, 1)).outcome == Outcome("refused", "share_exhausted")
    assert sim.groups == []
    found = run(plan(path, kind="speed"), book, sim, name="a", budget=Budget(2, 1))
    assert found.outcome == Outcome("stopped", "hand_limit", 1, 500) and found.kind_left_ms == 1500
    book.close()


def test_a_trial_of_no_kind_in_the_book_leaves_no_share_known(path):
    book = TrialBook(path)
    earlier(book, "T1", 5)
    sim = Sim(hand(0.5))
    found = run(plan(path), book, sim)
    assert found.outcome == Outcome("refused", "book_inconsistent") and found.halted and sim.groups == []  # (as the audit has it: its run is of no kind a plan can have)
    book.close()


UNKNOWN = {
    "a group not seen to stop": ([("ask",), ("child", True), ("spend", 9.0, 9.0)], "group_not_stopped"),
    "a group that cannot be measured": ("blind", "supervisor_failed"),
}


@JOURNALS
@pytest.mark.parametrize("how", [*UNKNOWN, "closing not confirmed", "the last answer of a sound closing lost"])
@pytest.mark.parametrize("next_kind", ["cash", "speed", "mtt"])
def test_a_run_that_leaves_anything_not_known_halts_the_book_for_every_kind_across_reopening(path, journal, how, next_kind):
    db = sqlite3.connect(path)
    db.execute(f"PRAGMA journal_mode={journal}")
    db.close()
    book = TrialBook(path)
    if how in UNKNOWN:
        script, code = UNKNOWN[how]
        sim = Sim(hand(0.5), blind=True) if script == "blind" else Sim(script)
    else:
        sim, code, real = Sim(hand(0.5)), "settle_unconfirmed", book.settle
        if how == "closing not confirmed":
            read = book._history
            book.settle = lambda *args: (setattr(book, "_history", lambda db=None: read(db) if db is None else None), real(*args))[1]
        else:  # every step of the closing is done and in the file; only the answer does not arrive
            book.settle = lambda *args: (real(*args), False)[1]
    found = run(plan(path), book, sim)
    assert found.outcome.code == code and found.halted is True and found.kind_left_ms is None
    kept = TrialBook(path).trials()
    if how == "the last answer of a sound closing lost":
        assert kept == [("cash:a", "stopped", "hand_limit", 1, 1, 1, 500)] and book.unconfirmed() == []  # the book itself is sound
    book.close()
    book = TrialBook(path)  # a new process
    late = Sim(hand(0.5))
    again = run(plan(path, kind=next_kind, run_id="run-2"), book, late, name="b")
    assert again.outcome == Outcome("refused", "halted") and again.halted and late.groups == []  # stopped; not tried again
    assert book.trials() == kept  # and not a record removed
    book.close()


def test_the_first_small_trial_goes_through_the_start_once_entry(path):
    book = TrialBook(path)
    found = run(plan(path, first=True), book, Sim([("ask",), ("spend", 0.5, 0.5), ("raise",)]))
    assert found.outcome == Outcome("failed", "step_failed", 1, 500) and not found.halted
    book.close()
    book = TrialBook(path)
    late = Sim(hand(0.5))
    again = run(plan(path, first=True, run_id="run-2"), book, late, name="b")
    assert again.outcome == Outcome("refused", "started_before") and late.groups == [] and len(book.trials()) == 1
    assert run(plan(path, run_id="run-3"), book, late, name="c").outcome == Outcome("stopped", "hand_limit", 1, 500)  # another, ordinary run
    book.close()


# ------------------------------------------------------------------------ review 8132536056


def journal_of(path, journal):
    db = sqlite3.connect(path)
    db.execute(f"PRAGMA journal_mode={journal}")
    db.close()


def spent_cash(path):
    book = TrialBook(path)
    for n in range(24):
        earlier(book, f"cash:old{n}", 1800000, seconds=1799)  # (of half an hour each, the last second kept back: there was room for the last)
    book.close()


@pytest.mark.parametrize("kind", ["speed", "mtt"])
@pytest.mark.parametrize("before", ["an empty book", "cash used up"])
def test_the_first_small_trial_is_a_cash_run_and_no_other_kind_can_take_it(path, kind, before):
    if before == "cash used up":
        spent_cash(path)
    book = TrialBook(path)
    kept = book.trials()
    sim = Sim(hand(0.5))
    found = run(plan(path, kind=kind, first=True), book, sim)
    assert found.outcome == Outcome("refused", "first_not_cash") and sim.groups == []
    assert book.trials() == kept and book.started_once() == []  # no charge and no mark
    again = run(plan(path, first=True), book, sim)  # the cash first trial is still to be had, when cash has room for it
    if before == "cash used up":
        assert again.outcome == Outcome("refused", "share_exhausted") and sim.groups == [] and book.started_once() == []
    else:
        assert again.outcome == Outcome("stopped", "hand_limit", 1, 500) and len(book.started_once()) == 1
    book.close()


@JOURNALS
@pytest.mark.parametrize("first", [True, False])
def test_a_run_that_was_started_is_not_started_again_under_another_name_flag_or_kind(path, journal, first):
    journal_of(path, journal)
    book = TrialBook(path)
    failed = run(plan(path, first=first), book, Sim([("ask",), ("spend", 0.5, 0.5), ("raise",)]))
    assert failed.outcome == Outcome("failed", "step_failed", 1, 500) and failed.halted is False
    kept = book.trials()
    book.close()
    book = TrialBook(path)
    for more, name in (({}, "b"), ({"first": not first}, "b"), ({"first": False}, "c"), ({"kind": "speed", "first": False}, "d"),
                       ({"kind": "mtt", "first": False}, "a"), ({"inputs": ("other",), "first": False}, "e"),
                       ({"depends_on": (), "first": False}, "f")):
        sim = Sim(hand(0.5))
        found = run(plan(path, **{"first": first, **more}), book, sim, name=name)
        assert found.outcome == Outcome("refused", "run_started_before") and sim.groups == [] and book.trials() == kept
    sim = Sim(hand(0.5))  # an independent ordinary run has a run id of its own
    assert run(plan(path, run_id="run-2"), book, sim, name="b").outcome == Outcome("stopped", "hand_limit", 1, 500)
    assert book.trials() == [*kept, ("cash:b", "stopped", "hand_limit", 1, 1, 1, 500)]  # the failed run is still on record
    book.close()


def test_the_registered_run_holds_the_task_version_run_kind_flag_dependencies_inputs_and_how_it_ended(path):
    book = TrialBook(path)
    run(plan(path, first=True), book, Sim(hand(0.5)))
    assert book._db.execute("SELECT * FROM run").fetchall() == [
        ("run-1", "CASH-02 T0", SHA, "cash", 1, json.dumps([OTHER]), json.dumps(["fixture-60-61"]), "cash:a", "ended",
         json.dumps(["stopped", "hand_limit", 1, 500, 1]))]  # settled, and held until the next entry takes it over
    book.close()


def _no_halt_row(book):
    book._db.set_authorizer(lambda action, one, two, *rest: sqlite3.SQLITE_IGNORE if (action, one) == (sqlite3.SQLITE_UPDATE, "run")
                            else sqlite3.SQLITE_OK)


def _interrupted(book):
    real = book.settle

    def settle(*args):
        real(*args)
        raise InterruptedError

    book.settle = settle


def _last_reading_fails(book):
    real, count = book._history, []

    def history(db=None):
        count.append(1)
        return real(db) if not book.trials() or book.trials()[-1][1] == "open" else None

    book._history = history


UNCLEARED = {"the clearing is not written": _no_halt_row, "left by an exception after the closing": _interrupted,
             "the last reading of what is left fails": _last_reading_fails}


@JOURNALS
@pytest.mark.parametrize("how", list(UNCLEARED))
@pytest.mark.parametrize("next_kind", ["cash", "speed", "mtt"])
def test_a_run_that_is_not_cleared_stays_pending_and_stops_every_kind_after_reopening(path, journal, how, next_kind):
    journal_of(path, journal)
    book = TrialBook(path)
    UNCLEARED[how](book)
    sim = Sim(hand(0.5))
    try:
        found = run(plan(path), book, sim)
    except InterruptedError:
        found = None
    assert found is None or (found.halted is True and found.kind_left_ms is None)
    book.close()
    book = TrialBook(path)  # a new process
    kept = book.trials()
    assert kept == [("cash:a", "stopped", "hand_limit", 1, 1, 1, 500)]  # A's own record is whole
    assert [row[8] for row in book._db.execute("SELECT * FROM run")] == ["pending"]
    late = Sim(hand(0.5))
    again = run(plan(path, kind=next_kind, run_id="run-2"), book, late, name="b")
    assert again.outcome == Outcome("refused", "halted") and again.halted and late.groups == [] and book.trials() == kept
    book.close()


@JOURNALS
@pytest.mark.parametrize("fault", ["insert ignored", "commit ignored", "another file"])
def test_a_registration_that_is_not_confirmed_starts_nothing(path, tmp_path, journal, fault):
    journal_of(path, journal)
    book = TrialBook(path)
    run(plan(path, run_id="run-0"), book, Sim(hand(0.5)), name="z")  # the table is there, and one cleared run
    if fault == "another file":
        book._path = str(tmp_path / "elsewhere.db")
        wanted = plan(str(tmp_path / "elsewhere.db"))
        open(wanted.book_path, "w").close()
    else:
        wanted = plan(path)
        hit = (sqlite3.SQLITE_INSERT, "run") if fault == "insert ignored" else (sqlite3.SQLITE_TRANSACTION, "COMMIT")
        book._db.set_authorizer(lambda action, one, two, *rest: sqlite3.SQLITE_IGNORE if (action, one) == hit else sqlite3.SQLITE_OK)
    sim = Sim(hand(0.5))
    found = run(wanted, book, sim)
    # (with the plan pointing at another file, the meter of this test is not this book's: that is found first)
    # A commit that is ignored is met first where the entry notes that it is about to read the meter.
    assert found.outcome == Outcome("refused", {"another file": "meter_went_back", "commit ignored": "book_unverifiable"}.get(
        fault, "run_unregistered"))
    assert found.halted and sim.groups == []
    assert len(book.trials()) == 1
    book.close()


@pytest.mark.parametrize("change", [{"inputs": None}, {"depends_on": None}, {"kind": []}, {"kind": None}, {"task": None},
                                    {"version": None}, {"run_id": 7}, {"book_path": None}, {"first": None}, {"first": 1}])
def test_a_plan_of_the_wrong_types_is_refused_and_nothing_is_raised(path, change):
    book = TrialBook(path)
    sim = Sim(hand(0.5))
    found = run(plan(path, **change), book, sim) if "run_id" not in change and "task" not in change and "version" not in change \
        else run_t0(plan(path, **change), book, "a", SMALL, ROLES, None)
    assert found.outcome == Outcome("refused", "bad_plan") and sim.groups == [] and book.trials() == []
    book.close()


@pytest.mark.parametrize("budget", [Budget(None, 1), Budget(1, None), Budget(0, 1), Budget(1.5, 1), Budget(True, 1), None, (2, 1)])
def test_a_budget_of_the_wrong_types_is_refused_and_nothing_is_raised(path, budget):
    book = TrialBook(path)
    sim = Sim(hand(0.5))
    found = run(plan(path), book, sim, budget=budget)
    assert found.outcome == Outcome("refused", "bad_budget") and sim.groups == [] and book.trials() == []
    book.close()


# ------------------------------------------------------------------------ review 8132733824


@JOURNALS
@pytest.mark.parametrize("how", ["the reading back fails", "the reading back is short"])
@pytest.mark.parametrize("next_kind", ["cash", "speed", "mtt"])
def test_an_end_that_is_not_read_back_is_not_cleared_in_the_file_either(path, journal, how, next_kind, monkeypatch):
    import training.t0_entry as entry

    journal_of(path, journal)
    book = TrialBook(path)
    real, calls = entry._elsewhere, []

    def elsewhere(book):  # the registration is read back as it should be; what comes after is not
        calls.append(1)
        runs, history = real(book)
        if len(calls) == 1:
            return runs, history
        return (None, None) if how == "the reading back fails" else (runs[:-1], history)

    monkeypatch.setattr(entry, "_elsewhere", elsewhere)
    found = run(plan(path), book, Sim(hand(0.5)))
    assert found.outcome == Outcome("stopped", "hand_limit", 1, 500) and found.halted is True and found.kind_left_ms is None
    monkeypatch.setattr(entry, "_elsewhere", real)
    book.close()
    book = TrialBook(path)
    kept = book.trials()
    assert kept == [("cash:a", "stopped", "hand_limit", 1, 1, 1, 500)]
    assert [row[8] for row in book._db.execute("SELECT * FROM run")] == ["ended"]  # the file agrees with what was returned
    late = Sim(hand(0.5))
    again = run(plan(path, kind=next_kind, run_id="run-2"), book, late, name="b")
    assert again.outcome == Outcome("refused", "halted") and late.groups == [] and book.trials() == kept
    book.close()


def test_when_all_is_read_back_the_next_run_goes_on_from_what_is_left(path):
    book = TrialBook(path)
    assert run(plan(path), book, Sim(hand(0.5))).kind_left_ms == 43_200_000 - 500
    book.close()
    book = TrialBook(path)
    found = run(plan(path, run_id="run-2"), book, Sim(hand(0.5)), name="b")
    assert found.outcome == Outcome("stopped", "hand_limit", 1, 500) and found.kind_left_ms == 43_200_000 - 1000
    book.close()


CONTRADICTIONS = {
    "the trial says less than the run": lambda db: db.execute("UPDATE trial SET cpu_ms = 0"),
    "the trial says more than the run": lambda db: db.execute("UPDATE trial SET cpu_ms = 900"),
    "the trial ended otherwise": lambda db: db.execute("UPDATE trial SET state = 'completed', code = 'completed'"),
    "the trial is gone": lambda db: db.execute("DELETE FROM trial"),
    "the run is gone": lambda db: db.execute("DELETE FROM run"),
    "a trial of no run": lambda db: db.execute("INSERT INTO trial VALUES ('cash:x', 'stopped', 'cpu_limit', 2, 1, 0, 5)"),
    "a refused run with a trial": lambda db: db.execute("UPDATE run SET ended = ?", (json.dumps(["refused", "cores", 0, 0, 0]),)),
    "an end that is no end": lambda db: db.execute("UPDATE run SET ended = 'x'"),
    "two runs of one trial": lambda db: db.execute(
        "INSERT INTO run SELECT 'run-9', task, version, kind, first, depends_on, inputs, trial_id, state, ended FROM run"),
    "a halt of the first version": lambda db: (db.execute("CREATE TABLE halt (trial_id TEXT NOT NULL, reason TEXT NOT NULL) STRICT"),
                                               db.execute("INSERT INTO halt VALUES ('cash:a', 'settle_unconfirmed')")),
}


@JOURNALS
@pytest.mark.parametrize("how", list(CONTRADICTIONS))
@pytest.mark.parametrize("next_kind", ["cash", "speed", "mtt"])
def test_runs_and_trials_that_do_not_tell_one_story_stop_every_kind(path, journal, how, next_kind):
    journal_of(path, journal)
    book = TrialBook(path)
    assert run(plan(path), book, Sim(hand(0.5))).halted is False  # A: one hand, 500 ms, cleared
    book.close()
    db = sqlite3.connect(path, isolation_level=None)
    CONTRADICTIONS[how](db)
    db.close()
    book = TrialBook(path)
    kept = book.trials()
    late = Sim(hand(0.5))
    found = run(plan(path, kind=next_kind, run_id="run-2"), book, late, name="b")
    assert found.outcome.status == "refused" and found.outcome.code in ("book_inconsistent", "halted") and found.halted
    assert late.groups == [] and book.trials() == kept and found.kind_left_ms is None  # not a balance of 43199500
    book.close()


def test_an_empty_halt_table_of_the_first_version_stops_nothing(path):
    book = TrialBook(path)
    book._db.execute("CREATE TABLE halt (trial_id TEXT NOT NULL, reason TEXT NOT NULL) STRICT")
    assert run(plan(path), book, Sim(hand(0.5))).outcome == Outcome("stopped", "hand_limit", 1, 500)
    book.close()


def test_a_new_run_that_asks_for_the_name_of_a_closed_trial_is_refused_before_it_is_registered(path):
    book = TrialBook(path)
    run(plan(path), book, Sim(hand(0.5)))
    sim = Sim(hand(0.5))
    found = run(plan(path, run_id="run-2"), book, sim)  # the same name `a`
    assert found.outcome == Outcome("refused", "trial_exists") and found.halted is False and sim.groups == []
    assert [row[0] for row in book._db.execute("SELECT * FROM run")] == ["run-1"]  # nothing pending is left behind
    assert run(plan(path, run_id="run-2"), book, sim, name="b").outcome == Outcome("stopped", "hand_limit", 1, 500)  # and run-2 is free
    assert run(plan(path, run_id="run-3", kind="speed"), book, Sim(hand(0.5)), name="a").outcome.status == "stopped"  # speed:a is another
    book.close()


# ------------------------------------------------------------------------ review 8132980594

FIRST_FAULTS = {
    "the mark is gone": lambda db: db.execute("DELETE FROM once"),
    "the mark is of another run": lambda db: db.execute("UPDATE once SET run_id = 'run-7'"),
    "the mark is of another trial": lambda db: db.execute("UPDATE once SET trial_id = 'cash:z'"),
    "the mark is of another version": lambda db: db.execute("UPDATE once SET version = ?", (OTHER,)),
    "the mark is of another task": lambda db: db.execute("UPDATE once SET task = 'x'"),
    "the mark has another name": lambda db: db.execute("UPDATE once SET name = 'x'"),
    "the run is no longer a first": lambda db: db.execute("UPDATE run SET first = 0"),
    "the run's flag is 2": lambda db: db.execute("UPDATE run SET first = 2"),
    "the run is of another kind": lambda db: db.execute("UPDATE run SET kind = 'speed'"),
    "the trial's hands are 0": lambda db: db.execute("UPDATE trial SET hands = 0"),
    "the run's hands done are 0": lambda db: db.execute("UPDATE run SET ended = replace(ended, ', 1, 500, 1]', ', 0, 500, 1]')"),
    "the run's hands booked are 0": lambda db: db.execute("UPDATE run SET ended = replace(ended, ', 500, 1]', ', 500, 0]')"),
    "more hands done than booked": lambda db: db.execute("UPDATE run SET ended = replace(ended, ', 1, 500, 1]', ', 2, 500, 1]')"),
}


ENDINGS = {"stopped": hand(0.5), "failed": [("ask",), ("spend", 0.5, 0.5), ("raise",)]}


@JOURNALS
@pytest.mark.parametrize("how, ending", [(how, ending) for how in FIRST_FAULTS for ending in ENDINGS
                                         if "hands" not in how or ending == "stopped"])  # the hand counts are the stopped run's
def test_a_first_trial_whose_run_trial_and_mark_do_not_agree_stops_everything(path, journal, how, ending):
    script = ENDINGS[ending]
    journal_of(path, journal)
    book = TrialBook(path)
    assert run(plan(path, first=True), book, Sim(script)).halted is False
    assert len(book.started_once()) == 1
    book.close()
    db = sqlite3.connect(path, isolation_level=None)
    assert FIRST_FAULTS[how](db).rowcount == 1, "the fault changed nothing"
    db.close()
    for more in ({"first": True}, {}, {"kind": "speed"}, {"kind": "mtt"}):  # another first, and an ordinary run of every kind
        book = TrialBook(path)
        kept, marks = book.trials(), book.started_once()
        late = Sim(hand(0.5))
        found = run(plan(path, run_id="run-2", **more), book, late, name="b")
        assert found.outcome.code in ("book_inconsistent", "halted") and found.halted and late.groups == []  # (told once; then the note stands for it)
        assert found.outcome.code == "book_inconsistent" or book._db.execute("SELECT count(*) FROM anomaly").fetchone() == (1,)
        assert book.trials() == kept and book.started_once() == marks
        book.close()


def test_a_second_first_run_or_a_mark_of_no_run_stops_everything(path):
    for change in ("INSERT INTO once VALUES ('another', 'cash:q', 't', '" + SHA + "', 'run-q')",
                   "INSERT INTO run SELECT 'run-9', task, version, kind, 1, depends_on, inputs, 'cash:q', 'cleared', ended FROM run"):
        book = TrialBook(path)
        book._db.execute("DELETE FROM run") if book._db.execute("SELECT count(*) FROM sqlite_master WHERE name = 'run'").fetchone()[0] \
            else None
        book._db.execute("DELETE FROM trial")
        book._db.execute("DELETE FROM once")
        book._db.execute("DROP TABLE IF EXISTS tail")
        book._db.execute("DROP TABLE IF EXISTS handover")
        book._db.execute("DROP TABLE IF EXISTS highest")
        assert run(plan(path, first=True), book, Sim(hand(0.5))).halted is False
        book._db.execute(change)
        if "run-9" in change:
            book._db.execute("INSERT INTO trial VALUES ('cash:q', 'stopped', 'hand_limit', 2, 1, 1, 500)")
        late = Sim(hand(0.5))
        assert run(plan(path, run_id="run-2"), book, late, name="b").outcome == Outcome("refused", "book_inconsistent")
        assert late.groups == []
        book.close()


def test_a_first_request_that_was_refused_with_no_trial_does_not_take_the_first_start(path):
    book = TrialBook(path)
    sim = Sim(hand(0.5))
    refused = run_t0(plan(path, first=True), book, "a", SMALL, ROLES, lambda *args: 0, supervisor=supervisor(sim, version=SHA, run_id="run-1"),
                     meter=sim.meter, clock=sim.clock, cores=lambda: 2)  # two cores: refused by the guard, after registration
    assert refused.outcome.status == "refused" and refused.halted is False and sim.groups == []
    assert book.trials() == [] and book.started_once() == []
    assert run(plan(path, run_id="run-2"), book, Sim(hand(0.5)), name="b").outcome == Outcome("stopped", "hand_limit", 1, 500)  # ordinary
    assert run(plan(path, run_id="run-3", first=True), book, Sim(hand(0.5)), name="c").outcome == Outcome("stopped", "hand_limit", 1, 500)
    assert len(book.started_once()) == 1
    assert run(plan(path, run_id="run-4"), book, Sim(hand(0.5)), name="d").halted is False  # and the book goes on
    book.close()


def test_hands_done_and_hands_booked_are_two_numbers_and_a_trial_stopped_before_its_first_hand_is_a_lawful_record(path):
    book = TrialBook(path)
    found = run(plan(path), book, Sim([("spend", 5.0, 5.0)]), budget=Budget(3, 3))  # the processor limit before the first hand
    assert found.outcome == Outcome("stopped", "cpu_limit", 0, 2000) and found.halted is False
    assert book.trials() == [("cash:a", "stopped", "cpu_limit", 2, 3, 3, 2000)]  # none done, three booked
    assert json.loads(book._db.execute("SELECT ended FROM run").fetchone()[0]) == ["stopped", "cpu_limit", 0, 2000, 3]
    book.close()
    book = TrialBook(path)
    assert run(plan(path, run_id="run-2"), book, Sim(hand(0.5)), name="b").outcome == Outcome("stopped", "hand_limit", 1, 500)
    book.close()


# ------------------------------------------------------------------------ review 8133289675


def interleaved(path, b_run, a_kwargs):
    """A passes its checks of the plan; before its first BEGIN IMMEDIATE another connection goes through the entry whole."""
    book = TrialBook(path)
    seen = {}

    def trace(statement):
        if statement.startswith("BEGIN IMMEDIATE") and not seen:
            seen["b"] = None  # once
            other = TrialBook(path)
            try:
                seen["b"] = b_run(other)
            finally:
                other.close()

    book._db.set_trace_callback(trace)
    sim = Sim(hand(0.75))
    found = run(plan(path, run_id="run-a"), book, sim, **a_kwargs)
    book._db.set_trace_callback(None)
    return book, found, sim, seen["b"]


@JOURNALS
def test_a_run_that_another_connection_got_in_before_is_judged_on_the_book_as_that_one_left_it(path, journal):
    journal_of(path, journal)
    book = TrialBook(path)
    earlier(book, "cash:old", 43_198_000)  # two seconds of cash are left
    book.close()
    book, found, sim, b = interleaved(path, lambda other: run(plan(path, run_id="run-b"), other, Sim(hand(0.5)), name="b"),
                                      {"name": "a"})
    assert b.outcome == Outcome("stopped", "hand_limit", 1, 500) and b.kind_left_ms == 1500
    assert found.outcome == Outcome("refused", "share_exhausted") and found.kind_left_ms == 1500 and sim.groups == []  # not -500
    assert [row[0] for row in book._db.execute("SELECT * FROM run")] == ["old-cash:old", "run-b"]
    book.close()


@JOURNALS
def test_a_run_another_connection_left_uncleared_stops_the_one_that_was_already_past_its_checks(path, journal):
    journal_of(path, journal)

    def lost(other):  # B's closing is in the file; its answer is not
        real = other.settle
        other.settle = lambda *args: (real(*args), False)[1]
        return run(plan(path, run_id="run-b"), other, Sim(hand(0.5)), name="b")

    book, found, sim, b = interleaved(path, lost, {"name": "a"})
    assert b.outcome.code == "settle_unconfirmed" and b.halted
    assert found.outcome == Outcome("refused", "halted") and found.halted and sim.groups == []
    assert [(row[0], row[8]) for row in book._db.execute("SELECT * FROM run")] == [("run-b", "pending")]
    book.close()


@JOURNALS
def test_a_name_another_connection_took_first_is_refused_and_leaves_no_registration(path, journal):
    journal_of(path, journal)
    book, found, sim, b = interleaved(path, lambda other: run(plan(path, run_id="run-b"), other, Sim(hand(0.5)), name="a"),
                                      {"name": "a"})
    assert b.halted is False and found.outcome == Outcome("refused", "trial_exists") and found.halted is False and sim.groups == []
    assert [(row[0], row[8]) for row in book._db.execute("SELECT * FROM run")] == [("run-b", "ended")]  # no second, pending row; B as it settled
    book.close()
    book = TrialBook(path)  # and after reopening the book goes on
    assert run(plan(path, run_id="run-a"), book, Sim(hand(0.5)), name="c").outcome == Outcome("stopped", "hand_limit", 1, 500)
    book.close()


@JOURNALS
def test_with_room_left_and_the_other_run_cleared_both_runs_go_through(path, journal):
    journal_of(path, journal)
    book, found, sim, b = interleaved(path, lambda other: run(plan(path, run_id="run-b"), other, Sim(hand(0.5)), name="b"),
                                      {"name": "a"})
    assert b.kind_left_ms == 43_200_000 - 500 and (found.outcome.status, found.outcome.hands, found.outcome.cpu_ms) == ("stopped", 1, 750) and len(sim.groups) == 1
    assert found.halted is False and found.kind_left_ms == 43_200_000 - 1250 and len(book.started_once()) == 0
    book.close()


@JOURNALS
@pytest.mark.parametrize("first", [True, False])
@pytest.mark.parametrize("nth", [1, 2, 3, 4])
def test_one_failed_reading_of_the_book_after_the_trial_never_clears_a_run_on_a_number_it_did_not_read(path, journal, first, nth):
    journal_of(path, journal)
    book = TrialBook(path)
    real, count = book._history, []

    def history(db=None):
        if db is None and book.trials() and book.trials()[-1][1] != "open":  # this connection's readings, once the trial is closed
            count.append(1)
            if len(count) == nth:
                return None
        return real(db)

    book._history = history
    found = run(plan(path, first=first), book, Sim(hand(0.5)))
    assert found.outcome == Outcome("stopped", "hand_limit", 1, 500)
    book._history = real
    state, ended = book._db.execute("SELECT state, ended FROM run").fetchone()
    if found.halted:
        assert found.kind_left_ms is None and state != "cleared"
    else:  # the reading that failed was not one the clearing rests on: then what was written is what the trial's row says
        assert state == "ended" and json.loads(ended) == ["stopped", "hand_limit", 1, 500, 1]
    assert len(count) >= nth or not found.halted
    book.close()
    book = TrialBook(path)
    assert book.trials() == [("cash:a", "stopped", "hand_limit", 1, 1, 1, 500)]
    late = Sim(hand(0.5))
    again = run(plan(path, run_id="run-2"), book, late, name="b")
    assert (again.outcome == Outcome("refused", "halted") and late.groups == []) if found.halted else again.halted is False
    book.close()


# ------------------------------------------------------------- CASH-10C: the lines of the calls, and the runs they are of


def called(book, *rows):
    """Lines as they stand in a book: (run, number, trial, what the line says)."""
    book._db.execute(_CALLS)
    for run_id, chunk, trial_id, said in rows:
        book._db.execute("INSERT INTO call VALUES (?, ?, ?, ?)", (run_id, chunk, trial_id, said if type(said) is str else json.dumps(said)))


def says(run_id="run-1", chunk=1, cpu_us=500_000, **more):
    return {"run_id": run_id, "chunk": chunk, "cpu_us": cpu_us, **more}


GOOD = ("run-1", 1, "cash:a", says())


@pytest.mark.parametrize("rows, stops", [
    ([], None), ([GOOD], None), ([("run-1", 1, "cash:a", says(cpu_us=None))], None),
    ([("run-1", 1, "cash:a", says(cpu_us=300_000)), ("run-1", 2, "cash:a", says(chunk=2, cpu_us=200_000))], None),
    ([("run-1", 1, "cash:a", says(cpu_us=300_000)), ("run-1", 2, "cash:a", says(chunk=2, cpu_us=200_001))], "book_inconsistent"),
    ([("run-1", 1, "cash:a", says(cpu_us=500_001))], "book_inconsistent"), ([("run-1", 1, "cash:a", says(cpu_us=-1))], "book_inconsistent"),
    ([("run-1", 1, "cash:a", says(cpu_us="5"))], "book_inconsistent"), ([("run-1", 1, "cash:b", says())], "book_inconsistent"),
    ([("run-x", 1, "cash:a", says("run-x"))], "book_inconsistent"), ([("run-1", 1, "cash:a", says("run-x"))], "book_inconsistent"),
    ([("run-1", 2, "cash:a", says())], "book_inconsistent"), ([("run-1", 1, "cash:a", says(chunk=True))], "book_inconsistent"),
    ([("run-1", 1, "cash:a", "no such text")], "book_inconsistent"), ([("run-1", 1, "cash:a", [1])], "book_inconsistent"),
    ([("run-1", 1, "cash:a", {})], "book_inconsistent")])
def test_lines_that_are_not_the_book_s_own_runs_and_trials_stop_every_kind(path, rows, stops):
    book = TrialBook(path)
    run(plan(path), book, Sim(hand(0.5)))
    assert book.trials() == [("cash:a", "stopped", "hand_limit", 1, 1, 1, 500)]
    called(book, *rows)
    assert audit(book, (), whole=False).stops == (((stops, ""),) if stops else ())
    assert [code for code, _ in audit(book, ()).stops if code != "calls_in_doubt"] == ([stops] if stops else [])
    stops = stops or ("calls_in_doubt" if rows else None)  # (CASH-11A: what these lines add up to is well; no record is so short a text)
    again = run(plan(path, run_id="run-2"), book, late := Sim(hand(0.5)), name="b")
    assert again.outcome == (Outcome("refused", stops) if stops else Outcome("stopped", "hand_limit", 1, 500)) and (late.groups == []) is (stops is not None)
    book.close()


def test_lines_of_the_calls_that_cannot_be_read_stop_every_kind(path):
    book = TrialBook(path)
    run(plan(path), book, Sim(hand(0.5)))
    book._db.execute("CREATE TABLE call (something TEXT)")
    assert audit(book, ()).stops == (("book_unverifiable", ""),)
    assert run(plan(path, run_id="run-2"), book, Sim(hand(0.5)), name="b").outcome == Outcome("refused", "book_unverifiable")
    book.close()


def kept(accounts, record, handed=None):
    """The run of `record` as an entry keeps it: with every other row the book had as that was registered (`taken_over`)."""
    accounts._others = _beside(accounts._book._db, record.plan.run_id)
    accounts.keep(record, handed or SimpleNamespace())
    return accounts


def text_of(chunk=1, **more):
    return SimpleNamespace(run_id="run-1", chunk=chunk, text=lambda: json.dumps(says(chunk=chunk, **more)))


@JOURNALS
def test_the_account_a_book_is_held_to_is_read_from_the_file_anew_each_time(path, journal):
    """Every row of the run and of its trial, whole: what is altered is seen, whatever else stands. Put right it is right
    for whoever had not seen it - and stays wrong for who had (review of 717257a), in the book too."""
    journal_of(path, journal)
    book = TrialBook(path)
    record = run(wanted := plan(path), book, Sim(hand(0.5)))
    call = SimpleNamespace(run_id="run-1", task=wanted.task, version=wanted.version, chunk=1)

    def held(record=record, *calls):
        return kept(Accounts(book, path), record, SimpleNamespace(handed=SimpleNamespace(records=calls)))

    def unmarked():
        assert len(book.unconfirmed()) == 1 and json.loads(book.unconfirmed()[0])[0] == "account_differs"
        book._db.execute("DELETE FROM unconfirmed")

    assert Accounts(book, path).amiss() == (0, "line_lost")  # of nothing nothing is said
    unmarked()
    accounts = held(record, text_of())
    assert accounts.amiss() == (0, "line_lost") and accounts.line(call) is None
    unmarked()
    assert held().amiss() is None  # no table: there never was a line
    called(book, GOOD)
    assert accounts.amiss() == (0, "line_lost")  # it had been wrong once
    unmarked()
    accounts = held(record, text_of())
    assert accounts.amiss() is None and accounts.line(call) == json.dumps(says()) == accounts.line(call) and accounts.lines(0) == (json.dumps(says()),)
    for name, value in (("run_id", "run-x"), ("task", "another"), ("version", "b" * 40), ("chunk", 2), ("chunk", None), ("chunk", True)):
        assert accounts.line(SimpleNamespace(**{**vars(call), name: value})) is None, name
    assert accounts.line(None) is None and accounts.wrong is None and book.unconfirmed() == []  # (a call that is another is not the book's fault)
    for calls in ((), (text_of(), text_of(2)), (text_of(wall_us=1),)):
        assert held(record, *calls).amiss() == (0, "line_lost")
        unmarked()
    book._db.execute("BEGIN IMMEDIATE")
    book._db.execute("UPDATE call SET line = 'x'")
    assert accounts.line(call) is None  # what is not committed is not there, and the connection it is on says nothing meanwhile
    assert book._db.in_transaction
    book._db.execute("ROLLBACK")
    accounts.end()  # ... where no mark could be put then: at the end there is one
    unmarked()
    for sql, undo, why in (("INSERT INTO unconfirmed VALUES ('cash:z')", "DELETE FROM unconfirmed", "line_lost"),
                           ("INSERT INTO anomaly (run_id, own, children) VALUES ('run-1', 1.0, 1.0)", "DELETE FROM anomaly", "line_lost"),
                           ("INSERT INTO trial VALUES ('speed:x', 'open', 'open', 1, 1, 0, 0)", "DELETE FROM trial WHERE trial_id = 'speed:x'", "line_lost"),
                           ("UPDATE run SET state = 'pending'", "UPDATE run SET state = 'ended'", "line_lost"),
                           ("UPDATE run SET task = 'x'", f"UPDATE run SET task = '{wanted.task}'", "account_differs"),
                           ("UPDATE run SET inputs = '[\"y\"]'", f"UPDATE run SET inputs = '{json.dumps(wanted.inputs)}'", "account_differs"),
                           ("UPDATE trial SET state = 'failed'", "UPDATE trial SET state = 'stopped'", "line_lost"),
                           ("UPDATE tail SET ms = ms + 1", "UPDATE tail SET ms = ms - 1", "account_differs"),
                           ("UPDATE handover SET limit_ms = limit_ms + 1", "UPDATE handover SET limit_ms = limit_ms - 1", "account_differs"),
                           ("UPDATE highest SET own = own + 1", "UPDATE highest SET own = own - 1", "account_differs"),
                           ("UPDATE call SET line = line || ' '", "UPDATE call SET line = rtrim(line)", "line_lost")):
        accounts = held(record, text_of())
        book._db.execute(sql)
        assert accounts.amiss() == (0, why) and accounts.line(call) is None, sql
        mark = [one for one in book.unconfirmed() if one.startswith("[")]
        book._db.execute(undo)
        assert accounts.line(call) is None and accounts.wrong == (0, why) and len(mark) == 1, undo
        book._db.execute("DELETE FROM unconfirmed")
        assert held(record, text_of()).line(call) == json.dumps(says()), undo
    # a trial that did not end whole is none a group is taken away on, though the record, the run and the trial agree
    ended = record.account
    book._db.execute("UPDATE trial SET code = 'cpu_limit'")
    book._db.execute("UPDATE run SET ended = replace(ended, 'hand_limit', 'cpu_limit')")
    rows = book._db.execute("SELECT * FROM run").fetchall(), book.trials()
    other = replace(record, outcome=replace(record.outcome, code="cpu_limit"), account=replace(ended, run=tuple(rows[0]), trial=tuple(rows[1])))
    assert audit(book, (), whole=False).stops == () and held(other, text_of()).amiss() == (0, "line_lost") and book.unconfirmed() == []  # (nobody's change)
    book._db.execute("UPDATE trial SET code = 'hand_limit'")
    book._db.execute("UPDATE run SET ended = replace(ended, 'cpu_limit', 'hand_limit')")
    accounts = held(record, text_of())
    assert accounts.line(call) == json.dumps(says())
    book._db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
    shutil.copy(path, path + ".copy")
    os.replace(path + ".copy", path)
    assert accounts.amiss() == (0, "line_lost") and accounts.line(call) is None  # the same to the letter, and another file
    book.close()


@JOURNALS
def test_while_the_accounts_are_read_nobody_commits_anything(path, journal, monkeypatch):
    """Between the two connections' readings, and between one table and the next: whoever tries is turned away."""
    import training.t0_entry as entry

    journal_of(path, journal)
    book = TrialBook(path)
    record = run(plan(path), book, Sim(hand(0.5)))
    accounts, tried, real = Accounts(book, path), [], entry._standing
    kept(accounts, record)

    def standing(db, *given):
        for _ in range(2):
            other = sqlite3.connect(path, isolation_level=None, timeout=0)
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                other.execute("UPDATE tail SET ms = ms + 1")
            other.close()
            tried.append(db is book._db)
            found = real(db, *given)
        return found

    monkeypatch.setattr(entry, "_standing", standing)
    assert accounts.amiss() is None and tried == [False] * 2 + [True] * 2 and not book._db.in_transaction
    book.close()


def test_a_run_is_charged_from_what_was_confirmed_of_it_and_from_nothing_else(path):
    book = TrialBook(path)
    record = run(plan(path), book, Sim(hand(0.5)))
    accounts = Accounts(book, path)
    kept(accounts, record)
    (own, children, _), = record.account.left
    at = lambda more: lambda: (own + more, children)
    assert charge_after(book, "run-1", at(0.25), accounts=accounts) == (250, False) and accounts.amiss() is None and accounts.cost_ms(0) == 750 + record.outside_ms
    assert charge_after(book, "run-1", at(0.25), accounts=accounts) == (0, False) and accounts.amiss() is None  # once
    book._db.execute("UPDATE handover SET own = own - 0.25")
    stood = [book._db.execute(f"SELECT * FROM {name}").fetchall() for name in ("run", "trial", "tail", "handover")]
    assert charge_after(book, "run-1", at(0.5), accounts=accounts) is None and accounts.wrong == (0, "account_differs")
    assert stood == [book._db.execute(f"SELECT * FROM {name}").fetchall() for name in ("run", "trial", "tail", "handover")]
    mark, = book.unconfirmed()
    assert json.loads(mark) == ["account_differs", "run-1", record.outside_ms + 250, own + 0.25, children, [own + 0.5, children]]
    assert audit(book, ()).stops == (("settle_unconfirmed", ""),)
    book.close()


@pytest.mark.parametrize("before", [None, "cash", "speed"])
def test_the_accounts_go_with_what_the_entry_does_itself(path, before):
    """A run of some day before that waited is taken over by the first of these, that one is charged and taken over by the
    second, the second is charged: at each step the book is what is expected of it, and what was charged is there once."""
    book = TrialBook(path)
    if before is not None:
        assert run(plan(path, run_id="run-0", kind=before), book, Sim(hand(0.5)), name="w").halted is False
    accounts, spent = Accounts(book, path), 0
    for number, name in enumerate("ab"):
        accounts.entered()
        record = run(plan(path, run_id=f"run-{name}"), book, Sim(hand(0.5)), name=name)
        kept(accounts, record)
        assert accounts.amiss() is None and accounts.wrong is None and accounts.waits(f"run-{name}") and record.account.top == record.account.left[0][:2]
        (own, children, _), = record.account.left
        assert charge_after(book, f"run-{name}", lambda own=own, children=children: (own, children + 0.25), accounts=accounts) == (250, False)
        assert accounts.amiss() is None and accounts.cost_ms(number) == record.outcome.cpu_ms + record.outside_ms + 250
        spent += accounts.cost_ms(number)
        assert accounts.unmoved() and accounts.last() is None and accounts.wrong is None and book.unconfirmed() == []
        book._db.execute("UPDATE highest SET children = max(children, ?)", (children + 0.25,))  # (these sims' meters go on from the highest kept)
        accounts._runs[-1][1] = replace(accounts._runs[-1][1], top=(own, children + 0.25))
    book._db.execute("BEGIN IMMEDIATE")
    assert accounts.taken_over("run-c") == "account_differs" and accounts.wrong == (1, "account_differs")  # it was registered by nobody
    book._db.execute("ROLLBACK")
    assert [bool(one.account.begun) for one, _ in accounts._runs] == [before == "cash", True]
    left = accounts.brought(1, record).kind_left_ms
    assert audit(book, ()).left_ms["cash"] == left == SHARES["cash"] * 1000 - spent - (500 if before == "cash" else 0)
    book.close()


BASE = ("run", "trial", "tail", "handover")


def base_of(book):
    return [book._db.execute(f"SELECT * FROM {name}").fetchall() for name in BASE]


def settled(path):
    """(the book, the settled run's record, the accounts that hold it, readings of a meter so much later)."""
    book = TrialBook(path)
    record = run(plan(path), book, Sim(hand(0.5)))
    accounts = Accounts(book, path)
    kept(accounts, record)
    (own, children, _), = record.account.left
    return book, record, accounts, lambda more: lambda: (own + more, children)


class Fails:
    """The book's connection, on which one COMMIT is turned away: the charge's, after that of its being under way."""

    def __init__(self, db, before=1):
        self._db, self.left = db, before

    def execute(self, sql, *given):
        if sql == "COMMIT":
            self.left -= 1
        if sql == "COMMIT" and self.left == -1:
            raise sqlite3.OperationalError("disk I/O error")
        return self._db.execute(sql, *given)

    def __getattr__(self, name):
        return getattr(self._db, name)


@JOURNALS
def test_a_charge_that_was_not_committed_is_expected_by_nobody_and_is_made_once_afterwards(path, journal):
    journal_of(path, journal)
    book, record, accounts, at = settled(path)
    was, real = base_of(book), book._db._inner
    book._db._inner = Fails(real)
    assert charge_after(book, "run-1", at(0.25), accounts=accounts) is None and accounts.wrong == (0, "line_lost")
    book._db._inner = real
    (own, children, _), = record.account.left
    mark, = book.unconfirmed()  # what it was not charged is said there: the charge's commit was turned away, and not that of the mark
    assert base_of(book) == was and json.loads(mark) == ["account_differs", "run-1", record.outside_ms, own, children, [own + 0.25, children]]
    assert accounts.amiss() == (0, "line_lost") and accounts.cost_ms(0) == 500 + record.outside_ms
    assert charge_after(book, "run-1", at(0.25), accounts=accounts) == (250, False)  # from the reading that was left where it was
    assert base_of(book)[2] == [(was[2][0][0], was[2][0][1] + 250, 0, was[2][0][3])] and accounts.cost_ms(0) == 750 + record.outside_ms
    assert accounts.amiss() == (0, "line_lost") and len(book.unconfirmed()) == 1
    book.close()


TAMPERED = {"another sum": "AFTER UPDATE OF ms ON tail BEGIN UPDATE tail SET ms = ms - 1; END",
            "another reading": "AFTER UPDATE OF own ON handover BEGIN UPDATE handover SET children = children + 1; END",
            "no reading": "AFTER UPDATE OF own ON handover BEGIN DELETE FROM handover; END",
            "another trial": "AFTER UPDATE OF own ON handover BEGIN UPDATE trial SET cpu_ms = cpu_ms - 1; END",
            "not written": "BEFORE UPDATE OF ms ON tail BEGIN SELECT RAISE(IGNORE); END",
            "turned away": "BEFORE UPDATE OF ms ON tail BEGIN SELECT RAISE(ABORT, 'no'); END"}


@JOURNALS
@pytest.mark.parametrize("held", [True, False])
@pytest.mark.parametrize("what", TAMPERED)
def test_a_book_that_does_not_take_what_is_charged_is_left_as_it_was_and_stopped(path, journal, what, held):
    """By a trigger somebody has put there. Held to accounts, the known cost is in the mark; without them it is over."""
    journal_of(path, journal)
    book, record, accounts, at = settled(path)
    was = base_of(book)
    book._db.execute(f"CREATE TRIGGER put {TAMPERED[what]}")
    found = charge_after(book, "run-1", at(0.25), accounts=accounts if held else None)
    if held or what != "another trial":  # (without accounts nothing says what the trial's row was)
        assert found is None and not book._db.in_transaction
        assert [rows if held or name != "tail" else [(*rows[0][:2], 0, rows[0][3])] for name, rows in zip(BASE, base_of(book), strict=True)] == was
    if held:
        (own, children, _), = record.account.left
        mark, = book.unconfirmed()
        assert json.loads(mark) == ["account_differs", "run-1", record.outside_ms, own, children, [own + 0.25, children]]
        assert accounts.wrong == (0, "line_lost" if what == "turned away" else "account_differs")
    book.close()


def test_the_mark_is_written_also_where_the_table_of_marks_was_taken_out(path):
    book, record, accounts, at = settled(path)
    book._db.execute("DROP TABLE unconfirmed")
    book._db.execute("UPDATE tail SET ms = CAST(x'ff' AS TEXT)")
    assert charge_after(book, "run-1", at(0.25), accounts=accounts) is None and len(book.unconfirmed()) == 1
    book._db.execute("UPDATE tail SET ms = ?", (record.outside_ms,))
    assert audit(book, ()).stops == (("settle_unconfirmed", ""),)
    book.close()


def test_a_run_that_was_taken_over_is_neither_charged_nor_marked_nor_a_change(path):
    book, _, accounts, at = settled(path)
    accounts.entered()
    assert run(plan(path, run_id="run-2"), book, Sim(hand(0.5)), name="b").halted is False
    was = base_of(book)
    for _ in range(2):
        assert accounts.waits("run-1") and charge_after(book, "run-1", at(9.0), accounts=accounts) is None
        assert accounts.wrong is None and base_of(book) == was and book.unconfirmed() == [] and not book._db.in_transaction
    book.close()


@pytest.mark.parametrize("change", [{"begun": ()}, {"begun": ((0.0, 0.0),)}, {"before_ms": 1}, "left"])
def test_two_runs_that_do_not_follow_one_from_the_other_are_not_one_account(path, change):
    """The second is to begin at the reading the first left, on what its kind had used by then; and what its record says is
    left of the share is what comes of that."""
    book, _, accounts, _ = settled(path)
    accounts.entered()
    record = run(plan(path, run_id="run-2"), book, Sim(hand(0.5)), name="b")
    good = Accounts(book, path)
    good._runs, good._entered = [list(accounts._runs[0])], True
    kept(good, record)
    assert good.wrong is None and good.amiss() is None
    accounts.keep(replace(record, kind_left_ms=record.kind_left_ms - 1) if change == "left" else replace(record, account=replace(record.account, **change)),
                  SimpleNamespace())
    assert accounts.wrong == (1 if change == "left" else 0, "account_differs")
    book.close()


@JOURNALS
@pytest.mark.parametrize("held", [True, False])
def test_a_meter_that_went_back_is_not_charged_by_when_the_note_of_it_is_not_taken(path, journal, held):
    journal_of(path, journal)
    book, record, accounts, _ = settled(path)
    (own, children, _), = record.account.left
    was, back = base_of(book), (own + 0.25, children - 0.125)
    book._db.execute("CREATE TRIGGER put BEFORE INSERT ON anomaly BEGIN SELECT RAISE(IGNORE); END")
    assert charge_after(book, "run-1", lambda: back, accounts=accounts if held else None) is None
    now = base_of(book)
    assert (now[0], now[1], now[3]) == (was[0], was[1], was[3]) and now[2] == [(*was[2][0][:2], 0 if held else 1, was[2][0][3])]
    marks = [json.loads(mark) for mark in book.unconfirmed()]
    assert [mark[-1] for mark in marks] == [[back[0], children]] if held else [mark[:2] for mark in marks] == [["charge_open", "run-1"]]  # (it did not end)
    book.close()


# ------------------------------------------------------------- a statement that changed nothing, or something else (review 8272)


def enter(path, reading, run_id, kind="cash", clock=None, **more):
    """Another day's run, by a meter that shows so much, and its group's half second when that is gone: (its record, how many groups it had)."""
    book, sim = TrialBook(path), Sim(hand(0.5))
    meter = lambda: (reading[0], reading[1] + sum(group.cpu for group in sim.groups if group.gone()))
    try:
        wanted = plan(path, run_id=run_id, kind=kind)
        record = entry_t0(wanted, book, run_id, SMALL, ROLES, lambda *args: 0, supervisor=supervisor(sim, task=wanted.task, version=SHA, run_id=run_id),
                          **{"meter": meter, "outer_meter": meter, "clock": clock or sim.clock, "outer_clock": sim.clock, "cores": lambda: 1, **more})
        return record, len(sim.groups)
    finally:
        book.close()


def left_at(path, own, children):
    """A book with one settled run in it, which left that reading."""
    record, groups = enter(path, (own, children - 0.5), "run-1")
    assert groups == 1 and record.halted is False and rows_of(path, "handover") == [("run-1", own, children, 2000)]
    return record


def tables_of(path):
    with sqlite3.connect(path) as db:
        return {name for name, in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}


def rows_of(path, table):
    db = sqlite3.connect(path)
    try:
        return db.execute(f"SELECT * FROM {table}").fetchall()
    finally:
        db.close()


def put(path, *statements):
    db = sqlite3.connect(path, isolation_level=None)
    for sql in statements:
        db.execute(sql)
    db.close()


@JOURNALS
@pytest.mark.parametrize("kind", ["cash", "mtt"])
@pytest.mark.parametrize("lower", ["own = own - 0.125", "children = children - 0.125", "own = 0, children = 0"])
@pytest.mark.parametrize("shown", [(1.0, 1.0), (1.125, 1.125), (2.0, 2.0)])
def test_a_reading_left_above_the_highest_there_is_stops_the_book_whatever_is_shown(path, journal, kind, lower, shown):
    """Each is written with the other in one transaction: no book of an entry's says so. A lower reading was turned away and the next
    one, higher, was let in."""
    journal_of(path, journal)
    left_at(path, 1.125, 1.125)
    put(path, f"UPDATE highest SET {lower}")
    was = [rows_of(path, name) for name in BASE]
    for n, reading in enumerate((shown, (2.0, 2.0), (90.0, 90.0))):
        record, groups = enter(path, reading, f"run-{n + 2}", kind)
        assert groups == 0 and record.halted is True and record.outcome.status == "refused" and len(rows_of(path, "anomaly")) == 1
    assert was == [rows_of(path, name) for name in BASE]


class Broken(BaseException):
    pass


def no_clock():
    raise OSError("no clock")


def cut_off():
    raise Broken


TURNED_AWAY = {  # what an entry is turned away for, or ended by, before the run that waits is looked at closer
    "no clock": {"clock": no_clock}, "broken off at the clock": {"clock": cut_off}, "a clock behind": {"clock": lambda: -1.0},
    "no meter": {"meter": lambda: None}, "what the caller rests on": {"with_base": lambda: "base_moved"}, "a mark that is not there": {"releasing": "zz"}, "a mark": {}}


@JOURNALS
@pytest.mark.parametrize("kind", ["cash", "mtt"])
@pytest.mark.parametrize("why", TURNED_AWAY)
def test_an_entry_turned_away_for_something_else_does_not_put_the_highest_right(path, journal, why, kind):
    """It writes what its meter showed as the highest, over what was left, and its note is out: nothing said any more that they had differed."""
    journal_of(path, journal)
    left_at(path, 1.0, 1.125)
    put(path, "UPDATE highest SET children = 1.0", *["INSERT INTO unconfirmed VALUES ('zz')"][:why == "a mark"])
    with contextlib.suppress(Broken):
        record, groups = enter(path, (2.0, 2.0), "run-2", kind, **TURNED_AWAY[why])
        assert groups == 0 and record.halted is True
    shown = (1.0, 1.0) if why == "no meter" else (2.0, 2.0)
    assert rows_of(path, "highest") == [(1, 1.0, 1.0)] and [row[1:] for row in rows_of(path, "anomaly")] == [("run-2", *shown)]
    put(path, "DELETE FROM unconfirmed")
    for n, reading in enumerate(((2.0, 2.0), (1.0, 1.0), (90.0, 90.0))):
        record, groups = enter(path, reading, f"run-{n + 3}", "mtt")
        assert groups == 0 and record.outcome.code == "halted"


@pytest.mark.parametrize("why", TURNED_AWAY)
def test_and_a_true_book_goes_on_after_it(path, why):
    left_at(path, 1.0, 1.125)
    put(path, *["INSERT INTO unconfirmed VALUES ('zz')"][:why == "a mark"])
    with contextlib.suppress(Broken):
        assert enter(path, (1.5, 1.5), "run-2", **TURNED_AWAY[why])[1] == 0
    assert rows_of(path, "highest") == [(1, 1.0, 1.125) if why == "no meter" else (1, 1.5, 1.5)] and rows_of(path, "anomaly") == []
    put(path, "DELETE FROM unconfirmed")
    assert enter(path, (1.5, 1.5), "run-3", "mtt")[1] == 1


@pytest.mark.parametrize("children, goes_on", [(1.0, False), (1.125, True)])
def test_a_reading_left_that_cannot_be_read_at_the_door_is_not_known_to_be_within_the_highest(path, monkeypatch, children, goes_on):
    """Once: nothing is read of the meter, the book is as it was, and whoever comes next finds what it says."""
    left_at(path, 1.0, 1.125)
    put(path, f"UPDATE highest SET children = {children}")
    real, asked = t0_entry._left, []
    monkeypatch.setattr(t0_entry, "_left", lambda db: asked.append(None) if not asked else real(db))
    record, groups = enter(path, (2.0, 2.0), "run-2", "mtt", clock=no_clock)
    assert (groups, record.outcome.code, record.halted) == (0, "book_unverifiable", True)
    assert rows_of(path, "highest") == [(1, 1.0, children)] and rows_of(path, "anomaly") == []
    assert enter(path, (2.0, 2.0), "run-3", "mtt")[1] == goes_on


def test_nor_is_one_gone_on_with_that_came_to_be_above_it_after_the_door(path, monkeypatch):
    left_at(path, 1.0, 1.125)
    real = t0_entry._Kept

    def kept(*given):
        put(path, "UPDATE highest SET children = 1.0")
        return real(*given)

    monkeypatch.setattr(t0_entry, "_Kept", kept)
    record, groups = enter(path, (2.0, 2.0), "run-2", "mtt")
    assert (groups, record.outcome.code, record.stopped) == (0, "book_inconsistent", True)
    monkeypatch.undo()
    assert enter(path, (2.0, 2.0), "run-3", "mtt")[1] == 0


def one_read_fails(monkeypatch, what, nth=0, then=lambda db: None):
    """One read of the rows of the run that waits, as it is taken over, fails once - the first time they are read, or the second."""
    real, failed = t0_entry._standing, []

    def standing(db, *given):
        asks = sys._getframe(1)
        if "_run_t0" not in (asks.f_code.co_name, asks.f_back.f_code.co_name):  # (read again, it is in a generator of its)
            return real(db, *given)

        class Once:
            def execute(self, sql, *args):
                if what in sql and len(failed) <= nth:
                    failed.append(sql)
                    if len(failed) > nth:
                        then(db)
                        raise sqlite3.OperationalError("disk I/O error")
                return db.execute(sql, *args)

        return real(Once(), *given)

    monkeypatch.setattr(t0_entry, "_standing", standing)
    return failed


@JOURNALS
@pytest.mark.parametrize("kind", ["cash", "mtt"])
@pytest.mark.parametrize("what", ["FROM sqlite_master", "FROM run WHERE", "FROM trial WHERE", "FROM tail WHERE", "FROM handover WHERE"])
@pytest.mark.parametrize("nth", [0, 1])
def test_rows_that_cannot_be_read_as_a_run_is_taken_over_are_a_refusal(path, monkeypatch, journal, kind, what, nth):
    journal_of(path, journal)
    left_at(path, 1.0, 1.0)
    was = [rows_of(path, name) for name in BASE]
    failed = one_read_fails(monkeypatch, what, nth)
    record, groups = enter(path, (1.25, 1.25), "run-2", kind)
    assert len(failed) == nth + 1 and (groups, record.outcome.code, record.halted) == (0, "book_unverifiable", True)
    assert was == [rows_of(path, name) for name in BASE] and rows_of(path, "highest") == [(1, 1.25, 1.25)] and rows_of(path, "anomaly") == []
    monkeypatch.undo()
    assert enter(path, (1.25, 1.25), "run-3", kind)[1] == 1  # nothing of it is in the book


@JOURNALS
@pytest.mark.parametrize("turned_away", [False, True])
def test_a_book_from_before_the_highest_was_kept_goes_on_from_what_its_last_run_left(path, journal, turned_away):
    """It has no such table; whoever makes it puts that in, with it."""
    journal_of(path, journal)
    left_at(path, 1.125, 1.125)
    put(path, "DROP TABLE highest")
    if turned_away:  # another's that had no clock: what its meter showed is kept, and that is behind nothing
        record, groups = enter(path, (1.25, 1.125), "run-x", clock=no_clock)
        assert (groups, record.halted, rows_of(path, "highest"), rows_of(path, "anomaly")) == (0, False, [(1, 1.25, 1.125)], [])
    record, groups = enter(path, (1.25, 1.125), "run-2")
    assert groups == 1 and record.halted is False and rows_of(path, "highest") == [(1, 1.25, 1.625)] and rows_of(path, "anomaly") == []


@JOURNALS
@pytest.mark.parametrize("why", TURNED_AWAY)
def test_a_book_that_lost_its_highest_is_no_book_from_before_it_was_kept(path, journal, why):
    """CASH-11A. It was gone on with from what was left; and whoever was turned away first put another in its place."""
    journal_of(path, journal)
    left_at(path, 1.125, 1.125)
    put(path, "DELETE FROM highest", *["INSERT INTO unconfirmed VALUES ('zz')"][:why == "a mark"])
    was = [rows_of(path, name) for name in BASE]
    with contextlib.suppress(Broken):
        assert enter(path, (2.0, 2.0), "run-2", **TURNED_AWAY[why])[1] == 0
    assert rows_of(path, "highest") == [] and len(rows_of(path, "anomaly")) == 1
    put(path, "DELETE FROM unconfirmed")
    for n in (3, 4):
        record, groups = enter(path, (2.0, 2.0), f"run-{n}")
        assert groups == 0 and record.halted is True
    assert was == [rows_of(path, name) for name in BASE]


@JOURNALS
@pytest.mark.parametrize("before", ["DROP TABLE highest", "DELETE FROM highest"])
@pytest.mark.parametrize("shown", [(1.0, 1.0), (1.125, 1.0), (1.0, 2.0)])
def test_and_a_meter_that_is_behind_that_stops_it_for_good(path, journal, before, shown):
    journal_of(path, journal)
    left_at(path, 1.125, 1.125)
    put(path, before)
    for n, reading in enumerate((shown, (2.0, 2.0), (90.0, 90.0))):
        record, groups = enter(path, reading, f"run-{n + 2}")
        assert groups == 0 and record.halted is True and record.outcome.code == ("halted" if n else "meter_went_back")
    assert rows_of(path, "anomaly")[0][1:] == ("run-2", 1.125, max(shown[1], 1.125)) and len(rows_of(path, "run")) == 1


LOST = {"left out": "BEFORE UPDATE ON highest BEGIN SELECT RAISE(IGNORE); END",
        "refused": "BEFORE UPDATE ON highest BEGIN SELECT RAISE(ABORT, 'no'); END",
        "less put in its place": "AFTER UPDATE ON highest BEGIN UPDATE highest SET own = OLD.own, children = OLD.children; END",
        "the row gone": "AFTER UPDATE ON highest BEGIN DELETE FROM highest; END"}


@JOURNALS
@pytest.mark.parametrize("fault", LOST)
@pytest.mark.parametrize("own, children", [(0.125, 0.0), (0.0, 0.125), (0.125, 0.25)])
def test_a_charge_by_which_the_highest_was_not_raised_is_within_no_limit_and_stops_the_book(path, journal, fault, own, children):
    """With no accounts to hold it to: what was used is booked, over, and a note stands."""
    journal_of(path, journal)
    left_at(path, 1.0, 1.0)
    put(path, "CREATE TRIGGER lost " + LOST[fault])
    book, ms = TrialBook(path), round(1000 * (own + children))
    assert charge_after(book, "run-1", lambda: (1.0 + own, 1.0 + children)) == (ms, True)
    book.close()
    assert rows_of(path, "tail") == [("run-1", ms, 1, 2)] and rows_of(path, "anomaly") == [(rows_of(path, "anomaly")[0][0], "run-1", 1.0 + own, 1.0 + children)]
    for n, reading in enumerate(((1.0, 1.0), (2.0, 2.0))):
        assert enter(path, reading, f"run-{n + 2}")[1] == 0


LATER = {"gone with the reading left": "AFTER UPDATE ON handover WHEN NEW.own + NEW.children > OLD.own + OLD.children BEGIN DELETE FROM highest; END",
         "gone with the cost": "AFTER UPDATE ON tail WHEN NEW.ms > OLD.ms BEGIN DELETE FROM highest; END",
         "less with the cost": "AFTER UPDATE ON tail WHEN NEW.ms > OLD.ms BEGIN UPDATE highest SET children = 0.5; END"}
NOT_TAKEN = ("CREATE TRIGGER mark BEFORE INSERT ON unconfirmed BEGIN SELECT RAISE(IGNORE); END", "CREATE TRIGGER put BEFORE INSERT ON anomaly BEGIN SELECT RAISE(IGNORE); END",
             t0_entry._HALT, "CREATE TRIGGER nohalt BEFORE INSERT ON halt BEGIN SELECT RAISE(IGNORE); END",
             "CREATE TRIGGER nohold BEFORE UPDATE ON tail WHEN OLD.held = 2 AND NEW.held = 1 BEGIN SELECT RAISE(IGNORE); END")


@JOURNALS
@pytest.mark.parametrize("taken", ["a mark", "a note", "a halt", "the run held again", "the highest as it was"])
@pytest.mark.parametrize("fault", [*LOST, *LATER])
@pytest.mark.parametrize("held", [True, False])
def test_what_is_charged_and_what_stops_the_book_for_it_are_in_it_together(path, journal, fault, held, taken):
    """Reviews 8280583570 and 8281168983: the book as the one commit leaves it, copied then and there and before anything else is
    written. The cost and the reading left are booked, and nobody begins on it, by whatever it still takes."""
    journal_of(path, journal)
    book, record, accounts, _ = settled(path)
    (own, children, _), = record.account.left
    (ms, *_), = [row[1:] for row in rows_of(path, "tail")]
    (top,) = rows_of(path, "highest")
    for one in NOT_TAKEN[:{"a mark": 0, "a note": 1, "a halt": 2, "the run held again": 4, "the highest as it was": 5}[taken]]:
        book._db.execute(one)
    book._db.execute("CREATE TRIGGER lost " + {**LOST, **LATER}[fault])
    asked = []
    found = charge_after(book, "run-1", lambda: asked.append(1) or (own, children + 0.125), accounts=accounts if held else None)
    if taken == "the highest as it was":  # nothing at all that would stop it: the meter is not asked, and nothing is charged (review 8285079439)
        assert found is None and asked == [] and (not held or accounts.wrong is not None)
        if held:
            accounts.end()
        book.close()
        assert rows_of(path, "tail") == [("run-1", ms, 0, 2)] and rows_of(path, "handover")[0][1:3] == (own, children) and rows_of(path, "highest") == [top]
        return
    assert found == (125, not held)
    at = path + ".as-committed"
    with sqlite3.connect(path) as db:
        db.execute("VACUUM INTO ?", (at,))
    if held:
        assert accounts.wrong == (0, "line_lost" if fault == "refused" else "account_differs")  # (a statement that failed is heard as one)
        accounts.end()
    book.close()
    by = {"a mark": "unconfirmed" if held else "anomaly", "a note": "anomaly", "a halt": "halt"}.get(taken)
    for n, one in enumerate((at, path)):
        assert rows_of(one, "tail") == [("run-1", ms + 125, int(not held), 1 if taken == "the run held again" else 2)]
        assert rows_of(one, "handover")[0][1:3] == (own, children + 0.125)
        assert [name for name in ("unconfirmed", "anomaly", "halt") if name != by and (name != "halt" or "halt" in tables_of(one)) and rows_of(one, name)] == []
        assert by is None or len(rows_of(one, by)) == 1
        if fault in LOST:
            assert rows_of(one, "highest") == [top]
        for shown in ((own, children), (own, children + 0.125), (9.0, 9.0)):
            for kind in ("cash", "speed", "mtt"):
                with sqlite3.connect(one) as db:
                    db.execute("VACUUM INTO ?", (copy := f"{path}.{n}-{kind}-{shown[0]}-{shown[1]}",))
                assert enter(copy, shown, "run-9", kind)[1] == 0, (one, shown, kind)


REFUSALS = {"all of it": "SELECT RAISE(ROLLBACK, 'no')", "the statement": "SELECT RAISE(ABORT, 'no')", "nothing said": "SELECT RAISE(IGNORE)"}


@JOURNALS
@pytest.mark.parametrize("how", REFUSALS)
@pytest.mark.parametrize("where", ["the highest", "the cost", "the reading left", "a mark for it", "a mark or a note for it", "any mark, note or halt", "its being taken out"])
@pytest.mark.parametrize("held", [True, False])
def test_a_charge_that_is_taken_back_leaves_a_book_that_is_stopped_already(path, monkeypatch, journal, held, where, how):
    """Review 8282097902: one refusal took the whole transaction back, what had been tried to stop the book with it, and the same was
    tried again. That a charge is under way was there before it. Seen in a copy made as the charge has failed, before anything is
    written for it, and at the end: nobody begins, also with the fault put right; and what the meter showed is booked once, or said."""
    journal_of(path, journal)
    book, record, accounts, _ = settled(path)
    (own, children, _), = record.account.left
    (ms, *_), = [row[1:] for row in rows_of(path, "tail")]
    no, gone = REFUSALS[how], "gone AFTER UPDATE ON handover BEGIN DELETE FROM highest; END"
    nomark, nonote = f"mark BEFORE INSERT ON unconfirmed WHEN NEW.trial_id LIKE '%differs%' BEGIN {no}; END", f"note BEFORE INSERT ON anomaly BEGIN {no}; END"
    faults = {"the highest": [f"lost BEFORE UPDATE ON highest BEGIN {no}; END"], "the cost": [f"lost BEFORE UPDATE ON tail WHEN NEW.ms > OLD.ms BEGIN {no}; END"],
              "the reading left": [f"lost BEFORE UPDATE ON handover BEGIN {no}; END"], "a mark for it": [gone, nomark], "a mark or a note for it": [gone, nomark, nonote],
              "any mark, note or halt": [gone, nomark.replace("LIKE '%differs%'", "IS NOT NULL"), nonote, f"halt BEFORE INSERT ON halt BEGIN {no}; END"],
              "its being taken out": [f"lost BEFORE DELETE ON unconfirmed WHEN OLD.trial_id LIKE '%charge_open%' BEGIN {no}; END"]}[where]
    if "halt" in where:
        book._db.execute(t0_entry._HALT)
    for one in faults:
        book._db.execute("CREATE TRIGGER " + one)
    at, real = path + ".as-it-failed", t0_entry._each_alone

    def each_alone(db, tries):
        if len(opens) and not os.path.exists(at):
            with sqlite3.connect(path) as one, sqlite3.connect(at) as to:
                one.backup(to)
        opens.append(None)
        return real(db, tries)

    opens = []
    monkeypatch.setattr(t0_entry, "_each_alone", each_alone)
    found = charge_after(book, "run-1", lambda: (own, children + 0.125), accounts=accounts if held else None)
    monkeypatch.setattr(t0_entry, "_each_alone", real)
    if held:
        assert accounts.wrong is not None
        accounts.end()
    said = [json.loads(one) for one in book.unconfirmed()] + [json.loads(one[1]) for one in (rows_of(path, "halt") if "halt" in tables_of(path) else [])]
    book.close()
    cost, left = rows_of(path, "tail")[0][1], rows_of(path, "handover")[0][1:3]
    if found is not None:
        assert found == (125, not held) and (cost, left) == (ms + 125, (own, children + 0.125))
    else:
        assert (cost, left) == (ms, (own, children)) and how != "nothing said" or where in ("the cost", "the reading left", "its being taken out")
        shown = [own, children + 0.125]
        assert shown in [one[-1] for one in said] or tuple(shown) in [row[2:] for row in rows_of(path, "anomaly")] or where == "any mark, note or halt"
    for n, one in enumerate(dict.fromkeys((at, path))):
        if not os.path.exists(one):
            assert found is not None or (where, held) == ("its being taken out", False)  # no failure, or none after which more was written
            continue
        for undone in (False, True):
            for shown in ((own, children), (own, children + 0.125), (9.0, 9.0)):
                for kind in ("cash", "speed", "mtt"):
                    with sqlite3.connect(one) as db, sqlite3.connect(copy := f"{path}.{n}-{undone}-{kind}-{shown[0]}-{shown[1]}") as to:
                        db.backup(to)
                    if undone:
                        put(copy, *(f"DROP TRIGGER {fault.split()[0]}" for fault in faults))
                    assert enter(copy, shown, "run-9" if shown != (9.0, 9.0) else "run-1", kind)[1] == 0, (one, undone, shown, kind)


STOPS = ("unconfirmed", "halt", "anomaly")


def stops_of(path):
    return [name for name in STOPS if name in tables_of(path) and rows_of(path, name)]


def copied(path, to):
    with sqlite3.connect(path) as one, sqlite3.connect(to) as other:
        one.backup(other)
    return to


def nobody_begins(path, readings):
    for n, reading in enumerate(readings):
        for run_id, kind in (("run-1", "cash"), ("run-9", "cash"), ("run-9", "speed"), ("run-9", "mtt")):
            assert enter(copied(path, f"{path}.{n}-{run_id}-{kind}"), reading, run_id, kind)[1] == 0, (reading, run_id, kind)


@JOURNALS
@pytest.mark.parametrize("shown", ["nothing", "broken off", "more"])
@pytest.mark.parametrize("by", ["a mark", "a halt", "a note"])
@pytest.mark.parametrize("when", ["INSERT", "DELETE", "the run marked over", None])
def test_another_run_that_is_changed_is_found_though_the_meter_said_nothing(path, journal, when, by, shown):
    """Review 8285079439: with no accounts, a meter that said nothing or was broken off hid that 7 ms were written to another run with the
    record, or with its being taken out. Without that nothing is stopped by such a meter: the run is over, or as it was."""
    journal_of(path, journal)
    left_at(path, 1.0, 1.0)
    enter(path, (1.0, 1.0), "run-2")
    number = ["a mark", "a halt", "a note"].index(by)
    table = ("unconfirmed", "halt", "anomaly")[number]
    put(path, t0_entry._HALT, t0_entry._ODD, *[NOT_TAKEN[n] for n in (0, 3)][:number])
    was = base_of(TrialBook(path))
    if when is not None:
        put(path, f"CREATE TRIGGER seven AFTER {when} ON {table} BEGIN UPDATE tail SET ms = ms + 7 WHERE run_id = 'run-1'; END" if when != "the run marked over" else
            "CREATE TRIGGER seven AFTER UPDATE OF over ON tail WHEN NEW.run_id = 'run-2' BEGIN UPDATE tail SET ms = ms + 7 WHERE run_id = 'run-1'; END")
    book, (own, children) = TrialBook(path), rows_of(path, "handover")[0][1:3]
    meter = {"nothing": lambda: None, "broken off": cut_off, "more": lambda: (own, children + 0.125)}[shown]
    if shown == "broken off":
        with pytest.raises(Broken):
            charge_after(book, "run-2", meter)
    else:
        assert charge_after(book, "run-2", meter) == (None if shown == "nothing" else (125, when is not None))
    book.close()
    if when is None or (when, shown) == ("the run marked over", "broken off"):  # (that one came to no such writing)
        assert stops_of(path) == [] and (shown != "broken off" or base_of(TrialBook(path)) == was)
        return
    assert stops_of(path) != []
    put(path, "DROP TRIGGER seven")
    nobody_begins(path, [(own, children), (own, children + 0.125), (9.0, 9.0)])


@JOURNALS
@pytest.mark.parametrize("on", ["UPDATE ON highest", "UPDATE OF ms ON tail", "UPDATE ON handover"])
def test_another_run_that_is_changed_as_one_is_charged_is_found_without_accounts_too(path, journal, on):
    journal_of(path, journal)
    left_at(path, 1.0, 1.0)
    enter(path, (1.0, 1.0), "run-2")
    put(path, f"CREATE TRIGGER seven AFTER {on} WHEN {'NEW.run_id' if 'highest' not in on else chr(39) + 'run-2' + chr(39)} = 'run-2' BEGIN UPDATE begun SET own = own + 7; END",
        *[t0_entry._BEGUN, "INSERT INTO begun VALUES ('run-1', 0, 0)"][:2 * ("begun" not in tables_of(path))])
    book, (own, children) = TrialBook(path), rows_of(path, "handover")[0][1:3]
    assert charge_after(book, "run-2", lambda: (own, children + 0.125)) == (125, True)
    book.close()
    put(path, "DROP TRIGGER seven")
    assert stops_of(path) != []
    nobody_begins(path, [(own, children), (own, children + 0.125), (9.0, 9.0)])


WRITES = {"the note in": "AFTER INSERT ON anomaly", "the note said": "AFTER UPDATE ON anomaly", "the note out": "AFTER DELETE ON anomaly", "the highest raised": "AFTER UPDATE ON highest",
          "the run": "AFTER INSERT ON run", "the run ended": "AFTER UPDATE OF state ON run WHEN NEW.run_id = 'run-2'", "the one before cleared": "AFTER UPDATE OF state ON run WHEN NEW.run_id = 'run-1'",
          "where it begins": "AFTER INSERT ON begun", "the reading taken over": "AFTER DELETE ON handover", "the trial opened": "AFTER INSERT ON trial", "the trial closed": "AFTER UPDATE ON trial",
          "the closing waits": "AFTER INSERT ON unconfirmed", "the closing confirmed": "AFTER DELETE ON unconfirmed", "the tail": "AFTER INSERT ON tail", "the tail measured": "AFTER UPDATE OF ms ON tail WHEN NEW.run_id = 'run-2'",
          "the reading left": "AFTER INSERT ON handover", "nothing": None}


@JOURNALS
@pytest.mark.parametrize("on", WRITES)
def test_another_run_that_is_changed_at_any_writing_of_an_entry_is_as_it_was_and_the_entry_is_none(path, journal, on):
    """Found beside review 8285079439: an entry with no accounts to hold it to had ended well, with 7 ms more in another run's cost."""
    journal_of(path, journal)
    for n, kind in ((0, "speed"), (1, "cash")):
        assert enter(path, (1.0 + n, 1.0 + n), f"run-{n}", kind)[1] == 1
    put(path, t0_entry._BEGUN)
    was = lambda: [row for row in rows_of(path, "tail") if row[0] == "run-0"]
    before = was()
    if WRITES[on]:
        put(path, f"CREATE TRIGGER seven {WRITES[on]} BEGIN UPDATE tail SET ms = ms + 7 WHERE run_id = 'run-0'; END")
    record, _ = enter(path, (3.0, 3.0), "run-2")
    assert was() == before
    well = not record.halted and record.outcome.status != "refused" and not stops_of(path)
    assert well is (on == "nothing"), record


class Cut:
    """The book's connection, on which the `nth` time that a statement begins with `sql` the process is told to end, as it comes back."""

    def __init__(self, db, sql, nth):
        self._db, self.sql, self.left = db, sql, nth

    def execute(self, sql, *given):
        found = self._db.execute(sql, *given)
        if sql.startswith(self.sql):
            self.left -= 1
            if self.left == 0:
                raise Broken
        return found

    def __getattr__(self, name):
        return getattr(self._db, name)


@JOURNALS
@pytest.mark.parametrize("held", [True, False])
@pytest.mark.parametrize("where", ["as the charge is committed", "as the charge is taken back", "as it is judged"])
def test_what_was_shown_is_charged_or_said_and_not_both_wherever_it_is_broken_off(path, monkeypatch, journal, held, where):
    """Found beside review 8285079439: told to end as the commit came back, the cost was there and was said to be charged to nobody as well; in
    the clean-up of a charge that was refused, or before the reading was made out, it was neither."""
    journal_of(path, journal)
    book, _, accounts, _ = settled(path)
    (own, children), (ms,) = rows_of(path, "handover")[0][1:3], [row[1] for row in rows_of(path, "tail")]
    if where == "as the charge is taken back":
        put(path, "CREATE TRIGGER nocost BEFORE UPDATE OF ms ON tail WHEN NEW.ms > OLD.ms BEGIN SELECT RAISE(ABORT, 'no'); END")
        book._db = Cut(book._db, "ROLLBACK", 1)
    elif where == "as the charge is committed":
        book._db = Cut(book._db, "COMMIT", 2)
    else:
        once, told = [], t0_entry._told
        monkeypatch.setattr(t0_entry, "_told", lambda *given: told(*given) if once else (once.append(1), cut_off()))
    with pytest.raises(Broken):
        charge_after(book, "run-1", lambda: (own, children + 0.125), accounts=accounts if held else None)
    if held:
        accounts.end()
    book.close()
    said = [json.loads(one)[-1] for one, in rows_of(path, "unconfirmed")] + [list(row[-2:]) for row in rows_of(path, "anomaly")]
    shown = [own, children + 0.125]
    if where == "as the charge is committed":
        assert rows_of(path, "tail")[0][1] == ms + 125 and list(rows_of(path, "handover")[0][1:3]) == shown and said == [] and stops_of(path) == []
        return
    assert rows_of(path, "tail")[0][1] == ms and shown in said
    put(path, "DROP TRIGGER IF EXISTS nocost")
    nobody_begins(path, [(own, children), (own, children + 0.125), (9.0, 9.0)])


@JOURNALS
@pytest.mark.parametrize("again, said", [(None, (0.0, 0.125)), ((0.0, 0.0), (0.0, 0.125)), ((0.0, -0.5), (0.0, 0.125)), ((0.0, 0.25), (0.0, 0.25)),
                                         ((0.25, 0.0), (0.25, 0.125)), ((0.0, 0.125), (0.0, 0.125))])
def test_what_the_meter_has_shown_once_is_not_lost_to_what_it_says_later(path, journal, again, said):
    """Review 8285079439: the charge was taken back, the meter asked again for the mark, and what that said written in the place of what was
    known. Each count is the most that was shown; and a charge after it books what it shows, and says no less."""
    journal_of(path, journal)
    book, _, accounts, _ = settled(path)
    (own, children), (ms,) = rows_of(path, "handover")[0][1:3], [row[1] for row in rows_of(path, "tail")]
    put(path, "CREATE TRIGGER nocost BEFORE UPDATE OF ms ON tail WHEN NEW.ms > OLD.ms BEGIN SELECT RAISE(ABORT, 'no'); END")
    shows = iter([(own, children + 0.125)])
    later = None if again is None else (own + again[0], children + again[1])
    known = [own + said[0], children + said[1]]
    assert charge_after(book, "run-1", lambda: next(shows, later), accounts=accounts, whole=True) is None
    told = lambda: [json.loads(one)[-1] for one, in rows_of(path, "unconfirmed")]
    assert told() == [known] and rows_of(path, "tail")[0][1] == ms
    put(path, "DROP TRIGGER nocost")
    found = charge_after(book, "run-1", lambda: (own, children + 0.0625), accounts=accounts)
    assert found is None or found[0] == rows_of(path, "tail")[0][1] - ms <= 63  # (once, and no more than that one showed)
    accounts.end()
    book.close()
    assert told() == [known]
    nobody_begins(path, [(own, children), (own, children + 0.125), (9.0, 9.0)])


NAN, INF = float("nan"), float("inf")
ONE_COUNT = [((0.25, NAN), (0.25, 0.0)), ((0.25, None), (0.25, 0.0)), ((NAN, 0.25), (0.0, 0.25)), ((None, 0.25), (0.0, 0.25)), ((0.25, -0.5), (0.25, 0.0)), ((-0.5, 0.25), (0.0, 0.25)),
             ((0.25, 1e300), (0.25, 0.0)), ((INF, 0.25), (0.0, 0.25)), ((0.25, 0.25), (0.25, 0.25)), ((NAN, None), None), ((-0.5, -0.5), None)]


def shown_by(path, much):
    """A reading so much beyond what the one run left; a count that is no number is that."""
    return tuple(x if x is None or not abs(x) < 1e9 else was + x for was, x in zip(rows_of(path, "handover")[0][1:3], much))


@JOURNALS
@pytest.mark.parametrize("much, known", ONE_COUNT)
@pytest.mark.parametrize("first", [None, (0.0, 0.125), (0.125, 0.0)])
def test_each_count_that_was_shown_is_said_whatever_the_other_was(path, journal, first, much, known):
    """Review 8287718664: one count that was none took the other's rise with it, where the charge was taken back (after a first reading, or with
    none before) and the meter asked again."""
    journal_of(path, journal)
    book, _, accounts, _ = settled(path)
    (own, children), (ms,) = rows_of(path, "handover")[0][1:3], [row[1] for row in rows_of(path, "tail")]
    later = shown_by(path, much)
    shows = iter([later if first is None else (own + first[0], children + first[1])])
    put(path, "CREATE TRIGGER nocost BEFORE UPDATE ON tail WHEN NEW.ms >= OLD.ms AND NEW.held = 2 BEGIN SELECT RAISE(ABORT, 'no'); END")
    assert charge_after(book, "run-1", lambda: next(shows, later), accounts=accounts, whole=True) is None
    accounts.end()
    book.close()
    most = None if known is None and first is None else [was + max(a, b) for was, a, b in zip((own, children), known or (0.0, 0.0), first or (0.0, 0.0))]
    assert [json.loads(one)[-1] for one, in rows_of(path, "unconfirmed")] == [most] and rows_of(path, "tail")[0][1] == ms
    put(path, "DROP TRIGGER nocost")
    nobody_begins(path, [(own, children), (own + 0.25, children + 0.25), (9.0, 9.0)])


@JOURNALS
@pytest.mark.parametrize("much, known", ONE_COUNT)
@pytest.mark.parametrize("by", ["the charge", "the charge, with accounts", "the last reading", "nothing"])
def test_each_count_that_was_shown_is_said_when_it_is_broken_off_then(path, journal, much, known, by):
    """... and where the process was told to end once the meter had come back. Not broken off, what can be told is booked and the other noted."""
    journal_of(path, journal)
    book, _, accounts, _ = settled(path)
    (own, children), (ms,) = rows_of(path, "handover")[0][1:3], [row[1] for row in rows_of(path, "tail")]
    later = shown_by(path, much)
    if by == "nothing":
        gained = sum(round(1000 * x) for x in known or ())
        found = charge_after(book, "run-1", lambda: later)
        assert found == (gained, known != much) and rows_of(path, "tail")[0][1] == ms + gained
        assert (stops_of(path) == []) is (known == much)
        return
    with pytest.raises(Broken):
        if by == "the last reading":
            accounts.past(lambda: later, cut_off)
        else:
            charge_after(book, "run-1", lambda: later, cut_off, accounts=None if by == "the charge" else accounts)
    accounts.end()
    book.close()
    said = [json.loads(one)[-1] for one, in rows_of(path, "unconfirmed")] + [list(row[-2:]) for row in rows_of(path, "anomaly")]
    assert rows_of(path, "tail")[0][1] == ms and (known is None or [own + known[0], children + known[1]] in said), said
    nobody_begins(path, [(own, children), (own + 0.25, children + 0.25), (9.0, 9.0)])


@JOURNALS
@pytest.mark.parametrize("how", ["IGNORE", "ABORT, 'no'", "ROLLBACK, 'no'"])
@pytest.mark.parametrize("whose", ["the other's more", "the other's less", "its own less", "nobody's"])
@pytest.mark.parametrize("guarded", [True, False])
def test_a_charge_that_is_refused_before_the_meter_is_asked_leaves_every_row_as_it_was(path, journal, guarded, whose, how):
    """Review 8287718664: nothing would have stopped the book, so the meter was not asked - and then the run was marked over all the same, with 7 ms
    of another's, or of its own, changed by that, and nothing to say so. Guarded, the same change is taken back and the book stays stopped."""
    journal_of(path, journal)
    book, _, accounts, _ = settled(path)
    accounts.end()
    left = rows_of(path, "handover")[0][1:3]
    assert charge_after(book, "run-1", lambda: (left[0], left[1] + 0.125)) == (125, False)
    book.close()
    enter(path, (left[0], left[1] + 0.125), "run-2")
    book = TrialBook(path)
    now = rows_of(path, "handover")[0][1:3]
    charge_after(book, "run-2", lambda: (now[0], now[1] + 0.125))
    put(path, t0_entry._HALT, t0_entry._ODD, *([] if guarded else [one.replace("IGNORE", how) for n, one in enumerate(NOT_TAKEN) if n != 2]))
    run_id, less = {"the other's more": ("run-1", "+ 7"), "the other's less": ("run-1", "- 7"), "its own less": ("run-2", "- 7"), "nobody's": ("run-2", "+ 0")}[whose]
    if whose != "nobody's":
        put(path, f"CREATE TRIGGER seven AFTER UPDATE OF over ON tail WHEN NEW.run_id = 'run-2' BEGIN UPDATE tail SET ms = ms {less} WHERE run_id = '{run_id}'; END")
    was, asked = [rows_of(path, table) for table in ("run", "trial", "tail", "handover", "highest")], []
    assert charge_after(book, "run-2", lambda: asked.append(1)) is None and asked == [1][:guarded]
    book.close()
    is_now = [rows_of(path, table) for table in ("run", "trial", "tail", "handover", "highest")]
    if guarded and whose == "nobody's":
        assert is_now[2] == [(*row[:2], int(row[0] == "run-2"), row[3]) for row in was[2]] and stops_of(path) == []  # (over, as ever for such a meter)
        return
    assert is_now == was and (stops_of(path) != []) is guarded
    if guarded:
        put(path, "DROP TRIGGER seven")
        nobody_begins(path, [(now[0], now[1]), (now[0], now[1] + 0.125), (9.0, 9.0)])


@JOURNALS
@pytest.mark.parametrize("held", [True, False])
@pytest.mark.parametrize("how", ["IGNORE", "ABORT, 'no'", "ROLLBACK, 'no'"])
@pytest.mark.parametrize("left", [0, 1, 2, 3, 4])
def test_the_meter_is_asked_only_where_something_would_stop_the_book(path, journal, left, how, held):
    """Review 8285079439: the first so many of the four ways are refused. With all four it went on without, and what was known by then was gone."""
    journal_of(path, journal)
    book, _, accounts, _ = settled(path)
    (own, children), was, asked = rows_of(path, "handover")[0][1:3], rows_of(path, "tail"), []
    put(path, t0_entry._HALT, t0_entry._ODD, *[NOT_TAKEN[n].replace("IGNORE", how) for n in (0, 3, 1, 4)[:left]])

    def over():
        copied(path, path + ".then")
        raise Broken

    meter = lambda: asked.append(1) or (own, children + 0.125)
    if left == 4:
        assert charge_after(book, "run-1", meter, over=over, accounts=accounts if held else None) is None and asked == []
        assert not held or accounts.wrong is not None
        accounts.end()
        book.close()
        assert [row[:2] + row[3:] for row in rows_of(path, "tail")] == [row[:2] + row[3:] for row in was] and stops_of(path) == []
        return
    with pytest.raises(Broken):
        charge_after(book, "run-1", meter, over=over, accounts=accounts if held else None)
    if held:
        accounts.end()
    book.close()
    assert asked == [1]
    for one in (path + ".then", path):
        put(one, *[f"DROP TRIGGER {name}" for name in ("mark", "nohalt", "put", "nohold")[:left]])
        assert stops_of(one) != [] or rows_of(one, "tail")[0][3] == 1
        nobody_begins(one, [(own, children), (own, children + 0.125), (9.0, 9.0)])


@JOURNALS
@pytest.mark.parametrize("held", [True, False])
@pytest.mark.parametrize("how", ["IGNORE", "ROLLBACK, 'no'"])
@pytest.mark.parametrize("by", ["a mark", "a halt", "a note", "the run held"])
@pytest.mark.parametrize("when", ["as the meter is read", "after it", "never"])
def test_a_charge_that_is_broken_off_leaves_the_book_stopped_and_one_that_is_not_leaves_nothing(path, journal, held, by, how, when):
    """Seen in a copy made while the meter is read - the process is gone there - and where it lives to be told of it. What the meter had
    shown by then is said as well, where the book takes it."""
    journal_of(path, journal)
    book, record, accounts, at = settled(path)
    number, was = ["a mark", "a halt", "a note", "the run held"].index(by), base_of(book)
    for sql in (t0_entry._HALT, t0_entry._ODD):
        book._db.execute(sql)
    for table in STOPS[:number]:  # what the book does not take
        book._db.execute(f"CREATE TRIGGER no_{table} BEFORE INSERT ON {table} BEGIN SELECT RAISE({how}); END")

    doubted = held and number and how != "IGNORE"  # a statement of the entry's own that failed: the book is stopped before the meter is asked
    when = "never" if doubted else when

    def broken():
        raise KeyboardInterrupt

    def meter():
        copied(path, path + ".gone")
        return broken() if when == "as the meter is read" else at(0.25)()

    def charged():
        return charge_after(book, "run-1", meter, broken if when == "after it" else False, accounts=accounts if held else None, whole=True)

    if when == "never" or doubted:
        found = charged()
        assert doubted or found == (250, False) and stops_of(path) == [] and rows_of(path, "tail")[0][-1] == 2
        assert not held or doubted or accounts.wrong is None and accounts.last() is None
    else:
        with pytest.raises(KeyboardInterrupt):
            charged()
        assert [row[:2] for row in base_of(book)[2]] == [row[:2] for row in was[2]] and base_of(book)[3] == was[3]  # nothing is charged
    book.close()
    (own, children, _), = record.account.left
    low, same, more = (own - 0.5, children), (own, children), (9.0, 9.0)
    if when != "after it" and not doubted:  # (before the meter had come back nothing was learned that could be lost: the book is as it was)
        assert stops_of(path) == [] and rows_of(path, "tail")[0][-1] == 2
        put(path, *(f"DROP TRIGGER no_{table}" for table in STOPS[:number]))
        assert enter(path, more, "run-9", "mtt")[1] == 1
    else:
        nobody_begins(path, (low, same, more))
        if when == "after it" and not doubted and number < 3:
            said = [json.loads(row[-1]) for name in STOPS[:2] for row in rows_of(path, name)]
            assert [own + 0.25, children] in [one[-1] for one in said] + [list(row[2:]) for row in rows_of(path, "anomaly")]
    if not doubted:
        nobody_begins(path + ".gone", (low, same, more))
        assert (stops_of(path + ".gone"), rows_of(path + ".gone", "tail")[0][-1]) == ([*STOPS[number:number + 1]], 1 if by == "the run held" else 2)


@JOURNALS
def test_a_charge_takes_out_its_own_record_and_nobody_else_s(path, journal):
    """One left by a process that is gone stays for a person; and of two that charge at a time each has its own."""
    journal_of(path, journal)
    book, record, _, at = settled(path)
    (own, children, _), = record.account.left
    other, seen = TrialBook(path), []
    put_there = t0_entry._Open.put

    def between(one):
        put_there(one)
        if one.db is book._db and not seen:
            seen.append(charge_after(other, "run-1", at(0.125)))  # somebody else, whole, before this one begins

    def meter():
        copied(path, path + ".gone")
        return own + 0.25, children

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(t0_entry._Open, "put", between)
        assert charge_after(book, "run-1", meter) == (125, False) and seen == [(125, False)]
    assert stops_of(path) == []
    left, = TrialBook(path + ".gone").unconfirmed()
    gone = TrialBook(path + ".gone")
    assert charge_after(gone, "run-1", lambda: (own + 0.25, children)) == (125, False) and gone.unconfirmed() == [left]
    for one in (book, other, gone):
        one.close()
    nobody_begins(path + ".gone", ((own, children), (9.0, 9.0)))


@JOURNALS
@pytest.mark.parametrize("held", [True, False])
def test_a_note_that_is_gone_again_before_the_charge_begins_is_not_relied_on(path, monkeypatch, journal, held):
    """An entry that is turned away has one there for a moment."""
    journal_of(path, journal)
    book, record, accounts, at = settled(path)
    (own, children, _), = record.account.left
    with sqlite3.connect(path) as other:
        other.execute(t0_entry._ODD)
        other.execute("INSERT INTO anomaly (run_id, own, children) VALUES ('run-9', 0, 0)")
    there = t0_entry._Open.put

    def then(one):
        there(one)
        put(path, "DELETE FROM anomaly")

    monkeypatch.setattr(t0_entry._Open, "put", then)
    charge_after(book, "run-1", lambda: (copied(path, path + ".gone"), at(0.25)())[1], accounts=accounts if held else None)
    book.close()
    nobody_begins(path + ".gone", ((own, children), (9.0, 9.0)))


@pytest.mark.parametrize("held", [True, False])
@pytest.mark.parametrize("what", ["a writer", "a reader"])
def test_a_book_that_somebody_else_has_just_then_is_not_charged_and_is_stopped(path, what, held):
    """It does not say what the book takes. Let go of as the charge has failed."""
    book, record, accounts, at = settled(path)
    (own, children, _), = record.account.left
    was = base_of(book)
    book._db.execute("PRAGMA busy_timeout = 20")
    other, asked = sqlite3.connect(path, isolation_level=None), []
    other.execute("BEGIN IMMEDIATE" if what == "a writer" else "BEGIN")
    other.execute("SELECT * FROM run").fetchall()
    real = t0_entry._Open.put

    def first(one, *whatever):
        try:
            real(one, *whatever)
        finally:
            if not asked:
                other.execute("ROLLBACK")
            asked.append(one.way)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(t0_entry._Open, "put", first)
        assert charge_after(book, "run-1", at(0.25), accounts=accounts if held else None) is None and asked[0] is None
    if held:
        accounts.end()
    assert base_of(book)[3] == was[3] and stops_of(path) == ["unconfirmed"]
    book.close()
    other.close()
    nobody_begins(path, ((own, children), (9.0, 9.0)))


def test_what_was_shown_is_said_once_the_reader_that_kept_the_charge_out_is_gone(path):
    """The record is there, and says nothing of it: it does not do for the mark (`Accounts.end`)."""
    book, record, accounts, _ = settled(path)
    (own, children, _), = record.account.left
    book._db.execute("PRAGMA busy_timeout = 20")
    other = sqlite3.connect(path, isolation_level=None)

    def meter():
        other.execute("BEGIN")
        other.execute("SELECT * FROM run").fetchall()
        return own, children + 0.125

    def once():
        return meter() if not other.in_transaction else (own, children + 0.125)

    assert charge_after(book, "run-1", once, accounts=accounts) is None
    other.execute("ROLLBACK")
    accounts.end()
    assert [json.loads(one)[-1] for one in book.unconfirmed()] == [[own, children + 0.125]]
    other.close()
    book.close()


def test_a_record_that_cannot_be_read_just_after_its_commit_is_there_and_is_taken_out(path):
    book, *_, at = settled(path)
    real, failed = t0_entry._Open._there, []

    def once(one, way):
        if not one.db.in_transaction and not failed:
            failed.append(way)
            raise sqlite3.OperationalError("database is locked")
        return real(one, way)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(t0_entry._Open, "_there", once)
        assert charge_after(book, "run-1", at(0.25)) == (250, False) and failed == ["mark"]
    assert stops_of(path) == []
    book.close()
    assert enter(path, (9.0, 9.0), "run-9", "mtt")[1] == 1


@JOURNALS
def test_what_its_being_taken_out_costs_the_book_is_found(path, journal):
    """The highest reading, which stood above what the run left."""
    journal_of(path, journal)
    book, record, _, _ = settled(path)
    (own, children, _), = record.account.left
    put(path, "UPDATE highest SET children = children + 4", "CREATE TRIGGER lost AFTER DELETE ON unconfirmed BEGIN DELETE FROM highest; END")
    assert charge_after(book, "run-1", lambda: (own, children + 0.125)) == (125, True)
    book.close()
    put(path, "DROP TRIGGER lost")
    nobody_begins(path, ((own, children + 1.0), (9.0, 9.0)))


@JOURNALS
@pytest.mark.parametrize("act", ["DELETE FROM highest", "UPDATE highest SET children = 0", "UPDATE highest SET children = 5"])
@pytest.mark.parametrize("when", ["INSERT ON run", "DELETE ON handover", "DELETE ON anomaly"])
def test_nobody_is_registered_by_what_costs_the_book_its_highest_reading(path, journal, when, act):
    """Whatever is written with the run's row, after the highest was raised: nothing of it stays, and nothing was begun. With that put right the next goes on."""
    journal_of(path, journal)
    left_at(path, 1.0, 1.0)
    put(path, f"CREATE TRIGGER lost AFTER {when} WHEN (SELECT children FROM highest) > 1.05 BEGIN {act}; END")
    was = rows_of(path, "run"), rows_of(path, "tail"), rows_of(path, "handover")
    for n, reading in enumerate(((1.0, 1.125), (2.0, 2.0))):
        record, groups = enter(path, reading, f"run-{n + 2}", "cash" if n else "mtt")
        assert groups == 0 and record.outcome.status == "refused" and record.halted is True
        assert (rows_of(path, "run"), rows_of(path, "tail"), rows_of(path, "handover")) == was and rows_of(path, "highest")[0][2] >= 1.0
    put(path, "DROP TRIGGER lost", "DELETE FROM anomaly", "UPDATE highest SET children = 2.0")
    assert enter(path, (2.0, 2.0), "run-9", "mtt")[1] == 1


@pytest.mark.parametrize("before", [None, "DROP TABLE highest", "DELETE FROM highest", "UPDATE highest SET own = 5.0"])
def test_a_charge_raises_the_highest_each_count_for_itself_and_puts_it_where_there_was_none(path, before):
    """(5.0: another's entry that was turned away has shown so much.)"""
    left_at(path, 1.0, 1.0)
    put(path, *[before][:before is not None])
    book = TrialBook(path)
    assert charge_after(book, "run-1", lambda: (1.0, 1.125)) == (125, False) == charge_after(book, "run-1", lambda: (1.0, 1.25))
    book.close()
    assert rows_of(path, "highest") == [(1, 5.0 if before and "5.0" in before else 1.0, 1.25)] and rows_of(path, "anomaly") == []


ALTERED = {  # as the first run ends, or as the second takes it over: what is put in the place of what was written
    "what it cost": ("ends", "AFTER UPDATE ON tail WHEN NEW.held = 2 BEGIN UPDATE tail SET over = 1 - over; END"),
    "the reading it left": ("ends", "AFTER INSERT ON handover BEGIN UPDATE handover SET children = 0.5; END"),
    "the limit it had": ("ends", "AFTER INSERT ON handover BEGIN UPDATE handover SET limit_ms = 9000; END"),
    "the highest as it ended": ("ends", "AFTER UPDATE ON highest WHEN OLD.own = 1.0 AND (SELECT count(*) FROM handover) BEGIN UPDATE highest SET own = 0.5; END"),
    "what was added to it": ("is taken over", "AFTER UPDATE ON tail WHEN OLD.held = 2 BEGIN UPDATE tail SET ms = OLD.ms WHERE run_id = OLD.run_id; END"),
    "how it ended": ("is taken over", "AFTER UPDATE ON run WHEN NEW.state = 'cleared' BEGIN UPDATE run SET task = 'x' WHERE run_id = NEW.run_id; END"),
    "where the next began": ("is taken over", "AFTER INSERT ON begun BEGIN UPDATE begun SET children = 1.25; END"),
    "the highest as it was begun": ("is taken over", "AFTER UPDATE ON highest BEGIN UPDATE highest SET own = OLD.own, children = OLD.children; END")}


@JOURNALS
@pytest.mark.parametrize("what", ALTERED)
def test_what_was_written_is_read_again_as_a_run_ends_and_as_it_is_taken_over(path, journal, what):
    """One row was changed each time, and it is not the one that was meant."""
    when, trigger = ALTERED[what]
    journal_of(path, journal)
    if when == "ends":
        book = TrialBook(path)
        for table in ("_TAIL", "_OVER", "_TOP"):
            book._db.execute(getattr(__import__("training.t0_entry", fromlist=["x"]), table))
        book.close()
        put(path, "CREATE TRIGGER altered " + trigger)
        record, groups = enter(path, (1.0, 0.5), "run-1")
        assert groups == 1 and record.halted is True
    else:
        left_at(path, 1.0, 1.0)
        put(path, "CREATE TABLE IF NOT EXISTS begun (run_id TEXT PRIMARY KEY, own REAL NOT NULL, children REAL NOT NULL) STRICT", "CREATE TRIGGER altered " + trigger)
        record, groups = enter(path, (1.5, 1.5), "run-2", "cash" if what == "where the next began" else "mtt")
        assert groups == 0 and record.halted is True and [row[0] for row in rows_of(path, "run")] == ["run-1"]
    if when == "ends":
        assert enter(path, (2.0, 2.0), "run-3", "mtt")[1] == 0


@pytest.mark.parametrize("trigger, stands", [("AFTER INSERT ON anomaly BEGIN UPDATE anomaly SET own = 0.5; END", 1), ("AFTER INSERT ON anomaly BEGIN DELETE FROM anomaly; END", 0),
                                             ("BEFORE INSERT ON anomaly BEGIN SELECT RAISE(IGNORE); END", 0)])
def test_a_note_that_is_not_there_as_it_was_given_is_none(path, trigger, stands):
    left_at(path, 1.0, 1.0)
    put(path, "CREATE TRIGGER altered " + trigger)
    book = TrialBook(path)
    assert note_back(book, "run-1", (1.0, 1.0)) is False and len(rows_of(path, "anomaly")) == stands
    book.close()


@JOURNALS
@pytest.mark.parametrize("shows", ["nothing", "what was left", "what was shown"])
def test_one_that_charges_again_does_not_answer_for_one_that_never_ended(path, journal, shows):
    """Review 8283595865: under the same name it took the other's record for its own, and out with it."""
    journal_of(path, journal)
    left_at(path, 1.0, 1.0)
    book = TrialBook(path)
    assert charge_after(book, "run-1", lambda: (1.0, 1.125), lambda: bool(copied(path, path + ".gone")) and False) == (125, False)
    book.close()
    gone = TrialBook(path + ".gone")
    was = gone.unconfirmed()
    assert charge_after(gone, "run-1", lambda: {"nothing": None, "what was left": (1.0, 1.0), "what was shown": (1.0, 1.125)}[shows]) == {
        "nothing": None, "what was left": (0, False), "what was shown": (125, False)}[shows]
    assert gone.unconfirmed() == was and len(was) == 1
    gone.close()
    nobody_begins(path + ".gone", ((1.0, 0.5), (1.0, 1.0), (2.0, 2.0)))


@JOURNALS
@pytest.mark.parametrize("held", [True, False])
@pytest.mark.parametrize("by", ["a mark", "a halt", "a note", "the run held"])
@pytest.mark.parametrize("when", ["put there", "taken out", "never"])
def test_a_book_that_changes_more_as_the_record_is_written_is_stopped(path, journal, held, by, when):
    """Review 8283595865: what a trigger changed of another run with it was taken for this entry's own writing."""
    journal_of(path, journal)
    number = ["a mark", "a halt", "a note", "the run held"].index(by)
    book, record, accounts, at = settled(path)
    (own, children, _), = record.account.left
    for sql in (t0_entry._HALT, t0_entry._ODD, "CREATE TABLE hits (n INTEGER)", "INSERT INTO hits VALUES (0)"):
        book._db.execute(sql)
    for table in STOPS[:number]:
        book._db.execute(f"CREATE TRIGGER no_{table} BEFORE INSERT ON {table} BEGIN SELECT RAISE(IGNORE); END")
    if when != "never":
        table, name = [("unconfirmed", "trial_id"), ("halt", "reason"), ("anomaly", "run_id"), ("tail", "run_id")][number]
        row, act = ("NEW", "INSERT") if when == "put there" else ("OLD", "DELETE")
        on = f"{act} ON {table} WHEN {row}.{name} LIKE '%charge_open%'" if number < 3 else f"UPDATE OF held ON tail WHEN NEW.held = {1 if when == 'put there' else 2}"
        book._db.execute(f"CREATE TRIGGER more AFTER {on} BEGIN UPDATE hits SET n = n + 1; END")
    found = charge_after(book, "run-1", at(0.25), accounts=accounts if held else None)
    assert (rows_of(path, "hits") == [(0,)]) == (when == "never")
    if held:
        assert (accounts.wrong is None) == (when == "never")
        accounts.end()
    book.close()
    assert found is not None and found[0] == 250 and rows_of(path, "tail")[0][1] == record.outside_ms + 250
    if when == "never":
        put(path, *(f"DROP TRIGGER no_{table}" for table in STOPS[:number]))
        assert enter(path, (9.0, 9.0), "run-9", "mtt")[1] == 1
    else:
        nobody_begins(path, ((own, children), (own + 0.25, children), (9.0, 9.0)))


SEVEN_LESS = "UPDATE tail SET ms = ms - 7 WHERE run_id = 'run-1';"


def two_runs(path, journal):
    """A book with two settled runs: 125 ms of the first's, and the second's reading left at (1, 1.625)."""
    the_second_of_two(path, journal)
    return TrialBook(path)


def the_second_of_two(path, journal):
    """`two_runs`, and the record of the second."""
    journal_of(path, journal)
    left_at(path, 1.0, 1.0)
    book = TrialBook(path)
    assert charge_after(book, "run-1", lambda: (1.0, 1.125)) == (125, False)
    book.close()
    record, _ = enter(path, (1.0, 1.125), "run-2")
    assert [row[:2] for row in rows_of(path, "tail")] == [("run-1", 125), ("run-2", 0)] and rows_of(path, "handover")[-1][1:3] == (1.0, 1.625)
    return record


@JOURNALS
@pytest.mark.parametrize("stray", [True, False])
def test_a_book_stopped_by_its_highest_alone_is_not_opened_by_the_next_charge(path, journal, stray):
    """Where the book takes no note, halt or hold, what was changed along with a charge is said by the highest as it was, below what the run has
    left - and the next charge raised it again, and nothing said so any more."""
    book = two_runs(path, journal)
    put(path, t0_entry._HALT, t0_entry._ODD, *(NOT_TAKEN[n] for n in (1, 3, 4)))
    if stray:
        put(path, f"CREATE TRIGGER zz AFTER UPDATE ON handover BEGIN {SEVEN_LESS} END")
    assert charge_after(book, "run-2", lambda: (1.0, 1.75)) == (125, stray)
    if stray:
        put(path, "DROP TRIGGER zz")
    for children in (1.875, 2.0):
        assert charge_after(book, "run-2", lambda now=(1.0, children): now) == (125, stray)
    book.close()
    assert rows_of(path, "tail")[1][1] == 375 and rows_of(path, "highest") == [(1, 1.0, 1.625 if stray else 2.0)]
    for kind in ("mtt", "cash"):
        copied(path, path + kind)
        put(path + kind, *(f"DROP TRIGGER {NOT_TAKEN[n].split()[2]}" for n in (1, 3, 4)))  # (they keep the next from being held, too)
        assert enter(path + kind, (1.0, 2.125), "run-9", kind)[1] == int(not stray)


@JOURNALS
@pytest.mark.parametrize("what", ["a note that is none", "a mark put in", "a mark taken out"])
def test_what_is_changed_with_a_note_or_a_mark_is_taken_back_with_it(path, journal, what):
    """One that did not come to be there, or that came with 7 ms less of another run's, leaves the book as it was and is not said to be there."""
    book, mark = two_runs(path, journal), "held"
    if what == "a mark taken out":
        assert t0_entry.hold_open(book, mark)
    put(path, t0_entry._ODD, {"a note that is none": f"CREATE TRIGGER zz BEFORE INSERT ON anomaly BEGIN {SEVEN_LESS} SELECT RAISE(IGNORE); END",
                              "a mark put in": f"CREATE TRIGGER zz AFTER INSERT ON unconfirmed BEGIN {SEVEN_LESS} END",
                              "a mark taken out": f"CREATE TRIGGER zz AFTER DELETE ON unconfirmed BEGIN {SEVEN_LESS} END"}[what])
    was = base_of(book)
    assert (note_back(book, "run-2", (1.0, 1.625)) if what == "a note that is none" else (t0_entry.let_go if "out" in what else t0_entry.hold_open)(book, mark)) is False
    assert base_of(book) == was and rows_of(path, "anomaly") == [] and book.unconfirmed() == [mark] * ("out" in what) and not book._db.in_transaction
    book.close()


def once(one, name, when=lambda *args: True):
    """`one`'s own `name` broken off the first time it is asked so."""
    real, asked = getattr(one, name), []

    def first(*args):
        if when(*args) and not asked:
            asked.append(1)
            raise Broken
        return real(*args)
    setattr(one, name, first)


@JOURNALS
@pytest.mark.parametrize("shown, said", [((5.25, 2.625), [5.25, 2.625]), ((5.25, NAN), [5.25, 2.5])])
def test_a_refused_charge_broken_off_as_it_is_to_be_said_is_said(path, journal, shown, said):
    journal_of(path, journal)
    book, _, accounts, _ = settled(path)
    put(path, "CREATE TRIGGER nocost BEFORE UPDATE OF ms ON tail WHEN NEW.ms > OLD.ms BEGIN SELECT RAISE(ABORT, 'no'); END")
    once(accounts, "showed")
    with pytest.raises(Broken):
        charge_after(book, "run-1", lambda: shown, accounts=accounts, whole=True)
    accounts.end()
    book.close()
    assert [json.loads(one)[-1] for one, in rows_of(path, "unconfirmed")] == [said] and rows_of(path, "tail")[0][1] == 0


@JOURNALS
def test_a_last_reading_that_is_booked_and_then_broken_off_is_not_said_as_charged_to_nobody_too(path, journal):
    journal_of(path, journal)
    book, _, accounts, _ = settled(path)
    assert charge_after(book, "run-1", lambda: (5.0, 2.5), accounts=accounts, whole=True) == (0, False) and accounts.last() is None
    assert accounts.past(lambda: (5.25, 2.625), lambda: False) is False
    once(accounts, "opened", lambda before, opened: before is None and opened is None)
    with pytest.raises(Broken):
        accounts.booked()
    accounts.end()
    book.close()
    assert rows_of(path, "tail")[0][1] == 375 and stops_of(path) == [] and rows_of(path, "handover")[0][1:3] == (5.25, 2.625)


@JOURNALS
@pytest.mark.parametrize("now, said", [((6.0, NAN), [6.0, 2.5]), ((NAN, 6.0), [5.0, 6.0]), ((6.0, 6.0), [6.0, 6.0]), ((6.0, 1e300), [6.0, 2.5]), ((NAN, None), None)])
def test_each_count_is_said_for_itself_of_a_run_that_was_taken_over_too(path, journal, now, said):
    journal_of(path, journal)
    book, _, accounts, _ = settled(path)
    accounts.entered()
    run(plan(path, run_id="run-2"), book, Sim(hand(0.5)), name="b", meter=lambda: (5.0, 2.5))
    accounts.doubt(0, "account_differs")
    charge_after(book, "run-1", lambda: now, accounts=accounts)
    accounts.end()
    book.close()
    found = [json.loads(one) for one, in rows_of(path, "unconfirmed")]
    assert [one[-1] for one in found if one[0] == "account_differs"] == [said], found


class Failing(sqlite3.Connection):
    """A connection whose statement number `at` fails - that one alone, or every reading after it too. All of them share the count."""

    at, seen, hit, lasting = None, 0, False, False

    def execute(self, sql, *given):
        cls = Failing
        if cls.at is not None:
            cls.seen += 1
            if cls.seen == cls.at or cls.lasting and cls.seen > cls.at and sql.lstrip()[:6].upper() in ("SELECT", "PRAGMA"):
                cls.hit = True
                raise sqlite3.OperationalError("disk I/O error")
        return super().execute(sql, *given)


@pytest.fixture
def failing(monkeypatch):
    """`failing(do, lasting)`: what `do(number)` comes to with each statement failing in its turn, until there is none left to fail."""
    connect = sqlite3.connect

    def each(do, lasting=False, most=400):
        monkeypatch.setattr(sqlite3, "connect", lambda *args, **more: connect(*args, **{"factory": Failing, **more}))
        for number in range(1, most):
            def asked(what, *args, number=number):
                """`what`, with that statement failing in it and in nothing else."""
                Failing.at, Failing.seen, Failing.lasting = number, 0, lasting
                try:
                    return what(*args)
                except (sqlite3.Error, _KeptAlone):  # (the latter: the book is not opened at all)
                    return None
                finally:
                    Failing.at = None
            Failing.hit = False
            do(number, asked)
            if not Failing.hit:
                return number - 1
        raise AssertionError("there is no end to it")
    yield each
    Failing.at = None


def stopped_by_the_highest_alone(path, journal):
    """A book whose first run was changed along with a charge to the second, and that says so by nothing but the highest it kept; what
    kept it from saying so is gone."""
    book = two_runs(path, journal)
    names = [NOT_TAKEN[n].split()[2] for n in (1, 3, 4)]
    put(path, t0_entry._HALT, t0_entry._ODD, *(NOT_TAKEN[n] for n in (1, 3, 4)), f"CREATE TRIGGER zz AFTER UPDATE ON handover BEGIN {SEVEN_LESS} END")
    assert charge_after(book, "run-2", lambda: (1.0, 1.75)) == (125, True)
    book.close()
    put(path, *(f"DROP TRIGGER {name}" for name in (*names, "zz")))
    assert stops_of(path) == [] and rows_of(path, "highest") == [(1, 1.0, 1.625)] and [row[1] for row in rows_of(path, "tail")] == [118, 125]


def unread(book, table, column):
    """The next reading of that column by this book's connection is denied, once."""
    left = [1]
    book._db.set_authorizer(lambda action, one, other, *_: sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_READ and (one, other) == (table, column) and left and left.pop()
                            else sqlite3.SQLITE_OK)


@JOURNALS
@pytest.mark.parametrize("more", [(0.0, 0.0), (0.0, 0.125), (0.125, 0.0), (0.125, 0.125)])
@pytest.mark.parametrize("fails", ["handover", "highest", None])
def test_what_cannot_be_read_as_a_charge_is_made_takes_nothing_from_what_stops_the_book(path, journal, more, fails):
    """Review 8289946553: a reading left that could not be read was taken for none, and the highest, all that stopped the book, was raised. What is
    known is charged, and the book stays stopped for everybody."""
    stopped_by_the_highest_alone(path, journal)
    book = TrialBook(path)

    def meter():
        if fails:
            unread(book, fails, "run_id" if fails == "handover" else "own")
        return 1.0 + more[0], 1.75 + more[1]

    found = charge_after(book, "run-2", meter)
    book._db.set_authorizer(None)
    book.close()
    gained = round(1000 * sum(more))
    assert found == (gained, True) and [row[1] for row in rows_of(path, "tail")] == [118, 125 + gained] and rows_of(path, "highest") == [(1, 1.0, 1.625)]
    assert rows_of(path, "anomaly") != []
    nobody_begins(path, [(1.0, 1.75), (1.0 + more[0], 1.75 + more[1]), (1.0, 2.125), (9.0, 9.0)])


@JOURNALS
@pytest.mark.parametrize("kept", [True, False])
def test_a_book_in_which_no_highest_was_kept_is_charged_as_before(path, journal, kept):
    """The control: an empty table, or none, is known to say nothing, and is no fault."""
    book = two_runs(path, journal)
    put(path, "DELETE FROM highest" if kept else "DROP TABLE highest")
    assert charge_after(book, "run-2", lambda: (1.0, 1.75)) == (125, False) and stops_of(path) == [] and rows_of(path, "highest") == [(1, 1.0, 1.75)]
    book.close()
    assert enter(path, (1.0, 2.125), "run-9", "mtt")[1] == 1


@JOURNALS
@pytest.mark.parametrize("lasting", [False, True])
@pytest.mark.parametrize("by", ["the highest", "a note", "a mark", "a halt", "the run held"])
@pytest.mark.parametrize("what", ["a charge", "a charge of nothing", "an entry"])
def test_a_book_that_is_stopped_stays_so_whichever_statement_fails(path, journal, failing, by, lasting, what):
    """Each statement of a charge, and of an entry, in its turn: once, and with every reading after it."""
    if by == "the highest":
        stopped_by_the_highest_alone(path, journal)
    else:
        book = two_runs(path, journal)
        assert charge_after(book, "run-2", lambda: (1.0, 1.75)) == (125, False)
        if by == "a note":
            assert note_back(book, "run-2", (1.0, 1.75))
        elif by == "a mark":
            assert t0_entry.hold_open(book, "held")
        else:
            put(path, *((t0_entry._HALT, "INSERT INTO halt VALUES ('run-2', 'x')") if by == "a halt" else ("UPDATE tail SET held = 1 WHERE run_id = 'run-2'",)))
        book.close()

    def tried(number, asked):
        one = f"{path}.{number}"
        copied(path, one)
        if what == "an entry":
            found = asked(enter, one, (1.0, 2.125), "run-9", "mtt")
            assert found is None or found[1] == 0, number
        else:
            book = TrialBook(one)
            asked(charge_after, book, "run-2", lambda: (1.0, 1.75 + 0.125 * (what == "a charge")))
            book.close()
        assert enter(one, (1.0, 2.125), "run-8", "mtt")[1] == 0, number
        assert rows_of(one, "tail")[0][1] == rows_of(path, "tail")[0][1]

    assert failing(tried, lasting) > 20


class Afterwards(Broken):
    """Broken off as the statement came back: it is done."""


class CutOff(sqlite3.Connection):
    """A connection on which the statements numbered in `at` come to nothing, each by what is raised there, once - or are done, and then broken
    off (`Afterwards`). All of them share the count."""

    at, seen, hit = {}, 0, 0

    def execute(self, sql, *given):
        if CutOff.at:
            CutOff.seen += 1
            if CutOff.seen in CutOff.at:
                CutOff.hit += 1
                if type(CutOff.at[CutOff.seen]) is Afterwards:
                    super().execute(sql, *given)
                raise CutOff.at[CutOff.seen]
        return super().execute(sql, *given)


@pytest.fixture
def cut(monkeypatch):
    """`cut(do, *kinds)`: `do(number, asked)` with each statement in its turn broken off, or failing, as the first of `kinds`, and those
    after it, one by one, as the others."""
    connect = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", lambda *args, **more: connect(*args, **{"factory": CutOff, **more}))

    def each(do, *kinds, apart=1, most=400):
        for number in range(1, most):
            def asked(what, *args, number=number, **more):
                CutOff.seen = CutOff.seen if CutOff.at else 0
                CutOff.at = {number + n * apart: kind for n, kind in enumerate(kinds)}
                try:
                    return what(*args, **more)
                except (sqlite3.Error, Broken):
                    return None
            CutOff.at, CutOff.hit = {}, 0
            try:
                do(number, asked)
            finally:
                CutOff.at = {}
            if not CutOff.hit:
                return number - 1
        raise AssertionError("there is no end to it")
    yield each
    CutOff.at = {}


FAILED = sqlite3.OperationalError("disk I/O error")
KINDS = [(Broken(),), (Afterwards(),), (FAILED,), (Broken(), Broken()), (Afterwards(), FAILED), (Broken(), FAILED), (FAILED, Broken()), (FAILED, FAILED)]


def told_as(what):
    return "-".join({Broken: "cut", Afterwards: "done and cut"}.get(type(one), "failed") for one in what) if type(what) is tuple else str(what)


def told(path, count):
    """Whether what was shown is in a charge, or in what the book says of itself."""
    return any(row[2] == count for row in rows_of(path, "handover")) or any(
        str(count) in str(row) for table in ("unconfirmed", "anomaly", "halt") if table in tables_of(path) for row in rows_of(path, table))


@JOURNALS
@pytest.mark.parametrize("kinds", [(Broken(),), (Afterwards(),), (FAILED,)], ids=["cut", "done and cut", "failed"])
def test_a_change_that_was_found_stops_the_book_wherever_the_writing_of_that_is_broken_off(path, journal, cut, kinds):
    """The mark was written and not committed; the same connection found it there as the entry ended, and closing took it away. Or the one try there
    was to begin failed."""
    first = path + ".0"
    record, looks = the_second_of_two(first, journal), []

    def tried(number, asked):
        one = f"{path}.{number}"
        copied(first, one)
        book = TrialBook(one)
        accounts = kept(Accounts(book, one), record)
        put(one, SEVEN_LESS)
        asked(accounts.last)
        asked(accounts.end)
        CutOff.at = {}
        assert not book._db.in_transaction, number
        book.close()
        if accounts.wrong is None:
            looks.append(number)  # (broken off before it was found: nobody knows of it)
            return
        assert rows_of(one, "tail")[0][1] == 118
        nobody_begins(one, [(1.0, 2.25), (9.0, 9.0)])

    assert cut(tried, *kinds) > len(looks) + 5 and looks == list(range(1, len(looks) + 1)) and (not looks or isinstance(kinds[0], Broken))


@JOURNALS
@pytest.mark.parametrize("kinds", KINDS, ids=told_as)
def test_a_meter_that_went_back_is_noted_wherever_the_note_is_broken_off(path, journal, cut, kinds):
    first = path + ".0"
    two_runs(first, journal).close()

    def tried(number, asked):
        one = f"{path}.{number}"
        copied(first, one)
        book = TrialBook(one)
        found = asked(note_back, book, "run-2", (1.0, 1.75))
        CutOff.at = {}
        assert not book._db.in_transaction, number
        book.close()
        if found is None and len(kinds) == 1 or found:
            assert [row[2:] for row in rows_of(one, "anomaly")] == [(1.0, 1.75)], number

    assert cut(tried, *kinds) >= 7


@JOURNALS
@pytest.mark.parametrize("held_to", [True, False])
@pytest.mark.parametrize("kinds, apart", [(kinds, apart) for kinds in KINDS for apart in range(1, 9) if len(kinds) > 1 or apart == 1], ids=told_as)
def test_what_the_meter_showed_is_charged_or_said_whatever_two_things_go_wrong(path, journal, cut, kinds, held_to, apart):
    """Of a charge: what was shown was in no charge and nowhere said, though the book took what was written the next moment."""
    first, children = path + ".0", 1.875
    record = the_second_of_two(first, journal)

    def tried(number, asked):
        one, shown = f"{path}.{number}", []
        copied(first, one)
        book = TrialBook(one)
        accounts = kept(Accounts(book, one), record) if held_to else None
        asked(charge_after, book, "run-2", lambda: shown.append(1) or (1.0, children), accounts=accounts)
        if held_to:
            asked(accounts.end)
        CutOff.at = {}
        assert not book._db.in_transaction, number
        book.close()
        if shown:
            assert told(one, children), number
            assert rows_of(one, "handover")[-1][2] == children or stops_of(one), number

    assert cut(tried, *kinds, apart=apart) > 20


@JOURNALS
@pytest.mark.parametrize("error", [Broken(), Afterwards(), None], ids=["cut", "done and cut", "not at all"])
def test_a_count_that_went_back_and_up_again_is_in_the_book_when_that_is_closed(path, journal, error, cut):
    """Review 8292611662: what was used is charged, once, and the note of the step back is there, or the entry that saw it is the last to know."""
    from training.t0_timing import _OrderedCounts

    journal_of(path, journal)
    book, _, accounts, _ = settled(path)
    counts, shown = _OrderedCounts(), [(5.0, 2.5)]
    meter = counts.of(lambda: shown[-1])
    counts.keep(book, "run-1", "cash:a", meter, False, accounts)
    shown.append((4.875, 2.5))
    meter()
    shown.append((5.125, 2.5))
    assert charge_after(book, "run-1", meter, accounts=accounts) == (125, False)
    real = t0_entry._noted

    def noted(db, *given):
        if error is not None and not CutOff.at:
            CutOff.seen, CutOff.at = 0, {}
            done = real(db, *given)
            CutOff.at = {2: error}  # the look whether there is one, and then the commit
            return done
        return real(db, *given)

    t0_entry._noted = noted
    try:
        with pytest.raises(Broken) if error is not None else contextlib.nullcontext():
            counts.note(book, "run-1", "cash:a")
    finally:
        t0_entry._noted = real
    assert error is None or CutOff.hit
    CutOff.at = {}
    accounts.end()
    assert not book._db.in_transaction
    book.close()
    assert rows_of(path, "tail")[0][1] == 125 and [row[2:] for row in rows_of(path, "anomaly")] == [(5.125, 2.5)]
    nobody_begins(path, [(5.125, 2.5), (9.0, 9.0)])


@JOURNALS
@pytest.mark.parametrize("moved", [True, False])
def test_a_last_reading_broken_off_before_anything_was_shown_lets_go_of_the_book_only_as_it_was(path, journal, moved):
    """What says that a reading is taken is taken out again when the meter was broken off: not where somebody wrote to the book meanwhile, for
    nobody has looked at it then (review 8295017023)."""
    journal_of(path, journal)
    book, _, accounts, _ = settled(path)
    assert accounts.amiss() is None  # (looked at whole, as an entry's are from its first registration on)

    def meter():
        if moved:
            with sqlite3.connect(path) as other:
                other.execute("UPDATE tail SET ms = ms + 7")
            other.close()
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        accounts.past(meter, lambda: False)
    assert (accounts.wrong is not None, len(book.unconfirmed())) == ((True, 1) if moved else (False, 0))
    book.close()
    assert enter(path, (9.0, 9.0), "run-9", kind="mtt")[1] == (0 if moved else 1)
