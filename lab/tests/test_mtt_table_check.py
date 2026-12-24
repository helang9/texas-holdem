"""D02-03C: the whole table read from the ledger before a hand's prizes are booked.

Cases from Issue #1, comment 8041267965, on real temporary files. Ten
players opened with 10000 and paid 2500 (pool 2250, fee 250) for the first
tournament: 7500 left, next sequence number 2. N = 5, button at seat 3,
seats 2 and 5 go out level. Virtual whole cents, figures written by hand.
"""

import copy
import itertools
import sqlite3
from pathlib import Path

import pytest

from database.mtt_ledger import MttLedger, Result, entry_event, open_event, prize_event
from database.mtt_prize_check import CheckedPrize, PrizeCheck, SeatBinding
from database.mtt_table_check import check_table

from .test_mtt_busts import BUTTON, PRIZES
from .test_mtt_prize_check import TIE, bound, owner, prize

ACCEPTED = Result("accepted", "accepted")
TABLES = ("trajectories", "events", "postings", "balances", "equity_samples", "fault_audit")
GOOD = [prize(2, 4, 450), prize(5, 4, 451)]
PASSED = PrizeCheck(True, "ok", "", (CheckedPrize(2, "P2", 4, 5, 450, 7950), CheckedPrize(5, "P5", 4, 5, 451, 7951)))
WRITES = ("INSERT", "UPDATE", "DELETE", "REPLACE", "CREATE", "DROP", "ALTER", "PRAGMA", "COMMIT", "SAVEPOINT")


def dump(path):
    db = sqlite3.connect(path)
    try:
        return {name: db.execute(f"SELECT * FROM {name} ORDER BY 1, 2, 3").fetchall() for name in TABLES}
    finally:
        db.close()


@pytest.fixture
def path(tmp_path):
    """Ten accounts P0..P9, each entered in its first tournament; closed again."""
    file = str(tmp_path / "mtt.db")
    ledger = MttLedger(file)
    for seat in range(10):
        assert ledger.submit(open_event(owner(seat), 10000, (2500,), 1000)) == ACCEPTED
        assert ledger.submit(entry_event(owner(seat), 1, 1, 2250, 250, 7500)) == ACCEPTED
    ledger.close()
    return file


def second(file, seat=5):
    """Replace the account of `seat` by one in its second tournament: 8000, no prize in the first, 3000 left."""
    db = sqlite3.connect(file)
    db.execute("PRAGMA foreign_keys = OFF")
    for name in TABLES:
        db.execute(f"DELETE FROM {name} WHERE trajectory_id = ?", (owner(seat),))
    db.commit()
    db.close()
    ledger = MttLedger(file)
    for event in (open_event(owner(seat), 8000, (2500, 2500), 1000), entry_event(owner(seat), 1, 1, 2250, 250, 5500),
                  prize_event(owner(seat), 2, 1, 9, 0, 5500), entry_event(owner(seat), 3, 2, 2250, 250, 3000)):
        assert ledger.submit(event) == ACCEPTED
    ledger.close()


class Run:
    """The file freshly opened; every statement on the ledger's connection recorded."""

    def __init__(self, file):
        self.file, self.ledger, self.statements = file, MttLedger(file), []
        self.ledger._db.set_trace_callback(self.statements.append)

    def check(self, events=GOOD, bindings=None, button=BUTTON, remaining=5, seats=TIE):
        bindings = bound(TIE) if bindings is None else bindings
        kept = copy.deepcopy((events, bindings, seats))
        found = check_table(remaining, button, seats, PRIZES, bindings, events, self.ledger)
        assert (events, bindings, seats) == kept
        return found

    def writes(self):
        return [s for s in self.statements if s.split()[0].upper() in WRITES]

    def close(self):
        self.ledger._db.set_trace_callback(None)
        self.ledger.close()


def once(file, sql=None, **how):
    """Optionally alter the file, then one check on a fresh connection that must leave the file as it was."""
    if sql:
        db = sqlite3.connect(file)
        db.execute("PRAGMA foreign_keys = OFF")
        db.execute(sql)
        db.commit()
        db.close()
    before, content = Path(file).read_bytes(), dump(file)
    run = Run(file)
    try:
        found = run.check(**how)
        assert run.writes() == [] and not run.ledger._db.in_transaction
        assert all(s.split()[0] in ("BEGIN", "SELECT", "ROLLBACK") for s in run.statements)
    finally:
        run.close()
    assert Path(file).read_bytes() == before and dump(file) == content  # closed and reopened: six tables unchanged
    return found


def refused(found, code, place):
    assert found == PrizeCheck(False, code, place)
    assert found.prizes == ()


# -------------------------------------------------------------- acceptance


