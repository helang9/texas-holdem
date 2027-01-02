"""CASH-04A: the shares told from a made-up book and made-up records. Nothing is started.

Issue #1, comment 8153211340.
"""

import json
from dataclasses import replace

import pytest

from training.ledger_audit import ON_RECORD, Earlier, audit, entry_error
from training.t0_entry import _RUN, _TAIL, SHARES, Plan
from training.trial_guard import Budget, TrialBook

pytestmark = pytest.mark.usefixtures("stand_in_calls")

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
    found = audit(book, ())
    book.close()
    assert found.stops == () and found.left_ms == {"speed": SPEED, "cash": CASH, "mtt": MTT}
    assert (SPEED, CASH, MTT) == (7_200_000, 43_200_000, 36_000_000) and SPEED + CASH + MTT == 24 * 3600 * 1000


def test_a_second_of_speed_and_half_a_second_that_failed_leave_7198500(path):
    """The whole made-up book of the plan: a speed run of one second, and one that failed after half a second."""
    book = TrialBook(path)
    booked(book, "speed:a", 1000, state="completed", code="done")
    booked(book, "speed:b", 400, state="failed", code="step_failed", tail=100)  # 400 in its trial, 100 after it
    found = audit(book, ())
    plan, budget, label = asked(path)
    code = entry_error(plan, book, "c", budget, label, ())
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
    found = audit(book, ())
    assert found.left_ms == {"speed": 59_000, "cash": CASH - 1000, "mtt": MTT}
    plan, budget, label = asked(path)
    assert entry_error(plan, book, "c", budget, label, ()) == "share_exhausted"  # a minute asked of 59 seconds
    plan, budget, label = asked(path, seconds=59)
    assert entry_error(plan, book, "c", budget, label, ()) is None
    plan, budget, label = asked(path, kind="mtt")
    assert entry_error(plan, book, "m", budget, label, ()) is None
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
    found = audit(book, ())
    assert found.stops != () and set(found.left_ms.values()) == {None}
    for kind in SHARES:
        plan, budget, label = asked(path, kind=kind)
        assert entry_error(plan, book, "n", budget, label, ()).startswith("halted:")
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
    assert entry_error(replace(plan, enabled=False), book, "c", budget, label, ()) == "disabled"
    assert entry_error(replace(plan, version="abc"), book, "c", budget, label, ()) == "bad_plan"
    assert entry_error(plan, book, "c", budget, Label(replace(plan, run_id="other")), ()) == "version_mismatch"
    assert (book._db.execute("SELECT * FROM run").fetchall(), book.trials()) == before
    book.close()


# --- review 8153667372 -------------------------------------------------------------------------------------------------


def nearly_spent(book):
    """Speed: one run of 900 ms and 100 after it, and four more that leave two seconds."""
    run_id = booked(book, "speed:a", 900, state="completed", code="done", tail=100)
    for name in "bcde":
        booked(book, f"speed:{name}", 1_799_250)
    return run_id


@pytest.mark.parametrize("journal", ["delete", "wal"])
def test_a_record_of_a_run_in_the_book_is_held_to_the_book_s_whole_sum_and_to_how_it_ended(path, journal):
    """P1: a complete record of the book's run for 1001 ms where the book has 900 and 100: two seconds left were
    still reported, and two seconds granted; and the same run recorded as failed was no conflict."""
    book = TrialBook(path)
    book._db.execute(f"PRAGMA journal_mode = {journal}")
    run_id = nearly_spent(book)
    same = Earlier("speed", "t", SHA, run_id, 1000, True)
    plan, budget, label = asked(path, seconds=2)
    found = audit(book, [same])
    assert found.stops == () and found.left_ms["speed"] == 2000 and entry_error(plan, book, "n", budget, label, [same]) is None
    more = replace(same, cpu_ms=1001)
    found = audit(book, [more])
    assert found.stops == (("history_conflict", run_id),) and found.used_ms["speed"] == SPEED - 1999 and found.left_ms["speed"] is None
    assert entry_error(plan, book, "n", budget, label, [more]) == "halted:history_conflict"
    for other in (replace(same, cpu_ms=999), replace(same, failed=True)):
        found = audit(book, [other])
        assert found.stops == (("history_conflict", run_id),) and found.used_ms["speed"] == SPEED - 2000, other
    partly = replace(same, cpu_ms=500, complete=False)  # part of it, under the book's name: not known for that
    found = audit(book, [partly])
    assert found.stops == () and found.left_ms["speed"] is None and found.unknown["speed"] == (run_id,)
    assert entry_error(plan, book, "n", budget, label, [partly]) == "balance_unknown"
    book.close()


