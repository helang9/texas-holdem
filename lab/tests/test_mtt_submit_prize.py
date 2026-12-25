"""D02-03K: a single PRIZE is `accepted` only when all of it is in the books and the commit is seen.

Cases from Issue #1, comment 8063713405, in temporary files only. P3 and P5
paid 2250 + 250 from 10000: bankroll 7500, pool 2250, next sequence number
2. Each case starts from clean books; an authorizer answers SQLITE_IGNORE
(or, for comparison, SQLITE_DENY) to one operation and SQLITE_OK to all
others. It is set and removed by the test. The ledger neither removes it,
nor reopens its connection, nor tries anything again.
"""

import sqlite3

import pytest

from database.mtt_ledger import MttLedger

from .test_mtt_final_hand import TWO_EVENTS
from .test_mtt_ignored_postings import JOURNALS, USES, entered, lines, reference
from .test_mtt_prize_check import prize
from .test_mtt_table_check import dump

WINNER = TWO_EVENTS[0]  # P3, first place, 11000: bankroll 18500
NOTHING = prize(5, 2, 0)  # P5, second place of a table that pays the first only: bankroll stays 7500
INSERT, UPDATE, TRANSACTION = sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_TRANSACTION


def only(action, first, second=None, verdict=sqlite3.SQLITE_IGNORE):
    """An authorizer for one operation; `second` None means any column."""

    def decide(act, a, b, *_):
        return verdict if (act, a) == (action, first) and second in (None, b) else sqlite3.SQLITE_OK

    return decide


def state(file, owner):
    """(bankroll, pool, fee), (next_seq, settled, unsettled), postings at 2, events at 2, samples at 2."""
    db = sqlite3.connect(file)
    try:
        held = dict(db.execute("SELECT account, cents FROM balances WHERE trajectory_id = ?", (owner,)))
        row = db.execute("SELECT next_seq, settled, unsettled_event FROM trajectories WHERE trajectory_id = ?",
                         (owner,)).fetchone()
        number = [db.execute(f"SELECT COUNT(*) FROM {table} WHERE trajectory_id = ? AND seq = 2", (owner,)).fetchone()[0]
                  for table in ("postings", "events", "equity_samples")]
        return (held["BANK"], held["MTT_POOL"], held["MTT_FEE"]), row, *number
    finally:
        db.close()


ENTERED = ((7500, 2250, 250), (2, 0, 1), 0, 0, 0)
WON = ((18500, -8750, 250), (3, 1, None), 1, 1, 1)
PAID_NOTHING = ((7500, 2250, 250), (3, 1, None), 0, 1, 1)

FAULTS = [  # what is ignored, the event sent
    ("sample", only(INSERT, "equity_samples"), WINNER),
    ("balances", only(UPDATE, "balances"), WINNER),
    ("balances.cents", only(UPDATE, "balances", "cents"), WINNER),
    ("settled", only(UPDATE, "trajectories", "settled"), WINNER),
    ("next_seq", only(UPDATE, "trajectories", "next_seq"), WINNER),
    ("unsettled_event", only(UPDATE, "trajectories", "unsettled_event"), WINNER),
    ("trajectory row", only(UPDATE, "trajectories"), WINNER),
    ("postings", only(INSERT, "postings"), WINNER),
    ("event", only(INSERT, "events"), WINNER),
    ("event of a prize of nothing", only(INSERT, "events"), NOTHING),
    ("sample of a prize of nothing", only(INSERT, "equity_samples"), NOTHING),
    ("trajectory row of a prize of nothing", only(UPDATE, "trajectories"), NOTHING),
    ("begin", only(TRANSACTION, "BEGIN"), WINNER),
    ("commit", only(TRANSACTION, "COMMIT"), WINNER),
    ("commit of a prize of nothing", only(TRANSACTION, "COMMIT"), NOTHING),
]


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("use", USES)
@pytest.mark.parametrize("name, fault, event", FAULTS, ids=[fault[0] for fault in FAULTS])
def test_an_ignored_write_is_not_accepted_and_the_same_connection_books_it_afterwards(
        tmp_path, journal, use, name, fault, event):
    file, ledger = entered(tmp_path, journal, use)
    content, owner = dump(file), event.trajectory_id
    ledger._db.set_authorizer(fault)
    for _ in range(2):  # the fault still there the second time: still not accepted
        with pytest.raises(sqlite3.Error):
            ledger.submit(event)
        assert not ledger._db.in_transaction  # nothing left open
        assert dump(file) == content and state(file, owner) == ENTERED  # another connection: six tables as before

    ledger._db.set_authorizer(None)  # removed by its owner; the same connection, sent again once
    assert ledger.submit(event).code == "accepted"
    assert state(file, owner) == (WON if event is WINNER else PAID_NOTHING)
    assert lines(file, owner) == ([(0, "MTT_POOL", "BANK", 11000)] if event is WINNER else [])
    assert ledger.submit(event).code == "duplicate_ignored"  # and again: nothing twice
    ledger.close()
    assert dump(file) == reference(tmp_path, journal, [event])  # reopened; the other account untouched
    assert state(file, "P5" if event is WINNER else "P3") == ENTERED