def test_the_correct_hand_passes_and_the_books_are_untouched(path):
    assert once(path) == PASSED
    ledger = MttLedger(path)
    assert [ledger.balances(owner(seat))["BANK"] for seat in (2, 5)] == [7500, 7500]  # proposed 7950 and 7951
    assert [ledger.summary(owner(seat)).unsettled_event for seat in (2, 5)] == [1, 1]
    ledger.close()


def test_one_read_transaction_for_the_whole_table(path):
    run = Run(path)
    assert run.check() == PASSED
    assert [s for s in run.statements if not s.startswith("SELECT")] == ["BEGIN", "ROLLBACK"]
    assert run.statements[0] == "BEGIN" and run.statements[-1] == "ROLLBACK" and len(run.statements) > 10
    run.close()


def at_five(**fields):
    return bound(TIE, s5=fields)


def test_sequence_number_wrong_in_binding_and_event_alike(path):
    # the pure check passes this; the ledger would book seat 2 and then refuse seat 5 as out_of_order
    events = [GOOD[0], prize_event("P5", 6, 1, 4, 451, 7951)]
    refused(once(path, events=events, bindings=at_five(next_seq=6)), "seq_mismatch", "seats[seat=5].next_seq")


def test_balance_wrong_by_a_cent_in_binding_and_event_alike(path):
    events = [GOOD[0], prize_event("P5", 2, 1, 4, 451, 7952)]
    refused(once(path, events=events, bindings=at_five(bank_cents=7501)),
            "balance_mismatch", "seats[seat=5].entry_balance")


def test_what_the_ledger_itself_does_with_those_two(path):
    """Why the table is read first: booked one by one, the first is accepted and the second refused."""
    for wrong, code in ((prize_event("P5", 6, 1, 4, 451, 7951), "out_of_order"),
                        (prize_event("P5", 2, 1, 4, 451, 7952), "balance_mismatch")):
        file = path + code
        Path(file).write_bytes(Path(path).read_bytes())
        ledger = MttLedger(file)
        assert ledger.submit(GOOD[0]) == ACCEPTED and ledger.submit(wrong) == Result("rejected", code)
        ledger.close()
        ledger = MttLedger(file)
        assert [ledger.balances(owner(seat))["BANK"] for seat in (2, 5)] == [7950, 7500]
        ledger.close()


def test_the_second_tournament(path):
    second(path)
    events = [GOOD[0], prize_event("P5", 4, 2, 4, 451, 3451)]
    bindings = at_five(unit_index=2, next_seq=4, bank_cents=3000)
    found = once(path, events=events, bindings=bindings)
    assert found.prizes == (CheckedPrize(2, "P2", 4, 5, 450, 7950), CheckedPrize(5, "P5", 4, 5, 451, 3451))
    six = [GOOD[0], prize_event("P5", 6, 2, 4, 451, 3451)]
    refused(once(path, events=six, bindings=at_five(unit_index=2, next_seq=6, bank_cents=3000)),
            "seq_mismatch", "seats[seat=5].next_seq")
    # bound as if still in its first tournament: the books say the second is the one awaiting settlement
    refused(once(path), "prize_already_booked", "seats[seat=5].prize")
    ledger = MttLedger(path)
    assert ledger.submit(events[1]) == ACCEPTED and ledger.balances("P5")["BANK"] == 3451  # what passed can be booked
    ledger.close()


# ---------------------------------------------------------------- refusals


def test_a_survivor_suspended_by_a_conflicting_resend(path):
    ledger = MttLedger(path)
    assert ledger.submit(entry_event("P3", 1, 1, 2400, 100, 7500)) == Result("fault", "key_conflict")
    ledger.close()
    refused(once(path), "trajectory_suspended", "seats[seat=3].suspended")  # seat 3 has no event in this hand


def test_a_missing_account(path):
    refused(once(path, bindings=bound(TIE, s4={"trajectory_id": "nobody"})),
            "trajectory_missing", "seats[seat=4].trajectory")
    refused(once(path, bindings=bound(TIE, s4={"trajectory_id": "\ud800"})),
            "trajectory_missing", "seats[seat=4].trajectory")


def test_already_paid(path):
    ledger = MttLedger(path)
    assert ledger.submit(GOOD[1]) == ACCEPTED
    ledger.close()
    refused(once(path), "prize_already_booked", "seats[seat=5].prize")
    # even with a binding moved on to match the books after the prize
    refused(once(path, events=[GOOD[0], prize_event("P5", 3, 1, 4, 451, 8402)],
                 bindings=at_five(next_seq=3, bank_cents=7951)), "prize_already_booked", "seats[seat=5].prize")


