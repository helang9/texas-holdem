"""D02-02M: one checked step at a time from a stored session into its target ledger.

Cases from Issue #1, comment 8025299817. Hands and funding are those of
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

from database.cash_rebuy_step import StepResult, continue_one
from database.hand_store import HandStore

from .test_cash_feed import cl
from .test_cash_rebuy import plan
from .test_cash_rebuy_events import ONE
from .test_cash_rebuy_progress import NEXT, Session, rows, send, six
from .test_cash_reconcile import dump

pytestmark = pytest.mark.skipif(cl is None, reason="CASH_LEDGER_FILE not set (cash ledger of PR #4)")

ENTRIES = ("register_table", "submit", "submit_hand")
WRITES = ("INSERT", "UPDATE", "DELETE", "REPLACE")


class Run:
    """Both files open, every call of the target's entries and every statement on its connection recorded."""

    def __init__(self, session, wrap=None):
        self.session = session
        self.store, self.ledger = HandStore(session.src), cl.CashLedger(session.dst)
        self.calls, self.statements = [], []
        for name in ENTRIES:
            honest = getattr(self.ledger, name)

            def entry(step, honest=honest, name=name):
                self.calls.append(name)
                return wrap(honest, step) if wrap else honest(step)

            setattr(self.ledger, name, entry)
        self.ledger._db.set_trace_callback(self.statements.append)

    def step(self):
        return continue_one(self.store, self.ledger, self.session.plan, self.session.funding, cl)

    def writes(self):
        return [s for s in self.statements if s.split()[0] in WRITES]

    def close(self):
        self.ledger._db.set_trace_callback(None)
        self.store.close()
        self.ledger.close()


def one_step(session, wrap=None):
    """One call on freshly opened files: (answer, entry calls, write statements on the target)."""
    run = Run(session, wrap)
    try:
        found = run.step()
        assert not run.store._db.in_transaction
        return found, run.calls, run.writes()
    finally:
        run.close()


def whole(session):
    """The ten tables of a ledger that took every step in one go."""
    path = str(session.dir / "whole.db")
    ledger = cl.CashLedger(path)
    for step in session.steps:
        assert send(ledger, step).code == "accepted"
    ledger.close()
    found = dump(path)
    Path(path).unlink()
    return found


def refused(found, code, place, sent=False):
    assert found == StepResult(False, code, place, sent=sent)
    assert found.done is None and found.total is None and found.next is None and found.complete is None


def empty(session):
    cl.CashLedger(session.dst).close()
    return session


# -------------------------------------------------------------- two seats


def test_two_seats_step_by_step_reopening_each_time(tmp_path):
    session = empty(Session(tmp_path))
    source = Path(session.src).read_bytes()
    counts = {}
    for k in range(8):
        found, calls, _ = one_step(session)
        assert found == StepResult(True, "advanced", "", k + 1, 8, NEXT[k + 1], k + 1 == 8, True)
        assert len(calls) == 1  # one entry call per step, of the right kind
        assert calls[0] == ("register_table" if k == 0 else "submit_hand" if k in (5, 7) else "submit")
        counts[k + 1] = rows(session.dst, "events"), rows(session.dst, "equity_samples")
    assert (counts[6], counts[7], counts[8]) == ((6, 4), (7, 4), (9, 6))
    assert dump(session.dst) == whole(session)
    assert Path(session.src).read_bytes() == source


def test_a_finished_target_is_sent_nothing_however_often(tmp_path):
    session = Session(tmp_path)
    session.target(session.steps)
    before = Path(session.dst).read_bytes()
    for _ in range(2):
        run = Run(session)
        for _ in range(2):
            assert run.step() == StepResult(True, "complete", "", 8, 8, "", True, False)
            assert not run.ledger._db.in_transaction
        assert run.calls == [] and run.writes() == []
        run.close()
    assert Path(session.dst).read_bytes() == before


@pytest.mark.parametrize("k", range(8))
def test_each_step_from_a_target_already_at_k(tmp_path, k):
    session = Session(tmp_path)
    session.target(session.steps[:k])
    found, calls, _ = one_step(session)
    assert (found.code, found.done, found.next, len(calls)) == ("advanced", k + 1, NEXT[k + 1], 1)
    again = cl.CashLedger(str(tmp_path / "again.db"))
    for step in session.steps[:k + 1]:
        assert send(again, step).code == "accepted"
    again.close()
    assert dump(session.dst) == dump(str(tmp_path / "again.db"))


