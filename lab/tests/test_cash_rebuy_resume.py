"""D02-02P: from a freshly started process, the books alone decide the next step.

Cases from Issue #1, comment 8034707397, on real temporary files that are
reopened for every call. Hands and funding are those of
test_cash_rebuy_reconcile: virtual cents, big blind 200.

Needs the cash ledger of PR #4 at 57a4449 outside the checkout; see
test_cash_feed for CASH_LEDGER_FILE. Without it everything here is skipped.
"""

import sqlite3
from fractions import Fraction as F
from pathlib import Path

import pytest

from database.cash_feed import FeedPlan
from database.cash_rebuy_resume import Resumed, resume_one
from database.hand_store import HandStore

from .test_cash_feed import cl
from .test_cash_rebuy import plan
from .test_cash_rebuy_leave import booked, everyone
from .test_cash_rebuy_progress import NEXT, Session, rows, six
from .test_cash_rebuy_reconcile import THREE
from .test_cash_rebuy_step import WRITES, Trials
from .test_cash_reconcile import dump

pytestmark = pytest.mark.skipif(cl is None, reason="CASH_LEDGER_FILE not set (cash ledger of PR #4)")

ENTRIES = ("register_table", "submit", "submit_hand")


class Run:
    """Both files freshly opened; every call of the target's entries and every statement on it recorded."""

    def __init__(self, session, wrap=None, api=None):
        self.session, self.api = session, api or cl
        self.store, self.ledger = HandStore(session.src), cl.CashLedger(session.dst)
        self.calls, self.statements = [], []
        for name in ENTRIES:
            honest = getattr(self.ledger, name)

            def entry(step, honest=honest, name=name):
                kind = "table" if name == "register_table" else "hand" if name == "submit_hand" else step.type
                self.calls.append((kind, getattr(step, "trajectory_id", None)))
                return wrap(honest, step) if wrap else honest(step)

            setattr(self.ledger, name, entry)
        self.ledger._db.set_trace_callback(self.statements.append)

    def resume(self, plan_=None, funding=None):
        return resume_one(self.store, self.ledger, plan_ or self.session.plan,
                          funding or self.session.funding, self.api)

    def writes(self):
        return [s for s in self.statements if s.split()[0] in WRITES]

    def close(self):
        self.ledger._db.set_trace_callback(None)
        self.store.close()
        self.ledger.close()


def one(session, wrap=None, api=None):
    """One call in a 'new process': (answer, entry calls, write statements on the target)."""
    run = Run(session, wrap, api)
    try:
        found = run.resume()
        assert not run.store._db.in_transaction and not run.ledger._db.in_transaction
        return found, run.calls, run.writes()
    finally:
        run.close()


def refused(found, code, place, stage=None, sent=False):
    assert found == Resumed(False, code, place, stage, None, sent)
    assert found.scores == () and found.rake_cents is None


def to_the_end(session, limit=40):
    """Call until complete; returns the entry calls of each call."""
    history = []
    for _ in range(limit):
        found, calls, writes = one(session)
        history.append(calls)
        assert found.ok and len(calls) <= 1
        if found.code == "complete":
            assert calls == [] and writes == []
            return found, history
        assert found.code == "advanced" and found.sent and found.scores == () and found.rake_cents is None
    raise AssertionError("did not finish")


def empty(session):
    cl.CashLedger(session.dst).close()
    return session


# -------------------------------------------------------------- two seats


