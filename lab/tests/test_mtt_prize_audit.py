"""D02-03E: after a lost answer, the books say whether a hand's prizes are in them.

Cases from Issue #1, comment 8052409978, on real temporary files that are
reopened. The same ten accounts as before: 7500 after the entry, next
sequence number 2. Virtual whole cents, figures written by hand.
"""

import copy
import itertools
import sqlite3
from pathlib import Path

import pytest

from database.mtt_ledger import MttLedger, Result, entry_event
from database.mtt_prize_audit import PrizeAudit, audit_prizes
from database.mtt_prize_batch import book_prizes
from database.mtt_prize_check import CheckedPrize

from .test_mtt_busts import BUTTON, PRIZES
from .test_mtt_prize_batch import PAID, Dying
from .test_mtt_prize_check import MIXED, TIE, bound, prize
from .test_mtt_table_check import ACCEPTED, FAULT_ROW, GOOD, Deny, alter, dump
from .test_mtt_table_check import path as path  # noqa: PLC0414 - the fixture: ten accounts entered

SIX = [prize(0, 4, 451), prize(2, 4, 450), prize(5, 6, 0)]
SIX_PAID = (CheckedPrize(0, "P0", 4, 5, 451, 7951), CheckedPrize(2, "P2", 4, 5, 450, 7950),
            CheckedPrize(5, "P5", 6, 6, 0, 7500))


def book(file, *events):
    """Booked one by one through the ledger itself."""
    ledger = MttLedger(file)
    for event in events:
        assert ledger.submit(event) == ACCEPTED
    ledger.close()


def audit(file, events=GOOD, seats=TIE, remaining=5, bindings=None, button=BUTTON):
    """One audit on a freshly opened file, which must be left exactly as it was."""
    before, content = Path(file).read_bytes(), dump(file)
    ledger, statements, submits = MttLedger(file), [], []
    ledger.submit = submits.append
    ledger._db.set_trace_callback(statements.append)
    bindings = bound(seats) if bindings is None else bindings
    kept = copy.deepcopy((events, bindings, seats))
    try:
        found = audit_prizes(remaining, button, seats, PRIZES, bindings, events, ledger)
        assert (events, bindings, seats) == kept and submits == [] and not ledger._db.in_transaction
        assert all(s.split()[0] in ("BEGIN", "SELECT", "ROLLBACK") for s in statements)
    finally:
        ledger._db.set_trace_callback(None)
        ledger.close()
    assert Path(file).read_bytes() == before and dump(file) == content
    if not found.ok:
        assert found.prizes == ()  # never part of the prizes
    return found


def conflict(found, code, place):
    assert found == PrizeAudit(False, "conflict", code, place)


# ------------------------------------------------------- the four given books


def test_only_seat_two_booked_is_part(path):
    book(path, GOOD[0])
    assert audit(path) == PrizeAudit(False, "partly_booked", "partly_booked", "busts[seat=5]", (), (2,))


def test_only_seat_five_booked_is_part(path):
    book(path, GOOD[1])
    assert audit(path) == PrizeAudit(False, "partly_booked", "partly_booked", "busts[seat=2]", (), (5,))


def test_both_booked_as_proposed_is_complete(path):
    book(path, *GOOD)
    assert audit(path) == PrizeAudit(True, "complete", "ok", "", PAID, (2, 5))
    ledger = MttLedger(path)
    assert [ledger.balances(t)["BANK"] for t in ("P2", "P5")] == [7950, 7951]
    assert [ledger.balances(t)["MTT_POOL"] for t in ("P2", "P5")] == [1800, 1799]
    ledger.close()


def test_the_two_amounts_swapped_with_balances_to_match_is_a_conflict(path):
    book(path, prize(2, 4, 451), prize(5, 4, 450))
    conflict(audit(path), "balance_mismatch", "busts[seat=2].prize_balance")


def test_one_place_booked_as_five_is_a_conflict(path):
    book(path, GOOD[0], prize(5, 5, 451))
    conflict(audit(path), "place_mismatch", "busts[seat=5].place")


def test_nothing_booked(path):
    assert audit(path) == PrizeAudit(False, "not_booked", "not_booked")


