"""CASH-05A: the fixed A/A case with every call of each arm's step handed to a worker by text. Nothing is timed.

Needs `lab/database/*.py` of #20 and `cash_ledger.py` of #4, which are not part of this branch; without them this
module is skipped. Temporary files, virtual cents. The host is made up (`test_chunk_handover.Working`): it runs the
worker in this process, from the order's text alone, on connections of the worker's own; each call costs what the
host says it costs.
"""

import os
import sqlite3
from dataclasses import replace

import pytest

hand_store = pytest.importorskip("database.hand_store", reason="database/hand_store.py of #20 is not in this branch")
cl = pytest.importorskip("database.cash_ledger", reason="database/cash_ledger.py of #4 is not in this branch")
feed = pytest.importorskip("database.cash_feed", reason="database/cash_feed.py of #20 is not in this branch")

from training.cgroup_system import CgroupSystem
from training.chunk_handover import Handing, pack, unpack
from training.group_supervisor import GroupSupervisor
from training.ledger_audit import audit
from training.t0_timing import CASE, simulated_timing, timing
from training.trial_guard import TrialBook

from .test_cgroup_system import ROOT as GROUP_ROOT
from .test_cgroup_system import S
from .test_chunk_handover import Working
from .test_referee_rebuy_ledger import NET
from .test_referee_rebuy_ledger_store import fresh
from .test_referee_submit_store import opened
from .test_t0_timing import SHA, lines, spent
from .test_t0_timing_store import plan_of, written

JOURNALS = pytest.mark.parametrize("journal", ["DELETE", "WAL"])
RUNS = ("speed-a", "speed-b")