def test_two_seats_from_an_empty_ledger(tmp_path):
    session = empty(Session(tmp_path))
    source = Path(session.src).read_bytes()
    answers, sent = [], []
    for _ in range(11):
        found, calls, writes = one(session)
        answers.append(found)
        sent.append(calls)
        assert len(calls) <= 1
    # eight bookings, two departures, and an eleventh call that only reads
    assert [a.stage for a in answers] == ["steps"] * 8 + ["seats"] * 2 + ["complete"]
    assert [a.code for a in answers] == ["advanced"] * 10 + ["complete"]
    assert [a.next for a in answers[:8]] == NEXT[1:]
    assert [a.next for a in answers[8:]] == ["seats[1].close", "", ""]
    assert [a.sent for a in answers] == [True] * 10 + [False]
    assert all(a.scores == () and a.rake_cents is None for a in answers[:10])  # no figures before the last check
    assert [c[0][0] for c in sent[:10]] == ["table", "OPEN", "BUYIN", "OPEN", "BUYIN", "hand", "BUYIN", "hand",
                                           "CLOSE", "CLOSE"]
    assert [c[0][1] for c in sent[8:10]] == ["A", "B"] and sent[10] == [] and writes == []
    final = answers[10]
    assert [s.net_cents for s in final.scores] == [280, -300] and final.rake_cents == 20
    assert [s.bb_per_100_planned for s in final.scores] == [70, -75]
    assert [s.max_drawdown for s in final.scores] == [0, F(3, 4)]
    assert (rows(session.dst, "events"), rows(session.dst, "equity_samples")) == (11, 6)
    assert dump(session.dst) == everyone(session) and Path(session.src).read_bytes() == source


def test_a_finished_session_is_only_read_however_often(tmp_path):
    session = booked(tmp_path, (0, 1))
    before = Path(session.dst).read_bytes()
    first = None
    for _ in range(2):
        run = Run(session)
        for _ in range(2):
            found = run.resume()
            first = first or found
            assert found == first and found.code == "complete" and not found.sent
        assert run.calls == [] and run.writes() == []
        run.close()
    assert Path(session.dst).read_bytes() == before


def test_the_last_booking_is_not_the_end_of_the_session(tmp_path):
    session = Session(tmp_path)
    session.target(session.steps[:7])
    found, calls, _ = one(session)
    assert found == Resumed(True, "advanced", "", "steps", "", True)  # the steps are done, the session is not
    assert calls == [("hand", None)]
    found, calls, _ = one(session)
    assert (found.stage, found.code, calls) == ("seats", "advanced", [("CLOSE", "A")])


def test_only_the_seat_still_at_the_table_is_closed(tmp_path):
    session = booked(tmp_path, (1,))
    found, calls, _ = one(session)
    assert found == Resumed(True, "advanced", "", "seats", "", True) and calls == [("CLOSE", "A")]
    found, calls, _ = one(session)
    assert found.code == "complete" and calls == [] and [s.net_cents for s in found.scores] == [280, -300]
    assert dump(session.dst) == everyone(session)


# -------------------------------------------------------------- six seats


def test_six_seats_from_an_empty_ledger(tmp_path):
    session = empty(six(tmp_path))
    found, history = to_the_end(session)
    sent = [calls[0] for calls in history if calls]
    assert len(history) == 27 and len(sent) == 26
    assert [kind for kind, _ in sent[20:]] == ["CLOSE"] * 6 and [owner for _, owner in sent[20:]] == list("ABCDEF")
    assert sum(1 for kind, _ in sent[:20] if kind == "CLOSE") == 0
    assert [s.net_cents for s in found.scores] == [-200, 840, -100, -200, -200, -200] and found.rake_cents == 60
    assert (rows(session.dst, "events"), rows(session.dst, "equity_samples")) == (35, 18)
    assert dump(session.dst) == everyone(session)


def test_six_seats_with_three_gone_only_the_others_are_closed(tmp_path):
    session = booked(tmp_path, (1, 3, 5), session=six(tmp_path))
    found, history = to_the_end(session)
    assert [calls[0] for calls in history if calls] == [("CLOSE", "A"), ("CLOSE", "C"), ("CLOSE", "E")]
    assert found.rake_cents == 60 and (rows(session.dst, "events"), rows(session.dst, "equity_samples")) == (35, 18)
    assert dump(session.dst) == everyone(session)


# ----------------------------------------------------- receipts and wrong rows


def lose(honest, step):
    assert honest(step) == cl.Result("accepted", "accepted")
    raise ConnectionError("receipt lost: secret")