def test_a_conflict_comes_before_part(path):
    book(path, prize(5, 5, 451))  # seat 2 not booked, seat 5 booked wrongly
    conflict(audit(path), "place_mismatch", "busts[seat=5].place")
    alter(path, "UPDATE trajectories SET suspended = 1 WHERE trajectory_id = 'P4'")
    conflict(audit(path), "trajectory_suspended", "seats[seat=4].suspended")  # the lowest seat with a conflict


# ---------------------------------------------- after the batch entry's lost answer


@pytest.mark.parametrize("mode, state", [("before", "not_booked"), ("after", "complete")])
def test_after_a_connection_lost_at_the_batch_commit(path, mode, state):
    ledger = MttLedger(path)
    ledger._db = Dying(ledger._db, "COMMIT", mode)
    assert book_prizes(5, BUTTON, TIE, PRIZES, bound(TIE), GOOD, ledger).code == "batch_unconfirmed"
    found = audit(path)
    assert found.state == state and found.prizes == (PAID if state == "complete" else ())


def test_after_an_ordinary_batch(path):
    ledger = MttLedger(path)
    assert book_prizes(5, BUTTON, TIE, PRIZES, bound(TIE), GOOD, ledger).ok
    ledger.close()
    assert audit(path) == PrizeAudit(True, "complete", "ok", "", PAID, (2, 5))


# -------------------------------------------------------------- the mixed hand


def mixed(file, **how):
    return audit(file, **{"events": SIX, "seats": MIXED, "remaining": 6, **how})


def test_two_of_three_booked_where_the_third_wins_nothing(path):
    book(path, *SIX[:2])
    assert mixed(path) == PrizeAudit(False, "partly_booked", "partly_booked", "busts[seat=5]", (), (0, 2))
    ledger = MttLedger(path)
    assert ledger.balances("P5")["BANK"] == 7500  # the same bankroll as when its prize of zero is booked
    ledger.close()
    book(path, SIX[2])
    assert mixed(path) == PrizeAudit(True, "complete", "ok", "", SIX_PAID, (0, 2, 5))
    db = sqlite3.connect(path)
    assert db.execute("SELECT seq, place, bank_after_cents FROM events WHERE trajectory_id = 'P5'"
                      " AND type = 'PRIZE'").fetchall() == [(2, 6, 7500)]
    assert db.execute("SELECT equity_cents FROM equity_samples WHERE trajectory_id = 'P5' AND seq = 2"
                      ).fetchall() == [(7500,)]
    assert db.execute("SELECT COUNT(*) FROM postings WHERE trajectory_id = 'P5' AND seq = 2").fetchone() == (0,)
    db.close()


def test_the_order_of_the_input_does_not_matter(path):
    book(path, *SIX[:2])
    expected = PrizeAudit(False, "partly_booked", "partly_booked", "busts[seat=5]", (), (0, 2))
    for i, (events, bindings) in enumerate(itertools.product(itertools.permutations(SIX),
                                                             itertools.permutations(bound(MIXED)))):
        if i % 97 == 0:
            assert mixed(path, events=list(events), bindings=list(bindings)) == expected
    book(path, prize(5, 6, 0))
    for events in itertools.permutations(SIX):
        assert mixed(path, events=list(events), bindings=bound(MIXED)[::-1]).state == "complete"


# ------------------------------------------------------- one thing changed


