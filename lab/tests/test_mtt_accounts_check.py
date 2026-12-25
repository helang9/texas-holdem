"""D02-03Q: before prizes are booked together, every seat's four balances are checked against its postings.

Cases from Issue #1, comment 8075923686, on the synthetic table of comment
7927358466. Ten accounts P0..P9 paid 2250 + 250 from 10000: bankroll 7500,
pool 2250, fee 250. The faults are made by another connection in the
temporary file only; no ordinary booking writes them. Virtual whole cents;
expected figures are written out by hand.
"""

import sqlite3

import pytest

from database.mtt_final_batch import FinalBatch
from database.mtt_ledger import MttLedger, prize_event
from database.mtt_prize_batch import PrizeBatch
from database.mtt_prize_check import CheckedPrize
from database.mtt_table_check import _accounts_error

from .test_mtt_final_audit import COMPLETE, NOT_BOOKED, both_orders
from .test_mtt_final_audit import audit as audit_final_once
from .test_mtt_final_batch import TWO_OK, stopped
from .test_mtt_final_batch import once as book_final_once
from .test_mtt_final_hand import PRIZES, TWO, TWO_EVENTS
from .test_mtt_prize_audit import audit as audit_prizes_once
from .test_mtt_prize_batch import PAID, books, pool_edge
from .test_mtt_prize_batch import once as book_prizes_once
from .test_mtt_prize_check import GOOD, TIE, bound, prize
from .test_mtt_table_check import ACCEPTED, dump, force
from .test_mtt_table_check import path as path  # noqa: PLC0414 - the fixture: ten accounts entered

JOURNALS = pytest.mark.parametrize("journal", ["DELETE", "WAL"])


def posting(owner):
    """The fee posting of the entry said to have gone to the pool; the balances are left as they are."""
    return (f"UPDATE postings SET payee = 'MTT_POOL' WHERE trajectory_id = '{owner}' AND seq = 1"
            " AND amount_cents = 250")


def balance(owner):
    """One cent moved from the pool to the fee: the four balances still add up to nothing."""
    return (f"UPDATE balances SET cents = CASE account WHEN 'MTT_POOL' THEN 2249 ELSE 251 END"
            f" WHERE trajectory_id = '{owner}' AND account IN ('MTT_POOL', 'MTT_FEE')")


FAULTS = pytest.mark.parametrize("fault", [posting, balance], ids=["posting", "balance"])
AT_FIVE = "seats[seat=5].pool_balance"
FIRST_ONLY = [prize(3, 1, 11000), prize(5, 2, 0)]


def sound(file):
    """Foreign keys on, and the file passes its own integrity checks: the fault is in the figures only."""
    db = sqlite3.connect(file)
    try:
        db.execute("PRAGMA foreign_keys = ON")
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        totals = db.execute("SELECT SUM(cents) FROM balances GROUP BY trajectory_id").fetchall()
        assert set(totals) == {(0,)}  # every account's balances still add up to nothing
    finally:
        db.close()


def submit(file, *events):
    ledger = MttLedger(file)
    for event in events:
        assert ledger.submit(event) == ACCEPTED
    ledger.close()


# ------------------------------------------------------------ the last hand


@JOURNALS
@FAULTS
def test_the_last_hand_is_not_booked_on_an_account_that_disagrees_with_its_postings(path, journal, fault):
    force(path, f"PRAGMA journal_mode = {journal}")
    assert audit_final_once(path)[0] == NOT_BOOKED  # checked once while all was well
    force(path, fault("P5"))
    sound(path)
    stopped(path, "balance_mismatch", AT_FIVE)  # both orders: nothing decided, nothing written, the file as it was
    both_orders(path, FinalAudit_conflict(AT_FIVE))
    assert books(path, "P3", "P5")[0] == (7500, 2250, 250, 0, 1, 2)


def FinalAudit_conflict(place):
    from database.mtt_final_audit import FinalAudit

    return FinalAudit(False, "conflict", "balance_mismatch", place)


@JOURNALS
@FAULTS
def test_with_only_the_winner_booked_the_other_seat_is_a_conflict_not_a_part(path, journal, fault):
    force(path, f"PRAGMA journal_mode = {journal}")
    submit(path, TWO_EVENTS[0])
    force(path, fault("P5"))
    sound(path)
    both_orders(path, FinalAudit_conflict(AT_FIVE))  # no prizes, no total, no seats booked