@pytest.mark.parametrize("sql, code, field", [
    ("UPDATE events SET bank_after_cents = 7501 WHERE trajectory_id = 'P5' AND seq = 1",
     "balance_mismatch", "entry_balance"),
    ("UPDATE trajectories SET next_seq = 3 WHERE trajectory_id = 'P5'", "seq_mismatch", "next_seq"),
    ("UPDATE balances SET cents = 7499 WHERE trajectory_id = 'P5' AND account = 'BANK'",
     "balance_mismatch", "bank_balance"),
    ("DELETE FROM balances WHERE trajectory_id = 'P5' AND account = 'BANK'", "balance_mismatch", "bank_balance"),
    ("UPDATE balances SET cents = 7500.5 WHERE trajectory_id = 'P5' AND account = 'BANK'",
     "balance_mismatch", "bank_balance"),
    ("UPDATE events SET seq = 7 WHERE trajectory_id = 'P5' AND seq = 1", "seq_mismatch", "last_seq"),
    ("UPDATE events SET type = 'STOP' WHERE trajectory_id = 'P5' AND seq = 1", "last_event_not_entry", "last_event"),
    ("UPDATE events SET unit_index = 2 WHERE trajectory_id = 'P5' AND seq = 1", "last_event_not_entry", "last_event"),
    ("DELETE FROM events WHERE trajectory_id = 'P5'", "last_event_not_entry", "last_event"),
    ("UPDATE trajectories SET unsettled_event = NULL WHERE trajectory_id = 'P5'", "unit_mismatch", "unsettled_event"),
    ("UPDATE trajectories SET unsettled_event = 2 WHERE trajectory_id = 'P5'", "unit_mismatch", "unsettled_event"),
    ("UPDATE trajectories SET settled = 1 WHERE trajectory_id = 'P5'", "settled_mismatch", "settled"),
    ("UPDATE trajectories SET status = 'stopped' WHERE trajectory_id = 'P5'", "trajectory_not_open", "status"),
    ("UPDATE trajectories SET status = 'completed' WHERE trajectory_id = 'P5'", "trajectory_not_open", "status"),
    ("UPDATE trajectories SET suspended = 1 WHERE trajectory_id = 'P5'", "trajectory_suspended", "suspended"),
    ("UPDATE trajectories SET fault = 1 WHERE trajectory_id = 'P5'", "trajectory_fault", "fault"),
    (("INSERT INTO fault_audit (trajectory_id, kind, unit_index, type, seq, bound_seq, offending_hash, booked_hash)"
      " VALUES ('P5', 'key_conflict', 1, 'ENTRY', 1, -1, 'a', 'b')"), "trajectory_fault", "fault"),
    ("DELETE FROM trajectories WHERE trajectory_id = 'P5'", "trajectory_missing", "trajectory"),
])
def test_one_thing_in_the_books_that_is_not_as_bound(path, sql, code, field):
    refused(once(path, sql), code, f"seats[seat=5].{field}")
    # the same thing at a survivor's account stops the hand as well
    other = path + ".survivor"
    Path(other).write_bytes(Path(path).read_bytes())
    refused(once(other, sql.replace("'P5'", "'P1'")), code, f"seats[seat=1].{field}")


def test_the_lowest_seat_and_the_first_field_in_any_order(path):
    db = sqlite3.connect(path)
    db.execute("UPDATE trajectories SET next_seq = 3, settled = 1 WHERE trajectory_id = 'P4'")
    db.execute("UPDATE balances SET cents = 1 WHERE trajectory_id = 'P2' AND account = 'BANK'")
    db.execute("UPDATE trajectories SET next_seq = 9 WHERE trajectory_id = 'P2'")
    db.commit()
    db.close()
    run = Run(path)
    for events in itertools.permutations(GOOD):
        for bindings in itertools.permutations(bound(TIE)):
            refused(run.check(list(events), list(bindings)), "seq_mismatch", "seats[seat=2].next_seq")
    run.close()
    db = sqlite3.connect(path)
    db.execute("UPDATE trajectories SET next_seq = 2 WHERE trajectory_id = 'P2'")
    db.execute("UPDATE balances SET cents = 7500 WHERE trajectory_id = 'P2' AND account = 'BANK'")
    db.commit()
    db.close()
    refused(once(path), "settled_mismatch", "seats[seat=4].settled")


def test_the_order_of_events_and_bindings_does_not_change_a_pass(path):
    run = Run(path)
    for events in itertools.permutations(GOOD):
        for bindings in itertools.permutations(bound(TIE)):
            assert run.check(list(events), list(bindings)) == PASSED
    assert run.writes() == []
    run.close()


# ------------------------------------------- the pure check first, transactions


