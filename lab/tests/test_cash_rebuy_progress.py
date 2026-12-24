"""D02-02K: read-only check of how many of a session's steps a target ledger holds.

Cases from Issue #1, comment 8016351692. Hands and funding are those of
test_cash_rebuy_events: virtual cents, blinds 100/200, rake 500 basis points
capped at 600.

Needs the cash ledger of PR #4 at 57a4449 outside the checkout; see
test_cash_feed for CASH_LEDGER_FILE. Without it everything here is skipped.
"""

import sqlite3
from pathlib import Path

import pytest

from database.cash_rebuy_events import rebuy_events
from database.cash_rebuy_progress import Progress, check_progress
from database.hand_store import HandStore

from .test_cash_continuity import filled
from .test_cash_feed import cl
from .test_cash_rebuy import BUST, FOLD, plan
from .test_cash_rebuy_events import ONE, SIX_1, SIX_2, Api
from .test_cash_reconcile import dump

pytestmark = pytest.mark.skipif(cl is None, reason="CASH_LEDGER_FILE not set (cash ledger of PR #4)")

SIX = ((400, 200),) * 6
TARGET, UNVERIFIABLE = "target.db", Progress(False, "target_unverifiable", "target")


def send(ledger, step):
    if type(step) is cl.TableSpec:
        return ledger.register_table(step)
    if type(step) is cl.TableHand:
        return ledger.submit_hand(step)
    return ledger.submit(step)


class Session:
    """A stored session, its steps, and a target file that has taken some of them."""

    def __init__(self, tmp_path, records=(BUST, FOLD), plan_=None, funding=ONE):
        self.dir, self.plan, self.funding = tmp_path, plan_ or plan(2), funding
        self.src, self.dst = str(tmp_path / "source.db"), str(tmp_path / TARGET)
        filled(self.src, "S", list(records))
        store = HandStore(self.src)
        self.steps = rebuy_events(store, self.plan, funding, cl).steps
        store.close()
        assert self.steps

    def target(self, steps):
        ledger = cl.CashLedger(self.dst)
        for step in steps:
            assert send(ledger, step).code == "accepted"
        ledger.close()
        return self

    def sql(self, *statements):
        db = sqlite3.connect(self.dst)
        for statement in statements:
            assert db.execute(statement).rowcount == 1, statement
        db.commit()
        db.close()
        return self

    def check(self, api=None):
        """Twice on open connections and twice after reopening; nothing may change or be sent."""
        before = Path(self.src).read_bytes(), Path(self.dst).read_bytes(), dump(self.dst)
        files = sorted(p.name for p in self.dir.iterdir())
        api = api or Api()
        found = []
        for _ in range(2):
            store, ledger = HandStore(self.src), cl.CashLedger(self.dst)
            sent = []
            for name in ("submit", "submit_hand", "register_table"):
                setattr(ledger, name, sent.append)
            for _ in range(2):
                found.append(check_progress(store, ledger, self.plan, self.funding, api))
                assert not store._db.in_transaction and not ledger._db.in_transaction
            assert sent == []
            store.close()
            ledger.close()
        assert all(one == found[0] for one in found)
        assert (Path(self.src).read_bytes(), Path(self.dst).read_bytes(), dump(self.dst)) == before
        assert sorted(p.name for p in self.dir.iterdir()) == files
        assert all(path == ":memory:" for path in api.opened) and api.closed == len(api.opened)
        return found[0]


def refused(found, code, place):
    assert found == Progress(False, code, place)
    assert found.done is None and found.total is None and found.next is None and found.complete is None


def rows(path, table):
    db = sqlite3.connect(path)
    try:
        return db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    finally:
        db.close()


# -------------------------------------------------------------- two seats

NEXT = ["table", "seats[0].open", "seats[0].buyin", "seats[1].open", "seats[1].buyin", "hand[1]",
        "hand[2].stacks[1]", "hand[2]", ""]