@JOURNALS
@FAULTS
def test_a_runner_up_paid_nothing_is_checked_all_the_same(path, journal, fault):
    force(path, f"PRAGMA journal_mode = {journal}")
    force(path, fault("P5"))
    how = {"events": FIRST_ONLY, "prizes": (11000,)}
    stopped(path, "balance_mismatch", AT_FIVE, **how)
    both_orders(path, FinalAudit_conflict(AT_FIVE), **how)


@FAULTS
def test_a_fault_at_the_winner_is_named_at_the_winners_seat(path, fault):
    force(path, fault("P3"))
    stopped(path, "balance_mismatch", "seats[seat=3].pool_balance")
    both_orders(path, FinalAudit_conflict("seats[seat=3].pool_balance"))


@FAULTS
def test_an_account_that_is_not_in_the_hand_is_not_looked_at(path, fault):
    force(path, fault("P9"))
    both_orders(path, NOT_BOOKED)
    assert book_final_once(path)[0] == TWO_OK
    both_orders(path, COMPLETE)
    assert books(path, "P3", "P5") == [(18500, -8750, 250, 1, None, 3), (14000, -4250, 250, 1, None, 3)]


def test_clean_books_are_booked_and_read_as_before(path):
    both_orders(path, NOT_BOOKED)
    assert book_final_once(path)[0] == TWO_OK
    both_orders(path, COMPLETE)


def test_a_pool_already_below_nothing_by_ordinary_bookings_is_in_order(path):
    """P5 in a second tournament of its own: the pool stands at -2000 after the prize, and all of it is posted."""
    from .test_mtt_table_check import second

    second(path)
    bindings = bound(TWO, s5={"unit_index": 2, "next_seq": 4, "bank_cents": 3000})
    events = [TWO_EVENTS[0], prize_event("P5", 4, 2, 2, 6500, 9500)]
    found, _ = book_final_once(path, events=events, bindings=bindings)
    assert found.ok and found.prizes[1] == CheckedPrize(5, "P5", 2, 2, 6500, 9500)
    assert books(path, "P5") == [(9500, -2000, 500, 2, None, 5)]
    both_orders(path, COMPLETE.__class__(True, "complete", "ok", "", found.prizes, 17500, (3, 5)),
                events=events, bindings=bindings)


# ------------------------------------------------- five left, two out together


@JOURNALS
@FAULTS
def test_the_shared_places_of_five_are_not_booked_either(path, journal, fault):
    """Before: seat 5 was paid 451 and the pool stood at 1799 where its postings said 2049."""
    force(path, f"PRAGMA journal_mode = {journal}")
    assert audit_prizes_once(path).state == "not_booked"
    force(path, fault("P5"))
    sound(path)
    content = dump(path)
    for events, bindings in ((GOOD, bound(TIE)), (GOOD[::-1], bound(TIE)[::-1])):
        found, _, commits = book_prizes_once(path, events=events, bindings=bindings)
        assert found == PrizeBatch(False, "balance_mismatch", AT_FIVE, (), 0) and commits == []
        assert dump(path) == content
        read = audit_prizes_once(path, events=events, bindings=bindings)
        assert (read.state, read.code, read.path, read.prizes, read.booked) == (
            "conflict", "balance_mismatch", AT_FIVE, (), ())


@FAULTS
@pytest.mark.parametrize("seat", [1, 3, 4])
def test_a_survivor_whose_account_disagrees_stops_the_whole_hand(path, fault, seat):
    force(path, fault(f"P{seat}"))
    content, place = dump(path), f"seats[seat={seat}].pool_balance"
    found, _, commits = book_prizes_once(path)
    assert found == PrizeBatch(False, "balance_mismatch", place, (), 0) and commits == [] and dump(path) == content
    read = audit_prizes_once(path)
    assert (read.state, read.code, read.path) == ("conflict", "balance_mismatch", place)


@FAULTS
def test_with_one_of_the_two_booked_a_survivor_or_the_other_is_still_a_conflict(path, fault):
    submit(path, GOOD[0])  # seat 2 paid as proposed
    assert audit_prizes_once(path).state == "partly_booked"
    force(path, fault("P4"))
    read = audit_prizes_once(path)
    assert (read.state, read.path, read.booked) == ("conflict", "seats[seat=4].pool_balance", ())