def test_the_cent_in_the_rebuy_posting_stops_the_second_hand(tmp_path):
    session = Session(tmp_path)
    session.target(session.steps[:7]).sql(
        "UPDATE postings SET amount_cents = 199 WHERE trajectory_id = 'B' AND seq = 3 AND line_no = 0")
    before = Path(session.dst).read_bytes()
    for _ in range(2):
        found, calls, writes = one_step(session)
        refused(found, "value_mismatch", "postings[trajectory_id=B,seq=3,line_no=0].amount_cents")
        assert calls == [] and writes == []
    assert Path(session.dst).read_bytes() == before and rows(session.dst, "hands") == 1


# ------------------------------------------------- nothing is sent when unsure


def test_a_source_that_does_not_check_out_leaves_the_target_untouched(tmp_path):
    session = Session(tmp_path)
    session.target(session.steps[:7])
    run = Run(session)
    refused(continue_one(run.store, run.ledger, plan(3), ONE, cl), "session_incomplete", "hand[3]")
    refused(continue_one(run.store, run.ledger, session.plan, ((200, 200), (399, 200)), cl),
            "rebuy_unaffordable", "hand[2].stacks[1]")
    run.store._db.execute("PRAGMA user_version=3")
    refused(run.step(), "source_unverifiable", "source")
    assert run.statements == [] and run.calls == []  # not one statement on the target
    run.close()


@pytest.mark.parametrize("pragma", ["user_version=3", "application_id=0", "application_id=0x44303242"])
def test_a_target_marked_as_something_else_is_sent_nothing(tmp_path, pragma):
    session = Session(tmp_path)
    session.target(session.steps[:7])
    run = Run(session)
    run.ledger._db.execute(f"PRAGMA {pragma}")  # on the open connection: the ledger itself refuses to open such a file
    run.statements.clear()
    for _ in range(2):
        refused(run.step(), "target_unverifiable", "target")
    assert run.calls == [] and run.writes() == [] and not run.ledger._db.in_transaction
    assert rows(session.dst, "hands") == 1
    run.close()


def test_the_callers_transaction_on_the_target_is_left_alone(tmp_path):
    session = Session(tmp_path)
    session.target(session.steps[:7])
    run = Run(session)
    db = run.ledger._db
    db.execute("CREATE TEMP TABLE caller (x)")
    db.execute("BEGIN")
    db.execute("INSERT INTO caller VALUES (1)")
    run.statements.clear()
    for _ in range(2):
        refused(run.step(), "target_unverifiable", "target")
    assert run.statements == [] and run.calls == []  # not read, not written, not ended
    assert db.in_transaction and db.execute("SELECT x FROM caller").fetchall() == [(1,)]
    db.execute("ROLLBACK")
    assert run.step().code == "advanced" and run.calls == ["submit_hand"]
    run.close()


def test_a_target_that_cannot_be_read_is_sent_nothing(tmp_path):
    session = Session(tmp_path)
    session.target(session.steps[:7])
    run = Run(session)

    def authorizer(action, *rest):
        return sqlite3.SQLITE_IGNORE if action == sqlite3.SQLITE_SELECT else sqlite3.SQLITE_OK

    run.ledger._db.set_authorizer(authorizer)
    refused(run.step(), "target_unverifiable", "target")
    assert run.calls == [] and run.writes() == []
    run.ledger._db.set_authorizer(None)
    assert run.step().code == "advanced"
    run.close()


def test_a_closed_target_is_sent_nothing(tmp_path):
    session = Session(tmp_path)
    session.target(session.steps[:7])
    run = Run(session)
    run.ledger._db.close()
    refused(run.step(), "target_unverifiable", "target")
    assert run.calls == []
    run.store.close()


@pytest.mark.parametrize("statement, code, place", [
    ("DELETE FROM equity_samples WHERE trajectory_id = 'B' AND seq = 2",
     "missing_row", "equity_samples[trajectory_id=B,seq=2]"),
    ("INSERT INTO table_rake VALUES ('T', 2, 0, 0)", "extra_row", "table_rake[table_id=T,hand_no=2]"),
    ("UPDATE balances SET cents = 299 WHERE trajectory_id = 'B' AND account = 'OTHERS'",
     "value_mismatch", "balances[trajectory_id=B,account=OTHERS].cents"),
    ("INSERT INTO equity_samples VALUES ('Mallory', 9, 1)", "extra_row", "equity_samples.trajectory_id"),
])
def test_a_target_that_differs_is_not_continued_or_repaired(tmp_path, statement, code, place):
    session = Session(tmp_path)
    session.target(session.steps[:7]).sql(statement)
    before = Path(session.dst).read_bytes()
    found, calls, writes = one_step(session)
    refused(found, code, place)
    assert calls == [] and writes == [] and Path(session.dst).read_bytes() == before
    assert "Mallory" not in repr(found)


