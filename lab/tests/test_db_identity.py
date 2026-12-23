"""D02-02I: feed, reconciliation and leave stop safely when a database cannot be identified.

Cases from Issue #1, comment 8008001829, on the three-hand session S at table
T (bankroll 2000 and buy-in 1000 each, virtual cents). Source marks are the
hand store's (0x44303242, version 2), target marks the cash ledger's
(0x44303142, version 2).

Needs the cash ledger of PR #4 at 57a4449 outside the checkout; see
test_cash_feed for CASH_LEDGER_FILE. Without it everything here is skipped.
"""

import shutil
import sqlite3
from pathlib import Path

import pytest

from database.cash_feed import FeedResult, feed_session
from database.cash_leave import Leave, leave_session
from database.cash_ledger_view import LedgerTarget
from database.cash_reconcile import Reconciliation, reconcile
from database.db_identity import identity_is, source_unverifiable
from database.hand_store import HandStore

from .test_cash_continuity import filled
from .test_cash_feed import PLAN, cl, hand1, hand2, hand3, opened, reopened
from .test_cash_leave import count_events
from .test_cash_reconcile import FUNDING, SCORES, dump

pytestmark = pytest.mark.skipif(cl is None, reason="CASH_LEDGER_FILE not set (cash ledger of PR #4)")

SOURCE, TARGET = ("source_unverifiable", "source"), ("target_unverifiable", "target")
ENTRIES = ("feed", "reconcile", "leave")


@pytest.fixture(scope="module")
def fixture_dir(tmp_path_factory):
    """The source, a ledger opened and bought in (2/2), and the same fully booked (5/5)."""
    root = tmp_path_factory.mktemp("identity")
    src = str(root / "source.db")
    filled(src, "S", [hand1(), hand2(), hand3()])
    opened(str(root / "opened.db")).close()
    shutil.copy(root / "opened.db", root / "booked.db")
    store, ledger = HandStore(src), reopened(str(root / "booked.db"))
    assert feed_session(store, LedgerTarget(ledger, cl), PLAN).sent == 3
    store.close()
    ledger.close()
    return root


class Case:
    """One entry on its own copies: the source, and the ledger in the state that entry starts from."""

    def __init__(self, fixture_dir, tmp_path, entry):
        self.entry = entry
        self.src, self.dst = str(tmp_path / "source.db"), str(tmp_path / "ledger.db")
        shutil.copy(fixture_dir / "source.db", self.src)
        shutil.copy(fixture_dir / ("opened.db" if entry == "feed" else "booked.db"), self.dst)
        self.store, self.ledger = HandStore(self.src), reopened(self.dst)
        self.writes = []
        for name in ("submit", "submit_hand"):
            setattr(self.ledger, name, self._counted(getattr(self.ledger, name)))

    def _counted(self, honest):
        def call(subject):
            self.writes.append(subject)
            return honest(subject)
        return call

    def run(self):
        """(ok, code, place, scores) of the entry."""
        if self.entry == "feed":
            found = feed_session(self.store, LedgerTarget(self.ledger, cl), PLAN)
            return found.ok, found.code, found.path, ()
        call = reconcile if self.entry == "reconcile" else leave_session
        found = call(self.store, self.ledger, PLAN, FUNDING, cl)
        return found.ok, found.code, found.path, found.scores

    def state(self):
        return Path(self.src).read_bytes(), Path(self.dst).read_bytes(), dump(self.dst)

    def idle(self):
        return not self.store._db.in_transaction and not self.ledger._db.in_transaction

    def close(self):
        self.store.close()
        self.ledger.close()


@pytest.fixture(params=ENTRIES)
def case(request, fixture_dir, tmp_path):
    made = Case(fixture_dir, tmp_path, request.param)
    yield made
    made.close()


def hide(db, mark, verdict):
    def authorizer(action, name, *rest):
        return verdict if action == sqlite3.SQLITE_PRAGMA and name == mark else sqlite3.SQLITE_OK

    db.set_authorizer(authorizer)


def refused(case, expected):
    """Twice the same refusal, nothing written anywhere, no transaction left behind."""
    before = case.state()
    for _ in range(2):
        assert case.run() == (False, *expected, ())
        assert case.idle()
    assert case.writes == [] and case.state() == before


def succeeds(case):
    ok, code, _, scores = case.run()
    assert (ok, code) == (True, "ok")
    assert scores == (() if case.entry == "feed" else SCORES)
    assert count_events(case.dst) == {"feed": (5, 5), "reconcile": (5, 5), "leave": (6, 6)}[case.entry]