@pytest.mark.parametrize("k", range(9))
def test_every_prefix_of_the_two_seat_session_is_recognised(tmp_path, k):
    session = Session(tmp_path)
    assert len(session.steps) == 8
    found = session.target(session.steps[:k]).check()
    assert found == Progress(True, "ok", "", k, 8, NEXT[k], k == 8)


def test_row_counts_around_the_rebuy(tmp_path):
    for k, events, samples in ((6, 6, 4), (7, 7, 4), (8, 9, 6)):
        folder = tmp_path / str(k)
        folder.mkdir()
        session = Session(folder)
        session.target(session.steps[:k])
        assert (rows(session.dst, "events"), rows(session.dst, "equity_samples")) == (events, samples)
        assert session.check().done == k
    # after step 6 the next is B's rebuy, after step 7 the second hand
    assert (NEXT[6], NEXT[7]) == ("hand[2].stacks[1]", "hand[2]")


def test_sending_everything_again_would_not_have_found_the_cent(tmp_path):
    session = Session(tmp_path)
    session.target(session.steps[:7]).sql(
        "UPDATE postings SET amount_cents = 199 WHERE trajectory_id = 'B' AND seq = 3")
    refused(session.check(), "value_mismatch", "postings[trajectory_id=B,seq=3,line_no=0].amount_cents")
    # what the ledger itself says when the eight steps are simply sent again, on a copy
    copy = str(tmp_path.parent / (tmp_path.name + "-copy.db"))
    Path(copy).write_bytes(Path(session.dst).read_bytes())
    ledger = cl.CashLedger(copy)
    answers = [send(ledger, step).status for step in session.steps]
    assert answers.count("duplicate_ignored") == 7 and answers.count("accepted") == 1
    amount = ledger._db.execute("SELECT amount_cents FROM postings WHERE trajectory_id = 'B' AND seq = 3")
    assert amount.fetchone()[0] == 199  # still there
    ledger.close()


FAULT_ROW = ("INSERT INTO fault_audit (trajectory_id, kind, unit_index, type, seq, bound_seq, offending_hash,"
             " booked_hash) VALUES ('B', 'seq_conflict', 2, 'HAND_RESULT', 3, 3, 'h', 'h')")


@pytest.mark.parametrize("statement, code, place", [
    ("DELETE FROM equity_samples WHERE trajectory_id = 'B' AND seq = 2",
     "missing_row", "equity_samples[trajectory_id=B,seq=2]"),
    ("UPDATE tables SET spec_hash = 'x' WHERE table_id = 'T'", "value_mismatch", "tables[table_id=T].spec_hash"),
    ("UPDATE events SET content_hash = 'x' WHERE trajectory_id = 'A' AND seq = 2",
     "value_mismatch", "events[trajectory_id=A,seq=2].content_hash"),
    ("UPDATE balances SET cents = 299 WHERE trajectory_id = 'B' AND account = 'OTHERS'",
     "value_mismatch", "balances[trajectory_id=B,account=OTHERS].cents"),
    ("UPDATE trajectories SET hands_played = 2 WHERE trajectory_id = 'A'",
     "value_mismatch", "trajectories[trajectory_id=A].hands_played"),
    ("UPDATE table_seats SET trajectory_id = NULL WHERE seat = 1",
     "value_mismatch", "table_seats[table_id=T,seat=1].trajectory_id"),
    ("INSERT INTO table_rake VALUES ('T', 2, 0, 0)", "extra_row", "table_rake[table_id=T,hand_no=2]"),
    (FAULT_ROW, "extra_row", "fault_audit[id=1]"),
    ("DELETE FROM hands WHERE hand_no = 1", "missing_row", "hands[table_id=T,hand_no=1]"),
    # kinds
    ("UPDATE equity_samples SET equity_cents = 200.5 WHERE trajectory_id = 'B' AND seq = 2",
     "value_mismatch", "equity_samples[trajectory_id=B,seq=2].equity_cents"),
    ("UPDATE events SET unit_index = 'x' WHERE trajectory_id = 'A' AND seq = 2",
     "value_mismatch", "events[trajectory_id=A,seq=2].unit_index"),
    ("UPDATE postings SET payer = X'42414E4B' WHERE trajectory_id = 'A' AND seq = 1",
     "value_mismatch", "postings[trajectory_id=A,seq=1,line_no=0].payer"),
    # keys that are not the session's are named by their column, not quoted
    ("INSERT INTO balances VALUES ('B', 'EVIL] ok=True', 0)", "extra_row", "balances[trajectory_id=B].account"),
    ("INSERT INTO equity_samples VALUES ('Mallory', 9, 1)", "extra_row", "equity_samples.trajectory_id"),
    ("INSERT INTO equity_samples VALUES ('B', 2.5, 1)", "extra_row", "equity_samples[trajectory_id=B].seq"),
])
def test_a_target_that_differs_in_one_row_is_refused_with_a_safe_place(tmp_path, statement, code, place):
    session = Session(tmp_path)
    session.target(session.steps[:7]).sql(statement)
    found = session.check()
    refused(found, code, place)
    assert "EVIL" not in repr(found) and "Mallory" not in repr(found)


