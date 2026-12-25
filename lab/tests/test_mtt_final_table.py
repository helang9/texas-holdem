"""D02-03I: the last hand's PRIZE events checked against the ledger before booking; read only.

Cases from Issue #1, comment 8059955100. Ten accounts P0..P9 paid 2250 + 250
from 10000 in their first tournament: bankroll 7500, next sequence number 2.
Virtual whole cents; expected figures are written out by hand.
"""

import copy
import sqlite3
from pathlib import Path

import pytest

from database.mtt_final_hand import FinalCheck, check_final_hand
from database.mtt_final_table import check_final_table
from database.mtt_ledger import MttLedger, prize_event
from database.mtt_prize_check import CheckedPrize, PrizeCheck, check_prizes
from engine.side_pot import settle

from .test_mtt_final_hand import (
    PRIZES,
    THREE,
    THREE_EVENTS,
    THREE_PASSED,
    TWO,
    TWO_EVENTS,
    TWO_PASSED,
)
from .test_mtt_prize_check import bound, prize
from .test_mtt_table_check import WRITES, Deny, dump, force
from .test_mtt_table_check import path as path  # noqa: PLC0414 - the fixture: ten accounts entered

TWO_OK = FinalCheck(True, "ok", "", TWO_PASSED, 17500)
THREE_OK = FinalCheck(True, "ok", "", THREE_PASSED, 21599)


class Run:
    """The file freshly opened; every statement on the ledger's connection recorded."""

    def __init__(self, file):
        self.ledger, self.statements = MttLedger(file), []
        self.ledger._db.set_trace_callback(self.statements.append)

    def check(self, seats=TWO, events=TWO_EVENTS, bindings=None, button=3, prizes=PRIZES, remaining=None):
        bindings = bound(seats) if bindings is None else bindings
        kept = copy.deepcopy((seats, events, bindings))
        found = check_final_table(len(seats) if remaining is None else remaining, button, seats, prizes, bindings,
                                  events, self.ledger)
        assert (seats, events, bindings) == kept
        return found

    def writes(self):
        return [s for s in self.statements if s.split()[0].upper() in WRITES]

    def close(self):
        self.ledger._db.set_trace_callback(None)
        self.ledger.close()


def once(file, reads=True, **how):
    """One check on a fresh connection, events and bindings as given and reversed; the file is left as it was."""
    before, content = Path(file).read_bytes(), dump(file)
    seats, events = how.get("seats", TWO), how.get("events", TWO_EVENTS)
    bindings = how.get("bindings") or bound(seats)
    answers = []
    for flip in (False, True):
        run = Run(file)
        try:
            given = {**how, "events": events[::-1], "bindings": bindings[::-1]} if flip else {**how, "bindings": bindings}
            answers.append(run.check(**given))
            assert run.writes() == [] and not run.ledger._db.in_transaction
            kinds = [s.split()[0] for s in run.statements]
            assert kinds == (["BEGIN", *["SELECT"] * 6, "ROLLBACK"] if reads else [])
        finally:
            run.close()
    assert answers[0] == answers[1]
    assert Path(file).read_bytes() == before and dump(file) == content  # reopened: six tables unchanged
    return answers[0]


def refused(found, code, place):
    assert found == FinalCheck(False, code, place)
    assert found.prizes == () and found.total_cents is None


# -------------------------------------------------------------- acceptance


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
def test_the_two_hands_of_the_task_pass_and_nothing_is_written(path, journal):
    force(path, f"PRAGMA journal_mode = {journal}")
    assert once(path) == TWO_OK
    assert once(path, seats=THREE, events=THREE_EVENTS) == THREE_OK
    ledger = MttLedger(path)
    assert [ledger.balances(f"P{seat}")["BANK"] for seat in (2, 3, 5)] == [7500, 7500, 7500]  # nothing booked
    ledger.close()


def test_the_older_entries_keep_their_agreements(path):
    assert check_final_hand(2, 3, TWO, PRIZES, bound(TWO), TWO_EVENTS) == TWO_OK
    assert check_prizes(2, 3, TWO, PRIZES, bound(TWO), TWO_EVENTS) == PrizeCheck(
        False, "survivor_event", "seats[seat=3]")