@pytest.mark.parametrize("how, code, place", [
    ({"events": [prize(2, 4, 451), prize(5, 4, 450)]}, "wrong_posting", "busts[seat=2].postings[0].amount_cents"),
    ({"events": [prize(2, 4, 450), prize(5, 5, 451)]}, "wrong_place", "busts[seat=5].place"),
    ({"events": GOOD[:1]}, "prize_missing", "busts[seat=5]"),
    ({"bindings": bound(TIE)[1:]}, "binding_missing", "seats[seat=2]"),
    ({"remaining": 4}, "players_exceed_remaining", "remaining"),
    ({"button": True}, "bad_button", "button"),
])
def test_what_the_pure_check_refuses_never_reaches_the_ledger(path, how, code, place):
    run = Run(path)
    refused(run.check(**how), code, place)
    assert run.statements == []
    run.close()


def test_the_callers_transaction_is_not_read_in_and_not_ended(path):
    run = Run(path)
    db = run.ledger._db
    db.execute("CREATE TEMP TABLE caller (x)")
    db.execute("BEGIN")
    db.execute("INSERT INTO caller VALUES (1)")
    run.statements.clear()
    for _ in range(2):
        refused(run.check(), "ledger_unverifiable", "ledger.transaction")
    assert run.statements == [] and db.in_transaction
    assert db.execute("SELECT x FROM caller").fetchall() == [(1,)]
    db.execute("ROLLBACK")
    assert run.check() == PASSED
    run.close()


class Deny:
    """Refuse reads of one table (or the BEGIN) on a connection; `off()` restores them."""

    def __init__(self, db, table=None, action=None):
        self.db = db

        def decide(act, first, *_):
            if table and act == sqlite3.SQLITE_READ and first == table:
                return sqlite3.SQLITE_DENY
            if action and act == sqlite3.SQLITE_TRANSACTION and first == action:
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        db.set_authorizer(decide)

    def off(self):
        self.db.set_authorizer(None)


@pytest.mark.parametrize("table", ["trajectories", "fault_audit", "events", "balances"])
def test_a_read_that_fails_gives_no_figures_and_the_next_call_is_sound(path, table):
    before = Path(path).read_bytes()
    run = Run(path)
    deny = Deny(run.ledger._db, table=table)
    refused(run.check(), "ledger_unverifiable", "ledger")
    assert not run.ledger._db.in_transaction and run.writes() == []
    deny.off()
    assert run.check() == PASSED and run.writes() == []
    run.close()
    assert Path(path).read_bytes() == before


def test_a_transaction_that_cannot_begin(path):
    run = Run(path)
    deny = Deny(run.ledger._db, action="BEGIN")
    refused(run.check(), "ledger_unverifiable", "ledger")
    assert not run.ledger._db.in_transaction
    deny.off()
    assert run.check() == PASSED
    run.close()


def test_a_read_cut_short_part_of_the_way_through(path):
    """Seats 1 to 4 are read, then the connection fails: nothing of what was read is given out."""
    run = Run(path)
    real = run.ledger._db

    class Failing:
        def __init__(self):
            self.count = 0

        def execute(self, sql, *args):
            if "P5" in repr(args):
                raise sqlite3.OperationalError("disk I/O error: secret")
            self.count += 1
            return real.execute(sql, *args)

        @property
        def in_transaction(self):
            return real.in_transaction

    run.ledger._db = failing = Failing()
    found = run.check()
    refused(found, "ledger_unverifiable", "ledger")
    assert failing.count > 10 and not real.in_transaction and "secret" not in repr(found)
    run.ledger._db = real
    assert run.check() == PASSED
    run.close()


def test_another_connection_writing_meanwhile_does_not_block_or_get_blocked(path):
    run = Run(path)
    assert run.check() == PASSED  # the snapshot is given up at once: a writer can go on afterwards
    other = MttLedger(path)
    assert other.submit(GOOD[1]) == ACCEPTED
    other.close()
    refused(run.check(), "prize_already_booked", "seats[seat=5].prize")
    run.close()


def test_nobody_out_still_reads_every_seat(path):
    seats = [(1, 3000, 2900), (3, 5000, 5100), (4, 2000, 2000)]
    run = Run(path)
    found = check_table(5, BUTTON, seats, PRIZES, bound(seats), [], run.ledger)
    assert found == PrizeCheck(True, "ok", "", ())
    run.close()
    db = sqlite3.connect(path)
    db.execute("UPDATE trajectories SET suspended = 1 WHERE trajectory_id = 'P4'")
    db.commit()
    db.close()
    run = Run(path)
    refused(check_table(5, BUTTON, seats, PRIZES, bound(seats), [], run.ledger),
            "trajectory_suspended", "seats[seat=4].suspended")
    run.close()


def test_a_binding_too_large_for_the_database_is_a_mismatch_not_a_crash(path):
    big = 10**30
    events = [GOOD[0], prize_event("P5", big, big, 4, 451, big + 451)]
    refused(once(path, events=events, bindings=[*bound(TIE)[:1], *bound(TIE)[2:],
                                                 SeatBinding(5, "P5", big, big, big)]),
            "unit_mismatch", "seats[seat=5].unsettled_event")
