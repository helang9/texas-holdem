"""D02-02N: after a fully booked session with rebuys, one seat leaves per call.

Cases from Issue #1, comment 8030026743. Hands and funding are those of
test_cash_rebuy_progress: virtual cents, blinds 100/200, rake 500 basis points
capped at 600.

Needs the cash ledger of PR #4 at 57a4449 outside the checkout; see
test_cash_feed for CASH_LEDGER_FILE. Without it everything here is skipped.
"""

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from database.cash_feed import FeedPlan
from database.cash_leave import leave_session
from database.cash_rebuy_events import rebuy_events
from database.cash_rebuy_leave import LeaveResult, _closes, leave_one
from database.hand_store import HandStore

from .test_cash_feed import cl
from .test_cash_rebuy import BUST, BUST_AGAIN, plan
from .test_cash_rebuy_events import ONE
from .test_cash_rebuy_progress import Session, rows, send, six
from .test_cash_rebuy_step import WRITES, Bare, Trials, failing_receipt
from .test_cash_reconcile import dump

pytestmark = pytest.mark.skipif(cl is None, reason="CASH_LEDGER_FILE not set (cash ledger of PR #4)")


def closes(session):
    store = HandStore(session.src)
    events = rebuy_events(store, session.plan, session.funding, cl)
    store.close()
    return _closes(list(events.steps), session.plan, events, cl)


def booked(tmp_path, left=(), **how):
    """A session whose target holds every step and the departures of the seats in `left`."""
    session = how.pop("session", None) or Session(tmp_path, **how)
    session.target(list(session.steps) + [closes(session)[seat] for seat in left])
    return session


class Run:
    """Both files open; every call of the target's entries and every statement on its connection recorded."""

    def __init__(self, session, wrap=None, api=None):
        self.session, self.api = session, api or cl
        self.store, self.ledger = HandStore(session.src), cl.CashLedger(session.dst)
        self.calls, self.statements = [], []
        for name in ("register_table", "submit", "submit_hand"):
            honest = getattr(self.ledger, name)

            def entry(step, honest=honest, name=name):
                self.calls.append((name, getattr(step, "type", None), getattr(step, "trajectory_id", None)))
                if api is not None:
                    api.stage = "after"
                return wrap(honest, step) if wrap else honest(step)

            setattr(self.ledger, name, entry)
        self.ledger._db.set_trace_callback(self.statements.append)

    def leave(self):
        return leave_one(self.store, self.ledger, self.session.plan, self.session.funding, self.api)

    def writes(self):
        return [s for s in self.statements if s.split()[0] in WRITES]

    def close(self):
        self.ledger._db.set_trace_callback(None)
        self.store.close()
        self.ledger.close()


def one(session, wrap=None, api=None):
    """One call on freshly opened files: (answer or exception, entry calls, write statements on the target)."""
    run = Run(session, wrap, api)
    try:
        try:
            found = run.leave()
        except Exception as error:  # noqa: BLE001 - shown by the assertions
            found = error
        assert not run.store._db.in_transaction
        return found, run.calls, run.writes()
    finally:
        run.close()


def refused(found, code, place, sent=False):
    assert found == LeaveResult(False, code, place, sent=sent)
    assert found.left is None and found.seats is None and found.next is None and found.complete is None


def close_rows(path):
    db = sqlite3.connect(path)
    try:
        return db.execute(
            "SELECT trajectory_id, seq, unit_index, bank_after_cents, table_after_cents FROM events"
            " WHERE type = 'CLOSE' ORDER BY trajectory_id").fetchall()
    finally:
        db.close()


def balances(path):
    db = sqlite3.connect(path)
    try:
        return db.execute("SELECT trajectory_id, account, cents FROM balances ORDER BY 1, 2").fetchall()
    finally:
        db.close()


def everyone(session):
    """The ten tables of a ledger that took every step and then every departure, in seat order."""
    path = str(session.dir / "everyone.db")
    ledger = cl.CashLedger(path)
    for step in list(session.steps) + closes(session):
        assert send(ledger, step).code == "accepted"
    ledger.close()
    found = dump(path)
    Path(path).unlink()
    return found


# -------------------------------------------------------------- two seats