def ran(tmp_path, journal, chunk=1, host=None, pairs=None, runs=None, reading=None, **more):
    """The case's two arms, each on a pair of files of its own, every call an order to a worker of the one host."""
    files = []
    for arm in "ab":
        (tmp_path / arm).mkdir(exist_ok=True)
        if not (tmp_path / arm / "hands.db").exists():
            fresh(tmp_path / arm, journal)
        files.append((str(tmp_path / arm / "hands.db"), str(tmp_path / arm / "ledger.db")))
    books = [(opened(src), cl.CashLedger(dst)) for src, dst in files]
    path, host = str(tmp_path / "t0.db"), host or Working(cost=S // 4)  # 250 ms a call
    host.shown = True  # the meter counts the groups that are gone

    def meter():
        if reading is not None:
            reading(host)  # what a test has happen as the meter is read
        return 1.0, sum(used for folder, used in host.used.items() if not host.members[folder]) / S

    given = {"meter": meter, "outer_meter": meter, "clock": lambda: host.now / S, "cores": lambda: 1, "chunk": chunk}
    named = files if pairs is None else pairs(files)
    runs = runs or RUNS
    watch = tuple(Handing(GroupSupervisor(CgroupSystem(host, root=GROUP_ROOT, run_id=run_id, enabled=True), CASE.task, SHA, run_id),
                          path, [named[number]]) for number, run_id in enumerate(runs))
    host.watch = watch
    book = TrialBook(path)
    try:
        # CASH-06B (review 8175502618): a fixture's records, by the entry for fixtures, with the two lines of its list
        feeds = (plan_of("a"), plan_of("b"))
        found = simulated_timing(book, SHA, runs, feeds, books, cl, watch, (dict(given), dict(given)),
                                 **{"enabled": True, "history": (), "listed": lines(runs, feeds), **more})
        assert found.made_up is True
        return found, book.trials(), files, path, host
    finally:
        book.close()
        for store, ledger in books:
            store.close()
            ledger.close()


@JOURNALS
@pytest.mark.parametrize("chunk", [1, 2])
def test_the_case_through_the_chain_is_the_case_called_here(tmp_path, journal, chunk):
    found, trials, files, path, host = ran(tmp_path, journal, chunk)
    assert host.failures == [] and found.reason is None
    assert found.valid is True and found.nets == (NET, NET) == (CASE.nets, CASE.nets) and found.difference == (0,) * 6
    assert found.hands == (2, 2) and len(host.channels) == 2 * (2 // chunk)  # a worker a call, each on connections of its own
    # this host counts 250 ms for each hand a worker is given leave for: two hands an arm, whatever the chunk
    assert found.cost_ms == (500, 500) == (trials[0][6], trials[1][6]) and found.used_ms == 1000
    assert written(files) == [(2, 26), (2, 26)]
    book = TrialBook(path)
    seen = audit(book, ())
    assert seen.first_taken is False and seen.used_ms["cash"] == 0 and seen.stops == ()
    book.close()


def account(path):
    book = TrialBook(path)
    try:
        seen = audit(book, ())
        return seen.used_ms["speed"], seen.first_taken, [row[0] for row in book._db.execute("SELECT run_id FROM run")]
    finally:
        book.close()


def given(host):
    return sum(channel.answers.count(True) for channel in host.channels)


@JOURNALS
def test_paths_that_are_the_other_arm_s_books_start_nothing(tmp_path, journal):
    found, trials, files, path, host = ran(tmp_path, journal, pairs=lambda files: files[::-1])
    assert found.valid is False and found.cost_ms == () and found.reason == "a:step_failed" and trials[0][5:] == (0, 0)
    assert host.channels == [] and account(path)[0] == 0 and written(files) == [(0, 0), (0, 0)] and account(path)[1:] == (False, ["speed-a"])


def other(order, what):
    if what == "another run":
        return replace(order, run_id="speed-x")
    if what == "another plan":
        return replace(order, made={**order.made, "plan": replace(order.made["plan"], session_id="S-other")})
    if what == "another file":
        return replace(order, files=(((1, 2), order.files[0][1]),))
    if what == "another button":
        return replace(order, made={**order.made, "button": order.made["button"] + 1})
    receipt = unpack(order.receipts[0])  # at the second call: a hand that was confirmed, changed
    table = list(receipt.tables[0])
    if what == "a confirmed hand left out":
        return replace(order, receipts=())
    table[1] = (table[1][0][::-1],) if type(table[1][0]) is tuple else (table[1][0],) * 2
    return replace(order, receipts=(pack(replace(receipt, tables=(tuple(table),))),))


@JOURNALS
@pytest.mark.parametrize("what, at", [("another run", 1), ("another run", 2), ("another plan", 1), ("another plan", 2), ("another file", 1),
                                      ("another file", 2), ("another button", 2), ("a confirmed hand left out", 2),
                                      ("a confirmed hand changed", 2)])
def test_an_order_changed_on_its_way_gets_no_further_permit_and_no_result(tmp_path, journal, what, at):
    host = Working(cost=S // 4)
    host.sent = lambda text: pack(other(unpack(text), what)) if len(host.orders) == at else text
    found, trials, files, path, host = ran(tmp_path, journal, host=host)
    assert found.valid is False and found.cost_ms == () and found.reason == "a:step_failed"
    assert given(host) == at - 1 and len(host.channels) == at and written(files) == [(0, 0), (0, 0)]
    # what was used stays - the hand that was given leave for, in the book and in the trial; arm b is not begun
    assert account(path) == (250 * (at - 1), False, ["speed-a"]) and trials[0][5:] == (at - 1, 250 * (at - 1))


@JOURNALS
@pytest.mark.parametrize("at", [1, 2])
@pytest.mark.parametrize("how", ["lost", "no text", "another run's"])
def test_a_receipt_that_does_not_come_back_as_it_was_given_stops_the_arm(tmp_path, journal, at, how):
    host = Working(cost=S // 4)

    def back(event):
        if len(host.receipts) != at:
            return event
        if how == "lost":
            return ("lost",)
        return (*event[:2], None if how == "no text" else pack(replace(unpack(event[2]), run_id="speed-x")))

    host.back = back
    found, trials, files, path, host = ran(tmp_path, journal, host=host)
    assert found.valid is False and found.cost_ms == () and found.reason == "a:step_failed"
    assert given(host) == at and len(host.channels) == at and written(files) == [(2, 26) if at == 2 else (0, 0), (0, 0)]
    assert account(path) == (250 * at, False, ["speed-a"]) and trials[0][5:] == (at, 250 * at)  # the hands given leave for stay counted


@JOURNALS
@pytest.mark.parametrize("field, value", [("net_cents", -39999), ("stored", 1), ("booked", 25), ("ok", False)])
def test_a_table_said_to_be_settled_that_is_not_what_the_parent_reads_in_its_books_is_no_result(tmp_path, journal, field, value):
    from .test_chunk_handover_store import changed

    host = Working(cost=S // 4)
    host.back = lambda event: (*event[:2], changed(event[2], field, value)) if len(host.receipts) == 2 else event
    found, trials, files, path, host = ran(tmp_path, journal, host=host)
    assert found.valid is False and found.cost_ms == () and found.reason == "a:step_failed" and len(host.channels) == 2
    assert account(path) == (500, False, ["speed-a"]) and trials[0][5:] == (2, 500) and written(files)[1] == (0, 0)


# ------------------------------------------------------------------------------------------------- review 8163540338


def at_return(host, number, then):
    """Do `then` when the host hears the `number`th worker return, before the supervisor does."""
    heard = []

    def back(event):
        heard.append(event)
        if len(heard) == number:
            then()
        return event

    host.back = back


def renamed(host, name):
    supervisor = host.watch[0]._inner
    setattr(supervisor, name, {"version": "b" * 40, "task": "another task", "run_id": "speed-x"}[name])


NAMES = pytest.mark.parametrize("name", ["version", "task", "run_id"])


@JOURNALS
@NAMES
def test_a_supervisor_that_is_another_s_once_the_first_hand_is_back_gets_no_more(tmp_path, journal, name):
    """It was held to the plan when the arm was entered, and to nothing after: the book said one version, the group's
    record another, and both arms were given their four hands and found valid."""
    host = Working(cost=S // 4)
    at_return(host, 1, lambda: renamed(host, name))
    found, _, _, path, host = ran(tmp_path, journal, host=host)
    assert found.valid is False and found.reason.startswith("a:") and found.cost_ms == () and found.nets == ()
    assert given(host) == 1 and len(host.channels) == 1 and account(path) == (250, False, ["speed-a"])  # arm b is not begun
    # (the call was the first one's, and its line says so whatever its supervisor is called by now: review 8216539558)
    assert host.watch[0]._inner.records[-1][name] == {"version": SHA, "task": CASE.task, "run_id": "speed-a"}[name]


@JOURNALS
@NAMES
def test_a_supervisor_that_is_another_s_between_two_hands_of_a_call_gives_no_leave_for_the_second(tmp_path, journal, name):
    host = Working(cost=S // 4)
    real = host.start

    def start(path, step, args):
        channel = real(path, step, args)
        answer = channel.answer

        def answered(yes):
            answer(yes)
            if yes is True and given(host) == 1:
                renamed(host, name)

        channel.answer = answered
        return channel

    host.start = start
    found, _, _, path, host = ran(tmp_path, journal, chunk=2, host=host)
    assert found.valid is False and found.reason.startswith("a:") and found.cost_ms == ()
    assert given(host) == 1 and len(host.channels) == 1 and account(path) == (250, False, ["speed-a"])


@JOURNALS
@NAMES
def test_a_supervisor_that_is_another_s_at_the_arm_s_last_receipt_keeps_what_was_used_and_arm_b_is_not_begun(tmp_path, journal, name):
    host = Working(cost=S // 4)
    at_return(host, 2, lambda: renamed(host, name))
    found, _, _, path, host = ran(tmp_path, journal, host=host)
    assert found.valid is False and found.reason.startswith("a:") and found.cost_ms == ()
    assert given(host) == 2 and len(host.channels) == 2 and account(path) == (500, False, ["speed-a"])


class ByTheCall(Working):
    """A host whose made-up count is 250 ms for each worker started, and nothing for a hand (review 8163540338)."""

    def start(self, path, step, args):
        channel = super().start(path, step, args)
        self.used[path] += S // 4
        self.now += S // 4
        return channel


@JOURNALS
@pytest.mark.parametrize("chunk", [1, 2])
def test_counted_by_the_call_an_arm_costs_what_its_calls_cost(tmp_path, journal, chunk):
    found, _, files, _, _ = ran(tmp_path, journal, chunk, host=ByTheCall(cost=0))
    assert found.valid is True and found.hands == (2, 2) and found.difference == (0,) * 6 and written(files) == [(2, 26), (2, 26)]
    assert found.cost_ms == (500 // chunk,) * 2 and found.used_ms == 1000 // chunk  # made-up readings: no rate is told from them


def close_changed(files):
    db = sqlite3.connect(files[0][1])
    done = db.execute("UPDATE events SET bank_after_cents = bank_after_cents + 1 WHERE trajectory_id = 'T0-a-0' AND type = 'CLOSE'")
    db.commit()
    db.close()
    assert done.rowcount == 1


def hand_gone(files):
    db = sqlite3.connect(files[0][0])
    done = db.execute("DELETE FROM hands WHERE hand_no = 1")
    db.commit()
    db.close()
    assert done.rowcount == 1


CHANGES = pytest.mark.parametrize("change", [close_changed, hand_gone])


def files_under(tmp_path):
    return [(str(tmp_path / arm / "hands.db"), str(tmp_path / arm / "ledger.db")) for arm in "ab"]


@JOURNALS
@CHANGES
@pytest.mark.parametrize("at, hands", [(3, 3), (4, 4)])
def test_arm_a_changed_while_arm_b_runs_is_no_result(tmp_path, journal, change, at, hands):
    """Each arm's files were read when it ended, and the run's account at the end: arm a's settled files, changed by
    another connection during arm b, were never looked at again, and the timing was valid. Changed as arm b's first
    hand comes back, its second hand is given no leave; changed at its last, there is no result all the same."""
    host = Working(cost=S // 4)
    at_return(host, at, lambda: change(files_under(tmp_path)))
    found, _, _, path, host = ran(tmp_path, journal, host=host)
    assert found.valid is False and found.reason == "b:arm_a_differs" and found.cost_ms == () and found.nets == ()
    assert given(host) == hands and account(path)[0] == 250 * hands
    # ... and taken up again nothing more is given leave for, or written
    again = Working(cost=S // 4)
    once_more, _, _, _, _ = ran(tmp_path, journal, host=again)
    assert once_more.valid is False and given(again) == 0 and again.channels == [] and account(path)[0] == 250 * hands


@JOURNALS
@CHANGES
def test_arm_a_changed_before_arm_b_is_entered_starts_no_arm_b(tmp_path, journal, change):
    host = Working(cost=S // 4)
    at_return(host, 2, lambda: change(files_under(tmp_path)))
    found, _, _, path, host = ran(tmp_path, journal, host=host)
    assert found.valid is False and found.cost_ms == () and given(host) == 2 and account(path)[0] == 500


@JOURNALS
@pytest.mark.parametrize("how", ["raises", "not ok", "other scores"])
def test_arm_a_that_cannot_be_read_again_at_the_end_is_no_result(tmp_path, journal, how, monkeypatch):
    import importlib

    module = importlib.import_module("database.cash_rebuy_reconcile")
    real, calls = module.reconcile_left, []

    def reconcile_left(store, ledger, plan, *more):
        read = real(store, ledger, plan, *more)
        calls.append(plan.session_id)
        if plan.session_id != plan_of("a").session_id:
            return read  # arm b's own settling, in the parent, is as it was: the last reading of arm a is not
        if how == "raises":
            raise sqlite3.OperationalError("disk I/O error")
        return replace(read, ok=False) if how == "not ok" else replace(read, scores=tuple(reversed(read.scores)))

    host = Working(cost=S // 4)
    at_return(host, 4, lambda: monkeypatch.setattr(module, "reconcile_left", reconcile_left))
    found, _, _, path, host = ran(tmp_path, journal, host=host)
    assert calls and found.valid is False and found.reason == "b:arm_a_differs" and found.cost_ms == ()
    assert given(host) == 4 and account(path)[0] == 1000


# ------------------------------------------------------------------------------------------------- review 8164316715


def put_aside(tmp_path, arm, journal, anew=True):
    """The arm's folder moved away, and - `anew` - new empty files of the same journal mode made where it was."""
    (tmp_path / arm).rename(tmp_path / f"{arm}-aside")
    if anew:
        (tmp_path / arm).mkdir()
        fresh(tmp_path / arm, journal)


@JOURNALS
@pytest.mark.parametrize("anew", [True, False])
@pytest.mark.parametrize("at, arm", [(1, "a"), (2, "a"), (3, "a"), (3, "b"), (4, "a"), (4, "b"),
                                     (1, "b"), (2, "b")])  # review 8165272768: arm b's, before arm b is begun
def test_files_put_in_the_place_of_an_arm_s_are_no_result_and_are_not_written_to(tmp_path, journal, anew, at, arm):
    """P1: the paths were looked at when the timing began and the connections held were read after: an arm's folder
    moved aside and empty files made in its place left a valid timing over a path with nothing in it."""
    host = Working(cost=S // 4)
    at_return(host, at, lambda: put_aside(tmp_path, arm, journal, anew))
    found, _, _, path, host = ran(tmp_path, journal, host=host)
    assert found.valid is False and found.cost_ms == () and found.nets == ()
    assert given(host) == at and account(path)[0] == 250 * at
    aside = [(str(tmp_path / f"{arm}-aside" / "hands.db"), str(tmp_path / f"{arm}-aside" / "ledger.db"))]
    # what was moved aside is as the arm left it: whole, or - a table is written when it is settled - not yet begun
    assert written(aside) == [(2, 26) if (at, arm) in ((2, "a"), (3, "a"), (4, "a"), (4, "b")) else (0, 0)]
    if anew:  # what was put in its place: nothing written
        assert written([files_under(tmp_path)["ab".index(arm)]]) == [(0, 0)]
    again = Working(cost=S // 4)
    if anew:
        once_more, _, _, _, _ = ran(tmp_path, journal, host=again)
        assert once_more.valid is False and given(again) == 0 and again.channels == [] and account(path)[0] == 250 * at


def unread(monkeypatch, times):
    """Arm a's hand store refuses to say what file it is on the first `times` times the timing asks for its mark, and
    at no other reading. The pair asked about first - arm a's own connections - is kept for the test."""
    from training import t0_timing

    real, calls, kept = t0_timing._mark, [], []

    def deny(action, first, *more):  # (the mark is of the file the connection says it is on: review 8166177579)
        return sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_PRAGMA and first == "database_list" else sqlite3.SQLITE_OK

    def mark(pair):
        if not kept:
            kept.append(pair)
        if pair is not kept[0] or len(calls) >= times:
            return real(pair)
        calls.append(1)
        pair[0]._db.set_authorizer(deny)
        try:
            return real(pair)
        finally:
            pair[0]._db.set_authorizer(None)

    monkeypatch.setattr(t0_timing, "_mark", mark)
    return kept


@JOURNALS
@pytest.mark.parametrize("times", [1, 99])
def test_an_arm_a_whose_mark_cannot_be_read_is_not_confirmed_and_arm_b_is_not_begun(tmp_path, journal, times, monkeypatch):
    """P1: a mark that could not be read was a mark of None, the mark of books with no files: nothing to compare,
    arm b run, and - failing every time - a valid timing."""
    unread(monkeypatch, times)
    found, _, _, path, host = ran(tmp_path, journal)
    assert found.valid is False and found.reason == "a:books_unread" and found.cost_ms == ()
    assert given(host) == 2 and len(host.channels) == 2 and account(path) == (500, False, ["speed-a"])


@JOURNALS
def test_arm_a_changed_on_the_parent_s_own_connection_while_arm_b_runs_gives_no_further_leave(tmp_path, journal, monkeypatch):
    """... and what the parent's own connection commits moves no `data_version` it reads: seen by what the connection
    has changed. As arm b's first hand comes back: no leave for its second."""
    kept = unread(monkeypatch, 0)
    host = Working(cost=S // 4)

    def change():
        db = kept[0][1]._db
        assert db.execute("UPDATE events SET bank_after_cents = bank_after_cents + 1 WHERE trajectory_id = 'T0-a-0' AND type = 'CLOSE'").rowcount == 1
        db.commit()

    at_return(host, 3, change)
    found, _, _, path, host = ran(tmp_path, journal, host=host)
    assert found.valid is False and found.reason == "b:arm_a_differs" and found.cost_ms == ()
    assert given(host) == 3 and account(path)[0] == 750


def first_record(host, how):
    records = host.watch[0]._inner.records
    if how == "gone":
        del records[0]
    else:
        records[0][how] = {"version": "b" * 40, "task": "another task", "run_id": "speed-x"}[how]


@JOURNALS
@pytest.mark.parametrize("how", ["version", "task", "run_id", "gone"])
@pytest.mark.parametrize("at, hands", [(2, 2), (3, 3), (4, 4)])
def test_a_record_of_an_earlier_call_that_is_no_longer_what_was_recorded_is_no_result(tmp_path, journal, how, at, hands):
    """P1: the supervisor's last record was held to the run and the ones before it to nothing: arm a's first record
    made another version's, task's or run's, or taken away, and the timing valid."""
    host = Working(cost=S // 4)
    at_return(host, at, lambda: first_record(host, how))
    found, _, _, path, host = ran(tmp_path, journal, host=host)
    if (at, how) == (2, "gone"):
        # the first record gone as the second call's is made: one record of two calls, and which is whose is not
        # known - a call with no record of its own (review 8166177579)
        stopped_account(tmp_path, journal, path, found, host, 2)
        return
    assert found.valid is False and found.cost_ms == () and found.reason.startswith("a:" if at == 2 else "b:")
    assert given(host) == hands and account(path)[0] == 250 * hands and (at > 2 or account(path)[2] == ["speed-a"])
    again = Working(cost=S // 4)
    once_more, _, _, _, _ = ran(tmp_path, journal, host=again)
    assert once_more.valid is False and given(again) == 0 and account(path)[0] == 250 * hands


# ------------------------------------------------------------------------------------------------- review 8165272768


@JOURNALS
@pytest.mark.parametrize("at", [1, 2])
def test_arm_b_s_files_put_aside_while_arm_a_runs_are_seen_before_arm_b_and_what_took_their_place_is_empty(tmp_path, journal, at):
    """P1: an arm's files were held from its own first call. Arm b's, moved aside while arm a ran, were another's by
    then: all four hands given leave for, the files put in their place written whole, and only then no result."""
    host = Working(cost=S // 4)
    at_return(host, at, lambda: put_aside(tmp_path, "b", journal))
    found, _, files, path, host = ran(tmp_path, journal, host=host)
    assert found.valid is False and found.cost_ms == () and given(host) == at and account(path) == (250 * at, False, ["speed-a"])
    assert written([files[1]]) == [(0, 0)] and found.reason == ("a:files_differ" if at == 1 else "b:files_differ")


def changed_in_the_last_round(monkeypatch, then):
    """Do `then` as the last round of reading, having read arm a again, comes to arm b. (Each arm is read once as it
    is confirmed, and both once more in the last round: the fourth reading.)"""
    from training import t0_timing

    real, calls = t0_timing._reads_again, []

    def reads_again(pair, flow):
        calls.append(1)
        if len(calls) == 4:
            then()
        return real(pair, flow)

    monkeypatch.setattr(t0_timing, "_reads_again", reads_again)
    return calls


LATE = {"a hand gone": lambda tmp_path, journal, host: hand_gone(files_under(tmp_path)),
        "a closing amount a cent more": lambda tmp_path, journal, host: close_changed(files_under(tmp_path)),
        "other files in their place": lambda tmp_path, journal, host: put_aside(tmp_path, "a", journal),
        "the first record another version's": lambda tmp_path, journal, host: first_record(host, "version"),
        "the first record gone": lambda tmp_path, journal, host: first_record(host, "gone")}


@JOURNALS
@pytest.mark.parametrize("how", list(LATE))
def test_arm_a_changed_once_the_last_round_has_read_it_is_no_result(tmp_path, journal, how, monkeypatch):
    """P1: the last round held each arm to its mark and read it, one after the other: arm a, read, was free to
    change while arm b was read."""
    host = Working(cost=S // 4)
    calls = changed_in_the_last_round(monkeypatch, lambda: LATE[how](tmp_path, journal, host))
    found, _, _, path, host = ran(tmp_path, journal, host=host)
    assert len(calls) == 4 and found.valid is False and found.reason == "b:arm_a_differs" and found.cost_ms == ()
    assert given(host) == 4 and account(path)[0] == 1000
    monkeypatch.undo()
    if how != "other files in their place":
        again = Working(cost=S // 4)
        once_more, _, _, _, _ = ran(tmp_path, journal, host=again)
        assert once_more.valid is False and given(again) == 0 and account(path)[0] == 1000


@JOURNALS
def test_the_last_round_with_nothing_changed_is_the_result(tmp_path, journal, monkeypatch):
    calls = changed_in_the_last_round(monkeypatch, lambda: None)
    found, _, _, _, host = ran(tmp_path, journal)
    # four, all of them while arm b is counted (review 8177947356): none after the last reading
    assert len(calls) == 4 and found.valid is True and found.used_ms == 1000
    # two calls an arm, a record each - and two records that say the same are two records
    for watch in host.watch:
        records = watch._inner.records
        assert len(records) == 2 and records[0] == records[1] and records[0] is not records[1]


def stopped_account(tmp_path, journal, path, found, host, hands):
    """A call whose record does not bear out what the supervisor answered of it (review 8166177579): what it used
    and whether what it started is gone is not known. No result; the arm is closed as the guard closes any call whose
    group is not known gone - halted, charged whole; the book stopped, no balance to be had; nothing more given,
    under this run's name or another's."""
    assert found.valid is False and found.reason == "a:group_not_stopped" and found.cost_ms == () and found.nets == ()
    assert given(host) == hands and found.records[-1].halted is True and found.records[-1].outcome.cpu_ms >= 250 * hands
    book = TrialBook(path)
    try:
        seen = audit(book, ())
        assert seen.stops != () and seen.left_ms["speed"] is None
    finally:
        book.close()
    for runs in (RUNS, ("speed-c", "speed-d")):
        again = Working(cost=S // 4)
        once_more, _, _, _, _ = ran(tmp_path, journal, host=again, runs=runs)
        assert once_more.valid is False and given(again) == 0 and again.channels == []


@JOURNALS
@pytest.mark.parametrize("gone", [True, False])
def test_a_call_that_left_a_record_more_than_its_own_is_no_call_to_build_on(tmp_path, journal, gone):
    """P1: whatever was added to the records, one or many, was held to the run's names and nothing else: a copy of the
    first record put in with the second call's left three records of two calls, 750000 us recorded of 500000 used."""
    host = Working(cost=S // 4)

    def one_more():
        records = host.watch[0]._inner.records
        records.append({**records[0], "group_gone": gone})

    at_return(host, 2, one_more)
    found, _, _, path, host = ran(tmp_path, journal, host=host)
    assert len(host.watch[0]._inner.records) == 3
    stopped_account(tmp_path, journal, path, found, host, 2)


@JOURNALS
@pytest.mark.parametrize("change", [{"group_gone": False}, {"ended": "unknown"}, {"cpu_us": 0}, {"least_cpu_us": 0}, {"cpu_us": None},
                                    {"wall_us": None}, {"wall_us": -1}, {"wall_us": 1.5}])
def test_a_record_that_does_not_say_what_the_supervisor_answered_of_the_call_is_no_call_to_build_on(tmp_path, journal, change, monkeypatch):
    """... and one record, of the right names, that says the group is not gone, or that how the call ended is not known,
    or that it used nothing, or that has no time it lasted or one that is no count (review 8166177579), where the
    supervisor answered `returned`, gone, 250000 us."""
    real, calls = GroupSupervisor.call, []

    def call(self, *args):
        said = real(self, *args)
        calls.append(said)
        if len(calls) == 1:
            assert (said.ended, said.group_gone, said.cpu_us) == ("returned", True, 250000)
            self.records[-1].update(change)
        return said

    monkeypatch.setattr(GroupSupervisor, "call", call)
    found, _, _, path, host = ran(tmp_path, journal)
    assert len(calls) == 1
    monkeypatch.undo()
    stopped_account(tmp_path, journal, path, found, host, 1)


@JOURNALS
@pytest.mark.parametrize("lost", [None, "group_gone", "cpu_us", "least_cpu_us", "wall_us", "ended", "run_id"])
def test_a_call_with_no_record_or_one_that_lacks_a_word_is_no_call_to_build_on(tmp_path, journal, lost, monkeypatch):
    """P1 (review 8167235565): the first call's record gone, or there without one of what a record says, was an
    ordinary failure - `a:step_failed`, not halted, 7199750 ms still on the account."""
    real, calls = GroupSupervisor.call, []

    def call(self, *args):
        said = real(self, *args)
        calls.append(said)
        if len(calls) == 1:
            assert (said.ended, said.group_gone, said.cpu_us) == ("returned", True, 250000)
            if lost is None:
                self.records.pop()
            else:
                del self.records[-1][lost]
        return said

    monkeypatch.setattr(GroupSupervisor, "call", call)
    found, _, _, path, host = ran(tmp_path, journal)
    assert len(calls) == 1
    monkeypatch.undo()
    stopped_account(tmp_path, journal, path, found, host, 1)


def lasting(monkeypatch, at, lasted):
    """The record of call `at` says it lasted `lasted(what the call was given to last)` microseconds."""
    real, calls = GroupSupervisor.call, []

    def call(self, step, args, cpu_left, wall_left):
        said = real(self, step, args, cpu_left, wall_left)
        calls.append(wall_left)
        if len(calls) == at:
            assert self.records[-1]["wall_us"] <= wall_left
            self.records[-1]["wall_us"] = lasted(calls)
        return said

    monkeypatch.setattr(GroupSupervisor, "call", call)
    return calls


@JOURNALS
@pytest.mark.parametrize("at, over, hands", [(1, 1, 1), (1, 1_000_001, 1), (2, 1, 2)])
def test_a_call_recorded_as_lasting_past_what_it_was_given_is_no_call_to_build_on(tmp_path, journal, at, over, hands, monkeypatch):
    """P1 (review 8167235565): a time lasted was held to being a count and no more. A first call given 59 s and
    recorded as 59000001 us, or past the whole arm's 60 s, went on to four permits and a valid result."""
    calls = lasting(monkeypatch, at, lambda given: given[-1] + over)
    found, _, _, path, host = ran(tmp_path, journal)
    assert len(calls) == hands and calls[0] == 59_000_000
    monkeypatch.undo()
    stopped_account(tmp_path, journal, path, found, host, hands)


@JOURNALS
def test_a_second_call_recorded_as_lasting_what_the_first_was_given_is_past_what_is_left(tmp_path, journal, monkeypatch):
    """... and held to what this call was given, which is less with every call: what the first could have lasted,
    the second cannot."""
    calls = lasting(monkeypatch, 2, lambda given: given[0])
    found, _, _, path, host = ran(tmp_path, journal)
    assert len(calls) == 2 and calls[1] < calls[0]
    monkeypatch.undo()
    stopped_account(tmp_path, journal, path, found, host, 2)


@JOURNALS
def test_a_last_call_recorded_as_lasting_just_what_it_was_given_is_a_call(tmp_path, journal, monkeypatch):
    """The control: the arm's last call, to the microsecond of what it was given - nothing more is asked of the arm."""
    calls = lasting(monkeypatch, 2, lambda given: given[-1])
    found, _, _, _, host = ran(tmp_path, journal)
    assert len(calls) == 4 and found.valid is True and found.used_ms == 1000 and given(host) == 4


@JOURNALS
@pytest.mark.parametrize("lasted", [59_000_000, 58_750_001])
def test_a_first_call_recorded_as_lasting_more_than_the_second_is_then_given_gets_no_second(tmp_path, journal, lasted, monkeypatch):
    """P1 (review 8167931720): each call was held to what it was given, and the calls not to one another. A first
    call given 59 s and recorded as lasting all of it, or 58750001 us, leaves nothing, or 249999 us - and the second
    was given 58750000 and went on: four permits, valid."""
    calls = lasting(monkeypatch, 1, lambda given: lasted)
    found, _, _, path, host = ran(tmp_path, journal)
    assert calls == [59_000_000]  # the second is given 58750000 by the guard's clock, and is not started
    monkeypatch.undo()
    stopped_account(tmp_path, journal, path, found, host, 1)


@JOURNALS
def test_a_first_call_recorded_as_lasting_just_what_the_second_is_not_given_is_a_call(tmp_path, journal, monkeypatch):
    """The control: 250000 us of 59 s, and 58750000 given next - to the microsecond."""
    calls = lasting(monkeypatch, 1, lambda given: 250_000)
    found, _, _, _, host = ran(tmp_path, journal)
    assert calls[:2] == [59_000_000, 58_750_000] and found.valid is True and given(host) == 4


@JOURNALS
@pytest.mark.parametrize("times, valid", [(124, False), (1, True)])
def test_a_supervisor_s_clock_that_runs_ahead_of_the_guard_s_is_no_result(tmp_path, journal, times, valid):
    """P1: no record touched - the host's clock, which the supervisor reads, runs 124 times the guard's. Each call is
    recorded as 31 s, two to an arm: 62 s of an arm's 59, each within what it was given. Four permits, valid."""
    host = Working(cost=S // 4)
    began = host.now
    host.clock_us = lambda: began + (host.now - began) * times
    found, _, _, path, host = ran(tmp_path, journal, host=host)
    if valid:
        assert found.valid is True and given(host) == 4
        return
    assert host.watch[0]._inner.records[0]["wall_us"] == 31_000_000
    stopped_account(tmp_path, journal, path, found, host, 1)


@JOURNALS
@pytest.mark.parametrize("left", ["none", "the first alone", "the last alone"])
def test_a_second_call_after_which_its_record_is_not_there_is_no_call_to_build_on(tmp_path, journal, left, monkeypatch):
    """P1 (review 8167931720): the records before were looked at first, and a second call that came back to no
    records at all was an ordinary failure for their being gone - 500 ms, not halted, 7199500 ms on the account."""
    real, calls = GroupSupervisor.call, []

    def call(self, *args):
        said = real(self, *args)
        calls.append(said)
        if len(calls) == 2:
            assert (said.ended, said.group_gone, said.cpu_us) == ("returned", True, 250000) and len(self.records) == 2
            if left == "none":
                self.records.clear()
            else:
                self.records.pop(1 if left == "the first alone" else 0)
        return said

    monkeypatch.setattr(GroupSupervisor, "call", call)
    found, _, _, path, host = ran(tmp_path, journal)
    assert len(calls) == 2
    monkeypatch.undo()
    stopped_account(tmp_path, journal, path, found, host, 2)


BESIDES = {
    "arm a's files put aside": lambda supervisor, tmp_path, journal: put_aside(tmp_path, "a", journal, True),
    "the supervisor under another run's name": lambda supervisor, tmp_path, journal: setattr(supervisor, "run_id", "speed-x"),
    "the first record another run's": lambda supervisor, tmp_path, journal: supervisor.records[0].update(run_id="speed-x"),
}
UNKNOWN = {
    "no records": lambda records: records.clear(),
    "group not gone": lambda records: records[-1].update(group_gone=False),
    "cpu_us none": lambda records: records[-1].update(cpu_us=None),
    "least_cpu_us no count": lambda records: records[-1].update(least_cpu_us=250000.0),
    None: lambda records: None,
}


@JOURNALS
@pytest.mark.parametrize("besides", sorted(BESIDES))
@pytest.mark.parametrize("unknown", [None, "no records", "group not gone", "cpu_us none", "least_cpu_us no count"])
def test_a_call_not_measured_stops_the_account_whatever_else_is_wrong_with_it(tmp_path, journal, besides, unknown, monkeypatch):
    """P1 (review 8168442794): the files, the supervisor's names and the records before were looked at first, and a
    second call that failed any of them was an ordinary failure - 500 ms, not halted, 7199500 ms on the account -
    whether or not its own record said what it used and that its group was gone. The control: the same with the
    call's record whole - a failure, and an account that knows what was used."""
    real, calls = GroupSupervisor.call, []

    def call(self, *args):
        said = real(self, *args)
        calls.append(said)
        if len(calls) == 2:
            assert (said.ended, said.group_gone, said.cpu_us) == ("returned", True, 250000)
            BESIDES[besides](self, tmp_path, journal)
            UNKNOWN[unknown](self.records)
        return said

    monkeypatch.setattr(GroupSupervisor, "call", call)
    found, _, _, path, host = ran(tmp_path, journal)
    assert len(calls) == 2
    monkeypatch.undo()
    if unknown:
        stopped_account(tmp_path, journal, path, found, host, 2)
        return
    assert found.valid is False and found.reason == "a:step_failed" and found.cost_ms == () and given(host) == 2
    assert found.records[-1].halted is False and account(path)[0] == 500


@JOURNALS
def test_a_time_used_at_least_that_is_no_count_is_no_call_to_build_on(tmp_path, journal, monkeypatch):
    """... and alone: `least_cpu_us` 250000.0 for 250000 was a valid result."""
    real, calls = GroupSupervisor.call, []

    def call(self, *args):
        said = real(self, *args)
        calls.append(said)
        if len(calls) == 2:
            self.records[-1]["least_cpu_us"] = 250000.0
        return said

    monkeypatch.setattr(GroupSupervisor, "call", call)
    found, _, _, path, host = ran(tmp_path, journal)
    monkeypatch.undo()
    stopped_account(tmp_path, journal, path, found, host, 2)


OTHER_KIND = {
    "group_gone": lambda record: record.update(group_gone=1),
    "least_cpu_us": lambda record: record.update(least_cpu_us=float(record["least_cpu_us"])),
    "wall_us": lambda record: record.update(wall_us=float(record["wall_us"])),
    "cpu_us": lambda record: record.update(cpu_us=float(record["cpu_us"])),
    None: lambda record: record.update(group_gone=True),  # the control: written again as it was
}


@JOURNALS
@pytest.mark.parametrize("word", ["group_gone", "least_cpu_us", "wall_us", "cpu_us", None])
@pytest.mark.parametrize("when, hands", [("before the second permit", 1), ("as the second receipt comes back", 2),
                                         ("as arm b's first receipt comes back", 3)])
def test_a_record_once_held_that_is_then_of_another_kind_of_value_is_no_result(tmp_path, journal, word, when, hands):
    """P1 (review 8168972633): the records before were held to by being equal, and 1 equals True, 250000.0 equals
    250000 - what is refused of a call's own record passed in a record already taken. Arm a's first record changed
    so, before a permit, as a receipt comes back, while arm b runs: four permits, valid, both arms' nets."""
    host = Working(cost=S // 4)

    def change():
        record = host.watch[0]._inner.records[0]
        was = dict(record)
        OTHER_KIND[word](record)
        assert record == was  # equal, to Python

    if when == "before the second permit":
        real, starts = host.start, []

        def start(*args, **more):
            starts.append(1)
            if len(starts) == 2:
                assert len(host.channels) == 1
                change()
            return real(*args, **more)

        host.start = start
    else:
        at_return(host, hands, change)
    found, _, _, path, host = ran(tmp_path, journal, host=host)
    if word is None:
        assert found.valid is True and given(host) == 4 and found.used_ms == 1000
        return
    assert found.valid is False and found.cost_ms == () and found.nets == () and given(host) == hands
    assert account(path)[0] == 250 * hands  # what was used is known, and kept
    again = Working(cost=S // 4)
    once_more, _, _, _, _ = ran(tmp_path, journal, host=again)
    assert once_more.valid is False and given(again) == 0


def first_hand_numbered(text, value):
    """The receipt of `text` with its first hand's number made `value`."""
    receipt = unpack(text)
    table = list(receipt.tables[0])
    table[1] = ({**table[1][0], "hand_no": value}, *table[1][1:])
    return pack(replace(receipt, tables=(tuple(table),)))


@JOURNALS
@pytest.mark.parametrize("at", [1, 2])
@pytest.mark.parametrize("value", [True, 2, 1])
def test_a_receipt_whose_first_hand_is_numbered_true_is_no_receipt_of_the_hand_dealt_here(tmp_path, journal, at, value):
    """P1 (review 8169517874): the hands a receipt brings were held to the hands dealt again here by being equal, and
    True equals 1. A first hand numbered True - `bad_hand` to the evidence - as it first comes back, or again with
    the second: four permits, valid, both arms' nets. Numbered 2 it was refused; numbered 1 it is the hand."""
    host = Working(cost=S // 4)

    def back(event):
        if len(host.receipts) != at:
            return event
        return (*event[:2], first_hand_numbered(event[2], value))

    host.back = back
    found, _, _, path, host = ran(tmp_path, journal, host=host)
    if value == 1 and value is not True:
        assert found.valid is True and given(host) == 4 and found.used_ms == 1000
        return
    assert found.valid is False and found.reason == "a:step_failed" and found.cost_ms == () and found.nets == ()
    assert given(host) == at and account(path)[0] == 250 * at
    again = Working(cost=S // 4)
    once_more, _, _, _, _ = ran(tmp_path, journal, host=again)
    assert once_more.valid is False and given(again) == 0 and account(path)[0] == 250 * at


@JOURNALS
@pytest.mark.parametrize("before, valid", [((False, 0), False), ((0, False), False), ((0, 0), True)])
def test_a_first_receipt_that_starts_from_false_starts_from_nowhere(tmp_path, journal, before, valid):
    """... and where a receipt starts from: (False, 0) was taken for (0, 0)."""
    host = Working(cost=S // 4)
    host.back = lambda event: (*event[:2], pack(replace(unpack(event[2]), before=before))) if len(host.receipts) == 1 else event
    found, _, _, path, host = ran(tmp_path, journal, host=host)
    if valid:
        assert found.valid is True and given(host) == 4
        return
    assert found.valid is False and found.reason == "a:step_failed" and given(host) == 1 and account(path)[0] == 250


def first_hand_s_history(text, inner, outer):
    """The receipt of `text` with the first row of its first hand's history made an `inner`, the history an `outer`."""
    receipt = unpack(text)
    table = list(receipt.tables[0])
    hand = dict(table[1][0])
    history = hand["report"]["history"]
    assert type(history) is tuple and type(history[0]) is tuple and history[0][2] == "sb"
    hand["report"] = {**hand["report"], "history": outer((inner(history[0]), *history[1:]))}
    table[1] = (hand, *table[1][1:])
    return pack(replace(receipt, tables=(tuple(table),)))


@JOURNALS
@pytest.mark.parametrize("at", [1, 2])
@pytest.mark.parametrize("inner, outer, valid", [(list, tuple, False), (tuple, list, False), (tuple, tuple, True)])
def test_a_receipt_with_a_row_of_a_hand_s_history_that_is_a_list_is_refused_as_the_evidence_refuses_it(tmp_path, journal, at, inner, outer, valid):
    """P2 (review 8170047163), a regression of the head before: lists and tuples were made alike all the way down,
    and a first hand whose first action came back a list - `record_differs` to the evidence - was taken: four
    permits, valid. As it first comes back, and again with the second hand."""
    from training.hand_evidence import BadEvidence, rebuild

    host, seen = Working(cost=S // 4), []

    def back(event):
        if len(host.receipts) != at:
            return event
        text = first_hand_s_history(event[2], inner, outer)
        _, hands, talks, *_ = unpack(text).tables[0]
        try:
            rebuild(hands[0], talks[0])
            seen.append(None)
        except BadEvidence as failed:
            seen.append(failed.code)
        return (*event[:2], text)

    host.back = back
    found, _, _, path, host = ran(tmp_path, journal, host=host)
    if valid:
        assert seen == [None] and found.valid is True and given(host) == 4
        return
    # A row that is a list is the evidence's `record_differs`. The history itself a list of rows that are tuples
    # the evidence reads; it is not the hand dealt here all the same, and is refused here as it was before.
    assert seen == ["record_differs" if inner is list else None]
    assert found.valid is False and found.reason == "a:step_failed" and found.cost_ms == () and found.nets == ()
    assert given(host) == at and account(path)[0] == 250 * at
    again = Working(cost=S // 4)
    once_more, _, _, _, _ = ran(tmp_path, journal, host=again)
    assert once_more.valid is False and given(again) == 0 and account(path)[0] == 250 * at


@JOURNALS
def test_a_receipt_whose_hands_come_in_a_list_is_the_receipt(tmp_path, journal):
    """The control: the row the hands come in is a list or a tuple, as it always was - nothing inside a hand is."""
    host = Working(cost=S // 4)

    def back(event):
        receipt = unpack(event[2])
        table = list(receipt.tables[0])
        table[1], table[2] = list(table[1]), list(table[2])
        return (*event[:2], pack(replace(receipt, tables=(tuple(table),))))

    host.back = back
    found, _, _, _, host = ran(tmp_path, journal, host=host)
    assert found.valid is True and given(host) == 4 and found.used_ms == 1000


ROWS = {
    "the first hand's talk a dictionary": lambda table: table.__setitem__(2, (dict.fromkeys(table[2][0]), *table[2][1:])),
    "the talks a dictionary": lambda table: table.__setitem__(2, dict.fromkeys(table[2])),
    "the hands a dictionary": lambda table: table.__setitem__(1, dict(enumerate(table[1], 1))),
    "the permits a dictionary": lambda table: table.__setitem__(3, dict.fromkeys(table[3])),
    "the first hand's talk a list": lambda table: table.__setitem__(2, (list(table[2][0]), *table[2][1:])),
    "the permits a list": lambda table: table.__setitem__(3, list(table[3])),
}


@JOURNALS
@pytest.mark.parametrize("at", [1, 2])
@pytest.mark.parametrize("what", sorted(ROWS))
def test_a_receipt_whose_rows_are_no_rows_is_refused_before_it_is_read_as_rows(tmp_path, journal, at, what):
    """P2 (review 8170583897), a regression of the head before: the hands, the talks, each hand's talk and the
    table's permits were made lists before they were looked at, and a dictionary made a list is its keys. A first
    hand's talk that is a dictionary - `bad_talk` to the evidence - as it first comes back, or again with the second
    hand: four permits, valid. A list for a tuple is the row it always was."""
    host = Working(cost=S // 4)

    def back(event):
        if len(host.receipts) != at:
            return event
        receipt = unpack(event[2])
        table = list(receipt.tables[0])
        ROWS[what](table)
        return (*event[:2], pack(replace(receipt, tables=(tuple(table),))))

    host.back = back
    found, _, _, path, host = ran(tmp_path, journal, host=host)
    if what.endswith("a list"):
        assert found.valid is True and given(host) == 4 and found.used_ms == 1000
        return
    assert found.valid is False and found.reason == "a:step_failed" and found.cost_ms == () and found.nets == ()
    assert given(host) == at and account(path)[0] == 250 * at
    again = Working(cost=S // 4)
    once_more, _, _, _, _ = ran(tmp_path, journal, host=again)
    assert once_more.valid is False and given(again) == 0 and account(path)[0] == 250 * at


TOP = {
    "the receipt's permits a dictionary": lambda receipt: replace(receipt, permits=dict.fromkeys(receipt.permits)),
    "the receipt's permits a list": lambda receipt: replace(receipt, permits=list(receipt.permits)),
    "the receipt's tables a dictionary": lambda receipt: replace(receipt, tables={0: receipt.tables[0]}),
    "the receipt's tables a list": lambda receipt: replace(receipt, tables=list(receipt.tables)),
    "the table a list": lambda receipt: replace(receipt, tables=(list(receipt.tables[0]),)),
    "as it is": lambda receipt: receipt,
}


@JOURNALS
@pytest.mark.parametrize("at", [1, 2])
@pytest.mark.parametrize("what", sorted(TOP))
def test_a_receipt_whose_permits_or_tables_are_not_the_tuples_a_receipt_has_is_refused(tmp_path, journal, at, what):
    """Review 8170814704, on the one table: what a receipt is made of is held to before any of it is gone over."""
    host, sent = Working(cost=S // 4), []

    def back(event):
        if len(host.receipts) != at:
            return event
        text = pack(TOP[what](unpack(event[2])))  # (a receipt that cannot be written is another case: "no text")
        came = unpack(text)
        sent.append((type(came.permits), type(came.tables), type(came.tables[0]) if type(came.tables) is not dict else None))
        return (*event[:2], text)

    host.back = back
    found, _, _, path, host = ran(tmp_path, journal, host=host)
    # what was sent is what came: the wire keeps a dictionary a dictionary and a list a list (review 8171503235)
    assert sent == [{"the receipt's permits a dictionary": (dict, tuple, tuple), "the receipt's permits a list": (list, tuple, tuple),
                     "the receipt's tables a dictionary": (tuple, dict, None), "the receipt's tables a list": (tuple, list, tuple),
                     "the table a list": (tuple, tuple, list), "as it is": (tuple, tuple, tuple)}[what]]
    if what == "as it is":
        assert found.valid is True and given(host) == 4
        return
    assert found.valid is False and found.reason == "a:step_failed" and found.cost_ms == () and found.nets == ()
    assert given(host) == at and account(path)[0] == 250 * at


def locks_on(path):
    """The locks this process holds on the file at `path`, as the kernel tells them."""
    inode, found = os.stat(path).st_ino, []
    for name in os.listdir("/proc/self/fdinfo"):
        try:
            with open("/proc/self/fdinfo/" + name) as held:
                lines = held.read().splitlines()
        except OSError:
            continue
        found += sorted(line.split()[4] for line in lines if line.startswith("lock:") and line.split()[6].rsplit(":", 1)[-1] == str(inode))
    return sorted(found)


@pytest.mark.parametrize("begin", ["BEGIN IMMEDIATE", "BEGIN", None])
def test_reading_arm_a_s_files_lets_go_of_no_lock_the_parent_holds_on_them(tmp_path, begin, monkeypatch):
    """P1 (review 8167235565): the files were read by opening them - and closing a file lets go of every lock the
    process holds on it, those of the connection in the middle of a statement or a transaction on it among them.
    Rollback journal; at the third receipt the parent begins on arm a's hand store and reads one row of two."""
    from training import t0_timing

    host, kept, seen, after = Working(cost=S // 4), {}, [], []

    def hold():
        db = host.watch[0]._run._books[0][0]._db
        if begin:
            db.execute(begin)
        kept["cursor"] = db.execute("SELECT hand_no FROM hands ORDER BY hand_no")
        assert kept["cursor"].fetchone() == (1,)
        kept["path"], kept["db"] = files_under(tmp_path)[0][0], db
        kept["locks"] = locks_on(kept["path"])

    def let_go():  # the statement read to its end and the transaction over, as they would be: the locks go then
        assert kept["db"].in_transaction is bool(begin) and kept["cursor"].fetchone() == (2,)
        after.append(locks_on(kept["path"]))
        assert kept["cursor"].fetchone() is None
        if begin:
            kept["db"].rollback()
        after.append(locks_on(kept["path"]))

    real = t0_timing._mark

    def mark(pair):
        found = real(pair)
        if kept and not after:
            seen.append(locks_on(kept["path"]))
        return found

    at_return(host, 3, lambda: (hold(), at_return(host, 1, let_go)))
    monkeypatch.setattr(t0_timing, "_mark", mark)
    found, _, _, _, host = ran(tmp_path, "DELETE", host=host)
    if not kept["locks"]:
        pytest.skip("this system does not tell a process its locks")
    assert kept["locks"] == (["READ", "WRITE"] if begin == "BEGIN IMMEDIATE" else ["READ"])
    assert seen and all(one == kept["locks"] for one in seen)  # held through every reading
    # ... until the parent itself is done: its transaction over or, with none, its statement read to the last row
    assert after == [kept["locks"] if begin else [], []]
    assert found.valid is True and given(host) == 4  # nothing was changed: a result
# ------------------------------------------------------------------------------------------------- review 8166177579


def held_open(host, files):
    """A statement of the parent's own on arm a's hand store, read to its first row and left open - the connection goes
    on seeing the store as it was then - and then the first hand taken out by another connection."""
    db = host.watch[0]._run._books[0][0]._db
    cursor = db.execute("SELECT hand_no FROM hands ORDER BY hand_no")
    assert cursor.fetchone() == (1,) and db.in_transaction is False
    host.cursor = cursor
    hand_gone(files)
    assert db.execute("SELECT count(*) FROM hands").fetchone() == (2,)  # the view from before: both hands
    other = sqlite3.connect(files[0][0])
    assert other.execute("SELECT count(*) FROM hands").fetchone() == (1,)  # what is committed
    other.close()


def test_a_hand_gone_from_arm_a_that_the_parent_s_connection_still_sees_gives_arm_b_no_further_leave(tmp_path):
    """P1 (write-ahead log): the marks and the readings were the held connections'. One with a statement left open saw
    arm a whole and unmoved after its first hand was gone: four permits, valid, two full sets of nets on [1, 2] hands."""
    host = Working(cost=S // 4)
    at_return(host, 3, lambda: held_open(host, files_under(tmp_path)))
    found, _, _, path, host = ran(tmp_path, "WAL", host=host)
    assert found.valid is False and found.reason == "b:arm_a_differs" and found.cost_ms == () and found.nets == ()
    assert given(host) == 3 and account(path)[0] == 750
    again = Working(cost=S // 4)
    once_more, _, _, _, _ = ran(tmp_path, "WAL", host=again)
    assert once_more.valid is False and given(again) == 0 and account(path)[0] == 750


def test_a_hand_gone_from_arm_a_in_the_last_round_that_the_parent_s_connection_still_sees_is_no_result(tmp_path, monkeypatch):
    host = Working(cost=S // 4)
    calls = changed_in_the_last_round(monkeypatch, lambda: held_open(host, files_under(tmp_path)))
    found, _, _, path, host = ran(tmp_path, "WAL", host=host)
    assert len(calls) == 4 and found.valid is False and found.reason == "b:arm_a_differs" and found.cost_ms == ()
    assert given(host) == 4 and account(path)[0] == 1000
    monkeypatch.undo()
    again = Working(cost=S // 4)
    once_more, _, _, _, _ = ran(tmp_path, "WAL", host=again)
    assert once_more.valid is False and given(again) == 0 and account(path)[0] == 1000


@JOURNALS
@pytest.mark.parametrize("at", [None, 1, 2])
def test_files_that_could_not_be_told_when_the_supervisor_was_made_start_nothing(tmp_path, journal, at, monkeypatch):
    """P1: a supervisor that could not tell its files when it was made held them to nothing until its first call - arm
    b's, by which time other files stood there, and were written whole."""
    from training import chunk_handover

    real, failed = chunk_handover._on_disk, []

    def on_disk(path):
        if path.endswith("b/ledger.db") and not failed:
            failed.append(path)
            raise OSError("stale file handle")
        return real(path)

    monkeypatch.setattr(chunk_handover, "_on_disk", on_disk)
    host = Working(cost=S // 4)
    if at:
        at_return(host, at, lambda: put_aside(tmp_path, "b", journal))
    found, _, files, path, host = ran(tmp_path, journal, host=host)
    assert failed and found.valid is False and found.reason == "a:files_differ" and found.cost_ms == () and found.records == ()
    assert given(host) == 0 and host.channels == [] and written([files[0]]) == [(0, 0)]  # nothing registered, nothing begun
    assert written(files_under(tmp_path)) == [(0, 0), (0, 0)] and path


# ------------------------------------------------------- CASH-06B: the supervisor's system, to the end (review 8175502618)


def test_the_project_s_entry_is_not_this_fixture_s(tmp_path):
    """The chain's fixture goes in by `simulated_timing`; the project's entry, handed the same, begins nothing."""
    book = TrialBook(str(tmp_path / "t0.db"))
    try:
        found = timing(book, SHA, RUNS, (plan_of("a"), plan_of("b")), ((None, None), (None, None)), cl, (None, None),
                       ({"meter": lambda: (1.0, 0.0), "outer_meter": lambda: (1.0, 0.0), "clock": lambda: 1.0},) * 2,
                       enabled=True, history=(), listed=lines(RUNS, (plan_of("a"), plan_of("b"))))
        assert found.valid is False and found.made_up is False and book.trials() == []
    finally:
        book.close()


def reopened(path):
    book = TrialBook(path)
    try:
        made = book._db.execute("SELECT count(*) FROM sqlite_master WHERE name = 'run'").fetchall() == [(1,)]
        return book.trials(), [row[0] for row in book._db.execute("SELECT run_id FROM run ORDER BY rowid")] if made else []
    finally:
        book.close()


SPEED_X = [
    # at reading; arm; registered runs; calls to a worker; hands given leave for; used ms
    (None, None, ["speed-a", "speed-b"], 2, 4, 1000),
    (1, "b", [], 0, 0, 0), (2, "b", [], 0, 0, 0),
    (3, "b", [], 0, 0, 0),  # under arm a's registration lock
    (7, "b", ["speed-a"], 0, 0, 0),  # as the call is ready to be made and is told what is left (review of f0d9629)
    (8, "b", ["speed-a"], 1, 0, 0), (9, "b", ["speed-a"], 1, 1, 250),  # as arm a's first, second hand is given leave for
    (16, "b", ["speed-a"], 1, 2, 500),  # arm b's first reading: arm a is done
    (28, "b", ["speed-a", "speed-b"], 2, 4, 1000), (29, "b", ["speed-a", "speed-b"], 2, 4, 1000),  # as arm b is closed: after all of it
    (30, "b", ["speed-a", "speed-b"], 2, 4, 1000),  # and when all has been looked at after that (review of f0d9629): the last
]


@JOURNALS
@pytest.mark.parametrize("at, arm, runs, calls, hands, used", SPEED_X, ids=[f"reading {case[0]}" for case in SPEED_X])
@pytest.mark.parametrize("item, to", [("system", "speed-x"), ("version", "e" * 40), ("task", "another task")])
def test_arm_b_s_supervisor_made_another_s_at_a_reading_gives_no_leave_after_it(tmp_path, journal, at, arm, runs, calls, hands, used, item, to):
    """P1 (reviews 8175502618, 8176299883): 120000 ms left, two hands a call, 250 ms a hand. Arm b's supervisor given a
    system of `speed-x` on the same host - or another whole version, or another task - as the n-th reading of the
    meter is taken. Before arm a's row is written, also under its lock: nothing registered, no worker called. As
    a hand of arm a is given leave for: that hand is not, what was used before stays. As arm b is to begin:
    it is not. As arm b is closed, after all of it: what was used stays used, and it is no valid timing. In none
    of them a group under another run's name."""
    read, turned = [], []

    def reading(host):
        read.append(len(host.channels))
        if len(read) == at:
            turned.append(given(host))
            if item == "system":
                host.watch[1]._inner.system = CgroupSystem(host, root=GROUP_ROOT, run_id=to, enabled=True)
            else:
                setattr(host.watch[1]._inner, item, to)

    found, _, _, path, host = ran(tmp_path, journal, 2, history=spent(120_000), reading=reading)
    trials, registered = reopened(path)
    assert (turned != []) is (at is not None)  # the reading was taken, and the change made at it
    if at is None:
        assert found.valid is True and found.reason is None and found.used_ms == used and len(read) == 30
    else:
        where = {"system": "run_id:system_of_another_run", "version": "version:supervisor_of_another_version",
                 "task": "task:supervisor_of_another_task"}[item]
        early = {"version": "b:version:differs", "task": "b:task:differs"}.get(item) if at < 3 else None
        assert found.valid is False and found.reason in (f"b:{where}", early), found.reason
    assert registered == runs and len(host.channels) == calls and given(host) == hands
    assert (sum(row[5] for row in trials), sum(row[6] for row in trials)) == (hands, used), trials
    assert not any("speed-x" in folder for folder in host.used)
    if at in (8, 9):
        assert turned == [at - 8]  # leave given before the change: none after it


A_SYSTEM = [(22, 2, 500), (23, 3, 750)]  # as arm b's first, second hand is given leave for: hands before it, used ms


@JOURNALS
@pytest.mark.parametrize("at, hands, used", A_SYSTEM)
def test_arm_a_s_supervisor_made_another_s_as_arm_b_is_given_leave_gives_none_after_it(tmp_path, journal, at, hands, used):
    """P1 (review 8177017745), the other way round: arm a done, its system made `speed-x`'s as a hand of arm b is to
    be given leave for - that hand is not."""
    read, turned = [], []

    def reading(host):
        read.append(1)
        if len(read) == at:
            turned.append(given(host))
            host.watch[0]._inner.system = CgroupSystem(host, root=GROUP_ROOT, run_id="speed-x", enabled=True)

    found, _, _, path, host = ran(tmp_path, journal, 2, history=spent(120_000), reading=reading)
    trials, registered = reopened(path)
    assert turned == [at - 20] and given(host) == turned[0]  # leave given before the change: none after it
    assert (found.valid, found.reason) == (False, "a:run_id:system_of_another_run") and registered == ["speed-a", "speed-b"]
    assert given(host) == hands and (sum(row[5] for row in trials), sum(row[6] for row in trials)) == (hands, used)
    assert not any("speed-x" in folder for folder in host.used)


@JOURNALS
@pytest.mark.parametrize("at", [29, 30])
@pytest.mark.parametrize("arm", ["a", "b"])
@pytest.mark.parametrize("what", ["hands.db", "ledger.db", "the folder", None])
def test_an_arm_s_file_put_away_at_the_last_reading_is_no_valid_timing(tmp_path, journal, arm, what, at):
    """P1 (review 8177432439): at the 29th reading - as arm b is closed; or at the 30th, the last - arm a's `hands.db` moved away and
    an empty one put at its path. Valid, 1000 ms, no difference at any seat: with `[(0, 26), (2, 26)]` at the
    plans' paths. Either arm, either file, or the whole folder with what lies beside the files."""
    (tmp_path / "spare").mkdir()
    fresh(tmp_path / "spare", journal)
    read = []

    def reading(host):
        read.append(1)
        if len(read) == at and what is not None:
            if what == "the folder":
                os.rename(str(tmp_path / arm), str(tmp_path / "away"))
                os.rename(str(tmp_path / "spare"), str(tmp_path / arm))
            else:
                (tmp_path / "away").mkdir()
                for side in ("", "-wal", "-shm"):
                    if os.path.exists(str(tmp_path / arm / what) + side):
                        os.rename(str(tmp_path / arm / what) + side, str(tmp_path / "away" / what) + side)
                os.rename(str(tmp_path / "spare" / what), str(tmp_path / arm / what))

    found, _, files, path, host = ran(tmp_path, journal, 2, history=spent(120_000), reading=reading)
    trials, registered = reopened(path)
    assert len(read) == (30 if what is None else at) and given(host) == 4  # the change was made after every hand, and nothing is read after it
    assert registered == ["speed-a", "speed-b"] and sum(row[6] for row in trials) == 1000  # both arms stay, and what they used
    if what is None:
        assert found.valid is True and found.used_ms == 1000 and written(files) == [(2, 26), (2, 26)]
        return
    assert (found.valid, found.reason, found.nets) == (False, f"{arm}:files_differ", ())  # no report of it


@JOURNALS
@pytest.mark.parametrize("at", [29, 30])
def test_a_book_moved_away_at_the_last_reading_is_no_valid_timing(tmp_path, journal, at):
    """P1 (review 8177017745): at the 29th reading - arm b's closing - or at the last, the 30th, `t0.db` moved to `used.db` and an empty book,
    made before, put in its place. Valid; by the same records 119000 ms left in the moved book, 120000 at the path."""
    spare = str(tmp_path / "spare.db")
    TrialBook(spare).close()
    read = []

    def reading(host):
        read.append(1)
        if len(read) == at:
            for side in ("", "-wal", "-shm"):
                if os.path.exists(str(tmp_path / "t0.db") + side):
                    os.rename(str(tmp_path / "t0.db") + side, str(tmp_path / "used.db") + side)
            os.rename(spare, str(tmp_path / "t0.db"))

    found, _, _, path, host = ran(tmp_path, journal, 2, history=spent(120_000), reading=reading)
    # (the book is asked for under the path in the very charge, and said to be another: the meter is asked once more for the mark, at the 29th too)
    assert len(read) == 30 and (found.valid, found.reason) == (False, "a:line_lost" if at == 29 else "a:account_differs") and given(host) == 4
    assert reopened(path) == ([], [])  # the path's book: nothing of either arm
    trials, registered = reopened(str(tmp_path / "used.db"))
    assert registered == ["speed-a", "speed-b"] and sum(row[6] for row in trials) == 1000  # what was used stays, there
    # (that the charge was under way is in the book that was moved, and cannot be taken out there: it is stopped by that - reviews 8282097902, 8285079439)
    for where, left in ((str(tmp_path / "used.db"), None), (path, 120_000)):
        book = TrialBook(where)
        try:
            assert audit(book, spent(120_000)).left_ms["speed"] == left
        finally:
            book.close()


@pytest.mark.parametrize("at", [1, 2, 3, 4, 5, 6])
@pytest.mark.parametrize("item, to", [("version", "e" * 40), ("task", "another task")])
def test_arm_a_s_supervisor_given_another_version_or_task_before_it_is_registered_starts_nothing(tmp_path, item, to, at):
    """Review 8175893470: at any reading before arm a's first call - while both arms are checked, after, under the
    registration's lock, or once it is registered - no permit, and no registration where it was not yet made; the
    reason names arm a and the item."""
    read = []

    def reading(host):
        read.append(1)
        if len(read) == at:
            setattr(host.watch[0]._inner, item, to)

    found, trials, _, _, host = ran(tmp_path, "DELETE", 2, history=spent(120_000), reading=reading)
    reasons = (f"a:{item}:differs", f"a:{item}:supervisor_of_another_{item}")
    assert found.valid is False and found.reason in reasons
    # by the fifth reading arm a is registered: it stays so, with nothing begun under it and no hand given leave for
    assert [row[0] for row in trials] == ["speed:t0-a"][: at > 4] and sum(row[5] + row[6] for row in trials) == 0
    assert [one._inner.records for one in host.watch] == [[], []]


@JOURNALS
@pytest.mark.parametrize("at, arm, hands, kept", [(1, 0, 1, (0, 0)), (3, 1, 3, (2, 0))])
def test_an_arm_that_would_be_sent_with_other_accounts_after_its_first_hand_writes_no_table(tmp_path, journal, at, arm, hands, kept):
    """Review 8191996874: what an order says the arm's table is made with is read off the run each time. A plan put
    in its place when the arm's first hand is back - the same but that two seats' accounts are each other's - is
    not what the first order said: no second order, no second leave, and the table is not written. Arm a's failing
    starts no arm b; arm b's leaves arm a as it was settled."""
    from .test_entries_read import other_plan

    host = Working(cost=S // 4)

    def change():
        run = host.watch[arm]._run
        run._made = {**run._made, "plan": other_plan(run._made["plan"])}

    at_return(host, at, change)
    found, _, _, path, host = ran(tmp_path, journal, host=host)
    assert found.valid is False and found.cost_ms == () and found.nets == ()
    assert given(host) == hands and account(path)[0] == 250 * hands
    had = []
    for store, _ in files_under(tmp_path):
        db = sqlite3.connect(store)
        try:
            had.append(db.execute("SELECT count(*) FROM hands").fetchone()[0])
        finally:
            db.close()
    assert tuple(had) == kept


def first_order(host, arm, change):
    """`change(run)` when the arm's first call is made, before it is handed on; the call then goes on as it was."""
    watch = host.watch[arm]
    if getattr(watch, "wrapped", False):
        return
    real, calls, watch.wrapped = watch.call, [], True

    def call(step, *more):
        calls.append(1)
        if len(calls) == 1:
            change(step.__self__)
        return real(step, *more)

    watch.call = call


def another_stream(run):
    run._made = {**run._made, "streams": (107, *tuple(run._made["streams"])[1:])}


def streams_turned(run):
    run._made = {**run._made, "streams": tuple(reversed(tuple(run._made["streams"])))}


def other_accounts_sent(run):
    from .test_entries_read import other_plan

    run._made = {**run._made, "plan": other_plan(run._made["plan"])}


def another_button(run):
    run._made = {**run._made, "button": 4}


@JOURNALS
@pytest.mark.parametrize("chunk", [1, 2])
@pytest.mark.parametrize("arm", [0, 1])
@pytest.mark.parametrize("change", [another_stream, streams_turned, other_accounts_sent, another_button])
def test_an_arm_whose_first_order_would_say_another_table_is_not_started(tmp_path, journal, chunk, arm, change):
    """Review 8192913512: the arm's first order was what the later ones were held to, and itself to nothing. A
    stream, the accounts or the button of what the run holds to be sent, changed before the arm's first call is
    handed on: nothing is started for the arm, no leave, not a hand in its files, no valid result. Arm a's failing
    starts no arm b; arm b's leaves arm a's two hands and their 500 ms."""
    host = Working(cost=S // 4)
    found, _, _, path, host = ran(tmp_path, journal, chunk=chunk, host=host, reading=lambda host: first_order(host, arm, change))
    assert found.valid is False and found.cost_ms == () and found.nets == (), found.reason
    assert given(host) == 2 * arm and account(path)[0] == 500 * arm
    had = []
    for store, _ in files_under(tmp_path):
        db = sqlite3.connect(store)
        try:
            had.append(db.execute("SELECT count(*) FROM hands").fetchone()[0])
        finally:
            db.close()
    assert tuple(had) == (2 * arm, 0)