def test_what_the_pure_check_refuses_never_reaches_the_ledger(path):
    refused(once(path, reads=False, events=TWO_EVENTS[1:]), "prize_missing", "winner[seat=3]")
    refused(once(path, reads=False, remaining=3), "players_elsewhere", "remaining")


# -------------------------------------------- the winner's chips before the hand

SHORT_TWO = [(3, 1, 3), (5, 2, 0)]
SHORT_THREE = [(3, 1, 5), (5, 2, 0), (2, 2, 0)]
EVEN_THREE = [(3, 2, 6), (5, 2, 0), (2, 2, 0)]


def test_a_winner_who_began_with_less_than_an_opponent_cannot_have_ended_it(path):
    assert check_final_hand(2, 3, SHORT_TWO, PRIZES, bound(SHORT_TWO), TWO_EVENTS).total_cents == 17500
    refused(once(path, reads=False, seats=SHORT_TWO), "winner_short", "winner[seat=3].before")
    assert check_final_hand(3, 3, SHORT_THREE, PRIZES, bound(SHORT_THREE), THREE_EVENTS).ok  # the pure check passes
    refused(once(path, reads=False, seats=SHORT_THREE, events=THREE_EVENTS), "winner_short", "winner[seat=3].before")


def test_what_the_engine_makes_of_those_two_hands():
    # seats in the order (3, 5) and (3, 5, 2), the first of them the best hand, the button on it, no rake
    awards, refunds, _ = settle([1, 2], {0: 9, 1: 1}, 0, 0, 0)
    assert [a + r for a, r in zip(awards, refunds, strict=True)] == [2, 1]  # not (3, 0): seat 5 gets one back
    awards, refunds, _ = settle([1, 2, 2], {0: 9, 1: 5, 2: 1}, 0, 0, 0)
    assert [a + r for a, r in zip(awards, refunds, strict=True)] == [3, 2, 0]  # not (5, 0, 0): a side pot of 2
    awards, refunds, _ = settle([2, 2, 2], {0: 9, 1: 5, 2: 1}, 0, 0, 0)
    assert [a + r for a, r in zip(awards, refunds, strict=True)] == [6, 0, 0]


def test_equal_chips_are_enough_and_the_others_need_not_be_covered_together(path):
    assert once(path, seats=EVEN_THREE, events=THREE_EVENTS) == THREE_OK
    assert once(path, seats=[(3, 40000, 100000), (5, 30000, 0), (2, 30000, 0)], events=THREE_EVENTS) == THREE_OK
    refused(once(path, reads=False, seats=[(3, 39999, 100000), (5, 40000, 0), (2, 20001, 0)],
                 events=[prize(3, 1, 11000), prize(5, 2, 6500), prize(2, 3, 4099)]),
            "winner_short", "winner[seat=3].before")


# ------------------------------------------------- what only the books can tell


def five(seq=2, bank=7500):
    return bound(TWO, s5={"next_seq": seq, "bank_cents": bank}), [TWO_EVENTS[0], prize_event("P5", seq, 1, 2, 6500,
                                                                                            bank + 6500)]


def three(seq=2, bank=7500):
    return bound(TWO, s3={"next_seq": seq, "bank_cents": bank}), [prize_event("P3", seq, 1, 1, 11000, bank + 11000),
                                                                  TWO_EVENTS[1]]


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("make, how, code, place, left", [
    (five, {"seq": 3}, "seq_mismatch", "seats[seat=5].next_seq", "out_of_order"),
    (five, {"bank": 7501}, "balance_mismatch", "seats[seat=5].entry_balance", "balance_mismatch"),
    (three, {"seq": 3}, "seq_mismatch", "seats[seat=3].next_seq", None),
    (three, {"bank": 7501}, "balance_mismatch", "seats[seat=3].entry_balance", None),
])
def test_wrong_in_binding_and_event_alike(path, journal, make, how, code, place, left):
    force(path, f"PRAGMA journal_mode = {journal}")
    bindings, events = make(**how)
    assert check_final_hand(2, 3, TWO, PRIZES, bindings, events).ok  # consistent in itself: the pure check passes
    refused(once(path, bindings=bindings, events=events), code, place)
    if left:  # what the ledger does if the two are sent one after the other all the same
        ledger = MttLedger(path)
        assert ledger.submit(events[0]).code == "accepted" and ledger.submit(events[1]).code == left
        ledger.close()
        ledger = MttLedger(path)
        assert [ledger.balances(f"P{seat}")["BANK"] for seat in (3, 5)] == [18500, 7500]  # the winner only
        ledger.close()