# ----------------------------------------- receipts that cannot be relied on


@pytest.mark.parametrize("k", [0, 1, 2, 6, 7])
def test_accepted_without_anything_written_is_not_progress(tmp_path, k):
    session = Session(tmp_path)
    session.target(session.steps[:k])
    before = Path(session.dst).read_bytes()
    found, calls, writes = one_step(session, lambda honest, step: cl.Result("accepted", "accepted"))
    refused(found, "step_unconfirmed", NEXT[k], sent=True)
    assert len(calls) == 1 and writes == [] and Path(session.dst).read_bytes() == before
    found, calls, _ = one_step(session)  # the next call judges from the file: still k
    assert (found.code, found.done, len(calls)) == ("advanced", k + 1, 1)


@pytest.mark.parametrize("k", [0, 1, 2, 6, 7])
def test_a_receipt_lost_after_the_commit_is_not_sent_again(tmp_path, k):
    session = Session(tmp_path)
    session.target(session.steps[:k])

    def lose(honest, step):
        assert honest(step).code == "accepted"
        raise ConnectionError("receipt lost: secret")

    found, calls, _ = one_step(session, lose)
    refused(found, "step_outcome_unknown", NEXT[k], sent=True)
    assert len(calls) == 1 and "secret" not in repr(found)
    found, calls, _ = one_step(session)  # the file is at k + 1: the step is not booked twice
    if k + 1 == 8:
        assert (found.code, found.done, calls) == ("complete", 8, [])
    else:
        assert (found.code, found.done, len(calls)) == ("advanced", k + 2, 1)
    while not found.complete:
        found, _, _ = one_step(session)
    assert dump(session.dst) == whole(session)


def test_an_error_before_anything_was_written_is_unknown_too_and_retried_from_the_file(tmp_path):
    session = Session(tmp_path)
    session.target(session.steps[:7])

    def fail(honest, step):
        raise RuntimeError("nothing sent")

    found, calls, writes = one_step(session, fail)
    refused(found, "step_outcome_unknown", "hand[2]", sent=True)
    assert len(calls) == 1 and writes == []
    found, calls, _ = one_step(session)
    assert (found.code, found.done, len(calls)) == ("advanced", 8, 1)


@pytest.mark.parametrize("receipt", [
    cl.Result("duplicate_ignored", "duplicate_ignored") if cl else None,
    cl.Result("rejected", "seq_gap") if cl else None,
])
def test_any_other_receipt_stops_the_step(tmp_path, receipt):
    session = Session(tmp_path)
    session.target(session.steps[:7])
    found, calls, _ = one_step(session, lambda honest, step: receipt)
    refused(found, "step_not_accepted", "hand[2]", sent=True)
    assert len(calls) == 1


@pytest.mark.parametrize("receipt", [None, "accepted", cl.Result("accepted", 1) if cl else None])
def test_a_receipt_that_cannot_be_read_is_unknown(tmp_path, receipt):
    session = Session(tmp_path)
    session.target(session.steps[:7])
    found, calls, _ = one_step(session, lambda honest, step: receipt)
    refused(found, "step_outcome_unknown", "hand[2]", sent=True)
    assert len(calls) == 1


def test_a_step_booked_with_a_wrong_figure_is_not_reported_as_progress(tmp_path):
    session = Session(tmp_path)
    session.target(session.steps[:6])

    def spoil(honest, step):
        receipt = honest(step)
        db = sqlite3.connect(session.dst)
        db.execute("UPDATE postings SET amount_cents = 199 WHERE trajectory_id = 'B' AND seq = 3")
        db.commit()
        db.close()
        return receipt

    found, calls, _ = one_step(session, spoil)
    refused(found, "step_unconfirmed", "hand[2].stacks[1]", sent=True)
    found, calls, writes = one_step(session)
    refused(found, "value_mismatch", "postings[trajectory_id=B,seq=3,line_no=0].amount_cents")
    assert calls == [] and writes == []


