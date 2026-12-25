"""D02-03R: the two stand-alone pre-checks compare every seat's four balances with its postings.

Cases from Issue #1, comment 8077036845, on the ten-account file: each of
P0..P9 paid 2250 + 250 from 10000, so bankroll 7500, pool 2250, fee 250. The
faults are written by another connection with foreign keys and CHECK rules
on. Read only: no booking is made here. Virtual whole cents; the expected
figures are written out by hand.
"""

import sqlite3
from pathlib import Path

import pytest

from database.mtt_final_hand import FinalCheck
from database.mtt_ledger import MttLedger, entry_event, open_event, prize_event
from database.mtt_prize_check import CheckedPrize, PrizeCheck

from .test_mtt_accounts_check import (
    AT_FIVE,
    FAULTS,
    FIRST_ONLY,
    JOURNALS,
    balance,
    posting,
    sound,
)
from .test_mtt_final_hand import TWO, TWO_EVENTS
from .test_mtt_final_table import SHORT_TWO, TWO_OK
from .test_mtt_final_table import Run as FinalRun
from .test_mtt_final_table import once as final_once
from .test_mtt_prize_check import MIXED, TIE, bound
from .test_mtt_table_check import (
    ACCEPTED,
    GOOD,
    NOBODY,
    PASSED,
    SIX,
    TABLES,
    Deny,
    dump,
    flipped,
    force,
)
from .test_mtt_table_check import Run as TableRun
from .test_mtt_table_check import path as path  # noqa: PLC0414 - the fixture: ten accounts entered

ENTRIES = pytest.mark.parametrize("entry", ["final", "table"])


def inject(file, *statements):
    """Another connection, with foreign keys and CHECK rules in force."""
    db = sqlite3.connect(file)
    db.execute("PRAGMA foreign_keys = ON")
    for statement in statements:
        db.execute(statement)
    db.commit()
    db.close()


def check(entry, file, **how):
    """Both orders of events and bindings, a fresh connection each; the file must be left byte for byte."""
    return final_once(file, **how) if entry == "final" else flipped(file, **how)


def clean(entry):
    return TWO_OK if entry == "final" else PASSED


def refused(entry, found, code, place):
    """No prizes, and for the last hand no total either."""
    assert found == (FinalCheck(False, code, place) if entry == "final" else PrizeCheck(False, code, place))
    assert found.prizes == () and getattr(found, "total_cents", None) is None


def run_of(entry, file):
    return FinalRun(file) if entry == "final" else TableRun(file)


# ----------------------------------------------------- the two faults of the task


@JOURNALS
@FAULTS
@ENTRIES
def test_an_account_that_disagrees_with_its_postings_does_not_pass_the_pre_check(path, journal, fault, entry):
    force(path, f"PRAGMA journal_mode = {journal}")
    assert check(entry, path) == clean(entry)  # 17500 in all for the last hand; 450 and 451 for the five
    inject(path, fault("P5"))
    sound(path)  # the file is whole and every account still adds up to nothing
    refused(entry, check(entry, path), "balance_mismatch", AT_FIVE)


@FAULTS
def test_a_runner_up_paid_nothing_and_a_bust_paid_nothing_are_checked_too(path, fault):
    how = {"events": FIRST_ONLY, "prizes": (11000,)}
    assert final_once(path, **how).total_cents == 11000
    six = {"events": SIX, "seats": MIXED, "remaining": 6}
    assert [p.prize_cents for p in flipped(path, **six).prizes] == [451, 450, 0]
    inject(path, fault("P5"))
    refused("final", final_once(path, **how), "balance_mismatch", AT_FIVE)
    refused("table", flipped(path, **six), "balance_mismatch", AT_FIVE)


@FAULTS
@pytest.mark.parametrize("seat", [1, 3, 4])
def test_a_survivor_of_the_five_is_checked(path, fault, seat):
    inject(path, fault(f"P{seat}"))
    refused("table", flipped(path), "balance_mismatch", f"seats[seat={seat}].pool_balance")


@FAULTS
def test_the_winner_of_the_last_hand_is_checked(path, fault):
    inject(path, fault("P3"))
    refused("final", final_once(path), "balance_mismatch", "seats[seat=3].pool_balance")


