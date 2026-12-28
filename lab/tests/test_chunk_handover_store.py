"""CASH-04B on the files of the cash-game chain: every call a worker that opens the books anew, by path.

Needs `lab/database/*.py` of #20 and `cash_ledger.py` of #4, which are not part of this branch; without them this
module is skipped. Temporary files, virtual cents, a made-up host; the worker is a thread of this process that is
handed a text. Review 8154514861.
"""

import os
import sqlite3
import threading
from dataclasses import replace

import pytest

hand_store = pytest.importorskip("database.hand_store", reason="database/hand_store.py of #20 is not in this branch")
cl = pytest.importorskip("database.cash_ledger", reason="database/cash_ledger.py of #4 is not in this branch")
pytest.importorskip("database.cash_feed", reason="database/cash_feed.py of #20 is not in this branch")

from training.cash_scenarios import ScenarioRun
from training.cgroup_system import CgroupSystem
from training.chunk_handover import Handing, pack, unpack, work
from training.evaluation_run import EvaluationRun, evaluated
from training.group_supervisor import GroupSupervisor
from training.hand_evidence import BadEvidence
from training.t0_entry import run_in_progress
from training.trial_guard import Budget, TrialBook

from . import test_cash_scenarios_store as direct
from . import test_evaluation_run_store as direct_evaluation
from .test_cash_scenarios import GROUPS, ROOT, SHA, entry, expected, roles_of
from .test_cgroup_system import ROOT as GROUP_ROOT
from .test_cgroup_system import S
from .test_chunk_handover import Working
from .test_referee_rebuy_ledger_store import fresh
from .test_referee_submit_store import opened, rows

JOURNALS = pytest.mark.parametrize("journal", ["DELETE", "WAL"])


def chain(host, path, pairs, task="CASH-03 scenarios", run_id="run-1"):
    return Handing(GroupSupervisor(CgroupSystem(host, root=GROUP_ROOT, run_id=run_id, enabled=True), task, SHA, run_id), path, pairs)


def measures(host, chunk):
    host.shown = True  # the meter counts the groups that are gone

    def meter():
        return 1.0, sum(used for folder, used in host.used.items() if not host.members[folder]) / S

    return {"meter": meter, "outer_meter": meter, "clock": lambda: host.now / S, "cores": lambda: 1, "chunk": chunk}


def files_of(tmp_path, journal, count=2):
    files = []
    for n in range(count):
        (tmp_path / f"books-{n}").mkdir(exist_ok=True)
        if not (tmp_path / f"books-{n}" / "hands.db").exists():
            fresh(tmp_path / f"books-{n}", journal)
        files.append((str(tmp_path / f"books-{n}" / "hands.db"), str(tmp_path / f"books-{n}" / "ledger.db")))
    return files


def ran(tmp_path, journal, chunk=1, host=None, pairs=None):
    """The two scenarios of test_cash_scenarios_store, every call handed to a worker by path."""
    files = files_of(tmp_path, journal)
    books = [(opened(src), cl.CashLedger(dst)) for src, dst in files]
    path, scenarios, host = str(tmp_path / "t0.db"), direct.stored_plan(), host or Working()
    made = ScenarioRun(ROOT, scenarios, roles_of(scenarios), GROUPS, books, cl, run_id="run-1", trial_id="cash:a",
                       live=lambda run_id, trial_id: run_in_progress(path, run_id, trial_id))
    book = TrialBook(path)
    try:
        record = made.run(entry(path), book, "a", Budget(60, 2), supervisor=chain(host, path, files if pairs is None else pairs(files)),
                          **measures(host, chunk))
        try:
            found = made.verified_evidence(expected(scenarios, path=path))
        except BadEvidence as failed:
            found = failed.code
        return record, made, found, host, files
    finally:
        book.close()
        for store, ledger in books:
            store.close()
            ledger.close()


def given(host):
    return sum(channel.answers.count(True) for channel in host.channels)


def hands_in(files):
    return [len(rows(src)["hands"]) for src, _ in files]