@pytest.mark.parametrize("sql, code, field", [
    ("UPDATE postings SET amount_cents = 450 WHERE trajectory_id = 'P5' AND seq = 2", "posting_mismatch", "postings"),
    ("UPDATE postings SET payee = 'MTT_FEE' WHERE trajectory_id = 'P5' AND seq = 2", "posting_mismatch", "postings"),
    ("DELETE FROM postings WHERE trajectory_id = 'P5' AND seq = 2", "posting_mismatch", "postings"),
    ("INSERT INTO postings VALUES ('P5', 2, 1, 'MTT_POOL', 'BANK', 1)", "posting_mismatch", "postings"),
    ("UPDATE postings SET line_no = 3 WHERE trajectory_id = 'P5' AND seq = 2", "posting_mismatch", "postings"),
    ("UPDATE equity_samples SET equity_cents = 7950 WHERE trajectory_id = 'P5' AND seq = 2",
     "sample_mismatch", "equity_sample"),
    ("DELETE FROM equity_samples WHERE trajectory_id = 'P5' AND seq = 2", "sample_mismatch", "equity_sample"),
    ("UPDATE balances SET cents = 7950 WHERE trajectory_id = 'P5' AND account = 'BANK'",
     "balance_mismatch", "bank_balance"),
    ("UPDATE balances SET cents = 1800 WHERE trajectory_id = 'P5' AND account = 'MTT_POOL'",
     "balance_mismatch", "pool_balance"),
    ("UPDATE balances SET cents = 249 WHERE trajectory_id = 'P5' AND account = 'MTT_FEE'",
     "balance_mismatch", "fee_balance"),
    ("UPDATE balances SET cents = 7951.5 WHERE trajectory_id = 'P5' AND account = 'BANK'",
     "balance_mismatch", "balances"),
    ("DELETE FROM balances WHERE trajectory_id = 'P5' AND account = 'SEED'", "balance_mismatch", "balances"),
    ("UPDATE postings SET amount_cents = 2251 WHERE trajectory_id = 'P5' AND seq = 1 AND payee = 'MTT_POOL'",
     "balance_mismatch", "bank_balance"),
    ("UPDATE events SET content_hash = 'x' WHERE trajectory_id = 'P5' AND seq = 2", "content_mismatch", "content_hash"),
    ("UPDATE events SET bank_after_cents = 7950 WHERE trajectory_id = 'P5' AND seq = 2",
     "balance_mismatch", "prize_balance"),
    ("UPDATE events SET place = 5 WHERE trajectory_id = 'P5' AND seq = 2", "place_mismatch", "place"),
    ("UPDATE events SET bank_after_cents = 7499 WHERE trajectory_id = 'P5' AND seq = 1",
     "balance_mismatch", "entry_balance"),
    ("UPDATE events SET type = 'STOP' WHERE trajectory_id = 'P5' AND seq = 1", "entry_mismatch", "entry"),
    ("UPDATE trajectories SET next_seq = 2 WHERE trajectory_id = 'P5'", "seq_mismatch", "next_seq"),
    ("UPDATE trajectories SET settled = 0 WHERE trajectory_id = 'P5'", "settled_mismatch", "settled"),
    ("UPDATE trajectories SET unsettled_event = 1 WHERE trajectory_id = 'P5'", "unit_mismatch", "unsettled_event"),
    ("UPDATE trajectories SET status = 'completed' WHERE trajectory_id = 'P5'", "trajectory_not_open", "status"),
    ("UPDATE trajectories SET suspended = 1 WHERE trajectory_id = 'P5'", "trajectory_suspended", "suspended"),
    ("UPDATE trajectories SET fault = 1 WHERE trajectory_id = 'P5'", "trajectory_fault", "fault"),
    (FAULT_ROW.format("P5"), "trajectory_fault", "fault"),
    ("DELETE FROM trajectories WHERE trajectory_id = 'P5'", "trajectory_missing", "trajectory"),
])
def test_one_thing_changed_in_a_complete_booking_is_a_conflict(path, sql, code, field):
    book(path, *GOOD)
    alter(path, sql)
    conflict(audit(path), code, f"busts[seat=5].{field}")


def test_a_later_event_is_outside_what_is_judged_here(path, tmp_path):
    from database.mtt_ledger import open_event

    file = str(tmp_path / "two.db")
    ledger = MttLedger(file)
    for seat in (1, 2, 3, 4):
        assert ledger.submit(open_event(f"P{seat}", 10000, (2500,), 1000)) == ACCEPTED
        assert ledger.submit(entry_event(f"P{seat}", 1, 1, 2250, 250, 7500)) == ACCEPTED
    for event in (open_event("P5", 10000, (2500, 2500), 1000), entry_event("P5", 1, 1, 2250, 250, 7500)):
        assert ledger.submit(event) == ACCEPTED
    ledger.close()
    book(file, *GOOD)
    assert audit(file).state == "complete"
    book(file, entry_event("P5", 3, 2, 2250, 250, 5451))  # the player goes on to the next tournament
    conflict(audit(file), "seq_mismatch", "busts[seat=5].next_seq")