@FAULTS
def test_a_hand_in_which_nobody_goes_out_is_checked(path, fault):
    nobody = {"events": [], "seats": NOBODY}
    assert flipped(path, **nobody) == PrizeCheck(True, "ok", "", ())
    inject(path, fault("P4"))
    refused("table", flipped(path, **nobody), "balance_mismatch", "seats[seat=4].pool_balance")


# ------------------------------------------------------------ what still passes


@FAULTS
@ENTRIES
def test_an_account_outside_the_hand_does_not_stop_it(path, fault, entry):
    inject(path, fault("P9"))
    assert check(entry, path) == clean(entry)
    nobody = {"events": [], "seats": NOBODY}
    assert flipped(path, **nobody) == PrizeCheck(True, "ok", "", ())


def below_nothing(file, seat=5):
    """`seat` won 6500 from a pool of 2250 and entered again: pool 2250 - 6500 + 2250 = -2000, all of it posted."""
    name = f"P{seat}"
    db = sqlite3.connect(file)
    db.execute("PRAGMA foreign_keys = OFF")
    for table in TABLES:
        db.execute(f"DELETE FROM {table} WHERE trajectory_id = ?", (name,))
    db.commit()
    db.close()
    ledger = MttLedger(file)
    for event in (open_event(name, 8000, (2500, 2500), 1000), entry_event(name, 1, 1, 2250, 250, 5500),
                  prize_event(name, 2, 1, 1, 6500, 12000), entry_event(name, 3, 2, 2250, 250, 9500)):
        assert ledger.submit(event) == ACCEPTED
    assert ledger.balances(name) == {"BANK": 9500, "MTT_POOL": -2000, "MTT_FEE": 500, "SEED": -8000}
    ledger.close()


SECOND = {"unit_index": 2, "next_seq": 4, "bank_cents": 9500}


def test_a_pool_below_nothing_that_its_postings_account_for_passes(path):
    below_nothing(path)
    events = [TWO_EVENTS[0], prize_event("P5", 4, 2, 2, 6500, 16000)]
    found = final_once(path, events=events, bindings=bound(TWO, s5=SECOND))
    assert found.ok and found.total_cents == 17500 and found.prizes[1] == CheckedPrize(5, "P5", 2, 2, 6500, 16000)
    events = [GOOD[0], prize_event("P5", 4, 2, 4, 451, 9951)]
    found = flipped(path, events=events, bindings=bound(TIE, s5=SECOND))
    assert found.ok and found.prizes[1] == CheckedPrize(5, "P5", 4, 5, 451, 9951)
    inject(path, "UPDATE balances SET cents = cents + CASE account WHEN 'MTT_POOL' THEN -1 ELSE 1 END"
                 " WHERE trajectory_id = 'P5' AND account IN ('MTT_POOL', 'MTT_FEE')")  # (-2001, 501)
    refused("table", flipped(path, events=events, bindings=bound(TIE, s5=SECOND)), "balance_mismatch", AT_FIVE)


# -------------------------------------------- the order of what is found at a seat

SUSPEND = "UPDATE trajectories SET suspended = 1 WHERE trajectory_id = '{}'"
STRAY = "INSERT INTO equity_samples VALUES ('P5', 3, 0)"


@ENTRIES
def test_what_was_found_before_at_a_seat_is_still_found_first(path, entry):
    low = "P3" if entry == "final" else "P2"  # the lower seat of the hand
    place = f"seats[seat={low[1]}]"
    force(path, balance("P5"), STRAY)
    refused(entry, check(entry, path), "stray_sample", "seats[seat=5].equity_sample")
    force(path, "DELETE FROM equity_samples WHERE trajectory_id = 'P5' AND seq = 3", SUSPEND.format("P5"))
    refused(entry, check(entry, path), "trajectory_suspended", "seats[seat=5].suspended")
    force(path, balance(low))  # the lower seat's balances before the higher seat's suspension
    refused(entry, check(entry, path), "balance_mismatch", f"{place}.pool_balance")
    force(path, SUSPEND.format(low))  # and at one seat the suspension before the balances
    refused(entry, check(entry, path), "trajectory_suspended", f"{place}.suspended")