def test_ignoring_a_column_that_does_not_change_is_no_fault(tmp_path):
    file, ledger = entered(tmp_path, "DELETE", "continued")
    ledger._db.set_authorizer(only(UPDATE, "trajectories", "status"))  # a prize leaves the status as it is
    assert ledger.submit(WINNER).code == "accepted" and state(file, "P3") == WON
    ledger.close()
    assert dump(file) == reference(tmp_path, "DELETE", [WINNER])


DENIED = [
    ("sample", only(INSERT, "equity_samples", verdict=sqlite3.SQLITE_DENY)),
    ("balances", only(UPDATE, "balances", verdict=sqlite3.SQLITE_DENY)),
    ("trajectory row", only(UPDATE, "trajectories", verdict=sqlite3.SQLITE_DENY)),
    ("postings", only(INSERT, "postings", verdict=sqlite3.SQLITE_DENY)),
    ("event", only(INSERT, "events", verdict=sqlite3.SQLITE_DENY)),
    ("begin", only(TRANSACTION, "BEGIN", verdict=sqlite3.SQLITE_DENY)),
    ("commit", only(TRANSACTION, "COMMIT", verdict=sqlite3.SQLITE_DENY)),
]


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("name, fault", DENIED, ids=[fault[0] for fault in DENIED])
def test_a_refused_write_for_comparison(tmp_path, journal, name, fault):
    file, ledger = entered(tmp_path, journal, "reopened")
    content = dump(file)
    ledger._db.set_authorizer(fault)
    with pytest.raises(sqlite3.Error):
        ledger.submit(WINNER)
    assert not ledger._db.in_transaction and dump(file) == content
    ledger._db.set_authorizer(None)
    assert ledger.submit(WINNER).code == "accepted" and ledger.submit(WINNER).code == "duplicate_ignored"
    ledger.close()
    assert dump(file) == reference(tmp_path, journal, [WINNER])


# ---------------------------------------------------------- transactions


def test_without_a_transaction_of_its_own_nothing_is_written(tmp_path):
    file, ledger = entered(tmp_path, "DELETE", "continued")
    content, statements = dump(file), []
    ledger._db.set_authorizer(only(TRANSACTION, "BEGIN"))
    ledger._db.set_trace_callback(statements.append)
    with pytest.raises(sqlite3.OperationalError, match="did not begin"):
        ledger.submit(WINNER)
    assert all(s.split()[0] not in ("INSERT", "UPDATE", "DELETE", "COMMIT", "ROLLBACK") for s in statements)
    ledger.close()
    assert dump(file) == content  # not written outside a transaction and so not in the books


