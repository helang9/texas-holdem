"""CASH-05A: the fixed A/A case with every call of each arm's step handed to a worker by text. Nothing is timed.

Needs `lab/database/*.py` of #20 and `cash_ledger.py` of #4, which are not part of this branch; without them this
module is skipped. Temporary files, virtual cents. The host is made up (`test_chunk_handover.Working`): it runs the
worker in this process, from the order's text alone, on connections of the worker's own; each call costs what the
host says it costs.
"""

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