def test_two_seats_leave_one_at_a_time(tmp_path):
    session = booked(tmp_path)
    source = Path(session.src).read_bytes()
    assert (rows(session.dst, "events"), rows(session.dst, "equity_samples")) == (9, 6)

    found, calls, _ = one(session)
    assert found == LeaveResult(True, "advanced", "", (0,), 2, "seats[1].close", False, True)
    assert calls == [("submit", "CLOSE", "A")]
    assert (rows(session.dst, "events"), rows(session.dst, "equity_samples")) == (10, 6)

    found, calls, _ = one(session)
    assert found == LeaveResult(True, "advanced", "", (0, 1), 2, "", True, True)
    assert calls == [("submit", "CLOSE", "B")]
    assert (rows(session.dst, "events"), rows(session.dst, "equity_samples")) == (11, 6)

    # sequence 2 + hands + rebuys, unit hands + 1, the bank takes what was on the table, the table is empty
    assert close_rows(session.dst) == [("A", 4, 3, 480, 0), ("B", 5, 3, 100, 0)]
    assert [row for row in balances(session.dst) if row[1] in ("BANK", "TABLE")] == [
        ("A", "BANK", 480), ("A", "TABLE", 0), ("B", "BANK", 100), ("B", "TABLE", 0)]
    assert dump(session.dst) == everyone(session)
    assert Path(session.src).read_bytes() == source


def test_when_everyone_has_left_nothing_is_sent_however_often(tmp_path):
    session = booked(tmp_path, (0, 1))
    before = Path(session.dst).read_bytes()
    for _ in range(2):
        run = Run(session)
        for _ in range(2):
            assert run.leave() == LeaveResult(True, "complete", "", (0, 1), 2, "", True, False)
            assert not run.ledger._db.in_transaction
        assert run.calls == [] and run.writes() == []
        run.close()
    assert Path(session.dst).read_bytes() == before


@pytest.mark.parametrize("k", range(8))
def test_a_session_short_of_a_step_gets_no_departure(tmp_path, k):
    from .test_cash_rebuy_progress import NEXT

    session = Session(tmp_path)
    session.target(session.steps[:k])
    before = Path(session.dst).read_bytes()
    found, calls, writes = one(session)
    refused(found, "steps_incomplete", NEXT[k])
    assert calls == [] and writes == [] and Path(session.dst).read_bytes() == before


def test_a_seat_that_left_out_of_order_is_accepted_and_only_the_other_is_sent(tmp_path):
    session = booked(tmp_path, (1,))
    found, calls, _ = one(session)
    assert found == LeaveResult(True, "advanced", "", (0, 1), 2, "", True, True)
    assert calls == [("submit", "CLOSE", "A")]
    assert dump(session.dst) == everyone(session)


def test_the_wrong_sequence_number_would_have_suspended_the_seat(tmp_path):
    """What the ledger itself does with B's departure under sequence 4: why the number is worked out."""
    session = booked(tmp_path)
    ledger = cl.CashLedger(session.dst)
    answer = ledger.submit(cl.close_event("B", 4, 3, 100, 100, 100))
    ledger.close()
    assert (answer.status, answer.code) == ("fault", "seq_conflict")
    found, calls, writes = one(session)  # and such a target is not continued
    assert found.ok is False and calls == [] and writes == []


def test_a_cent_in_a_booked_departure_stops_the_next_one(tmp_path):
    session = booked(tmp_path, (0,))
    session.sql("UPDATE postings SET amount_cents = 479 WHERE trajectory_id = 'A' AND seq = 4 AND line_no = 0")
    before = Path(session.dst).read_bytes()
    for _ in range(2):
        found, calls, writes = one(session)
        refused(found, "value_mismatch", "postings[trajectory_id=A,seq=4,line_no=0].amount_cents")
        assert calls == [] and writes == []
    assert Path(session.dst).read_bytes() == before and rows(session.dst, "events") == 10
    # the ledger itself would not have noticed: sent again, A's departure is a duplicate and the bank reads 480
    ledger = cl.CashLedger(session.dst)
    assert ledger.submit(closes(session)[0]).code == "duplicate_ignored"
    assert ledger.balances("A")["BANK"] == 480
    ledger.close()