# ------------------------------------------------------------- the target


def one_call(session, prepare):
    store, ledger = HandStore(session.src), cl.CashLedger(session.dst)
    prepare(ledger)
    try:
        return check_progress(store, ledger, session.plan, session.funding, cl), ledger
    finally:
        store.close()


@pytest.mark.parametrize("pragma", ["user_version=3", "application_id=0", "application_id=0x44303242"])
def test_target_marked_as_something_else(tmp_path, pragma):
    session = Session(tmp_path)
    session.target(session.steps[:7])
    db = sqlite3.connect(session.dst)
    db.execute(f"PRAGMA {pragma}")
    db.close()
    ledger = cl.CashLedger.__new__(cl.CashLedger)  # the ledger itself would refuse to open such a file
    ledger._db = sqlite3.connect(session.dst, isolation_level=None)
    store = HandStore(session.src)
    seen = []
    ledger._db.set_trace_callback(seen.append)
    for _ in range(2):
        refused(check_progress(store, ledger, session.plan, session.funding, cl), "target_unverifiable", "target")
        assert not ledger._db.in_transaction
    assert not any(line.startswith("SELECT") for line in seen)  # no business row read
    assert all(line.startswith(("BEGIN", "ROLLBACK", "PRAGMA")) for line in seen)
    store.close()
    ledger._db.close()


@pytest.mark.parametrize("mark", ["application_id", "user_version"])
@pytest.mark.parametrize("verdict", [sqlite3.SQLITE_IGNORE, sqlite3.SQLITE_DENY])
def test_target_marks_that_cannot_be_read(tmp_path, mark, verdict):
    session = Session(tmp_path)
    session.target(session.steps[:7])

    def hide(ledger):
        ledger._db.set_authorizer(
            lambda action, name, *rest: verdict if action == sqlite3.SQLITE_PRAGMA and name == mark
            else sqlite3.SQLITE_OK)

    found, ledger = one_call(session, hide)
    refused(found, "target_unverifiable", "target")
    assert not ledger._db.in_transaction
    ledger._db.set_authorizer(None)
    ledger.close()
    assert session.check().done == 7


