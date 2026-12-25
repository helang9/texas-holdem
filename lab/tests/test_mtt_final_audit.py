"""D02-03P: after a lost answer, the books are read and each seat of the last hand is judged.

Cases from Issue #1, comment 8074774126, on the synthetic table of comment
7927358466. Ten accounts P0..P9 paid 2250 + 250 from 10000: bankroll 7500,
pool 2250, fee 250, next sequence number 2. Two are left, the button at 3,
seats [(3, 60000, 100000), (5, 40000, 0)], prizes (11000, 6500, 4099, 501,
400). Virtual whole cents; expected figures are written out by hand.
"""

import copy
import sqlite3
from pathlib import Path

import pytest

from database.mtt_final_audit import FinalAudit, audit_final
from database.mtt_final_batch import FinalBatch, book_final
from database.mtt_ledger import MttLedger, prize_event
from database.mtt_prize_audit import audit_prizes
from database.mtt_prize_check import CheckedPrize

from .test_mtt_final_batch import once as book_once
from .test_mtt_final_hand import (
    PRIZES,
    THREE,
    THREE_EVENTS,
    THREE_PASSED,
    TWO,
    TWO_EVENTS,
    TWO_PASSED,
)
from .test_mtt_prize_batch import WRITES, Dying, books
from .test_mtt_prize_check import bound, prize
from .test_mtt_submit_prize import ALL_COLUMNS, only
from .test_mtt_table_check import ACCEPTED, dump, force
from .test_mtt_table_check import path as path  # noqa: PLC0414 - the fixture: ten accounts entered

COMPLETE = FinalAudit(True, "complete", "ok", "", TWO_PASSED, 17500, (3, 5))
NOT_BOOKED = FinalAudit(False, "not_booked", "not_booked")
JOURNALS = pytest.mark.parametrize("journal", ["DELETE", "WAL"])


def audit(file, seats=TWO, events=TWO_EVENTS, bindings=None, button=3, prizes=PRIZES, prepare=None):
    """One audit on a freshly opened file: the answer and the statements sent. Nothing may be written."""
    bindings = bound(seats) if bindings is None else bindings
    kept, before, content = copy.deepcopy((seats, events, bindings)), Path(file).read_bytes(), dump(file)
    ledger, statements, calls = MttLedger(file), [], []
    for name in ("submit", "_decide", "_book"):
        setattr(ledger, name, lambda *a, name=name, **k: calls.append(name))
    if prepare:
        prepare(ledger)
    ledger._db.set_trace_callback(statements.append)
    try:
        found = audit_final(len(seats), button, seats, prizes, bindings, events, ledger)
    finally:
        ledger._db.set_trace_callback(None)
    held = ledger._db.in_transaction
    ledger._db.set_authorizer(None)
    if held:
        ledger._db.execute("ROLLBACK")
    ledger.close()
    assert (seats, events, bindings) == kept and calls == []  # inputs untouched, no writing entry called
    assert [s for s in statements if s.split()[0].upper() in WRITES] == []
    assert Path(file).read_bytes() == before and dump(file) == content  # the six tables as they were
    return found, statements, held


def both_orders(file, wanted, **how):
    """The answer does not depend on the order of events and bindings; a read is one BEGIN ... ROLLBACK."""
    seats, events = how.get("seats", TWO), how.get("events", TWO_EVENTS)
    bindings = how.pop("bindings", None) or bound(seats)
    for flip in (False, True):
        given = {**how, "events": events[::-1] if flip else events, "bindings": bindings[::-1] if flip else bindings}
        found, statements, held = audit(file, **given)
        assert found == wanted and not held
        if found.state != "refused":
            assert (statements[0], statements[-1]) == ("BEGIN", "ROLLBACK")
            assert all(s.startswith("SELECT") for s in statements[1:-1])


def submit(file, *events):
    ledger = MttLedger(file)
    for event in events:
        assert ledger.submit(event) == ACCEPTED
    ledger.close()


# ------------------------------------------------------- the review's cases


