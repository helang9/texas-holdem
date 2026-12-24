"""D02-02O: read-only reconciliation after a fully booked session with rebuys and everyone gone.

Cases from Issue #1, comment 8033122859. Hands and funding are those of
test_cash_rebuy_leave: virtual cents, big blind 200, rake 500 basis points
capped at 600.

Needs the cash ledger of PR #4 at 57a4449 outside the checkout; see
test_cash_feed for CASH_LEDGER_FILE. Without it everything here is skipped.
"""

import sqlite3
from fractions import Fraction as F
from pathlib import Path

import pytest

from database.cash_feed import FeedPlan
from database.cash_rebuy_reconcile import LeftReconciliation, reconcile_left
from database.hand_store import HandStore

from .test_cash_feed import cl
from .test_cash_rebuy import BUST, BUST_AGAIN, THIRD, plan
from .test_cash_rebuy_events import ONE
from .test_cash_rebuy_leave import booked
from .test_cash_rebuy_progress import NEXT, Session, six
from .test_cash_rebuy_step import WRITES, Trials
from .test_cash_reconcile import dump

pytestmark = pytest.mark.skipif(cl is None, reason="CASH_LEDGER_FILE not set (cash ledger of PR #4)")

THREE = {"records": (BUST, BUST_AGAIN, THIRD), "plan_": plan(3) if cl else None, "funding": ((200, 200), (600, 200))}
ENTRIES = ("register_table", "submit", "submit_hand")


class Run:
    """Both files open; any call of the target's entries and every statement on its connection recorded."""

    def __init__(self, session, api=None):
        self.session, self.api = session, api or cl
        self.store, self.ledger = HandStore(session.src), cl.CashLedger(session.dst)
        self.calls, self.statements = [], []
        for name in ENTRIES:
            setattr(self.ledger, name, lambda step, name=name: self.calls.append(name))
        self.ledger._db.set_trace_callback(self.statements.append)

    def read(self, plan_=None, funding=None):
        return reconcile_left(self.store, self.ledger, plan_ or self.session.plan,
                              funding or self.session.funding, self.api)

    def writes(self):
        return [s for s in self.statements if s.split()[0] in WRITES]

    def close(self):
        self.ledger._db.set_trace_callback(None)
        self.store.close()
        self.ledger.close()


def examined(session, api=None):
    """Twice on open connections and twice more after reopening: one answer, nothing sent, nothing changed."""
    before = Path(session.src).read_bytes(), Path(session.dst).read_bytes(), dump(session.dst)
    files = sorted(p.name for p in session.dir.iterdir())
    found = []
    for _ in range(2):
        run = Run(session, api)
        for _ in range(2):
            found.append(run.read())
            assert not run.store._db.in_transaction and not run.ledger._db.in_transaction
        assert run.calls == [] and run.writes() == []
        run.close()
    assert all(one == found[0] for one in found)
    assert (Path(session.src).read_bytes(), Path(session.dst).read_bytes(), dump(session.dst)) == before
    assert sorted(p.name for p in session.dir.iterdir()) == files
    return found[0]


def refused(found, code, place):
    assert found == LeftReconciliation(False, code, place)
    assert found.scores == () and found.rake_cents is None  # no figures for anyone at the table


def figures(found):
    assert found.ok and found.code == "ok" and found.path == ""
    return ([s.net_cents for s in found.scores], [s.bb_per_100_planned for s in found.scores],
            [s.max_drawdown for s in found.scores])


# ------------------------------------------------------------ the figures


def test_two_seats(tmp_path):
    found = examined(booked(tmp_path, (0, 1)))
    assert figures(found) == ([280, -300], [70, -75], [0, F(3, 4)])
    assert [s.equity_cents for s in found.scores] == [((0, 200), (2, 380), (3, 480)), ((0, 400), (2, 200), (4, 100))]
    assert [(s.seat, s.trajectory_id) for s in found.scores] == [(0, "A"), (1, "B")]
    assert found.rake_cents == 20 and sum(s.net_cents for s in found.scores) + found.rake_cents == 0