def test_target_closed_in_a_transaction_or_failing_while_read(tmp_path):
    session = Session(tmp_path)
    session.target(session.steps[:7])

    found, ledger = one_call(session, lambda ledger: ledger._db.execute("BEGIN"))
    refused(found, "target_unverifiable", "target")
    assert ledger._db.in_transaction  # the caller's transaction is still the caller's
    ledger._db.execute("ROLLBACK")
    ledger.close()

    found, _ = one_call(session, lambda ledger: ledger.close())
    refused(found, "target_unverifiable", "target")

    def deny(ledger):
        ledger._db.set_authorizer(
            lambda action, table, *rest: sqlite3.SQLITE_DENY if table == "postings" else sqlite3.SQLITE_OK)

    found, ledger = one_call(session, deny)
    refused(found, "target_unverifiable", "target")
    assert "postings" not in repr(found) and not ledger._db.in_transaction
    ledger._db.set_authorizer(None)
    ledger.close()

    store = HandStore(session.src)
    refused(check_progress(store, object(), session.plan, session.funding, cl), "target_unverifiable", "target")
    store.close()
    assert session.check().done == 7


def test_the_source_is_judged_first_and_the_target_left_unread(tmp_path):
    session = Session(tmp_path)
    session.target(session.steps[:7])
    store, ledger = HandStore(session.src), cl.CashLedger(session.dst)
    seen = []
    ledger._db.set_trace_callback(seen.append)
    refused(check_progress(store, ledger, plan(3), ONE, cl), "session_incomplete", "hand[3]")
    refused(check_progress(store, ledger, session.plan, ((200, 200), (399, 200)), cl),
            "rebuy_unaffordable", "hand[2].stacks[1]")
    store._db.execute("PRAGMA user_version=3")
    refused(check_progress(store, ledger, session.plan, ONE, cl), "source_unverifiable", "source")
    assert seen == []
    store.close()
    ledger.close()


# -------------------------------------------------------------- six seats


def six(tmp_path):
    session = Session(tmp_path, (SIX_1, SIX_2), plan(2, 6), SIX)
    steps = session.steps
    assert len(steps) == 20 and type(steps[13]) is cl.TableHand
    assert [s.trajectory_id for s in steps[14:19]] == list("ACDEF") and type(steps[19]) is cl.TableHand
    return session


@pytest.mark.parametrize("k, following", [
    (13, "hand[1]"), (14, "hand[2].stacks[0]"), (15, "hand[2].stacks[2]"), (19, "hand[2]"), (20, "")])
def test_six_seats_by_step(tmp_path, k, following):
    session = six(tmp_path)
    assert session.target(session.steps[:k]).check() == Progress(True, "ok", "", k, 20, following, k == 20)


def test_six_seats_a_rebuy_out_of_seat_order_is_not_a_prefix(tmp_path):
    session = six(tmp_path)
    session.target(session.steps[:14] + session.steps[15:16])  # C rebuys, A has not: the ledger takes it
    assert rows(session.dst, "events") == 19  # as many rows as after A's rebuy
    # the first table that shows it: A has not used its sequence number 3
    refused(session.check(), "value_mismatch", "trajectories[trajectory_id=A].next_seq")


# ------------------------------------------------------------------ other


def test_a_target_with_someone_elses_session_is_not_this_sessions(tmp_path):
    session = Session(tmp_path)
    session.target(session.steps)
    ledger = cl.CashLedger(session.dst)
    assert ledger.submit(cl.open_event("Z", 500, 1, 200, 200)).code == "accepted"
    ledger.close()
    refused(session.check(), "extra_row", "trajectories.trajectory_id")


def test_answers_carry_no_cards_seeds_or_stored_text(tmp_path):
    session = Session(tmp_path)
    session.target(session.steps[:7])
    good = session.check()
    assert set(good.__dict__) == {"ok", "code", "path", "done", "total", "next", "complete"}
    session.sql("UPDATE events SET detail_json = 'secret words' WHERE trajectory_id = 'B' AND seq = 2")
    found = session.check()
    refused(found, "value_mismatch", "events[trajectory_id=B,seq=2].detail_json")
    assert "secret" not in repr(found)


def test_the_in_memory_ledgers_are_closed(tmp_path):
    session = Session(tmp_path)
    session.target(session.steps[:7])
    api = Api()
    assert session.check(api).done == 7
    assert api.opened == [":memory:"] * 8 and api.closed == 8  # per call: the whole-session trial, then the prefix