def test_a_survivor_suspended(path):
    book(path, *GOOD)
    ledger = MttLedger(path)
    assert ledger.submit(entry_event("P3", 1, 1, 2400, 100, 7500)) == Result("fault", "key_conflict")
    ledger.close()
    conflict(audit(path), "trajectory_suspended", "seats[seat=3].suspended")


@pytest.mark.parametrize("sql, code, field", [
    ("UPDATE balances SET cents = 7499 WHERE trajectory_id = 'P1' AND account = 'BANK'",
     "balance_mismatch", "bank_balance"),
    ("UPDATE trajectories SET next_seq = 3 WHERE trajectory_id = 'P1'", "seq_mismatch", "next_seq"),
])
def test_a_survivor_not_as_bound(path, sql, code, field):
    book(path, *GOOD)
    alter(path, sql)
    conflict(audit(path), code, f"seats[seat=1].{field}")


# ------------------------------------------------ nobody out, refusals, reading


def test_nobody_out_checks_the_table_and_says_nothing_is_due(path):
    seats = [(1, 3000, 2900), (3, 5000, 5100), (4, 2000, 2000)]
    assert audit(path, events=[], seats=seats) == PrizeAudit(True, "nothing_due")
    alter(path, "UPDATE trajectories SET suspended = 1 WHERE trajectory_id = 'P4'")
    conflict(audit(path, events=[], seats=seats), "trajectory_suspended", "seats[seat=4].suspended")


@pytest.mark.parametrize("how, code, place", [
    ({"events": [prize(2, 4, 451), prize(5, 4, 450)]}, "wrong_posting", "busts[seat=2].postings[0].amount_cents"),
    ({"events": GOOD[:1]}, "prize_missing", "busts[seat=5]"),
    ({"remaining": 4}, "players_exceed_remaining", "remaining"),
])
def test_what_the_pure_check_refuses_never_reaches_the_ledger(path, how, code, place):
    book(path, *GOOD)
    ledger, statements = MttLedger(path), []
    ledger._db.set_trace_callback(statements.append)
    how = {"events": GOOD, "remaining": 5, **how}
    found = audit_prizes(how["remaining"], BUTTON, TIE, PRIZES, bound(TIE), how["events"], ledger)
    assert found == PrizeAudit(False, "refused", code, place) and statements == []
    ledger._db.set_trace_callback(None)
    ledger.close()


def test_the_callers_transaction_is_not_read_in_and_not_ended(path):
    book(path, *GOOD)
    ledger, statements = MttLedger(path), []
    db = ledger._db
    db.execute("CREATE TEMP TABLE caller (x)")
    db.execute("BEGIN")
    db.execute("INSERT INTO caller VALUES (1)")
    db.set_trace_callback(statements.append)
    found = audit_prizes(5, BUTTON, TIE, PRIZES, bound(TIE), GOOD, ledger)
    assert found == PrizeAudit(False, "unverifiable", "ledger_unverifiable", "ledger.transaction")
    assert statements == [] and db.in_transaction and db.execute("SELECT x FROM caller").fetchall() == [(1,)]
    db.execute("ROLLBACK")
    assert audit_prizes(5, BUTTON, TIE, PRIZES, bound(TIE), GOOD, ledger).state == "complete"
    db.set_trace_callback(None)
    ledger.close()


@pytest.mark.parametrize("table", ["trajectories", "events", "postings", "balances", "equity_samples", "fault_audit"])
@pytest.mark.parametrize("verdict", [sqlite3.SQLITE_DENY, sqlite3.SQLITE_IGNORE])
def test_a_table_that_cannot_be_read(path, table, verdict):
    book(path, GOOD[0])
    content = dump(path)
    ledger = MttLedger(path)
    blind = Deny(ledger._db, table=table, verdict=verdict)
    found = audit_prizes(5, BUTTON, TIE, PRIZES, bound(TIE), GOOD, ledger)
    assert found == PrizeAudit(False, "unverifiable", "ledger_unverifiable", "ledger")  # not "part", not "none"
    assert not ledger._db.in_transaction
    blind.off()
    assert audit_prizes(5, BUTTON, TIE, PRIZES, bound(TIE), GOOD, ledger).state == "partly_booked"
    ledger.close()
    assert dump(path) == content


