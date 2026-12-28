"""CASH-04A: the shares told from a made-up book and made-up records. Nothing is started.

Issue #1, comment 8153211340.
"""

import json
from dataclasses import replace

import pytest

from training.ledger_audit import ON_RECORD, Earlier, audit, entry_error
from training.t0_entry import _RUN, _TAIL, SHARES, Plan
from training.trial_guard import Budget, TrialBook

SHA, OTHER = "a" * 40, "b" * 40
SPEED, CASH, MTT = (SHARES[kind] * 1000 for kind in ("speed", "cash", "mtt"))


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "t0.db")


def booked(book, trial_id, cpu_ms, state="stopped", code="cpu_limit", tail=0, run="cleared", held=0, task="t", version=SHA,
           depends_on=(), inputs=()):
    """A run with its trial, written straight into the book as the entry leaves one."""
    book._db.execute(_RUN)
    book._db.execute(_TAIL)
    run_id = "run-" + trial_id
    book._db.execute("INSERT INTO tail VALUES (?, ?, 0, ?)", (run_id, tail, held))
    book._db.execute("INSERT INTO trial VALUES (?, ?, ?, 1800, 1000, 0, ?)", (trial_id, state, code, cpu_ms))
    book._db.execute("INSERT INTO run VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?, ?)",
                     (run_id, task, version, trial_id.split(":")[0], json.dumps(list(depends_on)), json.dumps(list(inputs)),
                      trial_id, run, json.dumps([state, code, 0, cpu_ms, 0])))
    return run_id


class Label:
    def __init__(self, plan):
        self.task, self.version, self.run_id = plan.task, plan.version, plan.run_id


def asked(path, kind="speed", run_id="run-new", seconds=60):
    plan = Plan(kind, "t", SHA, run_id, path, enabled=True)
    return plan, Budget(seconds, 10), Label(plan)


def test_an_empty_book_and_no_records_leave_every_share_whole(path):
    book = TrialBook(path)
    found = audit(book)
    book.close()
    assert found.stops == () and found.left_ms == {"speed": SPEED, "cash": CASH, "mtt": MTT}
    assert (SPEED, CASH, MTT) == (7_200_000, 43_200_000, 36_000_000) and SPEED + CASH + MTT == 24 * 3600 * 1000


def test_a_second_of_speed_and_half_a_second_that_failed_leave_7198500(path):
    """The whole made-up book of the plan: a speed run of one second, and one that failed after half a second."""
    book = TrialBook(path)
    booked(book, "speed:a", 1000, state="completed", code="done")
    booked(book, "speed:b", 400, state="failed", code="step_failed", tail=100)  # 400 in its trial, 100 after it
    found = audit(book)
    plan, budget, label = asked(path)
    code = entry_error(plan, book, "c", budget, label)
    book.close()
    assert found.stops == () and found.used_ms == {"speed": 1500, "cash": 0, "mtt": 0}
    assert found.left_ms == {"speed": 7_198_500, "cash": CASH, "mtt": MTT} and code is None


def test_the_same_from_records_alone_and_a_record_given_twice_is_counted_once(path):
    ok = Earlier("speed", "t", SHA, "run-1", 1000, True)
    failed = Earlier("speed", "t", SHA, "run-2", 500, True, failed=True)
    book = TrialBook(path)
    found = audit(book, [ok, failed, ok, replace(failed)])
    book.close()
    assert found.stops == () and found.left_ms["speed"] == 7_198_500 and found.left_ms["cash"] == CASH


def test_a_record_of_a_run_that_is_in_the_book_adds_nothing_and_must_say_what_the_book_says(path):
    book = TrialBook(path)
    run_id = booked(book, "speed:a", 1000, depends_on=(OTHER,), inputs=("seed-60",))
    same = Earlier("speed", "t", SHA, run_id, 1000, True, depends_on=(OTHER,), inputs=("seed-60",))
    assert audit(book, [same]).left_ms["speed"] == SPEED - 1000
    for change in ({"task": "u"}, {"version": OTHER}, {"kind": "cash"}, {"depends_on": ()}, {"inputs": ("seed-61",)}):
        found = audit(book, [replace(same, **change)])
        assert found.stops == (("history_conflict", run_id),) and set(found.left_ms.values()) == {None}, change
    book.close()


def test_two_records_of_one_run_that_differ_stop_the_book(path):
    book = TrialBook(path)
    one = Earlier("speed", "t", SHA, "run-1", 1000, True)
    found = audit(book, [one, replace(one, cpu_ms=900)])
    plan, budget, label = asked(path)
    code = entry_error(plan, book, "c", budget, label, [one, replace(one, cpu_ms=900)])
    book.close()
    assert found.stops == (("history_conflict", "run-1"),) and set(found.left_ms.values()) == {None}
    assert code == "halted:history_conflict"