ONE_ACCOUNT = [
    ("UPDATE balances SET cents = 249 WHERE trajectory_id = 'P5' AND account = 'MTT_FEE'", "balance_mismatch",
     "fee_balance"),
    ("UPDATE balances SET cents = -9999 WHERE trajectory_id = 'P5' AND account = 'SEED'", "balance_mismatch",
     "seed_balance"),
    ("UPDATE balances SET cents = 2250.5 WHERE trajectory_id = 'P5' AND account = 'MTT_POOL'", "balance_mismatch",
     "pool_balance"),
    ("DELETE FROM balances WHERE trajectory_id = 'P5' AND account = 'MTT_FEE'", "balance_mismatch", "balances"),
    ("UPDATE postings SET amount_cents = 250.5 WHERE trajectory_id = 'P5' AND amount_cents = 250",
     "posting_mismatch", "postings"),
    ("UPDATE postings SET payee = 'ELSEWHERE' WHERE trajectory_id = 'P5' AND amount_cents = 250",
     "posting_mismatch", "postings"),
    # the bankroll by itself was found before, against the binding, and still is
    ("UPDATE balances SET cents = 7499 WHERE trajectory_id = 'P5' AND account = 'BANK'", "balance_mismatch",
     "bank_balance"),
]


@pytest.mark.parametrize("statement, code, field", ONE_ACCOUNT, ids=[str(n) for n in range(len(ONE_ACCOUNT))])
@ENTRIES
def test_each_account_and_each_posting_is_looked_at(path, entry, statement, code, field):
    force(path, statement)
    refused(entry, check(entry, path), code, f"seats[seat=5].{field}")


# ------------------------------------------------------------- reading


NEW_COLUMNS = ["line_no", "payer", "payee", "amount_cents"]


@JOURNALS
@pytest.mark.parametrize("verdict", [sqlite3.SQLITE_IGNORE, sqlite3.SQLITE_DENY], ids=["ignore", "deny"])
@pytest.mark.parametrize("column", NEW_COLUMNS)
@ENTRIES
def test_a_posting_column_that_is_not_really_read_makes_the_books_unverifiable(path, journal, verdict, column, entry):
    force(path, f"PRAGMA journal_mode = {journal}")
    inject(path, posting("P5"))
    before, content = Path(path).read_bytes(), dump(path)
    run = run_of(entry, path)
    refused(entry, run.check(), "balance_mismatch", AT_FIVE)  # prepared while all could be read
    blind = Deny(run.ledger._db, "postings", column=column, verdict=verdict)
    refused(entry, run.check(), "ledger_unverifiable", "ledger")
    assert not run.ledger._db.in_transaction and run.writes() == []
    blind.off()
    refused(entry, run.check(), "balance_mismatch", AT_FIVE)  # the same connection: the true answer again
    run.close()
    assert dump(path) == content
    if journal == "DELETE":
        assert Path(path).read_bytes() == before


@FAULTS
@ENTRIES
def test_what_is_refused_on_the_figures_alone_still_reads_nothing(path, fault, entry):
    inject(path, fault("P5"))
    run = run_of(entry, path)
    if entry == "final":
        assert run.check(events=TWO_EVENTS[1:]) == FinalCheck(False, "prize_missing", "winner[seat=3]")
        assert run.check(seats=SHORT_TWO) == FinalCheck(False, "winner_short", "winner[seat=3].before")
    else:
        found = run.check(events=GOOD[:1])
        assert not found.ok and found.code != "balance_mismatch" and found.prizes == ()
    assert run.statements == []
    run.close()


@FAULTS
@ENTRIES
def test_the_callers_transaction_and_savepoint_are_left_alone(path, fault, entry):
    inject(path, fault("P5"))
    run = run_of(entry, path)
    db = run.ledger._db
    db.execute("CREATE TEMP TABLE caller (x)")
    for begin, end in (("BEGIN", "ROLLBACK"), ("SAVEPOINT held", "ROLLBACK TO held")):
        db.execute(begin)
        db.execute("INSERT INTO caller VALUES (1)")
        run.statements.clear()
        refused(entry, run.check(), "ledger_unverifiable", "ledger.transaction")
        assert run.statements == [] and db.in_transaction
        assert db.execute("SELECT x FROM caller").fetchall() == [(1,)]  # the caller's work is still there, unended
        db.execute(end)  # fails if the transaction or the savepoint were no longer the caller's
        if db.in_transaction:
            db.execute("RELEASE held")
        assert db.execute("SELECT x FROM caller").fetchall() == []
    refused(entry, run.check(), "balance_mismatch", AT_FIVE)
    run.close()