@JOURNALS
def test_nothing_booked(path, journal):
    force(path, f"PRAGMA journal_mode = {journal}")
    both_orders(path, NOT_BOOKED)


@JOURNALS
def test_only_the_winner_booked_is_part(path, journal):
    force(path, f"PRAGMA journal_mode = {journal}")
    submit(path, TWO_EVENTS[0])
    both_orders(path, FinalAudit(False, "partly_booked", "partly_booked", "busts[seat=5]", (), None, (3,)))
    assert books(path, "P3", "P5") == [(18500, -8750, 250, 1, None, 3), (7500, 2250, 250, 0, 1, 2)]


@JOURNALS
def test_only_the_runner_up_booked_is_part(path, journal):
    force(path, f"PRAGMA journal_mode = {journal}")
    submit(path, TWO_EVENTS[1])
    both_orders(path, FinalAudit(False, "partly_booked", "partly_booked", "winner[seat=3]", (), None, (5,)))


@JOURNALS
def test_both_booked_as_proposed_is_complete(path, journal):
    force(path, f"PRAGMA journal_mode = {journal}")
    assert book_once(path)[0] == FinalBatch(True, "ok", "", TWO_PASSED, 17500, 2)
    both_orders(path, COMPLETE)
    assert books(path, "P3", "P5") == [(18500, -8750, 250, 1, None, 3), (14000, -4250, 250, 1, None, 3)]


@JOURNALS
def test_the_winner_booked_one_cent_short_is_a_conflict(path, journal):
    force(path, f"PRAGMA journal_mode = {journal}")
    submit(path, prize_event("P3", 2, 1, 1, 10999, 18499), TWO_EVENTS[1])  # the proposal is still 11000
    assert books(path, "P3")[0][0] == 18499
    both_orders(path, FinalAudit(False, "conflict", "balance_mismatch", "winner[seat=3].prize_balance"))


def test_what_the_old_entries_say_of_the_same_books(path):
    """The reason for this entry: the audit of other hands refuses a last hand, and the batch says only 'paid'."""
    for booked in ([], [TWO_EVENTS[0]], TWO_EVENTS):
        submit(path, *booked[len(booked) - 1:])
        ledger = MttLedger(path)
        old = audit_prizes(2, 3, TWO, PRIZES, bound(TWO), TWO_EVENTS, ledger)
        ledger.close()
        assert (old.state, old.code) == ("refused", "survivor_event")
        if booked:
            found = book_once(path)[0]
            assert (found.code, found.path) == ("prize_already_booked", "seats[seat=3].prize")


# ------------------------------------------------- a table with one prize


FIRST_ONLY = [prize(3, 1, 11000), prize(5, 2, 0)]
ONE_PRIZE = (CheckedPrize(3, "P3", 1, 1, 11000, 18500), CheckedPrize(5, "P5", 2, 2, 0, 7500))


def rows(file, sql):
    db = sqlite3.connect(file)
    try:
        return db.execute(sql).fetchall()
    finally:
        db.close()


@JOURNALS
def test_with_the_first_prize_only_the_runner_up_needs_his_event_of_nothing(path, journal):
    force(path, f"PRAGMA journal_mode = {journal}")
    how = {"events": FIRST_ONLY, "prizes": (11000,)}
    both_orders(path, NOT_BOOKED, **how)
    submit(path, FIRST_ONLY[0])
    both_orders(path, FinalAudit(False, "partly_booked", "partly_booked", "busts[seat=5]", (), None, (3,)), **how)
    assert books(path, "P5") == [(7500, 2250, 250, 0, 1, 2)]  # bankroll 7500, nothing of the prize booked
    submit(path, FIRST_ONLY[1])
    both_orders(path, FinalAudit(True, "complete", "ok", "", ONE_PRIZE, 11000, (3, 5)), **how)
    assert books(path, "P5") == [(7500, 2250, 250, 1, None, 3)]  # bankroll 7500 still
    assert rows(path, "SELECT type, place FROM events WHERE trajectory_id = 'P5' AND seq = 2") == [("PRIZE", 2)]
    assert rows(path, "SELECT equity_cents FROM equity_samples WHERE trajectory_id = 'P5' AND seq = 2") == [(7500,)]
    assert rows(path, "SELECT * FROM postings WHERE trajectory_id = 'P5' AND seq = 2") == []