# ------------------------------------------------------------- P1: source


@pytest.mark.parametrize("pragma", ["user_version=3", "application_id=0x44303142", "application_id=0"])
def test_p1_source_marked_as_something_else(case, pragma):
    case.store._db.execute(f"PRAGMA {pragma}")
    assert case.store.audit("S").ok  # the store's own audit still passes
    refused(case, SOURCE)
    assert not identity_is(case.store._db, 0x44303242, 2)  # not repaired


@pytest.mark.parametrize("mark", ["application_id", "user_version"])
@pytest.mark.parametrize("verdict", [sqlite3.SQLITE_IGNORE, sqlite3.SQLITE_DENY])
def test_p1_source_marks_that_cannot_be_read(case, mark, verdict):
    hide(case.store._db, mark, verdict)
    refused(case, SOURCE)
    case.store._db.set_authorizer(None)
    succeeds(case)  # the same connections go on once the marks can be read


def test_p1_source_inside_the_callers_transaction_is_left_alone(case):
    case.store._db.execute("BEGIN")
    before = case.state()
    for _ in range(2):
        assert case.run() == (False, *SOURCE, ())
        assert case.store._db.in_transaction and not case.ledger._db.in_transaction
    assert case.writes == [] and case.state() == before
    case.store._db.execute("ROLLBACK")
    succeeds(case)


def test_p1_source_closed_or_failing_while_read(case):
    def deny(action, table, *rest):
        return sqlite3.SQLITE_DENY if table == "hand_cards" else sqlite3.SQLITE_OK

    case.store._db.set_authorizer(deny)
    before = case.state()
    for _ in range(2):
        found = case.run()
        assert found == (False, *SOURCE, ()) and "hand_cards" not in repr(found)
        assert case.idle()
    assert case.writes == [] and case.state() == before
    case.store._db.set_authorizer(None)
    case.store.close()
    assert case.run() == (False, *SOURCE, ())
    assert case.writes == []
    case.store = HandStore(case.src)
    succeeds(case)


def test_p1_the_source_audits_own_findings_keep_their_place(case):
    case.store.close()
    db = sqlite3.connect(case.src)
    db.execute("DELETE FROM hand_steps WHERE session_id='S' AND hand_no=3 AND kind='actions' AND idx=0")
    db.commit()
    db.close()
    case.store = HandStore(case.src)
    refused(case, ("rows_differ_from_text", "hand[3].actions[0]"))


# ------------------------------------------------------------- P2: target


@pytest.mark.parametrize("mark", ["application_id", "user_version"])
@pytest.mark.parametrize("verdict", [sqlite3.SQLITE_IGNORE, sqlite3.SQLITE_DENY])
def test_p2_target_marks_that_cannot_be_read(case, mark, verdict):
    hide(case.ledger._db, mark, verdict)
    if verdict == sqlite3.SQLITE_IGNORE:
        assert case.ledger._db.execute(f"PRAGMA {mark}").fetchone() is None
    refused(case, TARGET)
    case.ledger._db.set_authorizer(None)
    succeeds(case)


@pytest.mark.parametrize("pragma", ["user_version=3", "application_id=0x44303242"])
def test_p2_target_marked_as_something_else(case, pragma):
    case.ledger._db.execute(f"PRAGMA {pragma}")
    refused(case, TARGET)


def test_p2_target_inside_the_callers_transaction_is_left_alone(case):
    case.ledger._db.execute("BEGIN")
    for _ in range(2):
        assert case.run() == (False, *TARGET, ())
        assert case.ledger._db.in_transaction and not case.store._db.in_transaction
    assert case.writes == []
    case.ledger._db.execute("ROLLBACK")
    succeeds(case)


@pytest.mark.parametrize("mark", ["application_id", "user_version"])
@pytest.mark.parametrize("verdict", [sqlite3.SQLITE_IGNORE, sqlite3.SQLITE_DENY])
def test_p2_target_marks_hidden_only_after_the_last_close(fixture_dir, tmp_path, mark, verdict):
    case = Case(fixture_dir, tmp_path, "leave")

    def after_commit(event):
        if getattr(event, "type", None) == "CLOSE" and event.trajectory_id == "B":
            hide(case.ledger._db, mark, verdict)

    case.ledger.after_commit = after_commit
    found = leave_session(case.store, case.ledger, PLAN, FUNDING, cl)
    assert found == Leave(False, *TARGET, 2, 0) and found.scores == ()
    assert count_events(case.dst) == (6, 6) and case.idle()
    assert leave_session(case.store, case.ledger, PLAN, FUNDING, cl) == Leave(False, *TARGET, 0, 0)
    case.ledger._db.set_authorizer(None)
    case.ledger.after_commit = None
    written = len(case.writes)
    assert leave_session(case.store, case.ledger, PLAN, FUNDING, cl) == Leave(True, "ok", "", 0, 2, SCORES)
    assert len(case.writes) == written and count_events(case.dst) == (6, 6)  # nobody left twice
    case.close()


