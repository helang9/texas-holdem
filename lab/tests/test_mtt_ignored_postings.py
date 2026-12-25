"""D02-03J, first review: a posting the connection is told to ignore must not pass for written.

Cases from Issue #1, comment 8062502336, in temporary files only. P3 and P5
paid 2250 + 250 from 10000: bankroll 7500, next sequence number 2. The fault
is an authorizer that answers SQLITE_IGNORE to an INSERT into `postings` and
SQLITE_OK to everything else. It is set and removed by the test, never by
the code under test, which neither reopens the connection nor tries again.
"""

import sqlite3
from pathlib import Path

import pytest

from database.mtt_final_batch import FinalBatch, book_final
from database.mtt_ledger import MttLedger, entry_event, open_event
from database.mtt_prize_batch import PrizeBatch, book_prizes
from database.mtt_prize_check import CheckedPrize

from .test_mtt_final_hand import PRIZES, TWO, TWO_EVENTS, TWO_PASSED
from .test_mtt_prize_check import bound, prize
from .test_mtt_table_check import ACCEPTED, dump

TWO_OK = FinalBatch(True, "ok", "", TWO_PASSED, 17500, 2)
JOURNALS = ["DELETE", "WAL"]
USES = ["continued", "reopened"]


def ignore_postings(act, first, *_):
    return sqlite3.SQLITE_IGNORE if (act, first) == (sqlite3.SQLITE_INSERT, "postings") else sqlite3.SQLITE_OK


def entered(tmp_path, journal, use, name="mtt.db"):
    """P3 and P5 opened and entered; the ledger that did it, or the file opened again."""
    file = str(tmp_path / name)
    db = sqlite3.connect(file)
    db.execute(f"PRAGMA journal_mode = {journal}")
    db.close()
    ledger = MttLedger(file)
    for seat in (3, 5):
        assert ledger.submit(open_event(f"P{seat}", 10000, (2500,), 1000)) == ACCEPTED
        assert ledger.submit(entry_event(f"P{seat}", 1, 1, 2250, 250, 7500)) == ACCEPTED
    if use == "reopened":
        ledger.close()
        ledger = MttLedger(file)
    return file, ledger


def reference(tmp_path, journal, events):
    """The six tables after the same events are booked one by one with no fault."""
    file, ledger = entered(tmp_path, journal, "continued", "reference.db")
    for event in events:
        assert ledger.submit(event) == ACCEPTED
    ledger.close()
    return dump(file)


def lines(file, owner):
    db = sqlite3.connect(file)
    try:
        return db.execute("SELECT line_no, payer, payee, amount_cents FROM postings WHERE trajectory_id = ?"
                          " AND seq = 2", (owner,)).fetchall()
    finally:
        db.close()


# ------------------------------------------------------- one event through submit


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("use", USES)
def test_a_single_prize_whose_posting_is_ignored_is_not_accepted(tmp_path, journal, use):
    file, ledger = entered(tmp_path, journal, use)
    content = dump(file)
    ledger._db.set_authorizer(ignore_postings)
    with pytest.raises(sqlite3.Error):
        ledger.submit(TWO_EVENTS[0])
    assert not ledger._db.in_transaction and dump(file) == content  # rolled back: the six tables as they were
    with pytest.raises(sqlite3.Error):  # the fault still there: still not accepted, still nothing written
        ledger.submit(TWO_EVENTS[0])
    assert dump(file) == content
    ledger._db.set_authorizer(None)  # the fault removed by its owner; the same connection, sent again once
    assert ledger.submit(TWO_EVENTS[0]) == ACCEPTED
    assert lines(file, "P3") == [(0, "MTT_POOL", "BANK", 11000)]
    assert ledger.balances("P3") == {"SEED": -10000, "BANK": 18500, "MTT_POOL": -8750, "MTT_FEE": 250}
    assert ledger.submit(TWO_EVENTS[0]).code == "duplicate_ignored"  # and once more: nothing is paid twice
    ledger.close()
    assert dump(file) == reference(tmp_path, journal, TWO_EVENTS[:1])


@pytest.mark.parametrize("journal", JOURNALS)
def test_a_prize_of_nothing_has_no_posting_to_lose(tmp_path, journal):
    file, ledger = entered(tmp_path, journal, "continued")
    ledger._db.set_authorizer(ignore_postings)
    nothing = prize(5, 2, 0)
    assert ledger.submit(nothing) == ACCEPTED and lines(file, "P5") == []
    assert ledger.submit(nothing).code == "duplicate_ignored"
    ledger.close()
    assert dump(file) == reference(tmp_path, journal, [nothing])


def test_postings_that_are_silently_not_written_are_noticed_by_reading_them_back(tmp_path):
    file, ledger = entered(tmp_path, "DELETE", "continued")
    content, real = dump(file), ledger._db

    class Deaf:
        """A connection whose executemany reports no error and writes nothing."""

        def execute(self, sql, *args):
            return real.execute(sql, *args)

        def executemany(self, sql, rows):
            return None

        in_transaction = property(lambda self: real.in_transaction)

    ledger._db = Deaf()
    with pytest.raises(sqlite3.IntegrityError, match="were not written"):
        ledger.submit(TWO_EVENTS[0])
    ledger._db = real
    assert not real.in_transaction and dump(file) == content
    assert ledger.submit(TWO_EVENTS[0]) == ACCEPTED
    ledger.close()