def test_a_target_left_in_a_transaction_by_the_step_is_not_confirmed(tmp_path):
    session = Session(tmp_path)
    session.target(session.steps[:7])
    run = Run(session, lambda honest, step: (honest(step), run.ledger._db.execute("BEGIN"))[0])
    refused(run.step(), "step_unconfirmed", "hand[2]", sent=True)
    assert run.ledger._db.in_transaction  # not ended here
    refused(run.step(), "target_unverifiable", "target")
    assert len(run.calls) == 1
    run.ledger._db.execute("ROLLBACK")
    assert run.step() == StepResult(True, "complete", "", 8, 8, "", True, False)
    run.close()


# ------------------------------------------------------- a process that dies

CHILD = """
import os, sys
sys.path.insert(0, os.getcwd())
from database.cash_rebuy_step import continue_one
from database.hand_store import HandStore
from tests.test_cash_feed import cl
from tests.test_cash_rebuy import plan
from tests.test_cash_rebuy_events import ONE

src, dst, where = sys.argv[1:4]
store, ledger = HandStore(src), cl.CashLedger(dst)
die = lambda *_: os._exit(7)
if where == "before_commit":
    ledger.before_commit = die
elif where == "after_commit":
    ledger.after_commit = die
else:  # after the first seat's event row of the hand: die when the second is about to be written
    seen = []
    def trace(statement):
        if statement.startswith("INSERT INTO events"):
            seen.append(1)
            if len(seen) == 2:
                os._exit(7)
    ledger._db.set_trace_callback(trace)
continue_one(store, ledger, plan(2), ONE, cl)
os._exit(0)
"""


@pytest.mark.parametrize("start, where, left_at", [
    (6, "before_commit", 6), (6, "after_commit", 7),
    (7, "first_seat_only", 7), (7, "before_commit", 7), (7, "after_commit", 8),
])
def test_a_process_killed_during_a_step_leaves_a_prefix_and_nothing_is_booked_twice(tmp_path, start, where, left_at):
    session = Session(tmp_path)
    session.target(session.steps[:start])
    done = subprocess.run(
        [sys.executable, "-c", CHILD, session.src, session.dst, where],
        cwd=str(Path(__file__).resolve().parent.parent), env=dict(os.environ), capture_output=True, timeout=120, check=False)
    assert done.returncode == 7, done.stderr[-500:]
    assert session.check().done == left_at  # the ten tables are exactly a prefix
    sent = []
    while True:
        found, calls, _ = one_step(session)
        sent += calls
        if found.complete:
            break
        assert found.code == "advanced"
    assert len(sent) == 8 - left_at  # only what was missing
    assert dump(session.dst) == whole(session)
    assert (rows(session.dst, "events"), rows(session.dst, "equity_samples")) == (9, 6)


# -------------------------------------------------------------- six seats


def test_six_seats_from_step_14_only_the_first_seats_rebuy_goes(tmp_path):
    session = six(tmp_path)
    session.target(session.steps[:14])
    found, calls, _ = one_step(session)
    assert found == StepResult(True, "advanced", "", 15, 20, "hand[2].stacks[2]", False, True)
    assert calls == ["submit"] and rows(session.dst, "events") == 19
    assert session.check().done == 15


def test_six_seats_a_rebuy_out_of_seat_order_is_not_continued(tmp_path):
    session = six(tmp_path)
    session.target(session.steps[:14] + session.steps[15:16])  # the third seat's rebuy, the first seat's missing
    assert rows(session.dst, "events") == 19
    source, before = Path(session.src).read_bytes(), (Path(session.dst).read_bytes(), dump(session.dst))
    for _ in range(2):
        run = Run(session)
        refused(run.step(), "value_mismatch", "trajectories[trajectory_id=A].next_seq")
        assert run.calls == [] and run.writes() == []
        assert not run.store._db.in_transaction and not run.ledger._db.in_transaction
        run.close()
    assert (Path(session.dst).read_bytes(), dump(session.dst)) == before
    assert Path(session.src).read_bytes() == source


def test_six_seats_all_twenty_steps(tmp_path):
    session = empty(six(tmp_path))
    sent = []
    for k in range(20):
        found, calls, _ = one_step(session)
        assert (found.code, found.done, found.total) == ("advanced", k + 1, 20)
        sent += calls
    assert len(sent) == 20 and found.complete
    assert one_step(session)[:2] == (StepResult(True, "complete", "", 20, 20, "", True, False), [])
    assert dump(session.dst) == whole(session)


# ------------------------------------------------------------------ other