# ------------- first review: unanswered queries, temporary tables, transactions

CENT = "UPDATE main.postings SET amount_cents = 199 WHERE trajectory_id = 'B' AND seq = 3"
CENT_PLACE = "postings[trajectory_id=B,seq=3,line_no=0].amount_cents"


class Opened:
    """Source and target held open, so that one connection can be tampered with and then let go."""

    def __init__(self, session):
        self.session = session
        self.store, self.ledger = HandStore(session.src), cl.CashLedger(session.dst)
        self.db = self.ledger._db
        self.sent = []
        for name in ("submit", "submit_hand", "register_table"):
            setattr(self.ledger, name, self.sent.append)

    def check(self):
        before = Path(self.session.src).read_bytes(), Path(self.session.dst).read_bytes()
        found = check_progress(self.store, self.ledger, self.session.plan, self.session.funding, cl)
        assert (Path(self.session.src).read_bytes(), Path(self.session.dst).read_bytes()) == before
        assert self.sent == [] and not self.store._db.in_transaction
        return found

    def close(self):
        self.store.close()
        self.ledger.close()


def at_step_7(tmp_path, *statements):
    session = Session(tmp_path)
    session.target(session.steps[:7])
    if statements:
        session.sql(*statements)
    return Opened(session)


def ignore_selects(numbers):
    """An authorizer that leaves the chosen SELECT statements of each call unrun (counted from 1)."""
    count = [0]

    def authorizer(action, *rest):
        if action == sqlite3.SQLITE_SELECT:
            count[0] += 1
            if count[0] in numbers:
                return sqlite3.SQLITE_IGNORE
        return sqlite3.SQLITE_OK

    return authorizer, count


@pytest.mark.parametrize("statement, place", [
    (FAULT_ROW, "fault_audit[id=1]"), (CENT, CENT_PLACE)])
@pytest.mark.parametrize("unrun", [{10}, {6}, {1}, set(range(1, 11))])
def test_p1_a_query_that_was_not_run_is_not_an_empty_table(tmp_path, statement, place, unrun):
    code = "extra_row" if "fault" in place else "value_mismatch"
    opened = at_step_7(tmp_path, statement)
    refused(opened.check(), code, place)  # read in full, the fault is found
    for _ in range(2):
        authorizer, count = ignore_selects(unrun)
        opened.db.set_authorizer(authorizer)
        refused(opened.check(), "target_unverifiable", "target")
        assert not opened.db.in_transaction and count[0] >= min(unrun)
    opened.db.set_authorizer(None)
    refused(opened.check(), code, place)  # the same connection, read in full again
    opened.close()


def test_p1_an_unrun_query_on_a_healthy_target_gives_no_progress_either(tmp_path):
    opened = at_step_7(tmp_path)
    for n in range(1, 11):
        authorizer, _ = ignore_selects({n})
        opened.db.set_authorizer(authorizer)
        refused(opened.check(), "target_unverifiable", "target")
    opened.db.set_authorizer(None)
    assert opened.check() == Progress(True, "ok", "", 7, 8, "hand[2]", False)
    opened.close()


def test_p1_empty_tables_that_were_really_read_are_still_step_0(tmp_path):
    session = Session(tmp_path)
    opened = Opened(session.target([]))
    seen = []
    opened.db.set_trace_callback(seen.append)
    assert opened.check() == Progress(True, "ok", "", 0, 8, "table", False)
    assert len([line for line in seen if line.startswith("SELECT")]) == 10
    assert all("FROM main." in line for line in seen if line.startswith("SELECT"))
    opened.close()