def test_a_seat_with_nothing_on_the_table_is_closed_without_a_posting(tmp_path):
    funding = ((200, 200), (600, 200))
    session = booked(tmp_path, records=(BUST, BUST_AGAIN), funding=funding)
    for seat in (0, 1):
        found, calls, _ = one(session)
        assert (found.code, found.left, len(calls)) == ("advanced", tuple(range(seat + 1)), 1)
    assert close_rows(session.dst) == [("A", 4, 3, 560, 0), ("B", 5, 3, 200, 0)]
    assert (rows(session.dst, "events"), rows(session.dst, "postings"), rows(session.dst, "equity_samples")) \
        == (11, 10, 6)
    db = sqlite3.connect(session.dst)
    assert db.execute("SELECT COUNT(*) FROM postings WHERE trajectory_id = 'B' AND seq = 5").fetchone() == (0,)
    db.close()
    assert one(session)[0] == LeaveResult(True, "complete", "", (0, 1), 2, "", True, False)


def test_the_older_entry_still_refuses_a_session_with_a_rebuy(tmp_path):
    session = booked(tmp_path)
    before = Path(session.dst).read_bytes()
    store, ledger = HandStore(session.src), cl.CashLedger(session.dst)
    found = leave_session(store, ledger, session.plan, ONE, cl)
    store.close()
    ledger.close()
    assert (found.code, found.path) == ("segment_boundary", "hand[2]")
    assert Path(session.dst).read_bytes() == before


# ------------------------------------------------- nothing is sent when unsure


def test_a_source_that_does_not_check_out_leaves_the_target_untouched(tmp_path):
    session = booked(tmp_path)
    run = Run(session)
    refused(leave_one(run.store, run.ledger, plan(3), ONE, cl), "session_incomplete", "hand[3]")
    refused(leave_one(run.store, run.ledger, session.plan, ((200, 200), (399, 200)), cl),
            "rebuy_unaffordable", "hand[2].stacks[1]")
    run.store._db.execute("PRAGMA user_version=3")
    refused(run.leave(), "source_unverifiable", "source")
    assert run.statements == [] and run.calls == []
    run.close()


@pytest.mark.parametrize("pragma", ["user_version=3", "application_id=0", "application_id=0x44303242"])
def test_a_target_marked_as_something_else_is_sent_nothing(tmp_path, pragma):
    session = booked(tmp_path)
    run = Run(session)
    run.ledger._db.execute(f"PRAGMA {pragma}")
    run.statements.clear()
    for _ in range(2):
        refused(run.leave(), "target_unverifiable", "target")
    assert run.calls == [] and run.writes() == [] and not run.ledger._db.in_transaction
    run.close()
    assert rows(session.dst, "events") == 9


def test_the_callers_transaction_on_the_target_is_left_alone(tmp_path):
    session = booked(tmp_path)
    run = Run(session)
    db = run.ledger._db
    db.execute("CREATE TEMP TABLE caller (x)")
    db.execute("BEGIN")
    db.execute("INSERT INTO caller VALUES (1)")
    run.statements.clear()
    for _ in range(2):
        refused(run.leave(), "target_unverifiable", "target")
    assert run.statements == [] and run.calls == []
    assert db.in_transaction and db.execute("SELECT x FROM caller").fetchall() == [(1,)]
    db.execute("ROLLBACK")
    assert run.leave().code == "advanced" and run.calls == [("submit", "CLOSE", "A")]
    run.close()


def test_a_target_that_cannot_be_read_or_is_closed_is_sent_nothing(tmp_path):
    session = booked(tmp_path)
    run = Run(session)

    def authorizer(action, *rest):
        return sqlite3.SQLITE_IGNORE if action == sqlite3.SQLITE_SELECT else sqlite3.SQLITE_OK

    run.ledger._db.set_authorizer(authorizer)
    refused(run.leave(), "target_unverifiable", "target")
    assert run.calls == [] and run.writes() == []
    run.ledger._db.set_authorizer(None)
    run.ledger._db.close()
    refused(run.leave(), "target_unverifiable", "target")
    assert run.calls == []
    run.store.close()