def test_the_ledger_keeps_no_statement_prepared(tmp_path):
    _, ledger = entered(tmp_path, "DELETE", "continued")
    seen = []
    ledger._db.set_authorizer(lambda act, first, *_: (seen.append((act, first)), sqlite3.SQLITE_OK)[1])
    assert ledger.submit(TWO_EVENTS[0]) == ACCEPTED
    first = seen.count((sqlite3.SQLITE_INSERT, "postings"))
    assert ledger.submit(TWO_EVENTS[1]) == ACCEPTED
    assert first == 1 and seen.count((sqlite3.SQLITE_INSERT, "postings")) == 2  # asked again for each statement
    ledger.close()


# ------------------------------------------------------------ the last hand's batch


def book(ledger, events=TWO_EVENTS, prizes=PRIZES):
    return book_final(2, 3, TWO, prizes, bound(TWO), events, ledger)


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("use", USES)
@pytest.mark.parametrize("since", ["the first seat", "the second seat"])
def test_the_batch_refuses_under_the_fault_and_books_once_when_it_is_gone(tmp_path, journal, use, since):
    file, ledger = entered(tmp_path, journal, use)
    content, honest, decided = dump(file), ledger._decide, []

    def decide(event):
        decided.append(event.trajectory_id)
        if since == "the second seat" and event.trajectory_id == "P5":
            ledger._db.set_authorizer(ignore_postings)  # the winner is written in the transaction by now
        return honest(event)

    ledger._decide = decide
    if since == "the first seat":
        ledger._db.set_authorizer(ignore_postings)
    found = book(ledger)
    assert (found.ok, found.booked, found.prizes, found.total_cents) == (False, 0, (), None)
    assert found.code in ("ledger_unverifiable", "batch_not_booked")
    assert decided == (["P3"] if since == "the first seat" else ["P3", "P5"])
    assert not ledger._db.in_transaction and dump(file) == content  # nothing of it is in the books
    if since == "the first seat":
        assert book(ledger).booked == 0 and dump(file) == content  # the fault still there: the same again

    ledger._db.set_authorizer(None)  # removed by the caller, as is the caller's wrapper
    ledger._decide = honest
    assert book(ledger) == TWO_OK  # the same connection, sent once more: the whole hand
    assert lines(file, "P3") == [(0, "MTT_POOL", "BANK", 11000)] and lines(file, "P5") == [(0, "MTT_POOL", "BANK", 6500)]
    again = book(ledger)
    assert again == FinalBatch(False, "prize_already_booked", "seats[seat=3].prize", (), None, 0)
    ledger.close()
    assert dump(file) == reference(tmp_path, journal, TWO_EVENTS)


@pytest.mark.parametrize("journal", JOURNALS)
@pytest.mark.parametrize("use", USES)
def test_many_calls_under_the_fault_do_not_spoil_the_connection(tmp_path, journal, use):
    file, ledger = entered(tmp_path, journal, use)
    content = dump(file)
    ledger._db.set_authorizer(ignore_postings)
    for _ in range(16):
        assert book(ledger).booked == 0
    assert dump(file) == content
    ledger._db.set_authorizer(None)
    assert book(ledger) == TWO_OK
    ledger.close()
    assert dump(file) == reference(tmp_path, journal, TWO_EVENTS)


@pytest.mark.parametrize("journal", JOURNALS)
def test_with_the_first_prize_only_the_runner_up_has_nothing_to_lose_but_the_winner_has(tmp_path, journal):
    events = [prize(3, 1, 11000), prize(5, 2, 0)]
    file, ledger = entered(tmp_path, journal, "reopened")
    content = dump(file)
    ledger._db.set_authorizer(ignore_postings)
    assert book(ledger, events, (11000,)).booked == 0 and dump(file) == content  # the winner's posting
    ledger._db.set_authorizer(None)
    found = book(ledger, events, (11000,))
    assert found.ok and found.booked == 2 and found.prizes[1] == CheckedPrize(5, "P5", 2, 2, 0, 7500)
    assert lines(file, "P3") == [(0, "MTT_POOL", "BANK", 11000)] and lines(file, "P5") == []
    assert book(ledger, events, (11000,)).code == "prize_already_booked"
    ledger.close()
    assert dump(file) == reference(tmp_path, journal, events)


def test_nothing_to_post_at_all_is_booked_even_under_the_fault(tmp_path):
    events = [prize(3, 1, 0), prize(5, 2, 0)]
    file, ledger = entered(tmp_path, "DELETE", "continued")
    ledger._db.set_authorizer(ignore_postings)
    assert book(ledger, events, ()).booked == 2  # two events, no posting: the fault touches nothing
    ledger.close()
    assert dump(file) == reference(tmp_path, "DELETE", events)


# ------------------------------------------------- the older batch, by the same code


@pytest.mark.parametrize("use", USES)
def test_the_knockouts_batch_recovers_on_the_same_connection_too(tmp_path, use):
    file, ledger = entered(tmp_path, "DELETE", use)
    content = dump(file)
    seats = [(3, 60000, 100000), (5, 40000, 0)]  # N = 2 seen by the older entry: only seat 5 is paid here
    args = (2, 3, seats, PRIZES, bound(seats), TWO_EVENTS[1:])
    ledger._db.set_authorizer(ignore_postings)
    assert book_prizes(*args, ledger).booked == 0 and dump(file) == content
    ledger._db.set_authorizer(None)
    assert book_prizes(*args, ledger) == PrizeBatch(True, "ok", "", (CheckedPrize(5, "P5", 2, 2, 6500, 14000),), 1)
    assert book_prizes(*args, ledger).code == "prize_already_booked"
    ledger.close()
    assert Path(file).exists() and dump(file) == reference(tmp_path, "DELETE", TWO_EVENTS[1:])