def test_three_hands_two_rebuys(tmp_path):
    found = examined(booked(tmp_path, (0, 1), **THREE))
    assert figures(found) == ([260, -300], [F(130, 3), -50], [F(5, 28), F(2, 3)])
    # a rebuy uses a sequence number and adds no sample: hands + 1 samples each
    assert found.scores[1].equity_cents == ((0, 600), (2, 400), (4, 200), (6, 300))
    assert found.scores[0].equity_cents == ((0, 200), (2, 380), (3, 560), (4, 460))
    assert found.rake_cents == 40 and sum(s.net_cents for s in found.scores) + 40 == 0


def test_six_seats(tmp_path):
    found = examined(booked(tmp_path, tuple(range(6)), session=six(tmp_path)))
    assert figures(found) == (
        [-200, 840, -100, -200, -200, -200], [-50, 210, -25, -50, -50, -50],
        [F(1, 2), F(5, 67), F(1, 2), F(1, 2), F(1, 2), F(1, 2)])
    assert all(len(s.equity_cents) == 3 for s in found.scores)
    assert found.rake_cents == 60 and sum(s.net_cents for s in found.scores) == -60


def test_figures_are_exact_fractions_and_whole_cents(tmp_path):
    found = examined(booked(tmp_path, (0, 1), **THREE))
    for score in found.scores:
        assert type(score.net_cents) is int and type(score.bb_per_100_planned) is F
        assert type(score.max_drawdown) is F and all(type(v) is int for pair in score.equity_cents for v in pair)