def test_a_temporary_table_of_the_same_name_is_not_what_is_read(path):
    book(path, *GOOD)
    ledger = MttLedger(path)
    ledger._db.execute("CREATE TEMP TABLE events AS SELECT * FROM main.events WHERE type <> 'PRIZE'")
    assert audit_prizes(5, BUTTON, TIE, PRIZES, bound(TIE), GOOD, ledger).state == "complete"
    ledger.close()


# ------------------- first review: stray rows, the fourth account, values of mixed kinds


def both_orders(file, **how):
    """The same audit with events and bindings as given and reversed; the two answers must be one."""
    seats = how.get("seats", TIE)
    events = how.get("events", GOOD)
    first = audit(file, **how)
    assert audit(file, **{**how, "events": events[::-1], "bindings": bound(seats)[::-1]}) == first
    return first


SAMPLE = "INSERT INTO equity_samples VALUES ('{}', 2, {})"


def test_a_sample_without_its_event_where_nothing_is_booked(path):
    alter(path, SAMPLE.format("P5", 7951))
    conflict(both_orders(path), "stray_sample", "seats[seat=5].equity_sample")


def test_a_sample_without_its_event_beside_one_booked_seat(path):
    book(path, GOOD[0])
    alter(path, SAMPLE.format("P5", 7951))
    conflict(both_orders(path), "stray_sample", "seats[seat=5].equity_sample")  # not "part", no seats listed


def test_a_sample_without_its_event_in_the_mixed_hand(path):
    book(path, *SIX[:2])
    alter(path, SAMPLE.format("P5", 7500))
    conflict(both_orders(path, events=SIX, seats=MIXED, remaining=6), "stray_sample", "seats[seat=5].equity_sample")


def test_a_stray_sample_at_a_survivor_stops_a_complete_hand(path):
    book(path, *GOOD)
    alter(path, SAMPLE.format("P3", 7500))
    conflict(both_orders(path), "stray_sample", "seats[seat=3].equity_sample")  # no prizes given


@pytest.mark.parametrize("sql", [
    "INSERT INTO postings VALUES ('P5', 2, 0, 'MTT_POOL', 'BANK', 451)",
    "INSERT INTO postings VALUES ('P5', 3, 0, 'MTT_POOL', 'BANK', 1)",
    "INSERT INTO postings VALUES ('P5', 'x', 0, 'MTT_POOL', 'BANK', 1)",
])
def test_a_posting_without_its_event(path, sql):
    book(path, GOOD[0])
    alter(path, sql)
    conflict(both_orders(path), "stray_posting", "seats[seat=5].postings")


def test_a_later_sample_or_one_numbered_in_text_is_stray_too(path):
    alter(path, "INSERT INTO equity_samples VALUES ('P1', 9, 7500)")
    conflict(both_orders(path), "stray_sample", "seats[seat=1].equity_sample")
    alter(path, "DELETE FROM equity_samples WHERE seq = 9", "INSERT INTO equity_samples VALUES ('P1', 'x', 7500)")
    conflict(both_orders(path), "stray_sample", "seats[seat=1].equity_sample")


def test_a_player_not_in_the_hand_with_such_a_sample_changes_nothing(path):
    alter(path, SAMPLE.format("P9", 7500), "INSERT INTO postings VALUES ('P9', 2, 0, 'MTT_POOL', 'BANK', 1)")
    assert both_orders(path) == PrizeAudit(False, "not_booked", "not_booked")
    book(path, GOOD[0])
    assert both_orders(path) == PrizeAudit(False, "partly_booked", "partly_booked", "busts[seat=5]", (), (2,))
    book(path, GOOD[1])
    assert both_orders(path) == PrizeAudit(True, "complete", "ok", "", PAID, (2, 5))


SEED_OFF = "UPDATE balances SET cents = -9999 WHERE trajectory_id = 'P5' AND account = 'SEED'"


def test_the_fourth_account_a_cent_out_is_not_complete(path):
    book(path, *GOOD)
    alter(path, SEED_OFF)  # -9999 + 7951 + 1799 + 250 = 1: the account no longer balances
    conflict(both_orders(path), "balance_mismatch", "busts[seat=5].seed_balance")