def test_the_shares_do_not_lend_to_each_other(path):
    book = TrialBook(path)
    booked(book, "speed:a", SPEED - 59_000)  # 59 seconds of speed left
    booked(book, "cash:a", 1000)
    found = audit(book)
    assert found.left_ms == {"speed": 59_000, "cash": CASH - 1000, "mtt": MTT}
    plan, budget, label = asked(path)
    assert entry_error(plan, book, "c", budget, label) == "share_exhausted"  # a minute asked of 59 seconds
    plan, budget, label = asked(path, seconds=59)
    assert entry_error(plan, book, "c", budget, label) is None
    plan, budget, label = asked(path, kind="mtt")
    assert entry_error(plan, book, "m", budget, label) is None
    book.close()


@pytest.mark.parametrize("how", ["pending", "ended and held", "ended, no tail", "a note", "a trial of no run"])
def test_a_run_left_or_a_use_never_confirmed_stops_every_kind(path, how):
    book = TrialBook(path)
    booked(book, "cash:a", 1000)
    if how == "pending":
        book._db.execute("INSERT INTO run VALUES ('run-x', 't', ?, 'cash', 0, '[]', '[]', 'cash:x', 'pending', '')", (SHA,))
    elif how == "ended and held":
        booked(book, "cash:b", 500, run="ended", held=1)
    elif how == "ended, no tail":
        booked(book, "cash:b", 500, run="ended")
        book._db.execute("DELETE FROM tail WHERE run_id = 'run-cash:b'")
    elif how == "a note":
        book._db.execute("CREATE TABLE anomaly (seq INTEGER PRIMARY KEY, run_id TEXT, own REAL, children REAL)")
        book._db.execute("INSERT INTO anomaly (run_id, own, children) VALUES ('run-cash:a', 2.0, 1.0)")
    else:
        book._db.execute("INSERT INTO trial VALUES ('cash:z', 'stopped', 'cpu_limit', 1800, 1000, 0, 5)")
    found = audit(book)
    assert found.stops != () and set(found.left_ms.values()) == {None}
    for kind in SHARES:
        plan, budget, label = asked(path, kind=kind)
        assert entry_error(plan, book, "n", budget, label).startswith("halted:")
    book.close()


def test_a_use_that_is_only_partly_known_leaves_its_share_s_balance_unknown(path):
    """Comment 8129000724: 64.82 seconds of one process's own time; the children's, the whole script's, never read."""
    book = TrialBook(path)
    found = audit(book, ON_RECORD)
    assert found.stops == () and found.used_ms["speed"] == 64_820 and found.unknown["speed"] == ("scratch-2026-12-27T18:52Z",)
    assert found.left_ms == {"speed": None, "cash": CASH, "mtt": MTT}
    plan, budget, label = asked(path)
    assert entry_error(plan, book, "c", budget, label, ON_RECORD) == "balance_unknown"  # no speed run on this record
    plan, budget, label = asked(path, kind="cash")
    assert entry_error(plan, book, "c", budget, label, ON_RECORD) is None
    # An empty book in its place does not make it known, and neither does naming the run again.
    plan, budget, label = asked(path, run_id="scratch-2026-12-27T18:52Z", kind="cash")
    assert entry_error(plan, book, "c", budget, label, ON_RECORD) == "run_on_record"
    book.close()


@pytest.mark.parametrize("bad", [None, "x", Earlier("gift", "t", SHA, "r", 1, True), Earlier("speed", "t", "abc", "r", 1, True),
                                 Earlier("speed", "t", SHA, "r", -1, True), Earlier("speed", "t", SHA, "r", 1.5, True),
                                 Earlier("speed", "t", SHA, "", 1, True), Earlier("speed", "t", SHA, "r", 1, "yes"),
                                 Earlier("speed", "t", SHA, "r", 1, True, depends_on=("abc",))])
def test_a_record_that_is_none_stops_the_book(path, bad):
    book = TrialBook(path)
    found = audit(book, [bad])
    plan, budget, label = asked(path, kind="cash")
    assert found.stops == (("bad_history", ""),) and entry_error(plan, book, "c", budget, label, [bad]) == "halted:bad_history"
    book.close()


def test_the_plan_s_own_check_comes_first_and_nothing_is_written(path):
    book = TrialBook(path)
    booked(book, "speed:a", 1000)
    before = book._db.execute("SELECT * FROM run").fetchall(), book.trials()
    plan, budget, label = asked(path)
    assert entry_error(replace(plan, enabled=False), book, "c", budget, label) == "disabled"
    assert entry_error(replace(plan, version="abc"), book, "c", budget, label) == "bad_plan"
    assert entry_error(plan, book, "c", budget, Label(replace(plan, run_id="other"))) == "version_mismatch"
    assert (book._db.execute("SELECT * FROM run").fetchall(), book.trials()) == before
    book.close()