def test_answers_carry_no_cards_seeds_or_stored_text(tmp_path):
    session = Session(tmp_path)
    session.target(session.steps[:7])
    found, _, _ = one_step(session)
    assert set(found.__dict__) == {"ok", "code", "path", "done", "total", "next", "complete", "sent"}
    store = HandStore(session.src)
    secrets = [str(record["seed"]) for record in store.records("S")]
    secrets += [text for record in store.records("S") for text in record["deck"][:4]]
    store.close()
    session.sql("UPDATE events SET detail_json = 'secret words' WHERE trajectory_id = 'B' AND seq = 2")
    refusal, _, _ = one_step(session)
    for answer in (found, refusal):
        assert "secret" not in repr(answer) and not any(f"'{s}'" in repr(answer) for s in secrets)


# ------------------------------------ first review: trial ledgers that fail, receipts in two parts


class Trials:
    """The ledger module; its in-memory ledgers are counted per stage and one of them can be made to fail.

    The stage is "before" until an entry of the target has been called and "after" from then on.
    `fail` is (stage, number within the stage counted from 1, "open" or "close"), or None.
    """

    def __init__(self, fail=None):
        self.fail, self.stage, self.count = fail, "before", {"before": 0, "after": 0}

    def __getattr__(self, name):
        return getattr(cl, name)

    def CashLedger(self, path):
        self.count[self.stage] += 1
        here = (self.stage, self.count[self.stage])
        if self.fail == (*here, "open"):
            raise sqlite3.OperationalError("trial-test-marker")
        ledger = cl.CashLedger(path)
        if self.fail == (*here, "close"):
            honest = ledger.close

            def close():
                honest()
                raise sqlite3.OperationalError("trial-test-marker")

            ledger.close = close
        return ledger


def staged(session, fail=None):
    """One call with `Trials`: (answer or the exception, entry calls, target statements, the api)."""
    api = Trials(fail)
    run = Run(session, lambda honest, step: (setattr(api, "stage", "after"), honest(step))[1])
    try:
        try:
            found = continue_one(run.store, run.ledger, session.plan, session.funding, api)
        except Exception as error:  # noqa: BLE001 - shown by the assertions
            found = error
        return found, list(run.calls), list(run.statements), api
    finally:
        run.close()


def at_seven(tmp_path):
    session = Session(tmp_path)
    session.target(session.steps[:7])
    return session


def trial_counts(tmp_path):
    folder = tmp_path / "count"
    folder.mkdir()
    found, calls, _, api = staged(at_seven(folder))
    assert found.code == "advanced" and len(calls) == 1
    assert api.count["before"] > 0 and api.count["after"] > 0
    return api.count


@pytest.mark.parametrize("at", ["open", "close"])
def test_p1_a_trial_ledger_failing_before_the_step_sends_nothing(tmp_path, at):
    count = trial_counts(tmp_path)["before"]
    for n in range(1, count + 1):
        folder = tmp_path / f"{at}{n}"
        folder.mkdir()
        session = at_seven(folder)
        before = Path(session.dst).read_bytes()
        found, calls, statements, _ = staged(session, ("before", n, at))
        refused(found, "trial_unverifiable", "trial")
        assert calls == [] and "trial-test-marker" not in repr(found)
        assert [s for s in statements if s.split()[0] in WRITES] == []
        assert Path(session.dst).read_bytes() == before and session.check().done == 7
        found, calls, _ = one_step(session)  # with the fault gone only the second hand goes
        assert (found.code, found.done, calls) == ("advanced", 8, ["submit_hand"])


@pytest.mark.parametrize("at", ["open", "close"])
def test_p1_a_source_check_that_fails_on_its_trial_leaves_the_target_unread(tmp_path, at):
    session = at_seven(tmp_path)
    found, calls, statements, _ = staged(session, ("before", 1, at))  # the first is the source's own trial
    refused(found, "trial_unverifiable", "trial")
    assert calls == [] and statements == []


@pytest.mark.parametrize("at", ["open", "close"])
def test_p1_a_trial_ledger_failing_after_the_step_confirms_nothing_and_is_not_resent(tmp_path, at):
    count = trial_counts(tmp_path)["after"]
    for n in range(1, count + 1):
        folder = tmp_path / f"{at}{n}"
        folder.mkdir()
        session = at_seven(folder)
        found, calls, _, _ = staged(session, ("after", n, at))
        refused(found, "step_unconfirmed", "hand[2]", sent=True)
        assert calls == ["submit_hand"] and "trial-test-marker" not in repr(found)
        assert session.check().done == 8  # it is in the file all the same
        found, calls, writes = one_step(session)
        assert found == StepResult(True, "complete", "", 8, 8, "", True, False)
        assert calls == [] and writes == []