# ---------------------------------------------------------------- control


def test_healthy_databases_go_through_feed_reconciliation_and_leave(fixture_dir, tmp_path):
    case = Case(fixture_dir, tmp_path, "feed")
    store, ledger = case.store, case.ledger
    assert not source_unverifiable(store)
    assert identity_is(store._db, 0x44303242, 2) and identity_is(ledger._db, 0x44303142, 2)
    assert feed_session(store, LedgerTarget(ledger, cl), PLAN) == FeedResult(True, "ok", "", 3, 0)
    assert feed_session(store, LedgerTarget(ledger, cl), PLAN) == FeedResult(True, "ok", "", 0, 3)
    assert reconcile(store, ledger, PLAN, FUNDING, cl) == Reconciliation(True, "ok", "", SCORES)
    assert leave_session(store, ledger, PLAN, FUNDING, cl) == Leave(True, "ok", "", 2, 0, SCORES)
    assert leave_session(store, ledger, PLAN, FUNDING, cl) == Leave(True, "ok", "", 0, 2, SCORES)
    assert count_events(case.dst) == (6, 6)
    assert [ledger.balances(t) for t in ("A", "B")] == [
        {**ledger.balances("A"), "BANK": 1800, "TABLE": 0}, {**ledger.balances("B"), "BANK": 2180, "TABLE": 0}]
    equity = sum(ledger.summary(t).equity_cents for t in ("A", "B"))
    assert equity == 3980 and 4000 - equity == 20  # the rake so far
    assert case.idle()
    case.close()


# ----------------------------- first review: identity before any business row


def traced(case):
    """Statements the entry runs on the target connection."""
    seen = []
    case.ledger._db.set_trace_callback(seen.append)
    try:
        return case.run(), seen
    finally:
        case.ledger._db.set_trace_callback(None)


def only_identity_was_asked(seen):
    assert seen and all(line in ("BEGIN", "ROLLBACK") or line.startswith("PRAGMA") for line in seen), seen
    # (a refused pragma never runs, so it may not show; what matters is that no row was read)


@pytest.mark.parametrize("pragma", ["user_version=3", "application_id=0"])
def test_p2_identity_is_settled_before_the_registration_is_judged(case, pragma):
    case.ledger._db.execute("UPDATE tables SET rake_bps=10001 WHERE table_id='T'")
    case.ledger._db.execute(f"PRAGMA {pragma}")
    before = case.state()
    for _ in range(2):
        found, seen = traced(case)
        assert found == (False, *TARGET, ())
        only_identity_was_asked(seen)
        assert case.idle()
    assert case.writes == [] and case.state() == before
    # with the marks back, and only then, the rate is what is wrong
    case.ledger._db.execute("PRAGMA user_version=2")
    case.ledger._db.execute("PRAGMA application_id=0x44303142")
    found = case.run()
    if case.entry == "feed":  # the feed compares the rate with the plan and has its own word for it
        assert found == (False, "rake_config_mismatch", "hand[1]", ())
    else:
        assert found == (False, "value_mismatch", "tables.rake_bps", ())
    assert case.writes == []
    case.ledger._db.execute("UPDATE tables SET rake_bps=500 WHERE table_id='T'")
    succeeds(case)


@pytest.mark.parametrize("mark", ["application_id", "user_version"])
@pytest.mark.parametrize("verdict", [sqlite3.SQLITE_IGNORE, sqlite3.SQLITE_DENY])
def test_p2_identity_is_settled_before_a_column_that_cannot_be_read(case, mark, verdict):
    def authorizer(action, first, second, *rest):
        if action == sqlite3.SQLITE_PRAGMA and first == mark:
            return verdict
        if action == sqlite3.SQLITE_READ and (first, second) == ("tables", "spec_hash"):
            return sqlite3.SQLITE_IGNORE
        return sqlite3.SQLITE_OK

    case.ledger._db.set_authorizer(authorizer)
    before = case.state()
    for _ in range(2):
        found, seen = traced(case)
        assert found == (False, *TARGET, ())
        only_identity_was_asked(seen)
        assert case.idle()
    assert case.writes == [] and case.state() == before
    case.ledger._db.set_authorizer(None)
    succeeds(case)