@pytest.mark.parametrize("left", [(), (0,), (1,), (0, 1)])
@pytest.mark.parametrize("statement, code, place", [
    ("DELETE FROM equity_samples WHERE trajectory_id = 'B' AND seq = 2",
     "missing_row", "equity_samples[trajectory_id=B,seq=2]"),
    ("DELETE FROM hands WHERE hand_no = 2", "missing_row", "hands[table_id=T,hand_no=2]"),
    ("UPDATE balances SET cents = cents + 1 WHERE trajectory_id = 'B' AND account = 'OTHERS'",
     "value_mismatch", "balances[trajectory_id=B,account=OTHERS].cents"),
    ("INSERT INTO equity_samples VALUES ('Mallory', 9, 1)", "extra_row", "equity_samples.trajectory_id"),
    ("INSERT INTO equity_samples VALUES ('A', 9, 480)", "extra_row", "equity_samples[trajectory_id=A,seq=9]"),
])
def test_a_target_that_differs_gets_no_departure_and_no_repair(tmp_path, left, statement, code, place):
    session = booked(tmp_path, left).sql(statement)
    before = Path(session.dst).read_bytes()
    found, calls, writes = one(session)
    refused(found, code, place)
    assert calls == [] and writes == [] and Path(session.dst).read_bytes() == before
    assert "Mallory" not in repr(found)


def test_the_ledger_takes_no_departure_before_the_last_hand_and_neither_does_this(tmp_path):
    session = Session(tmp_path)
    session.target(session.steps[:7])
    ledger = cl.CashLedger(session.dst)
    assert ledger.submit(cl.close_event("A", 3, 2, 380, 380, 380)).code == "premature_close"
    ledger.close()
    found, calls, writes = one(session)
    refused(found, "steps_incomplete", "hand[2]")
    assert calls == [] and writes == []


# ----------------------------------------- receipts that cannot be relied on


@pytest.mark.parametrize("left", [(), (0,)])
def test_accepted_without_anything_written_is_not_progress(tmp_path, left):
    session = booked(tmp_path, left)
    before = Path(session.dst).read_bytes()
    found, calls, writes = one(session, lambda honest, step: cl.Result("accepted", "accepted"))
    refused(found, "step_unconfirmed", f"seats[{len(left)}].close", sent=True)
    assert len(calls) == 1 and writes == [] and Path(session.dst).read_bytes() == before
    found, calls, _ = one(session)
    assert (found.code, found.left, len(calls)) == ("advanced", (*left, len(left)), 1)


@pytest.mark.parametrize("left", [(), (0,)])
def test_a_receipt_lost_after_the_commit_is_not_sent_again(tmp_path, left):
    session = booked(tmp_path, left)

    def lose(honest, step):
        assert honest(step) == cl.Result("accepted", "accepted")
        raise ConnectionError("receipt lost: secret")

    found, calls, _ = one(session, lose)
    refused(found, "step_outcome_unknown", f"seats[{len(left)}].close", sent=True)
    assert len(calls) == 1 and "secret" not in repr(found)
    sent = []
    while True:
        found, calls, _ = one(session)
        sent += calls
        if found.complete:
            break
    assert len(sent) == 1 - len(left)  # the departure that went through is not sent again
    assert dump(session.dst) == everyone(session)


RECEIPTS = {
    "rejected/accepted": (lambda: cl.Result("rejected", "accepted"), "step_outcome_unknown"),
    "accepted/rejected": (lambda: cl.Result("accepted", "seq_gap"), "step_outcome_unknown"),
    "code only": (lambda: Bare(code="accepted"), "step_outcome_unknown"),
    "None": (lambda: None, "step_outcome_unknown"),
    "raises on code": (lambda: failing_receipt("code", sqlite3.OperationalError), "step_outcome_unknown"),
    "raises on status": (lambda: failing_receipt("status", RuntimeError), "step_outcome_unknown"),
    "fault": (lambda: cl.Result("fault", "seq_conflict"), "step_not_accepted"),
    "duplicate": (lambda: cl.Result("duplicate_ignored", "duplicate_ignored"), "step_not_accepted"),
}


@pytest.mark.parametrize("name", sorted(RECEIPTS))
@pytest.mark.parametrize("written", [True, False])
def test_a_receipt_that_does_not_plainly_say_accepted_is_not_progress(tmp_path, name, written):
    session = booked(tmp_path)
    receipt, code = RECEIPTS[name]

    def wrap(honest, step):
        if written:
            assert honest(step) == cl.Result("accepted", "accepted")
        return receipt()

    found, calls, _ = one(session, wrap)
    refused(found, code, "seats[0].close", sent=True)
    assert len(calls) == 1 and "marker" not in repr(found)
    found, calls, _ = one(session)  # judged from the file
    assert (found.code, found.left) == ("advanced", (0, 1) if written else (0,))
    assert calls == [("submit", "CLOSE", "B" if written else "A")]


