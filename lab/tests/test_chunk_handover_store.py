"""CASH-04B on the files of the cash-game chain: every call a worker that opens the books anew, by path.

Needs `lab/database/*.py` of #20 and `cash_ledger.py` of #4, which are not part of this branch; without them this
module is skipped. Temporary files, virtual cents, a made-up host; the worker is a thread of this process that is
handed a text. Review 8154514861.
"""

import os
import sqlite3
import threading
from dataclasses import replace
from fractions import Fraction
from types import SimpleNamespace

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


def ran(tmp_path, journal, chunk=1, host=None, pairs=None, budget=None):
    """The two scenarios of test_cash_scenarios_store, every call handed to a worker by path."""
    files = files_of(tmp_path, journal)
    books = [(opened(src), cl.CashLedger(dst)) for src, dst in files]
    path, scenarios, host = str(tmp_path / "t0.db"), direct.stored_plan(), host or Working()
    made = ScenarioRun(ROOT, scenarios, roles_of(scenarios), GROUPS, books, cl, run_id="run-1", trial_id="cash:a",
                       live=lambda run_id, trial_id: run_in_progress(path, run_id, trial_id))
    book = TrialBook(path)
    try:
        record = made.run(entry(path), book, "a", budget or Budget(60, 2), supervisor=chain(host, path, files if pairs is None else pairs(files)),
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


# ------------------------------------------------------------------------------------------------- review 8155082574


def booked_in(files):
    found = []
    for _, dst in files:
        db = sqlite3.connect(dst)
        found.append(db.execute("SELECT count(*) FROM events").fetchone()[0])
        db.close()
    return found


def swapped(order, how):
    """An order whose two tables are changed about, path and file together - by itself it is in agreement."""
    books, files = order.books, order.files
    if how == "both tables, whole":
        return replace(order, books=books[::-1], files=files[::-1])
    return replace(order, books=((books[0][0], books[1][1]), (books[1][0], books[0][1])),  # the ledgers alone
                   files=((files[0][0], files[1][1]), (files[1][0], files[0][1])))


@JOURNALS
@pytest.mark.parametrize("how", ["both tables, whole", "the ledgers alone"])
@pytest.mark.parametrize("at", [1, 2])
def test_an_order_whose_tables_are_changed_about_on_its_way_gets_no_permit(tmp_path, journal, how, at):
    """P1: paths and file numbers changed about together - the worker found its order in agreement with itself, two
    permits were given, and the first pair of books held the second table's hand. The caller gives a permit only to
    a worker that says it read the order as written and has the caller's own files open, in the caller's order."""
    host = Working()
    host.sent = lambda text: pack(swapped(unpack(text), how)) if len(host.orders) == at else text
    record, made, found, host, files = ran(tmp_path, journal, host=host)
    assert (record.outcome.status, record.outcome.code, record.outcome.hands) == ("failed", "step_failed", at - 1)
    assert given(host) == at - 1 and hands_in(files) == [at - 1, 0] and made.state == "failed" and made.result is None
    assert booked_in(files)[1] == 0 and len(host.channels) == at and isinstance(found, str)  # the second table: nothing, anywhere
    if at == 2:  # what the first call wrote is the first table's, in the first table's books
        db = sqlite3.connect(files[0][0])
        assert [row[0] for row in db.execute("SELECT session_id FROM sessions")] == ["S-hand-63"]
        db.close()
    again, _, _, host, files = ran(tmp_path, journal, host=host)  # asked again: nothing started, nothing dealt again
    assert again.outcome.status == "refused" and len(host.channels) == at and hands_in(files) == [at - 1, 0]


@JOURNALS
def test_a_worker_on_a_connection_of_its_own_is_given_its_permits(tmp_path, journal):
    """The control: every worker opens the books anew, by path, and is the caller's order on the caller's files."""
    record, made, _, host, files = ran(tmp_path, journal)
    assert (record.outcome.hands, given(host), hands_in(files), made.state) == (2, 2, [1, 1], "settled")
    db = [sqlite3.connect(src) for src, _ in files]
    assert [[row[0] for row in one.execute("SELECT session_id FROM sessions")] for one in db] == [["S-hand-63"], ["S-hand-64"]]
    for one in db:
        one.close()


def changed(text, field, value):
    """A receipt's text with one figure of the first table's settlement another."""
    receipt = unpack(text)
    number, hands, talks, permits, busted, state, result = receipt.tables[0]
    if field in ("ok", "stored", "booked", "code", "path", "hand_no"):
        result = replace(result, **{field: value})
    else:
        result = replace(result, scores=(replace(result.scores[0], **{field: value}), *result.scores[1:]))
    return pack(replace(receipt, tables=((number, hands, talks, permits, busted, state, result), *receipt.tables[1:])))


FIGURES = {"the score a big blind better": ("bb_per_100_planned", Fraction(-49)),
           "the score of another sign": ("bb_per_100_planned", Fraction(50)),
           "a deeper fall": ("max_drawdown", Fraction(1, 2)),
           "no fall": ("max_drawdown", Fraction(0)),
           "the net a cent more": ("net_cents", -99),
           "no hand stored": ("stored", 0),
           "two hands stored": ("stored", 2),
           "nothing booked": ("booked", 0),
           "booked less than nothing": ("booked", -1),
           "one entry fewer booked": ("booked", 19),
           "one entry more booked": ("booked", 21),
           "a hand stored that is no count": ("stored", True),
           "another code": ("code", "ok"),
           "at a place": ("path", "target"),
           "at a hand": ("hand_no", 1)}


@JOURNALS
@pytest.mark.parametrize("what", list(FIGURES))
def test_a_receipt_with_one_figure_of_a_seat_or_of_the_writing_changed_is_not_taken(tmp_path, journal, what):
    """P2: seat 0 of the first table lost 100 at a big blind of 200 over one planned hand: -50 a hundred, and 1/5000
    of its 500000 at the deepest. A receipt saying -49, or 1/2, or that no hand was stored, or nothing booked, was
    taken, both permits given, and the figure stood in the run's result."""
    host = Working()
    host.back = lambda event: ("done", "returned", changed(event[2], *FIGURES[what])) if len(host.receipts) == 1 else event
    record, made, _, host, files = ran(tmp_path, journal, host=host)
    assert (record.outcome.status, record.outcome.code, record.outcome.hands) == ("failed", "step_failed", 1)
    assert given(host) == 1 and hands_in(files) == [1, 0] and len(host.channels) == 1  # the second table is not begun
    assert made.state == "failed" and made.result is None


@JOURNALS
def test_the_figures_as_the_books_have_them_are_taken(tmp_path, journal):
    host = Working()
    seen = []

    def back(event):
        first = unpack(event[2]).tables[0][6]
        seen.append((first.stored, first.booked, first.scores[0].bb_per_100_planned, first.scores[0].max_drawdown))
        return ("done", "returned", changed(event[2], "stored", first.stored))  # written anew, the same
    host.back = back
    record, made, *_ = ran(tmp_path, journal, host=host)
    assert record.outcome.hands == 2 and made.state == "settled" and seen[0] == (1, 20, Fraction(-50), Fraction(1, 5000))
    assert [(one.stored, one.booked) for one in made.result] == [(1, 20), (1, 20)]


@pytest.mark.parametrize("at", [1, 2])
def test_ninety_tables_whose_first_two_are_changed_about_in_the_order_are_not_evaluated(tmp_path, at):
    """P1: WAL, thirty hands a call, the first two tables' books and files changed about in the order - 180 permits
    were given, the first store held the second table, and 90 records came back as scored."""
    from .test_evaluation_run import manifest

    given_ = manifest()
    files = files_of(tmp_path, "WAL", 90)
    books = [(opened(src), cl.CashLedger(dst)) for src, dst in files]
    path, feeds, host = str(tmp_path / "t0.db"), direct_evaluation.feed_plans(given_), Working()

    def sent(text):
        order = unpack(text)
        if len(host.orders) != at:
            return text
        return pack(replace(order, books=(order.books[1], order.books[0], *order.books[2:]),
                            files=(order.files[1], order.files[0], *order.files[2:])))

    host.sent = sent
    made = EvaluationRun(given_, direct_evaluation.SNAPSHOTS, direct_evaluation.RULES, feeds, direct_evaluation.roles_of(given_), books,
                         cl, run_id="run-e", trial_id="cash:e", live=lambda run_id, trial_id: run_in_progress(path, run_id, trial_id))
    plan = direct_evaluation.entry(path)
    asked = {"entry": plan, "run_id": "run-e", "trial_id": "cash:e", "manifest": given_, "snapshots": direct_evaluation.SNAPSHOTS,
             "rules": direct_evaluation.RULES, "plans": feeds}
    book = TrialBook(path)
    try:
        record = made.run(plan, book, "e", Budget(60, 180), supervisor=chain(host, path, files, "CASH-03 evaluation", "run-e"),
                          **measures(host, 30))
        try:
            found = evaluated(made, asked)
        except Exception as failed:  # noqa: BLE001 - whatever it is called: no records to score
            found = failed
        started = len(host.channels)
        again = made.run(plan, book, "e", Budget(60, 180), supervisor=chain(host, path, files, "CASH-03 evaluation", "run-e"),
                         **measures(host, 30))
    finally:
        book.close()
        for store, ledger in books:
            store.close()
            ledger.close()
    done = 30 * (at - 1)
    assert (record.outcome.status, record.outcome.code, record.outcome.hands) == ("failed", "step_failed", done) and given(host) == done
    assert hands_in(files) == [2] * (done // 2) + [0] * (90 - done // 2) and made.state == "failed" and started == at
    assert not (type(found) is tuple and len(found) == 90) and getattr(found, "scored", False) is not True
    assert again.outcome.status == "refused" and len(host.channels) == started


# ------------------------------------------------------------------------------------------------- review 8156346681


def units_in(ledger_path):
    """What the entries called on a ledger have left there, an entry each: its table, its hands, its events - a hand's
    results, one a seat, being the one entry that booked the hand."""
    db = sqlite3.connect(ledger_path)
    try:
        return db.execute("SELECT (SELECT count(*) FROM tables) + (SELECT count(*) FROM hands)"
                          " + (SELECT count(*) FROM events WHERE type != 'HAND_RESULT')").fetchone()[0]
    finally:
        db.close()


def plain(text, **change):
    """A receipt's text whose first table's settlement is no record of the batch path's, only something with its fields."""
    receipt = unpack(text)
    number, hands, talks, permits, busted, state, result = receipt.tables[0]
    fields = {**{name: getattr(result, name) for name in ("ok", "code", "path", "hand_no", "stored", "booked", "scores", "rake_cents")},
              **change}
    for name in [name for name, value in fields.items() if value is plain]:
        del fields[name]  # `plain` for a value: the field is left out
    return pack(replace(receipt, tables=((number, hands, talks, permits, busted, state, SimpleNamespace(**fields)), *receipt.tables[1:])))


FORMS = {"the same figures in a plain form": {},
         "a plain form that names a refusal": {"code": "rejected"},
         "a plain form without its code": {"code": plain},
         "a plain form without its counts": {"stored": plain, "booked": plain},
         "a plain form that is not ok": {"ok": False}}


@JOURNALS
@pytest.mark.parametrize("what", list(FORMS))
def test_a_settlement_on_real_books_is_the_batch_path_s_own_record_or_none(tmp_path, journal, what):
    """P2: the first table's answer written as a plain object with `code="rejected"` and `ok=True` - its type decided
    that nothing of it was checked: two permits, settled, the evidence passed, `rejected` in the result."""
    host = Working()
    host.back = lambda event: ("done", "returned", plain(event[2], **FORMS[what])) if len(host.receipts) == 1 else event
    record, made, _, host, files = ran(tmp_path, journal, host=host)
    assert (record.outcome.status, record.outcome.code, record.outcome.hands) == ("failed", "step_failed", 1)
    assert given(host) == 1 and hands_in(files) == [1, 0] and len(host.channels) == 1 and made.state == "failed" and made.result is None
    again, _, _, host, files = ran(tmp_path, journal, host=host)
    assert again.outcome.status == "refused" and len(host.channels) == 1 and hands_in(files) == [1, 0]


@JOURNALS
@pytest.mark.parametrize("change", [{"ok": False}, {"code": "rejected"}, {"ok": False, "code": "rejected", "path": "target"}])
def test_a_record_of_the_batch_path_that_contradicts_itself_is_not_taken(tmp_path, journal, change):
    host = Working()

    def back(event):
        if len(host.receipts) != 1:
            return event
        text = event[2]
        for field, value in change.items():
            text = changed(text, field, value)
        return ("done", "returned", text)

    host.back = back
    record, made, _, host, files = ran(tmp_path, journal, host=host)
    assert (record.outcome.code, record.outcome.hands, given(host), hands_in(files), made.state) == ("step_failed", 1, 1, [1, 0], "failed")


@JOURNALS
@pytest.mark.parametrize("sent", [1, 8, 14, 19])
def test_a_table_whose_booking_was_begun_before_is_finished_and_its_fewer_entries_are_the_ledger_s_own(tmp_path, journal, sent, monkeypatch):
    """The lawful control: an earlier run's worker stored the first table's hand and was cut off after `sent` entries
    of its ledger. Another run on the same books stores nothing new for that table and books the rest: 0 and
    20 - sent, as its ledger shows - and is taken."""
    import database.cash_rebuy_batch as batch

    real, calls = batch._send, []

    def cut(ledger, step):
        if threading.current_thread() is not threading.main_thread():
            calls.append(1)
            if len(calls) > sent:
                raise OSError("MARK-7")
        return real(ledger, step)

    monkeypatch.setattr(batch, "_send", cut)
    record, made, _, _, files = ran(tmp_path, journal)
    assert (record.outcome.status, record.outcome.hands, made.state, hands_in(files)) == ("failed", 1, "failed", [1, 0])
    monkeypatch.setattr(batch, "_send", real)
    os.remove(tmp_path / "t0.db")  # another trial book: another run, on the books the first left
    seen = []
    host = Working()

    def back(event):
        seen.append([(one[6].stored, one[6].booked) for one in unpack(event[2]).tables if one[6] is not None])
        return event

    host.back = back
    had = units_in(files[0][1])  # what the entries that arrived left: fewer than were sent for - some went to a copy first
    assert 0 < had < 20
    record, made, _, host, files = ran(tmp_path, journal, host=host)
    assert (record.outcome.hands, made.state, hands_in(files)) == (2, "settled", [1, 1])
    assert seen == [[(0, 20 - had)], [(1, 20)]] and [(one.stored, one.booked) for one in made.result] == [(0, 20 - had), (1, 20)]
    assert units_in(files[0][1]) == 20 == units_in(files[1][1])


@JOURNALS
def test_fewer_entries_than_the_ledger_shows_are_not_taken_after_a_lawful_start_either(tmp_path, journal, monkeypatch):
    import database.cash_rebuy_batch as batch

    real, calls = batch._send, []

    def cut(ledger, step):
        if threading.current_thread() is not threading.main_thread():
            calls.append(1)
            if len(calls) > 8:
                raise OSError("MARK-7")
        return real(ledger, step)

    monkeypatch.setattr(batch, "_send", cut)
    ran(tmp_path, journal)
    monkeypatch.setattr(batch, "_send", real)
    os.remove(tmp_path / "t0.db")
    host = Working()
    files = files_of(tmp_path, journal)
    left = 20 - units_in(files[0][1])
    assert 0 < left < 20
    host.back = lambda event: ("done", "returned", changed(event[2], "booked", left - 1)) if len(host.receipts) == 1 else event
    record, made, _, host, _ = ran(tmp_path, journal, host=host)
    assert (record.outcome.code, record.outcome.hands, given(host), made.state) == ("step_failed", 1, 1, "failed")


# ------------------------------------------------------------------------------------------------- review 8156797047


@JOURNALS
@pytest.mark.parametrize("which, change", [
    (1, "UPDATE events SET bank_after_cents = bank_after_cents + 1 WHERE type = 'CLOSE' AND trajectory_id = (SELECT min(trajectory_id) FROM events)"),
    (0, "UPDATE hands SET hand_no = hand_no"),  # the store: written to, and nothing in it another
])
def test_books_of_a_table_this_call_was_not_to_write_that_were_written_to_all_the_same(tmp_path, journal, which, change):
    """P1: while the second table's call ran, one cent in a row of the first table's ledger was changed by another
    connection - no row more, no row fewer. The receipt was taken, the run settled, the evidence passed."""
    host = Working()
    files = files_of(tmp_path, journal)

    def back(event):
        if len(host.receipts) == 2:
            db = sqlite3.connect(files[0][which])
            assert db.execute(change).rowcount >= 1
            db.commit()
            db.close()
        return event

    host.back = back
    record, made, found, host, files = ran(tmp_path, journal, host=host)
    assert (record.outcome.status, record.outcome.code, record.outcome.hands) == ("failed", "step_failed", 2)
    assert given(host) == 2 and hands_in(files) == [1, 1] and made.state == "failed" and made.result is None and isinstance(found, str)
    again, _, _, host, files = ran(tmp_path, journal, host=host)
    assert again.outcome.status == "refused" and len(host.channels) == 2 and hands_in(files) == [1, 1]


# ------------------------------------------------------------------------------------------------- review 8157444699


@JOURNALS
@pytest.mark.parametrize("which, change", [
    (1, "DELETE FROM events WHERE type = 'HAND_RESULT' AND seq = 2 AND trajectory_id = 'hand-63-P0'"),  # a seat's result gone: as many entries as before
    (1, "UPDATE events SET bank_after_cents = bank_after_cents + 1 WHERE type = 'CLOSE' AND seq = 3 AND trajectory_id = 'hand-63-P0'"),  # no row more or fewer
])
def test_a_table_just_settled_whose_books_are_not_the_plan_s_is_not_taken(tmp_path, journal, which, change):
    """P1: as the first table's receipt came back, a seat's result was taken out of that table's ledger, or its
    closing amount moved a cent. Both permits were given, the run settled, the evidence passed."""
    host = Working()
    files = files_of(tmp_path, journal)

    def back(event):
        if len(host.receipts) == 1 and not host.__dict__.get("spoiled"):
            host.spoiled = True
            db = sqlite3.connect(files[0][which])
            assert db.execute(change).rowcount == 1
            db.commit()
            db.close()
        return event

    host.back = back
    record, made, found, host, files = ran(tmp_path, journal, host=host)
    assert (record.outcome.status, record.outcome.code, record.outcome.hands) == ("failed", "step_failed", 1)
    assert given(host) == 1 and hands_in(files) == [1, 0] and made.state == "failed" and made.result is None and isinstance(found, str)
    again, _, _, host, files = ran(tmp_path, journal, host=host)
    assert again.outcome.status == "refused" and len(host.channels) == 1 and hands_in(files) == [1, 0]


# ------------------------------------------------------------------------------------------------- review 8158505423


def another_hand(path, scratch, journal):
    """The one hand in the store at `path` made another, as lawful and of the same amounts: no flop was seen, so
    the same play from another seed's deck is a hand the record's own check passes. It is written by the store
    itself into a store of its own, and its rows are put in the place of the first's. What was changed."""
    from database.hand_record import dumps, loads, verify
    from tests.test_hand_record import shuffled

    db = sqlite3.connect(path)
    (session, text), = db.execute("SELECT session_id, record FROM hands").fetchall()
    record = loads(text)
    assert record["board"] == []
    other = {**record, "seed": 60, "deck": shuffled(60)}
    assert verify(other).ok and dumps(other) != text
    scratch.mkdir()
    fresh(scratch, journal)
    made = opened(str(scratch / "hands.db"))
    assert made.submit(session, other).status == "accepted"
    made.close()
    db.execute("ATTACH ? AS made", (str(scratch / "hands.db"),))
    changed = 0
    for table in ("hand_cards", "hand_steps", "hand_seats", "hands"):
        db.execute(f"DELETE FROM main.{table}")
    for table in ("hands", "hand_cards", "hand_steps", "hand_seats"):
        changed += db.execute(f"INSERT INTO main.{table} SELECT * FROM made.{table}").rowcount
    db.commit()
    db.close()
    check = opened(path)  # the store, opened anew, finds nothing wrong with itself
    assert [dumps(one) for one in check.records(session)] == [dumps(other)]
    check.close()
    return changed


@JOURNALS
def test_a_table_just_settled_whose_stored_hand_is_another_of_the_same_amounts_is_not_taken(tmp_path, journal):
    """P1: as the first table's receipt came back its stored hand was made another lawful hand of the same amounts.
    The ledger and the receipt were as before, the sums agreed: both permits given, settled, the evidence passed."""
    host = Working()
    files = files_of(tmp_path, journal)

    def back(event):
        if len(host.receipts) == 1 and not host.__dict__.get("spoiled"):
            host.spoiled = True
            assert another_hand(files[0][0], tmp_path / "other", journal) > 50
        return event

    host.back = back
    record, made, found, host, files = ran(tmp_path, journal, host=host)
    assert (record.outcome.status, record.outcome.code, record.outcome.hands) == ("failed", "step_failed", 1)
    assert given(host) == 1 and hands_in(files) == [1, 0] and made.state == "failed" and made.result is None and isinstance(found, str)
    again, _, _, host, files = ran(tmp_path, journal, host=host)
    assert again.outcome.status == "refused" and len(host.channels) == 1 and hands_in(files) == [1, 0]


# ------------------------------------------------------------------------------------------------- CASH-05B


def evaluation_through_the_chain(tmp_path, chunk, host=None, reads_back=None, first=None, **change):
    """Ninety tables of two hands on real books, `chunk` hands a call, every call a worker of its own: counted."""
    from training import cash_flow
    from training import chunk_handover as handover

    from .test_evaluation_run import manifest

    given_ = manifest(**change)
    files = files_of(tmp_path, "DELETE", 90)
    books = [(opened(src), cl.CashLedger(dst)) for src, dst in files]
    path, feeds, host = str(tmp_path / "t0.db"), direct_evaluation.feed_plans(given_), host or Working()
    made = EvaluationRun(given_, direct_evaluation.SNAPSHOTS, direct_evaluation.RULES, feeds, direct_evaluation.roles_of(given_), books,
                         cl, run_id="run-e", trial_id="cash:e", live=lambda run_id, trial_id: run_in_progress(path, run_id, trial_id))
    plan = direct_evaluation.entry(path)
    asked = {"entry": plan, "run_id": "run-e", "trial_id": "cash:e", "manifest": given_, "snapshots": direct_evaluation.SNAPSHOTS,
             "rules": direct_evaluation.RULES, "plans": feeds}
    counts = {"taken": 0, "read back": 0, "dealt again by the parent": 0, "dealt again by workers": 0, "dealt": 0, "opened": 0,
              "files read before permits": 0, "files read where the books stand": 0, "counts where the books stand": 0}
    inside = []
    readings = (handover._raw, handover._looked, Handing._marks)

    def raw(path):
        counts["files read before permits" if inside else "files read where the books stand"] += 1
        return readings[0](path)

    def looked(path, query):
        counts["counts where the books stand"] += 1
        return readings[1](path, query)

    def marks(self, run, upto):
        inside.append(1)
        try:
            return readings[2](self, run, upto)
        finally:
            inside.pop()

    parent = threading.get_ident()
    real = (EvaluationRun._take, Handing._reads_back, cash_flow.FullFlow._next, handover._open_pair)

    def open_pair(*args):
        counts["opened"] += 1
        return real[3](*args)

    def take(self, receipt):
        counts["taken"] += threading.get_ident() == parent
        return real[0](self, receipt)

    read = reads_back or real[1]

    def reads_back(run, number, result):
        counts["read back"] += 1
        return read(run, number, result)

    def deal(self, permit):
        code = real[2](self, permit)
        # a hand dealt with leave asked of nobody is one dealt again (`_adopt`); with the guard's, one dealt anew
        again = getattr(permit, "__name__", "") == "<lambda>"
        if code is None:
            counts["dealt" if not again else "dealt again by the parent" if threading.get_ident() == parent else "dealt again by workers"] += 1
        return code

    if first:
        first(made, books)
    EvaluationRun._take, Handing._reads_back, cash_flow.FullFlow._next = take, staticmethod(reads_back), deal
    handover._open_pair = open_pair
    handover._raw, handover._looked, Handing._marks = raw, looked, marks
    book = TrialBook(path)
    try:
        record = made.run(plan, book, "e", Budget(60, 180), supervisor=chain(host, path, files, "CASH-03 evaluation", "run-e"),
                          **measures(host, chunk))
        try:
            found = evaluated(made, asked)
        except BadEvidence as failed:
            found = failed.code
    finally:
        EvaluationRun._take, Handing._reads_back, cash_flow.FullFlow._next = real[0], staticmethod(real[1]), real[2]
        handover._open_pair = real[3]
        handover._raw, handover._looked, Handing._marks = readings
        book.close()
        for store, ledger in books:
            store.close()
            ledger.close()
    return record, made, found, host, files, counts


def test_a_worker_is_sent_and_deals_again_only_the_hands_of_the_table_not_yet_settled(tmp_path):
    """Reviews 8162722153, 8164055107: 180 hands, seven a call, 26 calls. Every order carried every receipt before
    it - 325 of them, 2275 hands dealt again by workers that had seven new ones to deal. Then the receipts that
    reached a table not settled were sent whole: 13 of them, 91 hands, 78 of those at tables long settled. Counted,
    not timed."""
    from .test_evaluation_run import manifest

    (tmp_path / "here").mkdir()
    _, _, wanted, _ = direct_evaluation.ran(tmp_path / "here", manifest(), chunk=30)
    record, made, found, host, files, counts = evaluation_through_the_chain(tmp_path, 7)
    orders = [unpack(text) for text in host.orders]
    assert host.failures == [] and record.outcome.hands == 180 == given(host) and len(orders) == 26 == len(host.channels)
    assert found == wanted and hands_in(files) == [2] * 90 and made.state == "settled"  # the whole evaluation, verified whole
    # Sent: a call that left a table with one hand of two is followed by an order with one receipt - 13 of the 26 -
    # and that receipt is of the one table begun, its one hand, and nothing of a table that is settled.
    assert [len(order.receipts) for order in orders] == [0, 1] * 13
    assert [order.resume[0] for order in orders] == [(7 * n) // 2 for n in range(26)]
    sent = [(order.resume, unpack(order.receipts[0])) for order in orders if order.receipts]
    for (done, permits), receipt in sent:
        (number, hands, _, _, _, state, _), = receipt.tables
        assert (number, len(hands), state, receipt.permits) == (done, 1, "open", (done + 1,)) and receipt.before == (done, len(permits))
        assert set(permits) == set(range(1, done + 1))  # the permits of the settled tables, and of them alone
    # Dealt again by workers: 13 hands, each at the table not settled; at a settled table, none (was 78 of 91).
    assert counts["dealt again by workers"] == 13 and counts["dealt"] == 180
    # The parent: every receipt taken over in order, every hand of it dealt again once; every table read back when
    # it settles, and all ninety once more before the run is called settled.
    assert counts["taken"] == 26 and counts["dealt again by the parent"] == 180 and counts["read back"] == 90 + 90
    # What a worker opens is another count, and is as it was: every worker opens the ninety pairs it is held to.
    assert counts["opened"] == 26 * 90
    # The parent's readings of the files, each on a connection opened for it (review 8168442794; counted, not timed):
    # before every permit, both files of every table settled before the call - 2 x tables settled x hands of the call,
    # call by call; and where the books stand, before and after each of 26 calls and twice in the last look, both
    # files of all ninety tables whole, and a count from each.
    assert counts["files read before permits"] == 15486 == sum(2 * (first // 2) * min(7, 180 - first) for first in range(0, 180, 7))
    assert counts["files read where the books stand"] == counts["counts where the books stand"] == 9720 == 2 * 90 * (2 * 26 + 2)


@pytest.mark.parametrize("how, at", [("said to stand further on", 2), ("said to stand further on", 3), ("said to stand further back", 2),
                                     ("said to stand further back", 3), ("a permit more", 2), ("a permit more", 3),
                                     ("the receipt left out", 2)])  # (the third order has none: it starts between two tables)
def test_an_order_that_says_another_place_to_start_from_gets_no_permit(tmp_path, how, at):
    host = Working()

    def sent(text):
        if len(host.orders) != at:
            return text
        order = unpack(text)
        done, permits = order.resume
        if how == "said to stand further on":
            return pack(replace(order, resume=(done + 1, (*permits, done + 1, done + 1)), receipts=()))
        if how == "said to stand further back":
            return pack(replace(order, resume=(done - 1, tuple(n for n in permits if n < done))))
        if how == "the receipt left out":
            return pack(replace(order, receipts=()))
        return pack(replace(order, resume=(done, (*permits, done + 1))))

    host.sent = sent
    record, made, found, host, files, _ = evaluation_through_the_chain(tmp_path, 7, host)
    done = 7 * (at - 1)
    assert (record.outcome.status, record.outcome.code, record.outcome.hands) == ("failed", "step_failed", done) and given(host) == done
    assert made.state == "failed" and len(host.channels) == at and isinstance(found, str) and sum(hands_in(files)) == done - done % 2


# ------------------------------------------------------------------------------------------------- review 8164055107


def hand_taken_out(path, scratch, journal):
    db = sqlite3.connect(path)
    for table in ("hand_cards", "hand_steps", "hand_seats", "hands"):
        db.execute(f"DELETE FROM {table}")
    db.commit()
    db.close()


def close_a_cent_more(path, scratch, journal):
    db = sqlite3.connect(path)
    (row,), = db.execute("SELECT rowid FROM events WHERE type = 'CLOSE' LIMIT 1").fetchall()
    assert db.execute("UPDATE events SET bank_after_cents = bank_after_cents + 1 WHERE rowid = ?", (row,)).rowcount == 1
    db.commit()
    db.close()


BETWEEN = pytest.mark.parametrize("which, change", [(0, another_hand), (0, hand_taken_out), (1, close_a_cent_more)])


def before_call(monkeypatch, number, then):
    """Do `then` as the `number`th call is handed on, before anything of it is read."""
    real, calls = Handing.call, []

    def call(self, *args):
        calls.append(1)
        if len(calls) == number:
            then()
        return real(self, *args)

    monkeypatch.setattr(Handing, "call", call)
    return calls


@JOURNALS
@BETWEEN
def test_a_settled_table_changed_between_two_calls_starts_no_other(tmp_path, journal, which, change, monkeypatch):
    """P1: the first table's receipt was taken over; before the second call another connection made its stored hand
    another of the same amounts, took it out, or moved a closing amount a cent. Where the books stood was read anew
    for each call and held to nothing: both permits, settled, the evidence passed."""
    files = files_of(tmp_path, journal)
    before_call(monkeypatch, 2, lambda: change(files[0][which], tmp_path / "other", journal))
    record, made, found, host, files = ran(tmp_path, journal)
    assert (record.outcome.status, record.outcome.code, record.outcome.hands, record.outcome.cpu_ms) == ("failed", "step_failed", 1, 10)
    assert given(host) == 1 and len(host.channels) == 1 and made.state == "failed" and made.result is None and isinstance(found, str)
    assert hands_in(files)[1] == 0 and units_in(files[1][1]) == 0  # the second table: nothing written
    monkeypatch.undo()
    again, _, _, host, files = ran(tmp_path, journal, host=host)
    assert again.outcome.status == "refused" and len(host.channels) == 1 and hands_in(files)[1] == 0


@JOURNALS
@BETWEEN
def test_a_settled_table_changed_as_the_last_receipt_is_taken_is_no_settled_run(tmp_path, journal, which, change, monkeypatch):
    """... and changed after the last call's books were read, there is nothing after to see it but the last look."""
    files = files_of(tmp_path, journal)
    real, takes = ScenarioRun._take, []

    def take(self, receipt):
        code = real(self, receipt)
        takes.append(code)
        if len(takes) == 2 and threading.get_ident() == main:
            change(files[0][which], tmp_path / "other", journal)
        return code

    main = threading.get_ident()
    monkeypatch.setattr(ScenarioRun, "_take", take)
    record, made, found, host, files = ran(tmp_path, journal)
    assert (record.outcome.status, record.outcome.code, record.outcome.hands, record.outcome.cpu_ms) == ("failed", "step_failed", 2, 20)
    assert given(host) == 2 and made.state == "failed" and made.result is None and isinstance(found, str)


@JOURNALS
def test_the_last_look_that_cannot_read_is_no_settled_run(tmp_path, journal, monkeypatch):
    real, calls = Handing._reads_back, []

    def reads_back(run, number, result):
        calls.append(number)
        if len(calls) > 2:
            raise sqlite3.OperationalError("disk I/O error")
        return real(run, number, result)

    monkeypatch.setattr(Handing, "_reads_back", staticmethod(reads_back))
    record, made, found, host, files = ran(tmp_path, journal)
    assert calls == [0, 1, 0] and (record.outcome.status, record.outcome.hands, record.outcome.cpu_ms) == ("failed", 2, 20)
    assert given(host) == 2 and made.state == "failed" and isinstance(found, str) and hands_in(files) == [1, 1]
    monkeypatch.undo()
    again, _, _, host, files = ran(tmp_path, journal, host=host)
    assert again.outcome.status == "refused" and given(host) == 2 and hands_in(files) == [1, 1]


@JOURNALS
@pytest.mark.parametrize("chunk", [1, 2])
def test_with_hands_to_spare_the_run_that_is_settled_ends_as_it_does_called_here(tmp_path, journal, chunk):
    """P1: with every table settled and a hand of the budget left, the guard calls once more for a run that asks
    for nothing. The worker stood after the last table, still open, and found the run empty: `step_failed`."""
    (tmp_path / "here").mkdir()
    (tmp_path / "there").mkdir()
    _, _, wanted, _ = direct.ran(tmp_path / "here", journal, chunk)
    record, made, found, host, files = ran(tmp_path / "there", journal, chunk, budget=Budget(60, 3))
    assert host.failures == [] and (record.outcome.status, record.outcome.code, record.outcome.hands) == ("completed", "completed", 2)
    assert given(host) == 2 and record.outcome.cpu_ms == 20 and hands_in(files) == [1, 1] and made.state == "settled"
    assert found == wanted and made.permits == (1, 2)
    last = unpack(host.orders[-1])
    assert last.resume == (2, (1, 2)) and last.receipts == () and host.channels[-1].answers == []  # asked for nothing
    assert [units_in(dst) for _, dst in files] == [units_in(str(tmp_path / "here" / f"books-{n}" / "ledger.db")) for n in range(2)]


@JOURNALS
@pytest.mark.parametrize("how", ["said to be settled", "said to be settled, with its permits"])
def test_an_order_that_says_the_run_is_settled_when_it_is_not_gets_no_permit_and_no_settled_run(tmp_path, journal, how):
    host = Working()

    def sent(text):
        if len(host.orders) != 2:
            return text
        order = unpack(text)
        return pack(replace(order, resume=(2, (1, 2) if how.endswith("permits") else (1,)), receipts=()))

    host.sent = sent
    record, made, found, host, files = ran(tmp_path, journal, host=host)
    assert (record.outcome.status, record.outcome.code, record.outcome.hands) == ("failed", "step_failed", 1)
    assert given(host) == 1 and hands_in(files) == [1, 0] and made.state == "failed" and isinstance(found, str)


def test_ten_tables_that_ran_out_end_the_evaluation_as_they_do_called_here(tmp_path):
    """P1: principal 39999 - ten tables end at their first hand, 170 hands of the 180 planned. The 26th order stood
    after all ninety tables with ten hands of the budget unasked: `run_empty`, and no report."""
    from .test_evaluation_run import manifest

    (tmp_path / "here").mkdir()
    there, _, wanted, _ = direct_evaluation.ran(tmp_path / "here", manifest(principal=39999), chunk=7)
    record, made, found, host, files, counts = evaluation_through_the_chain(tmp_path, 7, principal=39999)
    assert host.failures == [] and (record.outcome.status, record.outcome.code, record.outcome.hands) == ("completed", "completed", 170)
    assert record.outcome.hands == there.outcome.hands == given(host) and record.outcome.cpu_ms == 1700 and made.state == "settled"
    assert found == wanted and found[0]["scored"] is True and sum(hands_in(files)) == 170  # scored on the 180 planned, as called here
    assert sorted(set(hands_in(files))) == [1, 2] and hands_in(files).count(1) == 10
    last = unpack(host.orders[-1])
    assert last.resume[0] == 90 and len(last.resume[1]) == 170 and last.receipts == () and host.channels[-1].answers == []
    # nothing dealt anew or written by the closing call; every table read back as it settled, all once more at
    # each time the run was found settled
    assert counts["dealt"] == 170 and counts["dealt again by the parent"] == 170 and counts["read back"] % 90 == 0


def test_a_hand_taken_out_of_a_settled_table_between_two_calls_of_seven_hands_is_no_evaluation(tmp_path, monkeypatch):
    """Review 8164316715: ninety tables, seven hands a call. With two calls confirmed - fourteen hands, seven tables
    settled - the first table's first hand was taken out of its store by another connection. 180 permits, settled,
    scored, on 179 hands."""
    files = files_of(tmp_path, "DELETE", 90)

    def take_out():
        db = sqlite3.connect(files[0][0])
        for table in ("hand_cards", "hand_steps", "hand_seats", "hands"):
            db.execute(f"DELETE FROM {table} WHERE hand_no = 1")
        db.commit()
        db.close()

    before_call(monkeypatch, 3, take_out)
    record, made, found, host, files, counts = evaluation_through_the_chain(tmp_path, 7)
    assert (record.outcome.status, record.outcome.code, record.outcome.hands, record.outcome.cpu_ms) == ("failed", "step_failed", 14, 140)
    assert given(host) == 14 and len(host.channels) == 2 and made.state == "failed" and isinstance(found, str)  # no report
    assert hands_in(files) == [1] + [2] * 6 + [0] * 83 and counts["dealt"] == 14  # nothing written after


# ------------------------------------------------------------------------------------------------- review 8165075743


def first_hand_out(path, scratch, journal):
    db = sqlite3.connect(path)
    assert db.execute("DELETE FROM hands WHERE hand_no = 1").rowcount == 1
    db.commit()
    db.close()


def in_the_last_round(monkeypatch, at, then):
    """Do `then` as the parent's reading of the books comes to its `at`th reading, before that is done."""
    real, calls = Handing._reads_back, []

    def reads_back(run, number, result):
        calls.append(number)
        if len(calls) == at:
            then()
        return real(run, number, result)

    monkeypatch.setattr(Handing, "_reads_back", staticmethod(reads_back))
    return calls


def folder_aside(path, scratch, journal):
    aside(scratch.parent, journal)


@JOURNALS
@pytest.mark.parametrize("which, change", [(0, another_hand), (0, first_hand_out), (1, close_a_cent_more), (0, folder_aside)])
def test_a_table_changed_once_the_last_look_has_read_it_is_no_settled_run(tmp_path, journal, which, change, monkeypatch):
    """P1: the last look held the books to where they stood, once, and then read them table by table: the first
    table, read, was free to change while the second was read. Settled, the evidence passed, a hand short."""
    files = files_of(tmp_path, journal)
    calls = in_the_last_round(monkeypatch, 4, lambda: change(files[0][which], tmp_path / "other", journal))
    record, made, found, host, files = ran(tmp_path, journal)
    assert calls == [0, 1, 0, 1]  # each table as it settles; then both once more, and the first is changed after its turn
    assert (record.outcome.status, record.outcome.code, record.outcome.hands, record.outcome.cpu_ms) == ("failed", "step_failed", 2, 20)
    assert given(host) == 2 and made.state == "failed" and made.result is None and isinstance(found, str)
    monkeypatch.undo()
    if change is not folder_aside:
        again, _, _, host, files = ran(tmp_path, journal, host=host)
        assert again.outcome.status == "refused" and given(host) == 2 and len(host.channels) == 2


@JOURNALS
def test_the_last_look_with_nothing_changed_is_the_settled_run(tmp_path, journal, monkeypatch):
    calls = in_the_last_round(monkeypatch, 4, lambda: None)
    record, made, found, _, files = ran(tmp_path, journal)
    assert calls == [0, 1, 0, 1] and (record.outcome.status, record.outcome.hands) == ("stopped", 2) and made.state == "settled"
    assert type(found) is tuple and hands_in(files) == [1, 1]


def test_ninety_tables_whose_first_loses_a_hand_once_the_last_look_has_read_it_are_not_scored(tmp_path, monkeypatch):
    """... ninety tables, seven hands a call: 180 permits, 179 hands in the stores, ninety tables scored."""
    files = files_of(tmp_path, "DELETE", 90)
    real, calls = Handing._reads_back, []

    def reads_back(run, number, result):
        calls.append(number)
        if len(calls) == 92:  # ninety as the tables settled; the last look has read table 0 and comes to table 1
            first_hand_out(files[0][0], None, "DELETE")
        return real(run, number, result)

    record, made, found, host, files, _ = evaluation_through_the_chain(tmp_path, 7, reads_back=reads_back)
    assert calls[90:92] == [0, 1] and (record.outcome.status, record.outcome.hands, record.outcome.cpu_ms) == ("failed", 180, 1800)
    assert given(host) == 180 and sum(hands_in(files)) == 179 and made.state == "failed" and isinstance(found, str)  # no report


def aside(tmp_path, journal):
    """The first table's folder moved away, and new empty files of the same journal mode made where it was."""
    (tmp_path / "books-0").rename(tmp_path / "books-0-aside")
    (tmp_path / "books-0").mkdir()
    fresh(tmp_path / "books-0", journal)


@JOURNALS
@pytest.mark.parametrize("at, hands", [(1, 1), (2, 2)])
def test_other_files_put_in_the_place_of_a_table_s_are_no_settled_run(tmp_path, journal, at, hands):
    """P1 (with review 8164316715): the first table's files moved aside as a receipt came back and empty ones made in
    their place: the connections held went on being read, and the run settled over a path with nothing in it."""
    host = Working()
    files_of(tmp_path, journal)

    def back(event):
        if len(host.receipts) == at and not host.__dict__.get("spoiled"):
            host.spoiled = True
            aside(tmp_path, journal)
        return event

    host.back = back
    record, made, found, host, files = ran(tmp_path, journal, host=host)
    assert (record.outcome.status, record.outcome.code, record.outcome.hands, record.outcome.cpu_ms) == ("failed", "step_failed", hands, 10 * hands)
    assert given(host) == hands and made.state == "failed" and isinstance(found, str)
    assert hands_in(files) == [0, hands - 1] and units_in(files[0][1]) == 0  # nothing written to what was put there


@JOURNALS
def test_a_settled_table_changed_on_the_parent_s_own_connection_between_two_calls_starts_no_other(tmp_path, journal, monkeypatch):
    """... and what the parent's own connection commits moves no mark it reads of the file: the second hand was given
    leave for, and the last look refused."""
    real, calls = Handing.call, []

    def call(self, step, *args):
        calls.append(1)
        if len(calls) == 2:
            db = step.__self__._books[0][1]._db
            (row,), = db.execute("SELECT rowid FROM events WHERE type = 'CLOSE' LIMIT 1").fetchall()
            assert db.execute("UPDATE events SET bank_after_cents = bank_after_cents + 1 WHERE rowid = ?", (row,)).rowcount == 1
            db.commit()
        return real(self, step, *args)

    monkeypatch.setattr(Handing, "call", call)
    record, _, _, host, files = ran(tmp_path, journal)
    assert (record.outcome.status, record.outcome.code, record.outcome.hands, record.outcome.cpu_ms) == ("failed", "step_failed", 1, 10)
    assert given(host) == 1 and len(host.channels) == 1 and hands_in(files) == [1, 0] and units_in(files[1][1]) == 0


# ------------------------------------------------------------------------------------------------- review 8165616073


def a_cent_more_on(db):
    (row,), = db.execute("SELECT min(rowid) FROM events WHERE type = 'CLOSE'").fetchall()
    assert db.execute("UPDATE events SET bank_after_cents = bank_after_cents + 1 WHERE rowid = ?", (row,)).rowcount == 1
    db.commit()


def as_a_receipt_comes_back(monkeypatch, host, number, then):
    """Do `then(run)` - the parent's run, its own connections - when the host hears the `number`th worker return."""
    real, runs = Handing.call, []

    def call(self, step, *args):
        runs.append(step.__self__)
        return real(self, step, *args)

    def back(event):
        if len(host.receipts) == number and not host.__dict__.get("spoiled"):
            host.spoiled = True
            then(runs[-1])
        return event

    monkeypatch.setattr(Handing, "call", call)
    host.back = back


def three(tmp_path, journal, host):
    """Three scenarios of a hand each on real books, a hand a call, a budget of three hands."""
    from .test_cash_scenarios import planned

    files = files_of(tmp_path, journal, 3)
    books = [(opened(src), cl.CashLedger(dst)) for src, dst in files]
    scenarios = [replace(one, plan=direct.FeedPlan("S-" + one.label, one.table, 1, direct.FEED_RULES, one.plan.seats, 2))
                 for one in planned(labels=("hand-63", "hand-64", "hand-65"))]
    path = str(tmp_path / "t0.db")
    made = ScenarioRun(ROOT, scenarios, roles_of(scenarios), GROUPS, books, cl, run_id="run-1", trial_id="cash:a",
                       live=lambda run_id, trial_id: run_in_progress(path, run_id, trial_id))
    book = TrialBook(path)
    try:
        record = made.run(entry(path), book, "a", Budget(60, 3), supervisor=chain(host, path, files), **measures(host, 1))
        return record, made, host, files
    finally:
        book.close()
        for store, ledger in books:
            store.close()
            ledger.close()


@JOURNALS
@pytest.mark.parametrize("whose", ["the parent's own connection", "another connection", "nobody"])
def test_a_settled_table_changed_as_a_later_receipt_comes_back_is_not_taken_into_where_the_books_stand(tmp_path, journal, whose, monkeypatch):
    """P1: what the parent's connections had themselves changed was read and held to nothing as a receipt was taken:
    a closing amount of the first table moved a cent on the parent's own connection as the second table's receipt
    came back became where the books stood, and the third hand was given leave for."""
    host = Working()

    def then(run):
        if whose == "the parent's own connection":
            a_cent_more_on(run._books[0][1]._db)
        elif whose == "another connection":
            db = sqlite3.connect(files_of(tmp_path, journal, 3)[0][1])
            a_cent_more_on(db)
            db.close()

    as_a_receipt_comes_back(monkeypatch, host, 2, then)
    record, made, host, files = three(tmp_path, journal, host)
    if whose == "nobody":
        assert (record.outcome.status, record.outcome.hands, record.outcome.cpu_ms) == ("stopped", 3, 30) and made.state == "settled"
        assert hands_in(files) == [1, 1, 1]
        return
    assert (record.outcome.status, record.outcome.code, record.outcome.hands, record.outcome.cpu_ms) == ("failed", "step_failed", 2, 20)
    assert given(host) == 2 and made.state == "failed" and hands_in(files) == [1, 1, 0] and units_in(files[2][1]) == 0


@pytest.mark.parametrize("whose", ["the parent's own connection", "another connection"])
def test_ninety_tables_whose_first_is_changed_as_the_second_receipt_comes_back_stop_there(tmp_path, whose, monkeypatch):
    """... ninety tables, seven hands a call: on the parent's own connection, 180 permits and every hand written
    before the last look refused."""
    host = Working()

    def then(run):
        db = run._books[0][1]._db if whose == "the parent's own connection" else sqlite3.connect(files_of(tmp_path, "DELETE", 90)[0][1])
        a_cent_more_on(db)

    as_a_receipt_comes_back(monkeypatch, host, 2, then)
    record, made, found, host, files, counts = evaluation_through_the_chain(tmp_path, 7, host)
    assert (record.outcome.status, record.outcome.code, record.outcome.hands, record.outcome.cpu_ms) == ("failed", "step_failed", 14, 140)
    assert given(host) == 14 and made.state == "failed" and isinstance(found, str) and sum(hands_in(files)) == 14 and counts["dealt"] == 14


@JOURNALS
@pytest.mark.parametrize("table", [0, 1])
def test_files_put_in_the_place_of_a_table_s_once_the_run_has_told_its_files_start_nothing(tmp_path, journal, table):
    """P1: the run told its files apart as it was prepared; a supervisor made after held its paths to what they were
    by then. A table's folder moved aside in between, empty files in its place: permits given, the new files written."""
    files = files_of(tmp_path, journal)
    books = [(opened(src), cl.CashLedger(dst)) for src, dst in files]
    path, scenarios, host = str(tmp_path / "t0.db"), direct.stored_plan(), Working()
    made = ScenarioRun(ROOT, scenarios, roles_of(scenarios), GROUPS, books, cl, run_id="run-1", trial_id="cash:a",
                       live=lambda run_id, trial_id: run_in_progress(path, run_id, trial_id))
    assert made.prepared() is None
    (tmp_path / f"books-{table}").rename(tmp_path / f"books-{table}-aside")
    (tmp_path / f"books-{table}").mkdir()
    fresh(tmp_path / f"books-{table}", journal)
    book = TrialBook(path)
    try:
        record = made.run(entry(path), book, "a", Budget(60, 2), supervisor=chain(host, path, files), **measures(host, 1))
    finally:
        book.close()
        for store, ledger in books:
            store.close()
            ledger.close()
    assert (record.outcome.status, record.outcome.code, record.outcome.hands, record.outcome.cpu_ms) == ("failed", "step_failed", 0, 0)
    assert given(host) == 0 and host.channels == [] and hands_in(files) == [0, 0] and [units_in(dst) for _, dst in files] == [0, 0]
    assert hands_in([(str(tmp_path / f"books-{table}-aside" / "hands.db"), None)]) == [0]


# ------------------------------------------------------------------------------------------------- review 8166177579


def a_cent_more_that_the_parent_does_not_see(run, files, kept):
    """A statement of the parent's own on the first table's ledger, read to its first row and left open - the
    connection goes on seeing the ledger as it was then - and a closing amount moved a cent by another connection."""
    db = run._books[0][1]._db
    cursor = db.execute("SELECT rowid FROM events ORDER BY rowid")
    assert cursor.fetchone() is not None and db.in_transaction is False
    kept.append(cursor)
    seen = "SELECT sum(bank_after_cents) FROM events WHERE type = 'CLOSE'"
    before = db.execute(seen).fetchone()
    close_a_cent_more(files[0][1], None, "WAL")
    other = sqlite3.connect(files[0][1])
    assert db.execute(seen).fetchone() == before and other.execute(seen).fetchone() == (before[0] + 1,)
    other.close()


@pytest.mark.parametrize("when, hands", [("before the second call", 1), ("in the last look", 2)])
def test_a_settled_table_changed_where_the_parent_s_connection_still_sees_it_as_it_was_is_no_settled_run(tmp_path, when, hands, monkeypatch):
    """P1 (write-ahead log): where the books stood and what they held was read on the run's own connections. One
    with a statement left open saw the first table unmoved after a closing amount was a cent more: both permits,
    settled, the evidence passed."""
    files, kept, runs = files_of(tmp_path, "WAL"), [], []
    real_call, real_read, reads = Handing.call, Handing._reads_back, []

    def call(self, step, *args):
        runs.append(step.__self__)
        if len(runs) == 2 and when == "before the second call":
            a_cent_more_that_the_parent_does_not_see(runs[-1], files, kept)
        return real_call(self, step, *args)

    def reads_back(run, number, result):
        reads.append(number)
        if len(reads) == 4 and when == "in the last look":
            a_cent_more_that_the_parent_does_not_see(runs[-1], files, kept)
        return real_read(run, number, result)

    monkeypatch.setattr(Handing, "call", call)
    monkeypatch.setattr(Handing, "_reads_back", staticmethod(reads_back))
    record, made, found, host, files = ran(tmp_path, "WAL")
    assert kept and (record.outcome.status, record.outcome.code, record.outcome.hands, record.outcome.cpu_ms) == ("failed", "step_failed", hands, 10 * hands)
    assert given(host) == hands and made.state == "failed" and made.result is None and isinstance(found, str)
    assert hands_in(files) == [1, hands - 1]
    monkeypatch.undo()
    again, _, _, host, files = ran(tmp_path, "WAL", host=host)
    assert again.outcome.status == "refused" and given(host) == hands


# ------------------------------------------------------------------------------------------------- review 8166722029


def prepared_with_the_first_table_s_files_changed_under_it(made, books, tmp_path, journal, at=1):
    """`prepared()`, with the first table's folder moved aside and empty files made in its place while the files are
    being told: as the last table's ledger is asked what file it is on for the `at`th time - by when the first
    table's have been told. Nothing a query answers is changed."""
    seen, db = [], books[-1][1]._db

    def watch(statement):
        if "database_list" in statement:
            seen.append(statement)
            if len(seen) == at:
                aside(tmp_path, journal)

    db.set_trace_callback(watch)
    try:
        return made.prepared(), seen
    finally:
        db.set_trace_callback(None)


@JOURNALS
def test_a_table_s_files_changed_while_the_run_tells_its_files_start_nothing(tmp_path, journal):
    """P1: the files were told twice as the run was prepared - once to hold them apart, once to keep - and the
    second telling was the one kept. The first table's files changed between the two: prepared, one permit, a hand
    and twenty entries written to the files put in their place."""
    files = files_of(tmp_path, journal)
    books = [(opened(src), cl.CashLedger(dst)) for src, dst in files]
    path, scenarios, host = str(tmp_path / "t0.db"), direct.stored_plan(), Working()
    made = ScenarioRun(ROOT, scenarios, roles_of(scenarios), GROUPS, books, cl, run_id="run-1", trial_id="cash:a",
                       live=lambda run_id, trial_id: run_in_progress(path, run_id, trial_id))
    said, seen = prepared_with_the_first_table_s_files_changed_under_it(made, books, tmp_path, journal)
    assert said is None and len(seen) == 1  # told once: there is no second telling for other files to be found by
    book = TrialBook(path)
    try:
        record = made.run(entry(path), book, "a", Budget(60, 2), supervisor=chain(host, path, files), **measures(host, 1))
    finally:
        book.close()
        for store, ledger in books:
            store.close()
            ledger.close()
    assert (record.outcome.hands, record.outcome.cpu_ms) == (0, 0) and record.outcome.status in ("failed", "refused")
    assert given(host) == 0 and host.channels == [] and hands_in(files) == [0, 0] and [units_in(dst) for _, dst in files] == [0, 0]
    old = str(tmp_path / "books-0-aside")
    assert hands_in([(old + "/hands.db", None)]) == [0] and units_in(old + "/ledger.db") == 0


@JOURNALS
def test_two_tables_whose_files_are_told_and_not_changed_settle(tmp_path, journal):
    """The control: the same watching, and nothing moved."""
    files = files_of(tmp_path, journal)
    books = [(opened(src), cl.CashLedger(dst)) for src, dst in files]
    path, scenarios, host = str(tmp_path / "t0.db"), direct.stored_plan(), Working()
    made = ScenarioRun(ROOT, scenarios, roles_of(scenarios), GROUPS, books, cl, run_id="run-1", trial_id="cash:a",
                       live=lambda run_id, trial_id: run_in_progress(path, run_id, trial_id))
    said, seen = prepared_with_the_first_table_s_files_changed_under_it(made, books, tmp_path, journal, at=10 ** 6)
    assert said is None and len(seen) == 1  # each file told once
    book = TrialBook(path)
    try:
        record = made.run(entry(path), book, "a", Budget(60, 2), supervisor=chain(host, path, files), **measures(host, 1))
    finally:
        book.close()
        for store, ledger in books:
            store.close()
            ledger.close()
    assert (record.outcome.status, record.outcome.hands) == ("stopped", 2) and given(host) == 2 and hands_in(files) == [1, 1]


def test_ninety_tables_whose_first_has_its_files_changed_while_they_are_told_start_nothing(tmp_path):
    """... ninety tables, seven hands a call, as the ninetieth is told: seven permits, the first three tables written."""
    seen = []

    def first(made, books):
        seen.extend(prepared_with_the_first_table_s_files_changed_under_it(made, books, tmp_path, "DELETE"))

    record, _, found, host, files, counts = evaluation_through_the_chain(tmp_path, 7, first=first)
    assert seen[0] is None and len(seen[1]) == 1
    assert (record.outcome.hands, record.outcome.cpu_ms) == (0, 0) and record.outcome.status in ("failed", "refused")
    assert given(host) == 0 and host.channels == [] and sum(hands_in(files)) == 0 and sum(units_in(dst) for _, dst in files) == 0
    assert counts["dealt"] == 0 and isinstance(found, str)
    old = str(tmp_path / "books-0-aside")
    assert hands_in([(old + "/hands.db", None)]) == [0] and units_in(old + "/ledger.db") == 0


# ------------------------------------------------------------------------------------- reviews 8167481333, 8167931720


def account_stopped(tmp_path, journal, record, made, found, host, hands, done=None):
    """A call whose record does not bear out what the supervisor answered of it: no settled run, no evidence; the
    trial closed as the guard closes any call whose group is not known gone - halted, the book stopped, no balance
    to be had - and nothing more given when it is asked again."""
    from training.ledger_audit import audit

    assert (record.outcome.code, record.halted, record.outcome.hands) == ("group_not_stopped", True, hands - 1 if done is None else done)
    assert record.outcome.cpu_ms >= 10 * hands and given(host) == hands and made.state == "failed" and isinstance(found, str)
    book = TrialBook(str(tmp_path / "t0.db"))
    try:
        seen = audit(book, ())
        assert seen.stops != () and seen.left_ms["cash"] is None
    finally:
        book.close()
    _, _, _, host, _ = ran(tmp_path, journal, host=host)
    assert given(host) == hands


def with_the_record_of(monkeypatch, at, change):
    """`change(records, what each call so far was given to last)` once call `at` of the supervisor has come back."""
    real, calls = GroupSupervisor.call, []

    def call(self, step, args, cpu_left, wall_left):
        said = real(self, step, args, cpu_left, wall_left)
        calls.append(wall_left)
        if len(calls) == at:
            assert (said.ended, said.group_gone, said.cpu_us) == ("returned", True, 10000)
            change(self.records, calls)
        return said

    monkeypatch.setattr(GroupSupervisor, "call", call)
    return calls


def lasted(much):
    return lambda records, given_: records[-1].update(wall_us=much(given_))


UNMEASURED = {
    "no record": lambda records, _: records.pop(),
    "no group_gone": lambda records, _: records[-1].pop("group_gone"),
    "no cpu_us": lambda records, _: records[-1].pop("cpu_us"),
    "no wall_us": lambda records, _: records[-1].pop("wall_us"),
    "wall_us none": lambda records, _: records[-1].update(wall_us=None),
    "group not gone": lambda records, _: records[-1].update(group_gone=False),
    "a microsecond past what it was given": lasted(lambda given_: given_[-1] + 1),
}


@JOURNALS
@pytest.mark.parametrize("what", sorted(UNMEASURED))
@pytest.mark.parametrize("at", [1, 2])
def test_a_call_whose_record_is_not_there_or_not_whole_or_past_its_time_stops_the_account(tmp_path, journal, what, at, monkeypatch):
    """P1 (reviews 8167235565, 8167481333), on the two tables: the first call's record gone, or without a word of
    it, was `step_failed`, not halted, 43199990 ms still on the cash account; one recorded as 59000001 us of
    59000000 went on to settle with its evidence."""
    calls = with_the_record_of(monkeypatch, at, UNMEASURED[what])
    record, made, found, host, _ = ran(tmp_path, journal)
    assert len(calls) == at and calls[0] == 59_000_000
    monkeypatch.undo()
    account_stopped(tmp_path, journal, record, made, found, host, at)


@JOURNALS
@pytest.mark.parametrize("left", ["none", "the first alone", "the last alone"])
def test_a_second_call_that_comes_back_to_no_record_of_its_own_stops_the_account(tmp_path, journal, left, monkeypatch):
    """... and the second call's, with the first's or without (review 8167931720)."""
    change = {"none": lambda records, _: records.clear(), "the first alone": lambda records, _: records.pop(1),
              "the last alone": lambda records, _: records.pop(0)}[left]
    calls = with_the_record_of(monkeypatch, 2, change)
    record, made, found, host, _ = ran(tmp_path, journal)
    assert len(calls) == 2
    monkeypatch.undo()
    account_stopped(tmp_path, journal, record, made, found, host, 2)


@JOURNALS
@pytest.mark.parametrize("much", [59_000_000, 58_990_001])
def test_a_first_call_recorded_as_lasting_more_than_the_second_is_then_given_gets_no_second(tmp_path, journal, much, monkeypatch):
    """Review 8167931720: the first call recorded as lasting all it was given, or a microsecond more than leaves the
    58990000 us the guard gives the second. The second is not started."""
    calls = with_the_record_of(monkeypatch, 1, lasted(lambda _: much))
    record, made, found, host, _ = ran(tmp_path, journal)
    assert calls == [59_000_000]
    monkeypatch.undo()
    account_stopped(tmp_path, journal, record, made, found, host, 1, done=1)  # the first hand stands; the second call is not made


@JOURNALS
@pytest.mark.parametrize("at, much", [(2, lambda given_: given_[-1]), (1, lambda given_: 10_000)])
def test_calls_recorded_as_lasting_just_what_they_could_are_calls(tmp_path, journal, at, much, monkeypatch):
    """The controls: the last call to the microsecond of what it was given; the first 10000 us, and the second
    given 58990000."""
    calls = with_the_record_of(monkeypatch, at, lasted(much))
    record, made, found, _, files = ran(tmp_path, journal)
    assert calls == [59_000_000, 58_990_000] and (record.outcome.status, record.outcome.hands, record.halted) == ("stopped", 2, False)
    assert made.state == "settled" and not isinstance(found, str) and hands_in(files) == [1, 1]


def locks_on(path):
    """The locks this process holds on the file at `path`, as the kernel tells them."""
    inode, found = os.stat(path).st_ino, []
    for name in os.listdir("/proc/self/fdinfo"):
        try:
            with open("/proc/self/fdinfo/" + name) as held:
                lines = held.read().splitlines()
        except OSError:
            continue
        found += [line.split()[4] for line in lines if line.startswith("lock:") and line.split()[6].rsplit(":", 1)[-1] == str(inode)]
    return sorted(found)


@pytest.mark.parametrize("begin", ["BEGIN IMMEDIATE", "BEGIN", None])
def test_reading_where_the_books_stand_lets_go_of_no_lock_the_parent_holds_on_them(tmp_path, begin, monkeypatch):
    """P1 (review 8167481333): a table's files were read by opening them, and closing a file lets go of every lock
    the process holds on it. Rollback journal; before the second call the parent begins on the first table's ledger
    and reads one row - and then where the books stand is read, and the settled table as before a permit, both as
    the call would read them. (A worker cannot open a table so held: the parent is done with it before the call.)"""
    files, seen = files_of(tmp_path, "DELETE"), {}
    real = Handing.call

    def call(self, step, *args):
        run = step.__self__
        if not seen and run._confirmed[0] == 1:
            db = run._books[0][1]._db
            if begin:
                db.execute(begin)
            cursor = db.execute("SELECT rowid FROM events ORDER BY rowid")
            assert cursor.fetchone() is not None
            seen["held"] = locks_on(files[0][1])
            stood = self._counts(run)
            seen["after counts"] = locks_on(files[0][1])
            assert self._marks(run, 1) == [stood[0][2:]]
            seen["after marks"] = locks_on(files[0][1])
            assert db.in_transaction is bool(begin) and cursor.fetchone() is not None
            cursor.close()
            db.rollback()
            seen["done"] = locks_on(files[0][1])
        return real(self, step, *args)

    monkeypatch.setattr(Handing, "call", call)
    record, made, found, _, files = ran(tmp_path, "DELETE")
    if not seen["held"]:
        pytest.skip("this system does not tell a process its locks")
    assert seen["held"] == (["READ", "WRITE"] if begin == "BEGIN IMMEDIATE" else ["READ"])
    assert seen["after counts"] == seen["after marks"] == seen["held"] and seen["done"] == []
    assert (record.outcome.status, record.outcome.hands) == ("stopped", 2) and made.state == "settled" and not isinstance(found, str)


@JOURNALS
@pytest.mark.parametrize("times, settled", [(3100, False), (1, True)])
def test_a_supervisor_s_clock_that_runs_ahead_of_the_guard_s_settles_nothing(tmp_path, journal, times, settled):
    """Review 8168442794: no record touched - the host's clock, which the supervisor reads, runs 3100 times the
    guard's. Each call of 10000 us is recorded as 31 s, two of them 62 s of the run's 59, each within what it was
    given: settled, with its evidence."""
    host = Working()
    began = host.now
    host.clock_us = lambda: began + (host.now - began) * times
    record, made, found, host, files = ran(tmp_path, journal, host=host)
    if settled:
        assert (record.outcome.status, record.outcome.hands) == ("stopped", 2) and made.state == "settled" and hands_in(files) == [1, 1]
        return
    account_stopped(tmp_path, journal, record, made, found, host, 1, done=1)


# ------------------------------------------------------------------------------------------------- review 8168972633


@JOURNALS
@pytest.mark.parametrize("word, settled", [("group_gone", False), ("least_cpu_us", False), ("wall_us", False), (None, True)])
def test_the_first_call_s_record_of_another_kind_of_value_as_the_second_comes_back_is_no_settled_run(tmp_path, journal, word, settled, monkeypatch):
    """Review 8168972633, on the two tables: the first record's `group_gone` made 1 for True, or a time made
    250000.0 for 250000, as the second call comes back: equal, and not what was recorded. Settled, with evidence."""
    def change(records, _):
        was = dict(records[0])
        records[0].update({"group_gone": 1} if word == "group_gone" else {word: float(records[0][word])} if word else {})
        assert records[0] == was

    calls = with_the_record_of(monkeypatch, 2, change)
    record, made, found, host, _ = ran(tmp_path, journal)
    assert len(calls) == 2 and given(host) == 2
    if settled:
        assert (record.outcome.status, record.outcome.hands) == ("stopped", 2) and made.state == "settled" and not isinstance(found, str)
        return
    assert (record.outcome.status, record.outcome.code, record.halted) == ("failed", "step_failed", False)  # measured: what was used is known
    assert record.outcome.cpu_ms == 20 and made.state == "failed" and made.result is None and isinstance(found, str)
    monkeypatch.undo()
    again, _, _, host, _ = ran(tmp_path, journal, host=host)
    assert again.outcome.status == "refused" and given(host) == 2


BESIDES = {
    "the first table's files put aside": lambda supervisor, tmp_path, journal: aside(tmp_path, journal),
    "the supervisor under another run's name": lambda supervisor, tmp_path, journal: setattr(supervisor, "run_id", "run-x"),
    "the first record another run's": lambda supervisor, tmp_path, journal: supervisor.records[0].update(run_id="run-x"),
}
UNKNOWN = {
    "no records": lambda records: records.clear(),
    "group not gone": lambda records: records[-1].update(group_gone=False),
    "cpu_us none": lambda records: records[-1].update(cpu_us=None),
    None: lambda records: None,
}


@JOURNALS
@pytest.mark.parametrize("besides", sorted(BESIDES))
@pytest.mark.parametrize("unknown", [None, "no records", "group not gone", "cpu_us none"])
def test_a_second_call_not_measured_stops_the_account_whatever_else_is_wrong_with_it(tmp_path, journal, besides, unknown, monkeypatch):
    """Review 8168442794, on the two tables: a second call that came back to other files, another name or a changed
    record before it was `step_failed`, not halted, 43199980 ms on the cash account - whether or not its own record
    said what it used and that its group was gone. And then another run on the same book is given nothing either."""
    real, calls = GroupSupervisor.call, []

    def call(self, *args):
        said = real(self, *args)
        calls.append(said)
        if len(calls) == 2:
            BESIDES[besides](self, tmp_path, journal)
            UNKNOWN[unknown](self.records)
        return said

    monkeypatch.setattr(GroupSupervisor, "call", call)
    record, made, found, host, _ = ran(tmp_path, journal)
    assert len(calls) == 2
    monkeypatch.undo()
    if unknown is None:  # the control: measured, and a failure
        assert (record.outcome.status, record.outcome.code, record.halted, record.outcome.cpu_ms) == ("failed", "step_failed", False, 20)
        assert given(host) == 2 and made.state == "failed" and isinstance(found, str)
        return
    assert (record.outcome.code, record.halted) == ("group_not_stopped", True) and given(host) == 2
    assert made.state == "failed" and isinstance(found, str)
    from training.ledger_audit import audit

    book = TrialBook(str(tmp_path / "t0.db"))
    try:
        seen = audit(book, ())
        assert seen.stops != () and seen.left_ms["cash"] is None
    finally:
        book.close()


# ------------------------------------------------------------------------------------------------- review 8169517874


def first_hand_numbered(text, value):
    """The receipt of `text` with the first hand of its first table numbered `value`."""
    receipt = unpack(text)
    table = list(receipt.tables[0])
    table[1] = ({**table[1][0], "hand_no": value}, *table[1][1:])
    return pack(replace(receipt, tables=(tuple(table), *receipt.tables[1:])))


@JOURNALS
@pytest.mark.parametrize("change, hands", [(lambda text: first_hand_numbered(text, True), 1), (lambda text: first_hand_numbered(text, 2), 1),
                                           (lambda text: pack(replace(unpack(text), before=(False, 0))), 1), (lambda text: text, 2)])
def test_a_first_receipt_that_is_the_hand_dealt_here_but_for_a_kind_of_value_is_not_taken(tmp_path, journal, change, hands):
    """Review 8169517874, on the two tables: the first receipt's hand numbered True for 1, or the receipt starting
    from (False, 0), was taken - two permits, settled, with evidence. Numbered 2 it was refused; as it is, it settles."""
    host = Working()
    host.back = lambda event: (*event[:2], change(event[2])) if len(host.receipts) == 1 else event
    record, made, found, host, files = ran(tmp_path, journal, host=host)
    if hands == 2:
        assert (record.outcome.status, record.outcome.hands) == ("stopped", 2) and made.state == "settled" and not isinstance(found, str)
        return
    assert (record.outcome.status, record.outcome.code, record.outcome.cpu_ms) == ("failed", "step_failed", 10)
    assert given(host) == 1 and made.state == "failed" and made.result is None and isinstance(found, str) and hands_in(files) == [1, 0]
    again, _, _, host, _ = ran(tmp_path, journal, host=host)
    assert again.outcome.status == "refused" and given(host) == 1


# ------------------------------------------------------------------------------------------------- review 8170047163


def first_hand_s_first_action(text, kind):
    """The receipt of `text` with the first row of its first hand's history made a `kind`."""
    receipt = unpack(text)
    table = list(receipt.tables[0])
    hand = dict(table[1][0])
    history = hand["report"]["history"]
    assert type(history) is tuple and type(history[0]) is tuple
    hand["report"] = {**hand["report"], "history": (kind(history[0]), *history[1:])}
    table[1] = (hand, *table[1][1:])
    return pack(replace(receipt, tables=(tuple(table), *receipt.tables[1:])))


@JOURNALS
@pytest.mark.parametrize("kind, hands", [(list, 1), (tuple, 2)])
def test_a_first_receipt_with_an_action_that_is_a_list_is_not_taken(tmp_path, journal, kind, hands):
    """Review 8170047163, on the two tables: the first hand's first action come back a list - `record_differs` to
    the evidence."""
    host = Working()
    host.back = lambda event: (*event[:2], first_hand_s_first_action(event[2], kind)) if len(host.receipts) == 1 else event
    record, made, found, host, files = ran(tmp_path, journal, host=host)
    if hands == 2:
        assert (record.outcome.status, record.outcome.hands) == ("stopped", 2) and made.state == "settled" and not isinstance(found, str)
        return
    assert (record.outcome.status, record.outcome.code, record.outcome.cpu_ms) == ("failed", "step_failed", 10)
    assert given(host) == 1 and made.state == "failed" and isinstance(found, str) and hands_in(files) == [1, 0]
    again, _, _, host, _ = ran(tmp_path, journal, host=host)
    assert again.outcome.status == "refused" and given(host) == 1


# ------------------------------------------------------------------------------------------------- review 8170583897


@JOURNALS
@pytest.mark.parametrize("what, hands", [("a dictionary", 1), ("the talks a dictionary", 1), ("a list", 2)])
def test_a_first_receipt_whose_first_hand_s_talk_is_no_row_is_not_taken(tmp_path, journal, what, hands):
    """Review 8170583897, on the two tables (refused here before, and still): a talk that is a dictionary of its
    lines is no talk; one that is a list of them is the talk."""
    def changed(text):
        receipt = unpack(text)
        table = list(receipt.tables[0])
        talks = table[2]
        table[2] = dict.fromkeys(talks) if what == "the talks a dictionary" else \
            ((dict.fromkeys(talks[0]) if what == "a dictionary" else list(talks[0])), *talks[1:])
        return pack(replace(receipt, tables=(tuple(table), *receipt.tables[1:])))

    host = Working()
    host.back = lambda event: (*event[:2], changed(event[2])) if len(host.receipts) == 1 else event
    record, made, found, host, files = ran(tmp_path, journal, host=host)
    if hands == 2:
        assert (record.outcome.status, record.outcome.hands) == ("stopped", 2) and made.state == "settled" and not isinstance(found, str)
        return
    assert (record.outcome.status, record.outcome.code, record.outcome.cpu_ms) == ("failed", "step_failed", 10)
    assert given(host) == 1 and made.state == "failed" and isinstance(found, str) and hands_in(files) == [1, 0]


# ------------------------------------------------------------------------------------------------- review 8170814704


def in_the_table(number, change):
    def changed(receipt):
        table = list(receipt.tables[number])
        change(table)
        return replace(receipt, tables=(*receipt.tables[:number], tuple(table), *receipt.tables[number + 1:]))
    return changed


SHAPES = {
    # what: (the receipt it is done to, the change, whether the receipt is still a receipt)
    "the first receipt's permits a dictionary": (1, lambda receipt: replace(receipt, permits=dict.fromkeys(receipt.permits)), False),
    "the first receipt's permits a dictionary of another table": (1, lambda receipt: replace(receipt, permits={2: None}), False),
    "the second receipt's permits a dictionary": (2, lambda receipt: replace(receipt, permits=dict.fromkeys(receipt.permits)), False),
    "the first receipt's permits a list": (1, lambda receipt: replace(receipt, permits=list(receipt.permits)), False),
    "the first receipt's tables a dictionary": (1, lambda receipt: replace(receipt, tables=dict(enumerate(receipt.tables))), False),
    "the second receipt's tables a list": (2, lambda receipt: replace(receipt, tables=list(receipt.tables)), False),
    "the second receipt's table a list": (2, lambda receipt: replace(receipt, tables=(list(receipt.tables[0]),)), False),
    "the first table's permits a dictionary": (1, in_the_table(0, lambda table: table.__setitem__(3, dict.fromkeys(table[3]))), False),
    "the last table's permits a dictionary": (2, in_the_table(0, lambda table: table.__setitem__(3, dict.fromkeys(table[3]))), False),
    "the last table's talk a dictionary": (2, in_the_table(0, lambda table: table.__setitem__(2, (dict.fromkeys(table[2][0]),))), False),
    "the first table's permits a list": (1, in_the_table(0, lambda table: table.__setitem__(3, list(table[3]))), True),
    "the last table's hands and talks lists": (2, in_the_table(0, lambda table: (table.__setitem__(1, list(table[1])),
                                                                              table.__setitem__(2, list(table[2])))), True),
    "as they are": (1, lambda receipt: receipt, True),
}


@JOURNALS
@pytest.mark.parametrize("what", sorted(SHAPES))
def test_a_receipt_not_made_as_a_receipt_is_made_is_not_gone_over_on_the_two_tables(tmp_path, journal, what):
    """P2 (review 8170814704): the run of many tables went over a receipt's permits and tables before holding them
    to be the tuples a receipt has - and a dictionary gone over is its keys: `{1: None}` for `(1,)` settled, with
    evidence. In the receipt or in a table of it, the first table's or the last's. A list for a tuple inside a
    table - its hands, its talks, its permits - is the row it always was."""
    at, change, whole = SHAPES[what]
    host, sent = Working(), []

    def back(event):
        if len(host.receipts) != at:
            return event
        was = unpack(event[2])
        text = pack(change(was))  # (a receipt that cannot be written is another case: no text)
        came = unpack(text)
        sent.append(came == change(was) and (type(came.permits), type(came.tables)) == (type(change(was).permits), type(change(was).tables)))
        return (*event[:2], text)

    host.back = back
    record, made, found, host, files = ran(tmp_path, journal, host=host)
    assert sent == [True]  # what was sent is what came, kinds of row and all (review 8171503235)
    if whole:
        assert (record.outcome.status, record.outcome.hands) == ("stopped", 2) and made.state == "settled" and not isinstance(found, str)
        return
    assert (record.outcome.status, record.outcome.code, record.outcome.cpu_ms) == ("failed", "step_failed", 10 * at)
    assert given(host) == at and made.state == "failed" and made.result is None and isinstance(found, str)
    assert hands_in(files) == [1, at - 1]
    again, _, _, host, _ = ran(tmp_path, journal, host=host)
    assert again.outcome.status == "refused" and given(host) == at