def test_a_run_in_the_book_that_bears_the_leads_of_the_record_is_not_the_record_s_run(path):
    """P1: a run of 1 ms booked under the label and the commit of the 64.82 seconds: 1 ms used, 7199999 left."""
    book = TrialBook(path)
    one = ON_RECORD[0]
    book._db.execute(_RUN)
    book._db.execute(_TAIL)
    book._db.execute("INSERT INTO tail VALUES (?, 0, 0, 0)", (one.run_id,))
    book._db.execute("INSERT INTO trial VALUES ('speed:a', 'completed', 'done', 1800, 1000, 0, 1)")
    book._db.execute("INSERT INTO run VALUES (?, ?, ?, 'speed', 0, '[]', '[]', 'speed:a', 'cleared', ?)",
                     (one.run_id, one.task, one.version, json.dumps(["completed", "done", 0, 1, 0])))
    found = audit(book, ON_RECORD)
    plan, budget, label = asked(path)
    code = entry_error(plan, book, "n", budget, label, ON_RECORD)
    book.close()
    assert found.used_ms["speed"] == 64_821 and found.left_ms["speed"] is None and code == "balance_unknown"


@pytest.mark.parametrize("held", [list, tuple, iter, lambda records: (one for one in records)], ids=["list", "tuple", "iterator", "generator"])
def test_the_records_are_read_once_whatever_holds_them(path, held):
    """P1: the same record in an iterator: used up by the sums, and the name was free."""
    book = TrialBook(path)
    one = Earlier("speed", "t", SHA, "run-1", 1000, True)
    plan, budget, label = asked(path, run_id="run-1")
    assert entry_error(plan, book, "n", budget, label, held([one])) == "run_on_record"
    plan, budget, label = asked(path, run_id="run-1", kind="cash")
    assert entry_error(plan, book, "n", budget, label, held([one])) == "run_on_record"  # another kind: the same name
    plan, budget, label = asked(path, run_id="run-2")
    assert entry_error(plan, book, "n", budget, label, held([one])) is None
    book.close()


def test_a_run_or_a_trial_already_in_the_book_is_not_free(path):
    book = TrialBook(path)
    run_id = booked(book, "speed:a", 1000)
    for kind in ("speed", "cash"):
        plan, budget, label = asked(path, run_id=run_id, kind=kind)
        assert entry_error(plan, book, "n", budget, label, ()) == "run_on_record"
    plan, budget, label = asked(path, run_id="run-new")
    assert entry_error(plan, book, "a", budget, label, ()) == "trial_on_record"  # `speed:a` again, under a new run
    assert entry_error(plan, book, "b", budget, label, ()) is None
    book.close()
    book = TrialBook(path)  # opened again: the same
    assert entry_error(plan, book, "a", budget, label, ()) == "trial_on_record"
    book.close()


@pytest.mark.parametrize("left", ["once", "halt", "held tail", "handover", "open trial", "inputs", "depends_on", "unconfirmed"])
def test_what_is_left_in_a_book_stops_it_with_or_without_runs(path, left):
    """P1: a new book with one mark, one halt, one held account or one reading left and no run: no stop, and
    speed and cash both passed."""
    from training.t0_entry import _ODD, _OVER, _TOP

    book = TrialBook(path)
    for table in (_RUN, _TAIL, _OVER, _ODD, _TOP):
        book._db.execute(table)
    if left == "once":
        book._db.execute("INSERT INTO once VALUES ('CASH-01 first small trial', 'cash:a', 't', ?, 'run-1')", (SHA,))
    elif left == "halt":
        book._db.execute("CREATE TABLE halt (code TEXT)")
        book._db.execute("INSERT INTO halt VALUES ('usage_unknown')")
    elif left == "held tail":
        book._db.execute("INSERT INTO tail VALUES ('run-1', 5, 0, 1)")
    elif left == "handover":
        book._db.execute("INSERT INTO handover VALUES ('run-1', 1.0, 1.0, 10000)")
    elif left == "open trial":
        booked(book, "cash:a", 0, state="open", code="open")
    elif left == "unconfirmed":
        booked(book, "cash:a", 5)
        book._db.execute("INSERT INTO unconfirmed VALUES ('cash:a')")
    else:
        booked(book, "cash:a", 5)
        book._db.execute(f"UPDATE run SET {left} = 'not json'")
    found = audit(book, ())
    assert found.stops != () and set(found.left_ms.values()) == {None}, found
    for kind in ("speed", "cash"):
        plan, budget, label = asked(path, kind=kind)
        assert entry_error(plan, book, "n", budget, label, ()).startswith("halted:")
    book.close()