def test_a_departure_booked_with_a_wrong_figure_is_not_reported(tmp_path):
    session = booked(tmp_path)

    def spoil(honest, step):
        receipt = honest(step)
        db = sqlite3.connect(session.dst)
        db.execute("UPDATE postings SET amount_cents = 479 WHERE trajectory_id = 'A' AND seq = 4")
        db.commit()
        db.close()
        return receipt

    found, calls, _ = one(session, spoil)
    refused(found, "step_unconfirmed", "seats[0].close", sent=True)
    found, calls, writes = one(session)
    refused(found, "value_mismatch", "postings[trajectory_id=A,seq=4,line_no=0].amount_cents")
    assert calls == [] and writes == []


def trial_counts(tmp_path):
    folder = tmp_path / "count"
    folder.mkdir()
    api = Trials()
    found, calls, _ = one(booked(folder), api=api)
    assert found.code == "advanced" and len(calls) == 1
    assert api.count["before"] > 0 and api.count["after"] > 0
    return api.count


@pytest.mark.parametrize("at", ["open", "close"])
def test_a_trial_ledger_failing_before_the_departure_sends_nothing(tmp_path, at):
    for n in range(1, trial_counts(tmp_path)["before"] + 1):
        folder = tmp_path / f"{at}{n}"
        folder.mkdir()
        session = booked(folder)
        before = Path(session.dst).read_bytes()
        found, calls, writes = one(session, api=Trials(("before", n, at)))
        refused(found, "trial_unverifiable", "trial")
        assert calls == [] and writes == [] and "trial-test-marker" not in repr(found)
        assert Path(session.dst).read_bytes() == before
        found, calls, _ = one(session)
        assert (found.code, calls) == ("advanced", [("submit", "CLOSE", "A")])


@pytest.mark.parametrize("at", ["open", "close"])
def test_a_trial_ledger_failing_after_the_departure_confirms_nothing_and_is_not_resent(tmp_path, at):
    for n in range(1, trial_counts(tmp_path)["after"] + 1):
        folder = tmp_path / f"{at}{n}"
        folder.mkdir()
        session = booked(folder)
        found, calls, _ = one(session, api=Trials(("after", n, at)))
        refused(found, "step_unconfirmed", "seats[0].close", sent=True)
        assert calls == [("submit", "CLOSE", "A")] and "trial-test-marker" not in repr(found)
        found, calls, _ = one(session)
        assert (found.code, found.left, calls) == ("advanced", (0, 1), [("submit", "CLOSE", "B")])


def test_an_error_that_is_not_the_databases_is_not_swallowed(tmp_path):
    session = booked(tmp_path)

    class Broken(Trials):
        def CashLedger(self, path):
            raise TypeError("a programming error")

    found, calls, _ = one(session, api=Broken())
    assert type(found) is TypeError and calls == []


# ------------------------------------------------------- a process that dies

CHILD = """
import os, sys
sys.path.insert(0, os.getcwd())
from database.cash_rebuy_leave import leave_one
from database.hand_store import HandStore
from tests.test_cash_feed import cl
from tests.test_cash_rebuy import plan
from tests.test_cash_rebuy_events import ONE

src, dst, where = sys.argv[1:4]
store, ledger = HandStore(src), cl.CashLedger(dst)
setattr(ledger, where, lambda *_: os._exit(7))
leave_one(store, ledger, plan(2), ONE, cl)
os._exit(0)
"""


@pytest.mark.parametrize("left, where, events, needed", [
    ((), "before_commit", 9, 2), ((), "after_commit", 10, 1),
    ((0,), "before_commit", 10, 1), ((0,), "after_commit", 11, 0),
])
def test_a_process_killed_during_a_departure_leaves_whole_departures_only(tmp_path, left, where, events, needed):
    session = booked(tmp_path, left)
    source = Path(session.src).read_bytes()
    done = subprocess.run(
        [sys.executable, "-c", CHILD, session.src, session.dst, where],
        cwd=str(Path(__file__).resolve().parent.parent), env=dict(os.environ), capture_output=True, timeout=120,
        check=False)
    assert done.returncode == 7, done.stderr[-500:]
    assert rows(session.dst, "events") == events
    sent = []
    while True:
        run = Run(session)
        found = run.leave()
        assert not run.ledger._db.in_transaction and not run.store._db.in_transaction
        sent += run.calls
        run.close()
        assert found.ok
        if found.code == "complete":
            break
    assert len(sent) == needed and all(call[:2] == ("submit", "CLOSE") for call in sent)
    assert dump(session.dst) == everyone(session) and Path(session.src).read_bytes() == source