@FAULTS
def test_five_left_with_only_an_outsider_wrong_is_booked_as_before(path, fault):
    force(path, fault("P9"))
    found, _, commits = book_prizes_once(path)
    assert found == PrizeBatch(True, "ok", "", PAID, 2) and len(commits) == 1
    assert audit_prizes_once(path).state == "complete"
    assert books(path, "P5")[0][:3] == (7951, 1799, 250)  # 451 from a pool of 2250, as its postings say


def test_the_whole_number_edge_is_still_booked_and_still_refused_one_below(tmp_path):
    file, how = pool_edge(tmp_path, 0)  # the pool at the least the file holds once the prize is paid
    found, _, commits = book_prizes_once(file, **how)
    assert found.ok and found.booked == 2 and len(commits) == 1
    file, how = pool_edge(tmp_path, 1)
    found, _, commits = book_prizes_once(file, **how)
    assert found == PrizeBatch(False, "amount_out_of_range", "busts[seat=5].pool_balance", (), 0) and commits == []


# ------------------------------------------------------- the check by itself


def tables(file):
    db = sqlite3.connect(file)
    try:
        return {"balances": db.execute("SELECT * FROM balances").fetchall(),
                "postings": db.execute("SELECT * FROM postings").fetchall()}
    finally:
        db.close()


ONE_BY_ONE = [
    (None, None),
    ("UPDATE balances SET cents = 7499 WHERE trajectory_id = 'P5' AND account = 'BANK'",
     ("balance_mismatch", "bank_balance")),
    ("UPDATE balances SET cents = 2251 WHERE trajectory_id = 'P5' AND account = 'MTT_POOL'",
     ("balance_mismatch", "pool_balance")),
    ("UPDATE balances SET cents = 249 WHERE trajectory_id = 'P5' AND account = 'MTT_FEE'",
     ("balance_mismatch", "fee_balance")),
    ("UPDATE balances SET cents = -9999 WHERE trajectory_id = 'P5' AND account = 'SEED'",
     ("balance_mismatch", "seed_balance")),
    ("UPDATE balances SET cents = 2250.5 WHERE trajectory_id = 'P5' AND account = 'MTT_POOL'",
     ("balance_mismatch", "pool_balance")),
    ("UPDATE balances SET cents = 'abc' WHERE trajectory_id = 'P5' AND account = 'MTT_FEE'",
     ("balance_mismatch", "fee_balance")),
    ("DELETE FROM balances WHERE trajectory_id = 'P5' AND account = 'MTT_FEE'", ("balance_mismatch", "balances")),
    ("UPDATE postings SET amount_cents = 250.5 WHERE trajectory_id = 'P5' AND amount_cents = 250",
     ("posting_mismatch", "postings")),
    ("UPDATE postings SET payee = 'ELSEWHERE' WHERE trajectory_id = 'P5' AND amount_cents = 250",
     ("posting_mismatch", "postings")),
    (posting("P5"), ("balance_mismatch", "pool_balance")),
    (balance("P5"), ("balance_mismatch", "pool_balance")),
    ("UPDATE balances SET cents = cents + 1 WHERE trajectory_id = 'P5' AND account IN ('MTT_POOL', 'MTT_FEE')",
     ("balance_mismatch", "pool_balance")),  # the first of the two in the fixed order
]


@pytest.mark.parametrize("statement, wanted", ONE_BY_ONE, ids=[str(n) for n in range(len(ONE_BY_ONE))])
def test_each_account_is_compared_by_itself_in_a_fixed_order(path, statement, wanted):
    if statement:
        force(path, statement)
    read = tables(path)
    assert _accounts_error(read, "P5") == wanted
    assert _accounts_error(read, "P3") is None  # the other account is not touched by it


def test_the_figures_of_the_review(path):
    """With the check put out of action the old outcome is still there to be seen: booked, then in conflict."""
    from database import mtt_prize_audit, mtt_prize_batch

    force(path, posting("P5"))
    real = mtt_prize_batch._accounts_error
    mtt_prize_batch._accounts_error = lambda tables, owner: None
    try:
        assert book_final_once(path)[0] == FinalBatch(True, "ok", "", TWO_OK.prizes, 17500, 2)
    finally:
        mtt_prize_batch._accounts_error = real
    assert mtt_prize_audit._accounts_error is real
    assert books(path, "P5")[0][:3] == (14000, -4250, 250)  # in the books; the postings add up to (-4000, 0)
    both_orders(path, FinalAudit_conflict("busts[seat=5].pool_balance"))  # the seat booked, judged as before
    _ = PRIZES, TWO