def test_p1_an_error_that_is_not_the_databases_is_not_swallowed(tmp_path):
    session = at_seven(tmp_path)

    class Broken(Trials):
        def CashLedger(self, path):
            raise TypeError("a programming error")

    run = Run(session)
    with pytest.raises(TypeError):
        continue_one(run.store, run.ledger, session.plan, session.funding, Broken())
    assert run.calls == []
    run.close()


class Bare:
    """A receipt with only the named parts."""

    def __init__(self, **parts):
        self.__dict__.update(parts)


CONTRADICTIONS = {
    "rejected/accepted": lambda: cl.Result("rejected", "accepted"),
    "fault/accepted": lambda: cl.Result("fault", "accepted"),
    "None/accepted": lambda: cl.Result(None, "accepted"),
    "code only": lambda: Bare(code="accepted"),
    "accepted/rejected": lambda: cl.Result("accepted", "seq_gap"),
    "accepted/None": lambda: cl.Result("accepted", None),
    "status only": lambda: Bare(status="accepted"),
    "bytes": lambda: cl.Result(b"accepted", b"accepted"),
}


@pytest.mark.parametrize("k", [0, 1, 2, 5, 6, 7])
@pytest.mark.parametrize("name", sorted(CONTRADICTIONS))
def test_p2_a_receipt_whose_parts_do_not_both_say_accepted_is_not_progress(tmp_path, k, name):
    session = Session(tmp_path)
    session.target(session.steps[:k])

    def wrap(honest, step):
        assert honest(step) == cl.Result("accepted", "accepted")  # the ledger really booked it
        return CONTRADICTIONS[name]()

    found, calls, _ = one_step(session, wrap)
    refused(found, "step_outcome_unknown", NEXT[k], sent=True)
    assert len(calls) == 1 and session.check().done == k + 1
    found, calls, writes = one_step(session)  # judged from the file; the step is not sent again
    if k == 7:
        assert found == StepResult(True, "complete", "", 8, 8, "", True, False)
        assert calls == [] and writes == []
    else:
        assert (found.code, found.done, len(calls)) == ("advanced", k + 2, 1)


@pytest.mark.parametrize("status, code", [
    ("rejected", "out_of_order"), ("fault", "seat_mismatch"), ("duplicate_ignored", "duplicate_ignored")])
def test_p2_a_plain_refusal_is_still_a_refusal(tmp_path, status, code):
    session = at_seven(tmp_path)
    found, calls, _ = one_step(session, lambda honest, step: cl.Result(status, code))
    refused(found, "step_not_accepted", "hand[2]", sent=True)
    assert len(calls) == 1


def test_p2_the_ledgers_own_accepted_receipt_has_both_parts(tmp_path):
    session = empty(Session(tmp_path))
    ledger = cl.CashLedger(session.dst)
    assert [send(ledger, step) for step in session.steps] == [cl.Result("accepted", "accepted")] * 8
    ledger.close()


# ------------------------------------------- second review: a receipt that fails when read


def failing_receipt(part, error):
    """A receipt saying accepted in one part and raising `error` when the named part is read."""

    class Receipt:
        status = code = "accepted"

    def fail(self):
        raise error("test-receipt-marker")

    setattr(Receipt, part, property(fail))
    return Receipt()


@pytest.mark.parametrize("part", ["code", "status"])
@pytest.mark.parametrize("error", [sqlite3.OperationalError, RuntimeError])
@pytest.mark.parametrize("written", [True, False])
def test_p2_a_receipt_that_raises_when_read_is_unknown_not_an_exception(tmp_path, part, error, written):
    session = at_seven(tmp_path)

    def wrap(honest, step):
        if written:
            assert honest(step) == cl.Result("accepted", "accepted")
        return failing_receipt(part, error)

    found, calls, _ = one_step(session, wrap)
    refused(found, "step_outcome_unknown", "hand[2]", sent=True)
    assert calls == ["submit_hand"] and "test-receipt-marker" not in repr(found)
    assert session.check().done == (8 if written else 7)
    found, calls, writes = one_step(session)  # judged from the file
    if written:
        assert found == StepResult(True, "complete", "", 8, 8, "", True, False)
        assert calls == [] and writes == []
    else:
        assert (found.code, found.done, calls) == ("advanced", 8, ["submit_hand"])
    assert dump(session.dst) == whole(session)