def test_a_book_with_the_entry_s_tables_and_nothing_in_them_is_whole(path):
    from training.t0_entry import _ODD, _OVER, _TOP

    book = TrialBook(path)
    for table in (_RUN, _TAIL, _OVER, _ODD, _TOP):
        book._db.execute(table)
    found = audit(book, ())
    book.close()
    assert found.stops == () and found.left_ms == {"speed": SPEED, "cash": CASH, "mtt": MTT} and found.waiting is None


@pytest.mark.parametrize("journal", ["delete", "wal"])
def test_the_run_that_waits_to_be_taken_over_is_not_a_run_left(path, journal):
    """P1: two calls of 500 ms on the made-up host: one row, ended, settled, its reading left - and the check before
    the next entry said `halted:halted` of a book the entry itself takes over and goes on from."""
    import sqlite3

    from .test_t0_host import ONE, Host, entry

    db = sqlite3.connect(path)
    db.execute(f"PRAGMA journal_mode = {journal}")
    db.close()
    found, _, _ = entry(path, Host(ONE, ONE, [("return", 0)]))
    assert found.kind_left_ms == CASH - 1000 and found.halted is False
    book = TrialBook(path)
    seen = audit(book, ())
    plan = Plan("cash", "CASH-02 host", SHA, "run-2", path, enabled=True)
    assert seen.stops == () and seen.waiting == "run-1" and seen.left_ms["cash"] == CASH - 1000
    assert entry_error(plan, book, "b", Budget(10, 3), Label(plan), ()) is None
    before = book._db.execute("SELECT * FROM tail").fetchall(), book._db.execute("SELECT * FROM handover").fetchall()
    assert before[0][0][3] == 2 and len(before[1]) == 1  # nothing cleared by the look
    book.close()
    after, _, _ = entry(path, Host(ONE, [("return", 0)]), name="b", run_id="run-2")  # taken over: nothing twice
    assert after.halted is False and after.kind_left_ms == CASH - 1500
    book = TrialBook(path)
    assert audit(book, ()).left_ms["cash"] == CASH - 1500 and audit(book, ()).waiting == "run-2"
    # what is not such a run stops the book: held and not settled, another reading left, none left, two that wait
    for change in ("UPDATE tail SET held = 1 WHERE run_id = 'run-2'", "INSERT INTO handover VALUES ('run-9', 1.0, 1.0, 10000)",
                   "DELETE FROM handover", "UPDATE handover SET run_id = 'run-1'",
                   "UPDATE run SET state = 'ended' WHERE run_id = 'run-1'"):
        book._db.execute("BEGIN")
        book._db.execute(change)
        found = audit(book, ())
        book._db.execute("ROLLBACK")
        assert found.stops != () and found.waiting is None and set(found.left_ms.values()) == {None}, change
    book.close()


# --- review 8153982617 -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("journal", ["delete", "wal"])
def test_a_part_of_a_run_s_use_that_is_more_than_the_book_has_for_it_is_a_conflict(path, journal):
    """P1: the book has 900 and 100; a record knows of at least 1001: only speed was unknown, cash and mtt passed."""
    book = TrialBook(path)
    book._db.execute(f"PRAGMA journal_mode = {journal}")
    run_id = nearly_spent(book)
    part = Earlier("speed", "t", SHA, run_id, 1001, False)
    found = audit(book, [part])
    assert found.stops == (("history_conflict", run_id),) and found.used_ms["speed"] == SPEED - 1999
    assert set(found.left_ms.values()) == {None}
    for kind in SHARES:
        plan, budget, label = asked(path, kind=kind)
        assert entry_error(plan, book, "n", budget, label, [part]) == "halted:history_conflict"
    for known in (999, 1000):  # no more than the book has: the rest of it is not known, and that is speed's alone
        found = audit(book, [replace(part, cpu_ms=known)])
        assert found.stops == () and found.left_ms == {"speed": None, "cash": CASH, "mtt": MTT}
    book.close()