@JOURNALS
@pytest.mark.parametrize("mode, wanted", [("before", NOT_BOOKED), ("after", COMPLETE)])
def test_after_a_connection_lost_at_the_commit_the_books_say_which_it_was(path, journal, mode, wanted):
    force(path, f"PRAGMA journal_mode = {journal}")
    ledger = MttLedger(path)
    ledger._db = Dying(ledger._db, "COMMIT", mode)
    lost = book_final(2, 3, TWO, PRIZES, bound(TWO), TWO_EVENTS, ledger)
    assert lost == FinalBatch(False, "batch_unconfirmed", "ledger.commit", (), None, None)
    both_orders(path, wanted)  # opened again, with the bindings kept from before the booking


@JOURNALS
@pytest.mark.parametrize("mode, state", [("before", "not_booked"), ("after", "complete")])
def test_the_same_with_the_first_prize_only(path, journal, mode, state):
    force(path, f"PRAGMA journal_mode = {journal}")
    ledger = MttLedger(path)
    ledger._db = Dying(ledger._db, "COMMIT", mode)
    assert book_final(2, 3, TWO, (11000,), bound(TWO), FIRST_ONLY, ledger).code == "batch_unconfirmed"
    wanted = NOT_BOOKED if state == "not_booked" else FinalAudit(True, "complete", "ok", "", ONE_PRIZE, 11000, (3, 5))
    both_orders(path, wanted, events=FIRST_ONLY, prizes=(11000,))


def test_three_left_two_sharing_second_and_third(path):
    how = {"seats": THREE, "events": THREE_EVENTS}
    both_orders(path, NOT_BOOKED, **how)
    submit(path, THREE_EVENTS[2])  # seat 5 only
    both_orders(path, FinalAudit(False, "partly_booked", "partly_booked", "busts[seat=2]", (), None, (5,)), **how)
    submit(path, THREE_EVENTS[0])
    both_orders(path, FinalAudit(False, "partly_booked", "partly_booked", "busts[seat=2]", (), None, (3, 5)), **how)
    submit(path, THREE_EVENTS[1])
    both_orders(path, FinalAudit(True, "complete", "ok", "", THREE_PASSED, 21599, (2, 3, 5)), **how)


# ----------------------------------------------- one thing changed in the books