@pytest.mark.parametrize("start, left, stage, place, following", [
    (7, (), "steps", "hand[2]", [("CLOSE", "A")]),
    (8, (), "seats", "seats[0].close", [("CLOSE", "B")]),
    (8, (0,), "seats", "seats[1].close", []),
])
def test_a_receipt_lost_after_the_commit(tmp_path, start, left, stage, place, following):
    session = Session(tmp_path)
    if start == 8:
        booked(tmp_path, left, session=session)
    else:
        session.target(session.steps[:start])
    source = Path(session.src).read_bytes()
    found, calls, _ = one(session, lose)
    refused(found, "step_outcome_unknown", place, stage, sent=True)
    assert len(calls) == 1 and "secret" not in repr(found)
    found, calls, writes = one(session)  # a new process, judged from the books: no repeat, the next thing only
    assert calls == following
    if following:
        assert (found.code, found.stage) == ("advanced", "seats")
    else:
        assert found.code == "complete" and writes == [] and [s.net_cents for s in found.scores] == [280, -300]
    to_the_end(session)
    assert dump(session.dst) == everyone(session) and Path(session.src).read_bytes() == source


@pytest.mark.parametrize("start, left, stage, place", [
    (0, (), "steps", "table"), (7, (), "steps", "hand[2]"),
    (8, (), "seats", "seats[0].close"), (8, (0,), "seats", "seats[1].close"),
])
def test_accepted_without_anything_written(tmp_path, start, left, stage, place):
    session = Session(tmp_path)
    if start == 8:
        booked(tmp_path, left, session=session)
    else:
        session.target(session.steps[:start])
    before = Path(session.dst).read_bytes()
    found, calls, writes = one(session, lambda honest, step: cl.Result("accepted", "accepted"))
    refused(found, "step_unconfirmed", place, stage, sent=True)
    assert len(calls) == 1 and writes == [] and Path(session.dst).read_bytes() == before
    found, calls, _ = one(session)  # the same thing again, once, from the books
    assert (found.code, found.stage, len(calls)) == ("advanced", stage, 1)


@pytest.mark.parametrize("receipt, code", [
    (lambda: cl.Result("rejected", "accepted"), "step_outcome_unknown"),
    (lambda: cl.Result("fault", "seq_conflict"), "step_not_accepted"),
])
@pytest.mark.parametrize("start, stage, place", [(7, "steps", "hand[2]"), (8, "seats", "seats[0].close")])
def test_a_refusal_keeps_its_meaning_and_no_other_stage_is_entered(tmp_path, receipt, code, start, stage, place):
    session = Session(tmp_path)
    session.target(session.steps[:start])
    found, calls, _ = one(session, lambda honest, step: receipt())
    refused(found, code, place, stage, sent=True)
    assert len(calls) == 1  # not tried again, nothing else tried


def test_a_cent_in_a_booked_departure_stops_everything(tmp_path):
    session = booked(tmp_path, (1,))
    session.sql("UPDATE postings SET amount_cents = 99 WHERE trajectory_id = 'B' AND seq = 5 AND line_no = 0")
    before = Path(session.dst).read_bytes()
    for _ in range(2):
        found, calls, writes = one(session)
        refused(found, "value_mismatch", "postings[trajectory_id=B,seq=5,line_no=0].amount_cents")
        assert calls == [] and writes == []
    assert Path(session.dst).read_bytes() == before


def test_a_cent_in_an_equity_sample_gives_no_figures_for_anyone(tmp_path):
    session = booked(tmp_path, (0, 1), **THREE)
    assert one(session)[0].code == "complete"
    session.sql("UPDATE equity_samples SET equity_cents = 201 WHERE trajectory_id = 'B' AND seq = 4")
    found, calls, writes = one(session)
    refused(found, "value_mismatch", "equity_samples[trajectory_id=B,seq=4].equity_cents")
    assert calls == [] and writes == []


def test_three_hands_from_an_empty_ledger(tmp_path):
    session = empty(Session(tmp_path, **THREE))
    found, history = to_the_end(session)
    assert [s.net_cents for s in found.scores] == [260, -300] and found.rake_cents == 40
    assert [s.max_drawdown for s in found.scores] == [F(5, 28), F(2, 3)]
    assert sum(1 for calls in history if calls) == len(session.steps) + 2
    assert dump(session.dst) == everyone(session)


# ------------------------------------------------- source, target, trial ledgers


