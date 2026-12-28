"""CASH-05A: the fixed A/A case with every call of each arm's step handed to a worker by text. Nothing is timed.

Needs `lab/database/*.py` of #20 and `cash_ledger.py` of #4, which are not part of this branch; without them this
module is skipped. Temporary files, virtual cents. The host is made up (`test_chunk_handover.Working`): it runs the
worker in this process, from the order's text alone, on connections of the worker's own; each call costs what the
host says it costs.
"""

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
from training.t0_timing import CASE, timing
from training.trial_guard import TrialBook

from .test_cgroup_system import ROOT as GROUP_ROOT
from .test_cgroup_system import S
from .test_chunk_handover import Working
from .test_referee_rebuy_ledger import NET
from .test_referee_rebuy_ledger_store import fresh
from .test_referee_submit_store import opened
from .test_t0_timing import SHA
from .test_t0_timing_store import plan_of, written

JOURNALS = pytest.mark.parametrize("journal", ["DELETE", "WAL"])
RUNS = ("speed-a", "speed-b")


def ran(tmp_path, journal, chunk=1, host=None, pairs=None, **more):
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
        return 1.0, sum(used for folder, used in host.used.items() if not host.members[folder]) / S

    given = {"meter": meter, "outer_meter": meter, "clock": lambda: host.now / S, "cores": lambda: 1, "chunk": chunk}
    named = files if pairs is None else pairs(files)
    watch = tuple(Handing(GroupSupervisor(CgroupSystem(host, root=GROUP_ROOT, run_id=run_id, enabled=True), CASE.task, SHA, run_id),
                          path, [named[number]]) for number, run_id in enumerate(RUNS))
    host.watch = watch
    book = TrialBook(path)
    try:
        found = timing(book, SHA, RUNS, (plan_of("a"), plan_of("b")), books, cl, watch, (dict(given), dict(given)),
                       **{"enabled": True, "history": (), **more})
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
    assert host.watch[0]._inner.records[-1][name] != {"version": SHA, "task": CASE.task, "run_id": "speed-a"}[name]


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
    """Arm a's hand store refuses to say its `data_version` the first `times` times the timing asks for its mark, and
    at no other reading. The pair asked about first - arm a's own connections - is kept for the test."""
    from training import t0_timing

    real, calls, kept = t0_timing._mark, [], []

    def deny(action, first, *more):
        return sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_PRAGMA and first == "data_version" else sqlite3.SQLITE_OK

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
    """Do `then` as the last round of reading, having read arm a again, comes to arm b."""
    from training import t0_timing

    real, calls = t0_timing._reads_again, []

    def reads_again(pair, flow):
        calls.append(1)
        if len(calls) == 2:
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
    assert len(calls) == 2 and found.valid is False and found.reason == "b:arm_a_differs" and found.cost_ms == ()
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
    assert len(calls) == 2 and found.valid is True and found.used_ms == 1000
    # two calls an arm, a record each - and two records that say the same are two records
    for watch in host.watch:
        records = watch._inner.records
        assert len(records) == 2 and records[0] == records[1] and records[0] is not records[1]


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
    assert found.valid is False and found.reason.startswith("a:") and found.cost_ms == ()
    assert given(host) == 2 and len(host.watch[0]._inner.records) == 3 and account(path) == (500, False, ["speed-a"])


@JOURNALS
@pytest.mark.parametrize("change", [{"group_gone": False}, {"ended": "unknown"}, {"cpu_us": 0}, {"least_cpu_us": 0}])
def test_a_record_that_does_not_say_what_the_supervisor_answered_of_the_call_is_no_call_to_build_on(tmp_path, journal, change, monkeypatch):
    """... and one record, of the right names, that says the group is not gone, or that how the call ended is not known,
    or that it used nothing, where the supervisor answered `returned`, gone, 250000 us."""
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
    assert found.valid is False and found.reason.startswith("a:") and found.cost_ms == ()
    assert given(host) == 1 and len(calls) == 1 and account(path) == (250, False, ["speed-a"])