@pytest.mark.parametrize("table", ["postings", "fault_audit", "balances", "tables"])
def test_p1_a_temporary_table_of_the_same_name_does_not_stand_in_for_the_file(tmp_path, table):
    opened = at_step_7(tmp_path)
    opened.db.execute(f"CREATE TEMP TABLE {table} AS SELECT * FROM main.{table}")
    kept = opened.db.execute(f"SELECT * FROM temp.{table}").fetchall()
    assert opened.check().done == 7  # file and copy agree so far
    change = {
        "postings": (CENT, "value_mismatch", CENT_PLACE),
        "fault_audit": (FAULT_ROW.replace("INTO fault_audit", "INTO main.fault_audit"), "extra_row",
                        "fault_audit[id=1]"),
        "balances": ("UPDATE main.balances SET cents = 299 WHERE trajectory_id = 'B' AND account = 'OTHERS'",
                     "value_mismatch", "balances[trajectory_id=B,account=OTHERS].cents"),
        "tables": ("UPDATE main.tables SET spec_hash = 'x'", "value_mismatch", "tables[table_id=T].spec_hash"),
    }[table]
    assert opened.db.execute(change[0]).rowcount == 1
    for _ in range(2):
        refused(check_progress(opened.store, opened.ledger, opened.session.plan, ONE, cl), *change[1:])
        assert not opened.db.in_transaction
    assert opened.db.execute(f"SELECT * FROM temp.{table}").fetchall() == kept  # the caller's table is as it was
    opened.close()
    refused(opened.session.check(), *change[1:])  # and the same answer after reopening


def transactions(verdicts):
    """An authorizer answering BEGIN and ROLLBACK as told; everything else goes through."""
    def authorizer(action, operation, *rest):
        if action == sqlite3.SQLITE_TRANSACTION:
            return verdicts.get(operation, sqlite3.SQLITE_OK)
        return sqlite3.SQLITE_OK
    return authorizer


IGNORE, DENY = sqlite3.SQLITE_IGNORE, sqlite3.SQLITE_DENY


@pytest.mark.parametrize("verdicts, left_open", [
    ({"BEGIN": IGNORE, "ROLLBACK": IGNORE}, False),
    ({"BEGIN": IGNORE}, False),
    ({"BEGIN": DENY}, False),
    ({"ROLLBACK": IGNORE}, True),
    ({"ROLLBACK": DENY}, True),
])
def test_p1_a_transaction_that_did_not_begin_or_did_not_end(tmp_path, verdicts, left_open):
    opened = at_step_7(tmp_path)
    seen = []
    opened.db.set_authorizer(transactions(verdicts))
    opened.db.set_trace_callback(seen.append)
    refused(opened.check(), "target_unverifiable", "target")
    opened.db.set_trace_callback(None)
    if "BEGIN" in verdicts:  # nothing at all was read outside a transaction
        assert not any(line.startswith(("PRAGMA", "SELECT")) for line in seen)
    assert opened.db.in_transaction is left_open
    # asked again while the fault lasts: the same refusal, and no new statement on a transaction left open
    refused(opened.check(), "target_unverifiable", "target")
    assert opened.db.in_transaction is left_open
    # the caller's authorizer was not replaced: it is still the one answering
    opened.db.set_authorizer(None)
    if left_open:  # what is left is an empty read transaction; the caller ends it and all is as before
        refused(opened.check(), "target_unverifiable", "target")
        opened.db.execute("ROLLBACK")
    assert opened.check() == Progress(True, "ok", "", 7, 8, "hand[2]", False)
    assert not opened.db.in_transaction
    opened.close()
    assert opened.session.check().done == 7


def test_p1_the_callers_own_transaction_is_still_left_alone(tmp_path):
    opened = at_step_7(tmp_path)
    opened.db.execute("BEGIN")
    opened.db.execute("CREATE TABLE main.callers_work (x)")
    refused(opened.check(), "target_unverifiable", "target")
    assert opened.db.in_transaction
    assert opened.db.execute("SELECT COUNT(*) FROM main.callers_work").fetchone() == (0,)  # not rolled back
    opened.db.execute("ROLLBACK")
    assert opened.check().done == 7
    opened.close()