CHANGED = [  # after both are booked as proposed: what is forced, the code, the place
    ("UPDATE equity_samples SET equity_cents = 18499 WHERE trajectory_id = 'P3' AND seq = 2",
     "sample_mismatch", "winner[seat=3].equity_sample"),
    ("DELETE FROM equity_samples WHERE trajectory_id = 'P5' AND seq = 2", "sample_mismatch",
     "busts[seat=5].equity_sample"),
    ("UPDATE postings SET amount_cents = 10999 WHERE trajectory_id = 'P3' AND seq = 2", "posting_mismatch",
     "winner[seat=3].postings"),
    ("DELETE FROM postings WHERE trajectory_id = 'P5' AND seq = 2", "posting_mismatch", "busts[seat=5].postings"),
    ("UPDATE postings SET payer = 'SEED' WHERE trajectory_id = 'P3' AND seq = 2", "posting_mismatch",
     "winner[seat=3].postings"),
    ("UPDATE events SET place = 2 WHERE trajectory_id = 'P3' AND seq = 2", "place_mismatch", "winner[seat=3].place"),
    ("UPDATE events SET content_hash = 'x' WHERE trajectory_id = 'P5' AND seq = 2", "content_mismatch",
     "busts[seat=5].content_hash"),
    ("UPDATE balances SET cents = 18499 WHERE trajectory_id = 'P3' AND account = 'BANK'", "balance_mismatch",
     "winner[seat=3].bank_balance"),
    ("UPDATE balances SET cents = 18500.5 WHERE trajectory_id = 'P3' AND account = 'BANK'", "balance_mismatch",
     "winner[seat=3].balances"),
    ("UPDATE balances SET cents = -4249 WHERE trajectory_id = 'P5' AND account = 'MTT_POOL'", "balance_mismatch",
     "busts[seat=5].pool_balance"),
    ("UPDATE trajectories SET suspended = 1 WHERE trajectory_id = 'P5'", "trajectory_suspended",
     "busts[seat=5].suspended"),
    ("UPDATE trajectories SET fault = 1 WHERE trajectory_id = 'P3'", "trajectory_fault", "winner[seat=3].fault"),
    ("UPDATE trajectories SET settled = 0 WHERE trajectory_id = 'P3'", "settled_mismatch", "winner[seat=3].settled"),
    ("UPDATE trajectories SET unsettled_event = 1 WHERE trajectory_id = 'P5'", "unit_mismatch",
     "busts[seat=5].unsettled_event"),
    ("UPDATE trajectories SET next_seq = 4 WHERE trajectory_id = 'P3'", "seq_mismatch", "winner[seat=3].next_seq"),
    ("INSERT INTO equity_samples VALUES ('P3', 3, 1)", "stray_sample", "winner[seat=3].equity_sample"),
    ("INSERT INTO postings VALUES ('P5', 7, 0, 'MTT_POOL', 'BANK', 1)", "stray_posting", "busts[seat=5].postings"),
    (("INSERT INTO fault_audit (trajectory_id, kind, unit_index, type, seq, bound_seq, offending_hash, booked_hash)"
      " VALUES ('P5', 'key_conflict', 1, 'PRIZE', 2, -1, 'a', 'b')"), "trajectory_fault", "busts[seat=5].fault"),
]


@pytest.mark.parametrize("statement, code, place", CHANGED, ids=[f"{c[2]}-{n}" for n, c in enumerate(CHANGED)])
def test_one_row_changed_after_a_whole_booking_is_a_conflict_at_its_seat_and_field(path, statement, code, place):
    assert book_once(path)[0].ok
    force(path, statement)
    both_orders(path, FinalAudit(False, "conflict", code, place))


UNBOOKED = [  # nothing booked: a seat that is not as it was before
    ("INSERT INTO equity_samples VALUES ('P5', 2, 7500)", "stray_sample", "seats[seat=5].equity_sample"),
    ("INSERT INTO postings VALUES ('P3', 2, 0, 'MTT_POOL', 'BANK', 11000)", "stray_posting", "seats[seat=3].postings"),
    ("UPDATE trajectories SET suspended = 1 WHERE trajectory_id = 'P3'", "trajectory_suspended",
     "seats[seat=3].suspended"),
    ("UPDATE balances SET cents = 7499 WHERE trajectory_id = 'P5' AND account = 'BANK'", "balance_mismatch",
     "seats[seat=5].bank_balance"),
]


@pytest.mark.parametrize("statement, code, place", UNBOOKED, ids=[c[2] for c in UNBOOKED])
def test_a_seat_not_booked_must_be_as_it_was_before(path, statement, code, place):
    force(path, statement)
    both_orders(path, FinalAudit(False, "conflict", code, place))


def test_a_conflict_comes_before_part_and_the_lowest_seat_is_named(path):
    submit(path, TWO_EVENTS[0])  # the winner as proposed, the other seat not booked but disturbed
    force(path, "INSERT INTO equity_samples VALUES ('P5', 2, 14000)")
    both_orders(path, FinalAudit(False, "conflict", "stray_sample", "seats[seat=5].equity_sample"))
    force(path, "UPDATE equity_samples SET equity_cents = 1 WHERE trajectory_id = 'P3' AND seq = 2")
    both_orders(path, FinalAudit(False, "conflict", "sample_mismatch", "winner[seat=3].equity_sample"))  # seat 3 first