@pytest.mark.parametrize("journal", ["delete", "wal"])
@pytest.mark.parametrize("change", [{"version": "abc"}, {"depends_on": ("abc",)}, {"inputs": ("",)}, {"task": ""},
                                    {"task": "x" * 301}, {"inputs": ("a\nb",)}], ids=str)
def test_a_row_of_the_book_is_held_to_what_a_plan_is_held_to(path, journal, change):
    """P1: a short version, a short dependency, an empty input or an empty task in a cleared row: the check passed."""
    book = TrialBook(path)
    book._db.execute(f"PRAGMA journal_mode = {journal}")
    booked(book, "cash:a", 500, **{"depends_on": (OTHER,), "inputs": ("seed-60",), **change})
    book.close()
    book = TrialBook(path)
    found = audit(book, ())
    plan, budget, label = asked(path, kind="cash")
    assert found.stops == (("book_inconsistent", "run-cash:a"),) and set(found.left_ms.values()) == {None}
    assert entry_error(plan, book, "n", budget, label, ()) == "halted:book_inconsistent"
    book.close()


def test_a_whole_and_valid_row_passes(path):
    book = TrialBook(path)
    booked(book, "cash:a", 500, depends_on=(OTHER,), inputs=("seed-60",))
    plan, budget, label = asked(path, kind="cash")
    assert audit(book, ()).stops == () and entry_error(plan, book, "n", budget, label, ()) is None
    book.close()


@pytest.mark.parametrize("journal", ["delete", "wal"])
def test_only_the_last_run_may_wait_to_be_taken_over(path, journal):
    """P1: two runs done; the first set back to ended and settled with the reading left to its name, the second
    cleared: `waiting` was the first, and a new run passed."""
    import sqlite3

    from .test_t0_host import ONE, Host, entry

    db = sqlite3.connect(path)
    db.execute(f"PRAGMA journal_mode = {journal}")
    db.close()
    entry(path, Host(ONE, [("return", 0)]))
    entry(path, Host(ONE, [("return", 0)]), name="b", run_id="run-2")
    book = TrialBook(path)
    plan = Plan("cash", "CASH-02 host", SHA, "run-3", path, enabled=True)
    assert audit(book, ()).waiting == "run-2" and entry_error(plan, book, "c", Budget(10, 3), Label(plan), ()) is None
    for change in ("UPDATE run SET state = 'ended' WHERE run_id = 'run-1'", "UPDATE tail SET held = 2 WHERE run_id = 'run-1'",
                   "UPDATE run SET state = 'cleared' WHERE run_id = 'run-2'", "UPDATE tail SET held = 0 WHERE run_id = 'run-2'",
                   "UPDATE handover SET run_id = 'run-1'"):
        book._db.execute(change)
    found = audit(book, ())
    assert found.waiting is None and ("run_left", "run-1") in found.stops and set(found.left_ms.values()) == {None}
    assert entry_error(plan, book, "c", Budget(10, 3), Label(plan), ()).startswith("halted:")
    book.close()


def test_the_first_start_once_used_and_a_trial_name_a_refused_run_took_are_not_free(path):
    """P2: run-1/a first, done; run-2/b first: refused `started_before` by the entry, no trial row; run-3/b: refused
    `trial_exists`. The check before said None to both."""
    from .test_t0_host import ONE, Host, entry

    def checked(run_id, name, first):
        book = TrialBook(path)
        plan = Plan("cash", "CASH-02 host", SHA, run_id, path, enabled=True, first=first)
        try:
            return entry_error(plan, book, name, Budget(10, 3), Label(plan), ())
        finally:
            book.close()

    assert checked("run-1", "a", True) is None
    done, _, _ = entry(path, Host(ONE, [("return", 0)]), first=True)
    assert done.outcome.status == "completed"
    assert checked("run-2", "b", True) == "started_before"
    host = Host(ONE, [("return", 0)])
    refused, trials, _ = entry(path, host, name="b", run_id="run-2", first=True)
    assert (refused.outcome.status, refused.outcome.code) == ("refused", "started_before") and host.started() == []
    assert [row[0] for row in trials] == ["cash:a"]  # no trial of that name: the run's row holds it
    assert checked("run-3", "b", False) == "trial_on_record"
    host = Host(ONE, [("return", 0)])
    refused, _, _ = entry(path, host, name="b", run_id="run-3")
    assert refused.outcome.code == "trial_exists" and host.started() == []
    assert checked("run-4", "c", False) is None and checked("run-4", "c", True) == "started_before"