def test_a_source_that_does_not_check_out_leaves_the_target_unread(tmp_path):
    session = Session(tmp_path)
    session.target(session.steps[:7])
    run = Run(session)
    refused(run.resume(plan(3)), "session_incomplete", "hand[3]")
    refused(run.resume(funding=((200, 200), (399, 200))), "rebuy_unaffordable", "hand[2].stacks[1]")
    refused(run.resume(FeedPlan(**{**plan(2).__dict__, "seats": ((0, "A"), (1,))})), "bad_plan", "plan.seats[1]")
    refused(run.resume(funding=((200, 200), (400,))), "bad_funding", "funding[1]")
    run.store._db.execute("PRAGMA user_version=3")
    refused(run.resume(), "source_unverifiable", "source")
    assert run.statements == [] and run.calls == []
    run.close()


@pytest.mark.parametrize("start, left", [(3, ()), (8, ()), (8, (0, 1))])
def test_the_callers_transaction_on_the_target_is_left_alone(tmp_path, start, left):
    session = Session(tmp_path)
    if start == 8:
        booked(tmp_path, left, session=session)
    else:
        session.target(session.steps[:start])
    run = Run(session)
    db = run.ledger._db
    db.execute("CREATE TEMP TABLE caller (x)")
    db.execute("BEGIN")
    db.execute("INSERT INTO caller VALUES (1)")
    run.statements.clear()
    for _ in range(2):
        refused(run.resume(), "target_unverifiable", "target")
    assert run.statements == [] and run.calls == []
    assert db.in_transaction and db.execute("SELECT x FROM caller").fetchall() == [(1,)]
    db.execute("ROLLBACK")
    assert run.resume().ok and len(run.calls) == (0 if left else 1)
    run.close()


@pytest.mark.parametrize("pragma", ["user_version=3", "application_id=0"])
def test_a_target_marked_as_something_else(tmp_path, pragma):
    session = booked(tmp_path, (0,))
    run = Run(session)
    run.ledger._db.execute(f"PRAGMA {pragma}")
    run.statements.clear()
    refused(run.resume(), "target_unverifiable", "target")
    assert run.calls == [] and run.writes() == []
    run.close()


@pytest.mark.parametrize("start", [7, 8])
def test_a_trial_ledger_that_fails_first_sends_nothing(tmp_path, start):
    session = Session(tmp_path)
    session.target(session.steps[:start])
    found, calls, writes = one(session, api=Trials(("before", 1, "open")))
    refused(found, "trial_unverifiable", "trial")
    assert calls == [] and writes == [] and "trial-test-marker" not in repr(found)
    assert one(session)[0].code == "advanced"


def test_a_stage_that_finds_nothing_to_do_is_a_disagreement_not_progress(tmp_path, monkeypatch):
    from database import cash_rebuy_resume
    from database.cash_rebuy_step import StepResult

    session = Session(tmp_path)
    session.target(session.steps[:7])
    monkeypatch.setattr(cash_rebuy_resume, "continue_one",
                        lambda *a: StepResult(True, "complete", "", 8, 8, "", True, False))
    found, calls, writes = one(session)
    refused(found, "stage_disagreement", "hand[2]", "steps")
    assert calls == [] and writes == []


def test_answers_carry_no_cards_seeds_or_stored_text(tmp_path):
    session = booked(tmp_path, (0, 1))
    found, _, _ = one(session)
    assert set(found.__dict__) == {"ok", "code", "path", "stage", "next", "sent", "scores", "rake_cents"}
    store = HandStore(session.src)
    secrets = [str(record["seed"]) for record in store.records("S")]
    secrets += [text for record in store.records("S") for text in record["deck"][:4]]
    store.close()
    session.sql("UPDATE events SET detail_json = 'secret words' WHERE trajectory_id = 'B' AND seq = 2")
    refusal, _, _ = one(session)
    for answer in (found, refusal):
        assert "secret" not in repr(answer) and not any(f"'{s}'" in repr(answer) for s in secrets)


def test_no_table_is_added_to_either_file(tmp_path):
    session = empty(Session(tmp_path))
    names = []
    for path in (session.src, session.dst):
        db = sqlite3.connect(path)
        names.append(db.execute("SELECT name FROM sqlite_master ORDER BY name").fetchall())
        db.close()
    to_the_end(session)
    for path, before in zip((session.src, session.dst), names):
        db = sqlite3.connect(path)
        assert db.execute("SELECT name FROM sqlite_master ORDER BY name").fetchall() == before
        db.close()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["source.db", "target.db"]