# -------------------------------------------------------------- six seats


def test_six_seats_only_those_still_at_the_table_leave_in_seat_order(tmp_path):
    session = six(tmp_path)
    booked(tmp_path, (1, 3, 5), session=session)
    assert rows(session.dst, "events") == 32
    sent = []
    for expected in ((0, 1, 3, 5), (0, 1, 2, 3, 5), (0, 1, 2, 3, 4, 5)):
        found, calls, _ = one(session)
        assert (found.code, found.left) == ("advanced", expected)
        sent += calls
    assert [call[2] for call in sent] == ["A", "C", "E"]
    found, calls, writes = one(session)
    assert found == LeaveResult(True, "complete", "", (0, 1, 2, 3, 4, 5), 6, "", True, False)
    assert calls == [] and writes == []
    assert [row[1] for row in close_rows(session.dst)] == [5, 4, 5, 5, 5, 5]
    banks = [row[3] for row in close_rows(session.dst)]
    assert banks == [200, 1240, 300, 200, 200, 200] and sum(banks) == 2340 == 2400 - 60
    assert (rows(session.dst, "events"), rows(session.dst, "equity_samples")) == (35, 18)
    assert dump(session.dst) == everyone(session)


def test_six_seats_from_the_start(tmp_path):
    session = booked(tmp_path, session=six(tmp_path))
    for seat in range(6):
        found, calls, _ = one(session)
        assert (found.code, found.left, len(calls)) == ("advanced", tuple(range(seat + 1)), 1)
        assert found.next == (f"seats[{seat + 1}].close" if seat < 5 else "")
    assert dump(session.dst) == everyone(session)


# ------------------------------------------------------------------ other


def test_answers_carry_no_cards_seeds_or_stored_text(tmp_path):
    session = booked(tmp_path)
    found, _, _ = one(session)
    assert set(found.__dict__) == {"ok", "code", "path", "left", "seats", "next", "complete", "sent"}
    store = HandStore(session.src)
    secrets = [str(record["seed"]) for record in store.records("S")]
    secrets += [text for record in store.records("S") for text in record["deck"][:4]]
    store.close()
    session.sql("UPDATE events SET detail_json = 'secret words' WHERE trajectory_id = 'B' AND seq = 2")
    refusal, _, _ = one(session)
    for answer in (found, refusal):
        assert "secret" not in repr(answer) and not any(f"'{s}'" in repr(answer) for s in secrets)


# ------------------------------------------- first review: a plan that is not well formed


def changed(**changes):
    return FeedPlan(**{**plan(2).__dict__, **changes})


BAD_PLANS = {
    "second seat short": (changed(seats=((0, "A"), (1,))), "plan.seats[1]"),
    "first seat long": (changed(seats=((0, "A", 0), (1, "B"))), "plan.seats[0]"),
    "second seat None": (changed(seats=((0, "A"), None)), "plan.seats[1]"),
    "second seat list": (changed(seats=((0, "A"), (1, []))), "plan.seats[1]"),
    "no seats": (changed(seats=None), "plan.seats"),
    "table a list": (changed(table_id=[]), "plan.table_id"),
    "session first": (changed(session_id="", seats=((0,), (1, "B"))), "plan.session_id"),
}


@pytest.mark.parametrize("name", sorted(BAD_PLANS))
def test_p2_a_plan_that_is_not_well_formed_is_refused_not_raised(tmp_path, name):
    session = booked(tmp_path)
    before = Path(session.src).read_bytes(), Path(session.dst).read_bytes()
    bad, place = BAD_PLANS[name]
    run = Run(session)
    for _ in range(2):
        refused(leave_one(run.store, run.ledger, bad, session.funding, cl), "bad_plan", place)
    assert run.statements == [] and run.calls == []  # not one statement on the target
    assert not run.store._db.in_transaction and not run.ledger._db.in_transaction
    assert (Path(session.src).read_bytes(), Path(session.dst).read_bytes()) == before
    found = run.leave()  # the same open ledger, with the plan put right: one departure, A's
    assert found == LeaveResult(True, "advanced", "", (0,), 2, "seats[1].close", False, True)
    assert run.calls == [("submit", "CLOSE", "A")]
    run.close()