def test_the_order_in_which_the_seats_left_does_not_matter(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    assert examined(booked(a, (0, 1))) == examined(booked(b, (1, 0)))


# -------------------------------------------- the cent the summary does not see


def test_one_cent_in_an_equity_sample_gives_no_figures_for_anyone(tmp_path):
    session = booked(tmp_path, (0, 1), **THREE)
    session.sql("UPDATE equity_samples SET equity_cents = 201 WHERE trajectory_id = 'B' AND seq = 4")
    refused(examined(session), "value_mismatch", "equity_samples[trajectory_id=B,seq=4].equity_cents")
    # what the ledger's own summary says of such a file
    ledger = cl.CashLedger(session.dst)
    summary = ledger.summary("B")
    ledger.close()
    assert (summary.status, summary.net_cents) == ("completed", -300)
    assert summary.max_drawdown == F(133, 200) != F(2, 3)


@pytest.mark.parametrize("statement, code, place", [
    ("DELETE FROM equity_samples WHERE trajectory_id = 'B' AND seq = 4",
     "missing_row", "equity_samples[trajectory_id=B,seq=4]"),
    ("DELETE FROM equity_samples WHERE trajectory_id = 'A' AND seq = 0",
     "missing_row", "equity_samples[trajectory_id=A,seq=0]"),
    ("INSERT INTO equity_samples VALUES ('B', 5, 400)", "extra_row", "equity_samples[trajectory_id=B,seq=5]"),
    ("UPDATE balances SET cents = 301 WHERE trajectory_id = 'B' AND account = 'BANK'",
     "value_mismatch", "balances[trajectory_id=B,account=BANK].cents"),
    ("UPDATE balances SET cents = 1 WHERE trajectory_id = 'A' AND account = 'TABLE'",
     "value_mismatch", "balances[trajectory_id=A,account=TABLE].cents"),
    ("UPDATE postings SET amount_cents = 459 WHERE trajectory_id = 'A' AND seq = 5 AND line_no = 0",
     "value_mismatch", "postings[trajectory_id=A,seq=5,line_no=0].amount_cents"),
    ("DELETE FROM hands WHERE hand_no = 3", "missing_row", "hands[table_id=T,hand_no=3]"),
    ("UPDATE equity_samples SET equity_cents = 200.5 WHERE trajectory_id = 'B' AND seq = 4",
     "value_mismatch", "equity_samples[trajectory_id=B,seq=4].equity_cents"),
    ("INSERT INTO equity_samples VALUES ('Mallory', 9, 1)", "extra_row", "equity_samples.trajectory_id"),
])
def test_a_target_that_differs_in_one_row_gives_no_figures(tmp_path, statement, code, place):
    session = booked(tmp_path, (0, 1), **THREE).sql(statement)
    found = examined(session)
    refused(found, code, place)
    assert "Mallory" not in repr(found)


# ------------------------------------------- not everything booked, not everyone gone


@pytest.mark.parametrize("k", range(8))
def test_a_session_short_of_a_step_gives_no_figures_and_is_not_advanced(tmp_path, k):
    session = Session(tmp_path)
    session.target(session.steps[:k])
    refused(examined(session), "steps_incomplete", NEXT[k])


@pytest.mark.parametrize("left, place", [((), "seats[0].close"), ((0,), "seats[1].close"), ((1,), "seats[0].close")])
def test_while_a_seat_is_still_at_the_table_nobody_gets_figures_and_nobody_is_made_to_leave(tmp_path, left, place):
    session = booked(tmp_path, left)
    refused(examined(session), "seats_not_left", place)
    assert rows_of(session.dst, "CLOSE") == len(left)


def rows_of(path, kind):
    db = sqlite3.connect(path)
    try:
        return db.execute("SELECT COUNT(*) FROM events WHERE type = ?", (kind,)).fetchone()[0]
    finally:
        db.close()


def test_six_seats_with_three_gone(tmp_path):
    session = booked(tmp_path, (1, 3, 5), session=six(tmp_path))
    refused(examined(session), "seats_not_left", "seats[0].close")
    assert rows_of(session.dst, "CLOSE") == 3


def test_a_part_departure_with_a_wrong_row_reports_the_row(tmp_path):
    session = booked(tmp_path, (1,))
    session.sql("UPDATE equity_samples SET equity_cents = 101 WHERE trajectory_id = 'B' AND seq = 4")
    refused(examined(session), "value_mismatch", "equity_samples[trajectory_id=B,seq=4].equity_cents")


# ------------------------------------------------- source, target, trial ledgers


def test_a_source_that_does_not_check_out_leaves_the_target_unread(tmp_path):
    session = booked(tmp_path, (0, 1))
    run = Run(session)
    refused(run.read(plan(3)), "session_incomplete", "hand[3]")
    refused(run.read(funding=((200, 200), (399, 200))), "rebuy_unaffordable", "hand[2].stacks[1]")
    refused(run.read(FeedPlan(**{**plan(2).__dict__, "seats": ((0, "A"), (1,))})), "bad_plan", "plan.seats[1]")
    refused(run.read(funding=((200, 200), (400,))), "bad_funding", "funding[1]")
    run.store._db.execute("PRAGMA user_version=3")
    refused(run.read(), "source_unverifiable", "source")
    assert run.statements == [] and run.calls == []
    run.close()


@pytest.mark.parametrize("pragma", ["user_version=3", "application_id=0", "application_id=0x44303242"])
def test_a_target_marked_as_something_else(tmp_path, pragma):
    session = booked(tmp_path, (0, 1))
    run = Run(session)
    run.ledger._db.execute(f"PRAGMA {pragma}")
    run.statements.clear()
    for _ in range(2):
        refused(run.read(), "target_unverifiable", "target")
    assert run.calls == [] and run.writes() == [] and not run.ledger._db.in_transaction
    run.close()


def test_the_callers_transaction_on_the_target_is_left_alone(tmp_path):
    session = booked(tmp_path, (0, 1))
    run = Run(session)
    db = run.ledger._db
    db.execute("CREATE TEMP TABLE caller (x)")
    db.execute("BEGIN")
    db.execute("INSERT INTO caller VALUES (1)")
    run.statements.clear()
    for _ in range(2):
        refused(run.read(), "target_unverifiable", "target")
    assert run.statements == [] and run.calls == []  # not read, not ended
    assert db.in_transaction and db.execute("SELECT x FROM caller").fetchall() == [(1,)]
    db.execute("ROLLBACK")
    assert run.read().ok and run.calls == []
    run.close()


def test_a_target_that_cannot_be_read_or_is_closed(tmp_path):
    session = booked(tmp_path, (0, 1))
    run = Run(session)

    def authorizer(action, *rest):
        return sqlite3.SQLITE_IGNORE if action == sqlite3.SQLITE_SELECT else sqlite3.SQLITE_OK

    run.ledger._db.set_authorizer(authorizer)
    refused(run.read(), "target_unverifiable", "target")
    run.ledger._db.set_authorizer(None)
    assert run.read().ok
    run.ledger._db.close()
    refused(run.read(), "target_unverifiable", "target")
    assert run.calls == []
    run.store.close()


def test_the_target_is_read_in_one_transaction(tmp_path):
    session = booked(tmp_path, (0, 1))
    run = Run(session)
    assert run.read().ok
    kinds = [s.split()[0] for s in run.statements]
    assert kinds.count("BEGIN") == 1 and kinds.count("ROLLBACK") == 1 and "COMMIT" not in kinds
    assert kinds[0] == "BEGIN" and kinds[-1] == "ROLLBACK"  # every read lies inside it
    assert set(kinds[1:-1]) <= {"PRAGMA", "SELECT"} and kinds.count("SELECT") == 10
    run.close()


@pytest.mark.parametrize("at", ["open", "close"])
def test_a_trial_ledger_that_fails_gives_no_figures_and_no_exception(tmp_path, at):
    count = Trials()
    assert examined(booked(tmp_path, (0, 1)), count).ok
    total = count.count["before"] // 4  # examined asks four times
    assert total > 0
    (tmp_path / "x").mkdir()
    session = booked(tmp_path / "x", (0, 1))
    for n in range(1, total + 1):
        run = Run(session, Trials(("before", n, at)))
        found = run.read()
        refused(found, "trial_unverifiable", "trial")
        assert run.calls == [] and run.writes() == [] and "trial-test-marker" not in repr(found)
        run.close()
    assert examined(session).ok


def test_an_error_that_is_not_the_databases_is_not_swallowed(tmp_path):
    session = booked(tmp_path, (0, 1))

    class Broken(Trials):
        def CashLedger(self, path):
            raise TypeError("a programming error")

    run = Run(session, Broken())
    with pytest.raises(TypeError):
        run.read()
    assert run.calls == []
    run.close()


# ------------------------------------------------------------------ other


def test_the_older_entries_are_unchanged_and_still_refuse_a_rebuy(tmp_path):
    from database.cash_leave import leave_session
    from database.cash_reconcile import reconcile

    session = booked(tmp_path, (0, 1))
    before = Path(session.dst).read_bytes()
    store, ledger = HandStore(session.src), cl.CashLedger(session.dst)
    assert reconcile(store, ledger, session.plan, ONE, cl).code == "segment_boundary"
    assert leave_session(store, ledger, session.plan, ONE, cl).code == "segment_boundary"
    store.close()
    ledger.close()
    assert Path(session.dst).read_bytes() == before


def test_answers_carry_no_cards_seeds_or_stored_text(tmp_path):
    session = booked(tmp_path, (0, 1))
    found = examined(session)
    assert set(found.__dict__) == {"ok", "code", "path", "scores", "rake_cents"}
    store = HandStore(session.src)
    secrets = [str(record["seed"]) for record in store.records("S")]
    secrets += [text for record in store.records("S") for text in record["deck"][:4]]
    store.close()
    session.sql("UPDATE events SET detail_json = 'secret words' WHERE trajectory_id = 'B' AND seq = 2")
    refusal = examined(session)
    refused(refusal, "value_mismatch", "events[trajectory_id=B,seq=2].detail_json")
    for answer in (found, refusal):
        assert "secret" not in repr(answer) and not any(f"'{s}'" in repr(answer) for s in secrets)