def test_only_the_winner_already_booked(path):
    ledger = MttLedger(path)
    assert ledger.submit(TWO_EVENTS[0]).code == "accepted"
    ledger.close()
    refused(once(path), "prize_already_booked", "seats[seat=3].prize")


def test_a_suspended_seat_and_the_lowest_seat_first(path):
    force(path, "UPDATE trajectories SET suspended = 1 WHERE trajectory_id = 'P5'")
    refused(once(path), "trajectory_suspended", "seats[seat=5].suspended")
    refused(once(path, seats=THREE, events=THREE_EVENTS), "trajectory_suspended", "seats[seat=5].suspended")
    force(path, "INSERT INTO equity_samples VALUES ('P2', 2, 0)")
    refused(once(path, seats=THREE, events=THREE_EVENTS), "stray_sample", "seats[seat=2].equity_sample")


def test_a_stray_sample_at_the_seat_paid_nothing_and_at_the_winner(path):
    events = [prize(3, 1, 11000), prize(5, 2, 0)]
    assert once(path, events=events, prizes=(11000,)).prizes[1] == CheckedPrize(5, "P5", 2, 2, 0, 7500)
    force(path, "INSERT INTO equity_samples VALUES ('P5', 3, 0)")
    refused(once(path, events=events, prizes=(11000,)), "stray_sample", "seats[seat=5].equity_sample")
    force(path, "INSERT INTO postings VALUES ('P3', 2, 0, 'MTT_POOL', 'MTT_POOL', 1)")
    refused(once(path, events=events, prizes=(11000,)), "stray_posting", "seats[seat=3].postings")


def test_a_player_not_in_the_hand_does_not_stop_it(path):
    force(path, "UPDATE trajectories SET suspended = 1 WHERE trajectory_id = 'P9'",
          "INSERT INTO equity_samples VALUES ('P9', 2, 0)")
    assert once(path) == TWO_OK


# ------------------------------------------------------- reading and transactions


def test_the_callers_transaction_is_not_read_in_and_not_ended(path):
    run = Run(path)
    run.ledger._db.execute("BEGIN")
    run.statements.clear()
    refused(run.check(), "ledger_unverifiable", "ledger.transaction")
    assert run.statements == [] and run.ledger._db.in_transaction
    run.ledger._db.execute("ROLLBACK")
    assert run.check() == TWO_OK
    run.close()


@pytest.mark.parametrize("table", ["trajectories", "fault_audit", "events", "balances", "equity_samples", "postings"])
@pytest.mark.parametrize("verdict", [sqlite3.SQLITE_DENY, sqlite3.SQLITE_IGNORE])
def test_a_read_that_fails_gives_nothing_and_the_same_connection_recovers(path, table, verdict):
    before = Path(path).read_bytes()
    run = Run(path)
    assert run.check() == TWO_OK
    blind = Deny(run.ledger._db, table, column="trajectory_id", verdict=verdict)
    refused(run.check(), "ledger_unverifiable", "ledger")
    assert not run.ledger._db.in_transaction and run.writes() == []
    blind.off()
    assert run.check() == TWO_OK
    run.close()
    assert Path(path).read_bytes() == before


def test_a_transaction_that_cannot_begin(path):
    run = Run(path)
    deny = Deny(run.ledger._db, action="BEGIN")
    refused(run.check(), "ledger_unverifiable", "ledger")
    deny.off()
    assert run.check() == TWO_OK and not run.ledger._db.in_transaction
    run.close()