@JOURNALS
@pytest.mark.parametrize("chunk", [1, 2])
def test_two_scenarios_on_real_books_through_the_chain_are_the_two_scenarios_called_here(tmp_path, journal, chunk):
    """P1: the first table's hand was written and its receipt - a settled table, its seats' scores, their fractions -
    could not be put into text: `bad_receipt`, `step_failed`, the second table never begun."""
    (tmp_path / "here").mkdir()
    (tmp_path / "there").mkdir()
    _, here, wanted, _ = direct.ran(tmp_path / "here", journal, chunk)
    record, made, found, host, files = ran(tmp_path / "there", journal, chunk)
    assert host.failures == [] and record.outcome.hands == 2 == given(host) and made.state == "settled" and made.permits == (1, 2)
    assert found == wanted and type(found) is tuple  # every hand rebuilt, every total: the same
    for mine, theirs in zip(made.result, here.result, strict=True):
        assert mine.ok and mine.stored == 1 and replace(mine, path="") == replace(theirs, path="")
        assert [(score.seat, score.net_cents, score.equity_cents) for score in mine.scores] == \
            [(score.seat, score.net_cents, score.equity_cents) for score in theirs.scores]
        assert [(score.bb_per_100_planned, score.max_drawdown) for score in mine.scores] == \
            [(score.bb_per_100_planned, score.max_drawdown) for score in theirs.scores]  # exact, as fractions
    assert hands_in(files) == [1, 1] and len(host.channels) == 2 // chunk


@JOURNALS
@pytest.mark.parametrize("how", ["the other way round", "one pair of another table", "one file under two names", "none for a table",
                                 "a path that leads nowhere"])
def test_paths_that_are_not_the_run_s_own_books_in_order_start_nothing(tmp_path, journal, how):
    """P1: the paths in the other order - a permit was given and the hand written into the other table's store."""
    def pairs(files):
        if how == "the other way round":
            return files[::-1]
        if how == "one pair of another table":
            (tmp_path / "other").mkdir()
            return [files[0], fresh(tmp_path / "other", journal)]
        if how == "one file under two names":
            os.symlink(files[0][0], tmp_path / "alias.db")
            return [files[0], (str(tmp_path / "alias.db"), files[1][1])]
        if how == "none for a table":
            return [files[0], (None, None)]
        return [files[0], (str(tmp_path / "nowhere.db"), files[1][1])]

    record, made, _, host, files = ran(tmp_path, journal, pairs=pairs)
    assert (record.outcome.status, record.outcome.code, record.outcome.hands) == ("failed", "step_failed", 0)
    assert host.channels == [] and given(host) == 0 and hands_in(files) == [0, 0] and made.state == "failed"
    assert not os.path.exists(tmp_path / "nowhere.db")


@JOURNALS
@pytest.mark.parametrize("how", ["paths the other way round", "files the other way round", "a file that is another"])
def test_a_worker_whose_order_s_paths_are_not_the_files_it_names_asks_for_no_permit(tmp_path, journal, how):
    host = Working()

    def sent(text):
        order = unpack(text)
        if how == "paths the other way round":
            return pack(replace(order, books=order.books[::-1]))
        if how == "files the other way round":
            return pack(replace(order, files=order.files[::-1]))
        return pack(replace(order, files=(order.files[0], ((1, 2), order.files[1][1]))))

    host.sent = sent
    record, made, _, host, files = ran(tmp_path, journal, host=host)
    assert host.failures == ["books_differ"] and given(host) == 0 and hands_in(files) == [0, 0]
    assert (record.outcome.code, record.outcome.hands, made.state) == ("step_failed", 0, "failed")


@JOURNALS
def test_a_receipt_lost_after_the_hand_was_written_is_not_made_good_by_dealing_again(tmp_path, journal):
    host = Working()
    host.back = lambda event: ("lost",)
    record, made, _, host, files = ran(tmp_path, journal, host=host)
    assert (record.outcome.status, record.outcome.code, record.outcome.hands) == ("failed", "step_failed", 1)
    assert given(host) == 1 and hands_in(files) == [1, 0] and made.state == "failed" and len(host.channels) == 1
    again, _, _, host, files = ran(tmp_path, journal, host=host)  # the same run asked again: nothing is started
    assert again.outcome.status == "refused" and len(host.channels) == 1 and hands_in(files) == [1, 0]