def test_the_fourth_account_a_cent_out_is_not_part_either(path):
    book(path, GOOD[1])
    alter(path, SEED_OFF)
    conflict(both_orders(path), "balance_mismatch", "busts[seat=5].seed_balance")


@pytest.mark.parametrize("sql, code, field", [
    ("INSERT INTO postings VALUES ('P5', 2, 'x', 'MTT_POOL', 'BANK', 1)", "posting_mismatch", "postings"),
    ("UPDATE balances SET account = X'53' WHERE trajectory_id = 'P5' AND account = 'SEED'",
     "balance_mismatch", "balances"),
    ("UPDATE postings SET line_no = 'x' WHERE trajectory_id = 'P5' AND seq = 2", "posting_mismatch", "postings"),
    ("UPDATE postings SET amount_cents = 'x' WHERE trajectory_id = 'P5' AND seq = 1 AND payee = 'MTT_FEE'",
     "posting_mismatch", "postings"),
    ("UPDATE postings SET payer = X'53' WHERE trajectory_id = 'P5' AND seq = 0", "posting_mismatch", "postings"),
    ("UPDATE balances SET account = 7 WHERE trajectory_id = 'P5' AND account = 'SEED'",
     "balance_mismatch", "balances"),
    ("UPDATE events SET seq = 'x' WHERE trajectory_id = 'P5' AND seq = 0", "seq_mismatch", "last_seq"),
    ("UPDATE events SET type = X'53' WHERE trajectory_id = 'P5' AND seq = 1", "entry_mismatch", "entry"),
])
def test_values_of_mixed_kinds_are_a_conflict_not_a_crash(path, sql, code, field):
    book(path, *GOOD)
    db = sqlite3.connect(path)  # the columns' CHECK and key rules are those of the file as it is
    db.execute("PRAGMA foreign_keys = OFF")
    db.execute("PRAGMA ignore_check_constraints = ON")
    db.execute(sql)
    db.commit()
    db.close()
    conflict(both_orders(path), code, f"busts[seat=5].{field}")


def test_a_legitimately_negative_pool_and_the_second_tournament_still_pass(path, tmp_path):
    from .test_mtt_prize_batch import K, pool_edge
    from .test_mtt_table_check import second

    second(path)
    from database.mtt_ledger import prize_event

    events = [GOOD[0], prize_event("P5", 4, 2, 4, 451, 3451)]
    bindings = bound(TIE, s5={"unit_index": 2, "next_seq": 4, "bank_cents": 3000})
    assert audit(path, events=events, bindings=bindings).state == "not_booked"
    book(path, *events)
    found = audit(path, events=events, bindings=bindings)
    assert found.state == "complete" and found.prizes[1] == CheckedPrize(5, "P5", 4, 5, 451, 3451)
    ledger = MttLedger(path)
    assert (ledger.balances("P5")["MTT_POOL"], ledger.balances("P5")["MTT_FEE"]) == (4049, 500)
    ledger.close()

    file, how = pool_edge(tmp_path, 0)
    book(file, *how["events"])
    found = audit(file, **how)
    assert found.state == "complete" and found.booked == (2, 5)
    ledger = MttLedger(file)
    assert ledger.balances("A")["MTT_POOL"] == -K
    ledger.close()


# ------------------------- second review: stray rows after a prize that is booked

AFTER = "INSERT INTO equity_samples VALUES ('P5', 3, 0)"  # passes the file's own key and CHECK rules