def test_a_commit_not_carried_out_is_not_accepted_and_not_sent_again(tmp_path):
    file, ledger = entered(tmp_path, "DELETE", "continued")
    content, statements = dump(file), []
    ledger._db.set_authorizer(only(TRANSACTION, "COMMIT"))
    ledger._db.set_trace_callback(statements.append)
    with pytest.raises(sqlite3.OperationalError, match="not carried out"):
        ledger.submit(WINNER)
    assert not ledger._db.in_transaction and dump(file) == content
    ledger.close()
    assert dump(file) == content


def test_a_rollback_that_fails_too_is_reported_and_nothing_is_accepted(tmp_path):
    file, ledger = entered(tmp_path, "DELETE", "continued")
    content = dump(file)

    def decide(act, first, *_):
        return sqlite3.SQLITE_DENY if act == TRANSACTION and first in ("COMMIT", "ROLLBACK") else sqlite3.SQLITE_OK

    ledger._db.set_authorizer(decide)
    with pytest.raises(sqlite3.Error):
        ledger.submit(WINNER)
    assert ledger._db.in_transaction  # it could not be ended: that is the holder's to clear
    assert dump(file) == content  # not committed: another connection sees nothing of it
    ledger._db.set_authorizer(None)
    ledger._db.execute("ROLLBACK")
    assert ledger.submit(WINNER).code == "accepted"
    ledger.close()
    assert dump(file) == reference(tmp_path, "DELETE", [WINNER])


def test_the_callers_transaction_is_not_written_in_and_not_ended(tmp_path):
    file, ledger = entered(tmp_path, "DELETE", "continued")
    content = dump(file)
    ledger._db.execute("BEGIN")
    with pytest.raises(sqlite3.OperationalError):
        ledger.submit(WINNER)
    assert ledger._db.in_transaction  # still the caller's
    ledger._db.execute("ROLLBACK")
    assert dump(file) == content
    assert ledger.submit(WINNER).code == "accepted"
    ledger.close()


# ------------------------------------------------- what is kept as it was


def test_the_seams_and_the_answers_other_than_accepted_are_as_before(tmp_path):
    file, ledger = entered(tmp_path, "DELETE", "continued")
    content = dump(file)

    class Crash(Exception):
        pass

    def crash(event):
        raise Crash

    ledger.before_commit = crash  # an exception before the commit: rolled back
    with pytest.raises(Crash):
        ledger.submit(WINNER)
    assert dump(file) == content and not ledger._db.in_transaction
    ledger.before_commit, ledger.after_commit = None, crash  # after it: committed, the answer lost
    with pytest.raises(Crash):
        ledger.submit(WINNER)
    assert state(file, "P3") == WON
    ledger.after_commit = None
    assert ledger.submit(WINNER).code == "duplicate_ignored"
    assert ledger.submit(prize(3, 1, 11001)).code != "accepted"  # a conflicting resend: the ledger's own answer
    assert ledger.submit(prize(5, 2, 6500, bank=14001)).code == "balance_mismatch"
    assert ledger.submit(TWO_EVENTS[1]).code == "accepted" and state(file, "P5")[0] == (14000, -4250, 250)
    ledger.close()


def test_balances_that_still_add_up_to_nothing_but_are_a_cent_out(tmp_path, monkeypatch):
    file, ledger = entered(tmp_path, "DELETE", "continued")
    content, honest = dump(file), MttLedger._book

    def book(self, e, digest, delta):
        honest(self, e, digest, delta)
        self._db.execute("UPDATE balances SET cents = cents + 1 WHERE trajectory_id = 'P3' AND account = 'BANK'")
        self._db.execute("UPDATE balances SET cents = cents - 1 WHERE trajectory_id = 'P3' AND account = 'MTT_POOL'")

    monkeypatch.setattr(MttLedger, "_book", book)
    with pytest.raises(sqlite3.IntegrityError, match="not in the books as accepted"):
        ledger.submit(WINNER)
    assert dump(file) == content
    ledger.close()