class Kept:
    """Every store and ledger the worker opens, kept to be asked whether it was closed."""

    def __init__(self, monkeypatch, failing=False):
        self.held, real_store, real_ledger = [], hand_store.HandStore, cl.CashLedger
        kept = self

        class Store(real_store):
            def __init__(self, path):
                super().__init__(path)
                kept.held.append(self)

            def close(self):
                super().close()
                if failing and threading.current_thread() is not threading.main_thread():  # the worker's, not this test's own
                    raise OSError("MARK-9")

        class Ledger(real_ledger):
            def __init__(self, path):
                super().__init__(path)
                kept.held.append(self)

        monkeypatch.setattr(hand_store, "HandStore", Store)
        monkeypatch.setattr(cl, "CashLedger", Ledger)

    def still_open(self):
        found = 0
        for one in self.held:
            try:
                one._db.execute("SELECT 1")
                found += 1
            except sqlite3.ProgrammingError:
                pass
        return found


@pytest.mark.parametrize("how, code, made", [("a receipt that is none", "bad_order", 4), ("a second pair that is none", "bad_order", 2),
                                             ("the run is over", "run_not_live", 4), ("files that are another's", "books_differ", 0)])
def test_whatever_the_worker_opened_is_closed_when_it_fails(tmp_path, monkeypatch, how, code, made):
    """P2: an order with a receipt that is none: `bad_order`, and its four connections could still be asked."""
    _, _, _, host, files = ran(tmp_path, "DELETE")
    order, asked = unpack(host.orders[0]), []
    if how == "a receipt that is none":
        order = replace(order, receipts=("x",))
    elif how == "a second pair that is none":
        order = replace(order, books=(order.books[0], (None, 1)))
    elif how == "files that are another's":
        order = replace(order, files=order.files[::-1])
    kept = Kept(monkeypatch)
    with pytest.raises(Exception) as failed:
        work(pack(order), lambda: asked.append(1) or True)
    assert failed.value.code == code and asked == [] and len(kept.held) == made and kept.still_open() == 0
    assert hands_in(files) == [1, 1]


def test_a_store_that_does_not_close_is_a_call_that_failed(tmp_path, monkeypatch):
    host = Working()
    kept = Kept(monkeypatch, failing=True)
    record, made, _, host, files = ran(tmp_path, "DELETE", host=host)
    assert host.failures == ["close_failed"] and (record.outcome.code, record.outcome.hands) == ("step_failed", 1)
    assert kept.still_open() == 0 and made.state == "failed" and len(host.channels) == 1 and hands_in(files) == [1, 0]


def test_the_evaluation_on_real_books_through_the_chain_is_the_evaluation_called_here(tmp_path):
    """P1: the first receipt, of a table not yet settled, could be read; the second hand settled the table and its
    receipt could not be written. Ninety tables with a store and a ledger each, every call a worker of its own."""
    from .test_evaluation_run import manifest

    given_ = manifest()
    (tmp_path / "here").mkdir()
    _, _, wanted, _ = direct_evaluation.ran(tmp_path / "here", given_, chunk=30)
    files = files_of(tmp_path, "DELETE", 90)
    books = [(opened(src), cl.CashLedger(dst)) for src, dst in files]
    path, feeds, host = str(tmp_path / "t0.db"), direct_evaluation.feed_plans(given_), Working()
    made = EvaluationRun(given_, direct_evaluation.SNAPSHOTS, direct_evaluation.RULES, feeds, direct_evaluation.roles_of(given_), books,
                         cl, run_id="run-e", trial_id="cash:e", live=lambda run_id, trial_id: run_in_progress(path, run_id, trial_id))
    plan = direct_evaluation.entry(path)
    asked = {"entry": plan, "run_id": "run-e", "trial_id": "cash:e", "manifest": given_, "snapshots": direct_evaluation.SNAPSHOTS,
             "rules": direct_evaluation.RULES, "plans": feeds}
    book = TrialBook(path)
    try:
        record = made.run(plan, book, "e", Budget(60, 180), supervisor=chain(host, path, files, "CASH-03 evaluation", "run-e"),
                          **measures(host, 30))
        found = evaluated(made, asked)
    finally:
        book.close()
        for store, ledger in books:
            store.close()
            ledger.close()
    assert host.failures == [] and record.outcome.hands == 180 == given(host) and len(host.channels) == 6
    assert found == wanted and hands_in(files) == [2] * 90