def integrity(file):
    db = sqlite3.connect(file)
    try:
        return db.execute("PRAGMA integrity_check").fetchall(), db.execute("PRAGMA foreign_key_check").fetchall()
    finally:
        db.close()


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
def test_a_sample_at_the_next_number_stops_the_batch_before_it_starts(path, journal):
    alter(path, f"PRAGMA journal_mode = {journal}")
    alter(path, AFTER)
    assert integrity(path) == ([("ok",)], [])
    conflict(both_orders(path), "stray_sample", "seats[seat=5].equity_sample")
    content = dump(path)
    ledger = MttLedger(path)
    ledger._db = proxy = Dying(ledger._db, "COMMIT", "after")
    found = book_prizes(5, BUTTON, TIE, PRIZES, bound(TIE), GOOD, ledger)
    assert (found.ok, found.code, found.path, found.booked) == (False, "stray_sample",
                                                                "seats[seat=5].equity_sample", 0)
    assert proxy.hit == 0  # the commit was never reached
    ledger._db = proxy.real
    ledger.close()
    assert dump(path) == content
    conflict(both_orders(path), "stray_sample", "seats[seat=5].equity_sample")


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("mode", ["before", "after"])
def test_a_sample_that_appears_after_a_lost_answer_is_a_conflict_either_way(path, mode, journal):
    alter(path, f"PRAGMA journal_mode = {journal}")
    ledger = MttLedger(path)  # clean books: the batch really reaches its commit and loses the answer there
    ledger._db = Dying(ledger._db, "COMMIT", mode)
    found = book_prizes(5, BUTTON, TIE, PRIZES, bound(TIE), GOOD, ledger)
    assert (found.code, found.path, found.booked, found.prizes) == ("batch_unconfirmed", "ledger.commit", None, ())
    assert both_orders(path).state == ("complete" if mode == "after" else "not_booked")
    alter(path, AFTER)  # then the stray sample, in the reopened copy
    place = "busts[seat=5]" if mode == "after" else "seats[seat=5]"
    conflict(both_orders(path), "stray_sample", f"{place}.equity_sample")  # not complete, no prizes


def test_the_drawdown_that_such_a_sample_would_give(path):
    from fractions import Fraction

    book(path, *GOOD)
    ledger = MttLedger(path)
    assert ledger.summary("P5").max_drawdown == Fraction(10000 - 7951, 10000)
    ledger.close()
    assert audit(path).state == "complete"
    alter(path, AFTER)
    ledger = MttLedger(path)
    assert ledger.summary("P5").max_drawdown == 1
    ledger.close()
    conflict(both_orders(path), "stray_sample", "busts[seat=5].equity_sample")


def test_only_seat_five_booked_with_a_sample_after_it_is_not_part(path):
    book(path, GOOD[1])
    alter(path, AFTER)
    conflict(both_orders(path), "stray_sample", "busts[seat=5].equity_sample")  # no seats listed


def test_a_prize_of_zero_booked_with_a_sample_after_it(path):
    book(path, *SIX)
    alter(path, "INSERT INTO equity_samples VALUES ('P5', 3, 7500)")
    conflict(both_orders(path, events=SIX, seats=MIXED, remaining=6), "stray_sample", "busts[seat=5].equity_sample")


def test_a_posting_after_the_prize_that_adds_up_to_nothing(path):
    book(path, *GOOD)
    alter(path, "INSERT INTO postings VALUES ('P5', 3, 0, 'MTT_POOL', 'MTT_POOL', 1)")  # foreign keys off to write it
    assert integrity(path)[1] != []  # the file's own foreign-key check does see this one
    conflict(both_orders(path), "stray_posting", "busts[seat=5].postings")


@pytest.mark.parametrize("sql, code, field", [
    ("INSERT INTO equity_samples VALUES ('P5', 'x', 0)", "stray_sample", "equity_sample"),
    ("INSERT INTO equity_samples VALUES ('P5', 99, 7951)", "stray_sample", "equity_sample"),
    ("INSERT INTO postings VALUES ('P5', 'x', 0, 'MTT_POOL', 'MTT_POOL', 1)", "stray_posting", "postings"),
])
def test_later_or_unnumbered_rows_after_a_booked_prize(path, sql, code, field):
    book(path, *GOOD)
    alter(path, sql)
    conflict(both_orders(path), code, f"busts[seat=5].{field}")


def test_after_a_booked_prize_the_other_seats_are_judged_as_before(path):
    book(path, *GOOD)
    alter(path, "INSERT INTO equity_samples VALUES ('P3', 3, 0)")
    conflict(both_orders(path), "stray_sample", "seats[seat=3].equity_sample")
    alter(path, "DELETE FROM equity_samples WHERE trajectory_id = 'P3' AND seq = 3",
          "INSERT INTO equity_samples VALUES ('P9', 3, 0)", "INSERT INTO equity_samples VALUES ('P9', 2, 0)")
    assert both_orders(path) == PrizeAudit(True, "complete", "ok", "", PAID, (2, 5))  # a player not in the hand