def test_a_later_event_of_a_player_is_outside_what_is_judged(path):
    assert book_once(path)[0].ok
    force(path, "INSERT INTO events VALUES ('P3', 3, 2, 'CLOSE', NULL, 18500, 'h')",
          "UPDATE trajectories SET next_seq = 4, status = 'completed' WHERE trajectory_id = 'P3'")
    found = audit(path)[0]
    assert (found.state, found.path.split(".")[0]) == ("conflict", "winner[seat=3]")  # refused, not read as complete


# ------------------------------------------- refused, the caller's, unreadable


REFUSED = [
    ({"events": TWO_EVENTS[:1]}, "prize_missing", "busts[seat=5]"),
    ({"events": [prize(3, 1, 6500), prize(5, 2, 11000)]}, "wrong_posting", None),
    ({"seats": [(3, 40000, 100000), (5, 60000, 0)]}, "winner_short", "winner[seat=3].before"),
    ({"seats": [(3, 60000, 60000), (5, 40000, 40000)]}, "several_left", "seats"),
]


@pytest.mark.parametrize("how, code, place", REFUSED, ids=[c[1] for c in REFUSED])
def test_what_needs_no_books_is_refused_without_a_statement(path, how, code, place):
    for booked in (False, True):
        if booked:
            assert book_once(path)[0].ok
        found, statements, held = audit(path, **how)
        assert (found.ok, found.state, found.code) == (False, "refused", code) and statements == [] and not held
        assert place is None or found.path == place
        assert (found.prizes, found.total_cents, found.booked) == ((), None, ())


def test_a_callers_transaction_is_neither_read_in_nor_ended(path):
    def begin(ledger):
        ledger._db.execute("BEGIN")
        ledger._db.execute("PRAGMA user_version = 7")

    found, statements, held = audit(path, prepare=begin)
    assert found == FinalAudit(False, "unverifiable", "ledger_unverifiable", "ledger.transaction")
    assert statements == [] and held  # still the caller's, which the test then rolls back


@pytest.mark.parametrize("booked", [False, True], ids=["not booked", "booked"])
@pytest.mark.parametrize("verdict", [sqlite3.SQLITE_IGNORE, sqlite3.SQLITE_DENY], ids=["ignore", "deny"])
@pytest.mark.parametrize("table, column", ALL_COLUMNS, ids=[f"{t}.{c}" for t, c in ALL_COLUMNS])
def test_a_column_that_cannot_be_read_is_unverifiable_never_a_wrong_state(path, table, column, verdict, booked):
    if booked:
        assert book_once(path)[0].ok
    found, _, held = audit(path, prepare=lambda ledger: ledger._db.set_authorizer(
        only(sqlite3.SQLITE_READ, table, column, verdict=verdict)))
    true = COMPLETE if booked else NOT_BOOKED
    assert not held and found in (FinalAudit(False, "unverifiable", "ledger_unverifiable", "ledger"), true)
    assert audit(path)[0] == true  # the fault gone: read again as it is


@pytest.mark.parametrize("verdict", [sqlite3.SQLITE_IGNORE, sqlite3.SQLITE_DENY], ids=["ignore", "deny"])
@pytest.mark.parametrize("statement", ["BEGIN", "ROLLBACK"])
def test_a_read_transaction_that_does_not_begin_or_end_is_unverifiable(path, statement, verdict):
    assert book_once(path)[0].ok
    found, statements, _ = audit(path, prepare=lambda ledger: ledger._db.set_authorizer(
        only(sqlite3.SQLITE_TRANSACTION, statement, verdict=verdict)))
    assert found == FinalAudit(False, "unverifiable", "ledger_unverifiable", "ledger")
    if statement == "BEGIN":
        assert not any(s.startswith("SELECT") for s in statements)  # not begun: nothing is read
    assert audit(path)[0] == COMPLETE


def test_an_attached_database_of_the_same_names_is_not_what_is_read(path, tmp_path):
    other = str(tmp_path / "other.db")
    Path(other).write_bytes(Path(path).read_bytes())
    submit(other, *TWO_EVENTS)  # the other file holds the prizes; the main one does not

    def attach(ledger):
        ledger._db.execute("ATTACH DATABASE ? AS temp2", (other,))

    assert audit(path, prepare=attach)[0] == NOT_BOOKED
