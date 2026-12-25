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
from .test_mtt_prize_check import MIXED, TIE, bound, owner, prize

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
    assert run.statements[0] == "BEGIN" and run.statements[-1] == "ROLLBACK" and len(run.statements) == 8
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

    def __init__(self, db, table=None, action=None, column=None, verdict=sqlite3.SQLITE_DENY):
        self.db = db

        def decide(act, first, second, *_):
            if table and act == sqlite3.SQLITE_READ and first == table and column in (None, second):
                return verdict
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
    """Three tables are read, then the connection fails: nothing of what was read is given out."""
    run = Run(path)
    real = run.ledger._db

    class Failing:
        def __init__(self):
            self.count = 0

        def execute(self, sql, *args):
            if "balances" in sql:
                raise sqlite3.OperationalError("disk I/O error: secret")
            self.count += 1
            return real.execute(sql, *args)

        @property
        def in_transaction(self):
            return real.in_transaction

    run.ledger._db = failing = Failing()
    found = run.check()
    refused(found, "ledger_unverifiable", "ledger")
    assert failing.count == 5 and not real.in_transaction and "secret" not in repr(found)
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


# ------------------------- first review: columns not really read, shadowing tables

FAULT_ROW = ("INSERT INTO fault_audit (trajectory_id, kind, unit_index, type, seq, bound_seq, offending_hash,"
             " booked_hash) VALUES ('{}', 'key_conflict', 1, 'ENTRY', 1, -1, 'a', 'b')")


def alter(file, *statements):
    db = sqlite3.connect(file)
    db.execute("PRAGMA foreign_keys = OFF")
    for sql in statements:
        db.execute(sql)
    db.commit()
    db.close()


@pytest.mark.parametrize("seat", [3, 5])
def test_a_fault_record_whose_owner_cannot_be_read_is_not_no_fault(path, seat):
    alter(path, FAULT_ROW.format(owner(seat)))
    before, content = Path(path).read_bytes(), dump(path)
    run = Run(path)
    refused(run.check(), "trajectory_fault", f"seats[seat={seat}].fault")
    blind = Deny(run.ledger._db, "fault_audit", column="trajectory_id", verdict=sqlite3.SQLITE_IGNORE)
    for events in (GOOD, GOOD[::-1]):
        for bindings in (bound(TIE), bound(TIE)[::-1]):
            refused(run.check(events, bindings), "ledger_unverifiable", "ledger")
            assert not run.ledger._db.in_transaction
    blind.off()
    refused(run.check(), "trajectory_fault", f"seats[seat={seat}].fault")  # the same connection, sight restored
    assert run.writes() == []
    run.close()
    refused(once(path), "trajectory_fault", f"seats[seat={seat}].fault")  # reopened
    assert Path(path).read_bytes() == before and dump(path) == content


def test_a_fault_record_of_a_player_not_in_the_hand_does_not_stop_it(path):
    assert dump(path)["fault_audit"] == [] and once(path) == PASSED  # an empty fault table
    alter(path, FAULT_ROW.format("P8"))
    assert once(path) == PASSED
    alter(path, FAULT_ROW.format("P3"))
    refused(once(path), "trajectory_fault", "seats[seat=3].fault")


COLUMNS = [(table, column) for table, columns in (
    ("trajectories", ("trajectory_id", "status", "suspended", "fault", "next_seq", "settled", "unsettled_event")),
    ("fault_audit", ("trajectory_id",)),
    ("events", ("trajectory_id", "seq", "unit_index", "type", "bank_after_cents")),
    ("balances", ("trajectory_id", "account", "cents")),
) for column in columns]


@pytest.mark.parametrize("table, column", COLUMNS)
def test_any_column_that_is_not_really_read_makes_the_books_unverifiable(path, table, column):
    before = Path(path).read_bytes()
    run = Run(path)
    assert run.check() == PASSED  # statements prepared while everything could be read
    blind = Deny(run.ledger._db, table, column=column, verdict=sqlite3.SQLITE_IGNORE)
    refused(run.check(), "ledger_unverifiable", "ledger")
    assert not run.ledger._db.in_transaction and run.writes() == []
    blind.off()
    assert run.check() == PASSED
    run.close()
    assert once(path) == PASSED and Path(path).read_bytes() == before


def test_the_callers_own_authorizer_is_left_in_place(path):
    run = Run(path)
    seen = []

    def watch(*args):
        seen.append(args[:3])
        return sqlite3.SQLITE_OK

    run.ledger._db.set_authorizer(watch)
    assert run.check() == PASSED
    count = len(seen)
    assert count > 0 and run.check() == PASSED and len(seen) >= 2 * count - 2  # still called for every read
    run.close()


@pytest.mark.parametrize("table, change, code, field", [
    ("balances", "UPDATE main.balances SET cents = 7499 WHERE trajectory_id = 'P3' AND account = 'BANK'",
     "balance_mismatch", "bank_balance"),
    ("trajectories", "UPDATE main.trajectories SET next_seq = 6 WHERE trajectory_id = 'P3'",
     "seq_mismatch", "next_seq"),
    ("events", "UPDATE main.events SET bank_after_cents = 7499 WHERE trajectory_id = 'P3' AND seq = 1",
     "balance_mismatch", "entry_balance"),
    ("fault_audit", FAULT_ROW.format("P3").replace("INTO fault_audit", "INTO main.fault_audit"),
     "trajectory_fault", "fault"),
])
def test_a_temporary_table_of_the_same_name_does_not_hide_the_books(path, table, change, code, field):
    run = Run(path)
    db = run.ledger._db
    db.execute(f"CREATE TEMP TABLE {table} AS SELECT * FROM main.{table}")
    db.execute("PRAGMA foreign_keys = OFF")
    db.execute(change)
    shadow = db.execute(f"SELECT * FROM temp.{table} ORDER BY 1, 2, 3").fetchall()
    run.statements.clear()
    refused(run.check(), code, f"seats[seat=3].{field}")  # the connection with the shadow
    assert run.writes() == [] and not db.in_transaction
    assert db.execute(f"SELECT * FROM temp.{table} ORDER BY 1, 2, 3").fetchall() == shadow  # not touched
    run.close()
    refused(once(path), code, f"seats[seat=3].{field}")  # reopened: the same answer


def test_a_shadow_alone_changes_nothing(path):
    run = Run(path)
    for table in ("trajectories", "fault_audit", "events", "balances"):
        run.ledger._db.execute(f"CREATE TEMP TABLE {table} AS SELECT * FROM main.{table} WHERE 0")
    assert run.check() == PASSED  # empty shadows: the main tables are what is read
    run.close()


# ---------------------------------- D02-03G: the place of the next event must be empty


def force(file, *statements):
    """Write rows the ledger itself would not: keys and CHECK rules off, in the temporary file only."""
    db = sqlite3.connect(file)
    db.execute("PRAGMA foreign_keys = OFF")
    db.execute("PRAGMA ignore_check_constraints = ON")
    for statement in statements:
        db.execute(statement)
    db.commit()
    db.close()


def flipped(file, **how):
    """One check with events and bindings as given, one with both reversed: the two answers must be one."""
    seats, events = how.get("seats", TIE), how.get("events", GOOD)
    bindings = how.get("bindings") or bound(seats)
    first = once(file, **{**how, "bindings": bindings})
    assert once(file, **{**how, "events": events[::-1], "bindings": bindings[::-1]}) == first
    return first


NOBODY = [(1, 3000, 2900), (3, 5000, 5100), (4, 2000, 2000)]
SIX = [prize(0, 4, 451), prize(2, 4, 450), prize(5, 6, 0)]
NIL = "INSERT INTO postings VALUES ('P5', {}, 0, 'MTT_POOL', 'MTT_POOL', 1)"  # adds up to nothing


@pytest.mark.parametrize("seq", ["2", "3", "99", "'x'", "1.5", "X'02'"])
def test_a_sample_where_the_next_event_of_seat_five_will_go(path, seq):
    force(path, f"INSERT INTO equity_samples VALUES ('P5', {seq}, 0)")
    refused(flipped(path), "stray_sample", "seats[seat=5].equity_sample")


@pytest.mark.parametrize("seq", ["2", "3", "'x'", "1.5"])
def test_a_posting_where_the_next_event_of_seat_five_will_go(path, seq):
    force(path, NIL.format(seq))
    refused(flipped(path), "stray_posting", "seats[seat=5].postings")


def test_a_stray_sample_at_a_survivor(path):
    force(path, "INSERT INTO equity_samples VALUES ('P3', 2, 0)")
    refused(flipped(path), "stray_sample", "seats[seat=3].equity_sample")


def test_a_stray_sample_at_a_table_where_nobody_is_out(path):
    assert flipped(path, events=[], seats=NOBODY) == PrizeCheck(True, "ok", "", ())
    force(path, "INSERT INTO equity_samples VALUES ('P4', 2, 0)")
    refused(flipped(path, events=[], seats=NOBODY), "stray_sample", "seats[seat=4].equity_sample")


def test_a_stray_sample_at_the_seat_that_wins_nothing(path):
    assert [p.prize_cents for p in flipped(path, events=SIX, seats=MIXED, remaining=6).prizes] == [451, 450, 0]
    force(path, "INSERT INTO equity_samples VALUES ('P5', 3, 7500)")
    refused(flipped(path, events=SIX, seats=MIXED, remaining=6), "stray_sample", "seats[seat=5].equity_sample")


def test_several_things_wrong_at_one_seat(path):
    force(path, NIL.format(3))
    refused(flipped(path), "stray_posting", "seats[seat=5].postings")
    force(path, "INSERT INTO equity_samples VALUES ('P5', 3, 0)")
    refused(flipped(path), "stray_sample", "seats[seat=5].equity_sample")  # the sample before the posting
    force(path, "UPDATE balances SET cents = 7499 WHERE trajectory_id = 'P5' AND account = 'BANK'")
    refused(flipped(path), "balance_mismatch", "seats[seat=5].bank_balance")  # what D02-03C checks comes first


def test_several_seats_wrong(path):
    force(path, "INSERT INTO equity_samples VALUES ('P5', 2, 0)", NIL.format(2).replace("P5", "P2"))
    refused(flipped(path), "stray_posting", "seats[seat=2].postings")  # the lowest seat, whatever is wrong there
    force(path, "UPDATE trajectories SET suspended = 1 WHERE trajectory_id = 'P4'")
    refused(flipped(path), "stray_posting", "seats[seat=2].postings")
    force(path, "INSERT INTO equity_samples VALUES ('P1', 7, 0)")
    refused(flipped(path), "stray_sample", "seats[seat=1].equity_sample")


def test_such_rows_at_a_player_not_in_the_hand_do_not_stop_it(path):
    force(path, "INSERT INTO equity_samples VALUES ('P9', 2, 0)", "INSERT INTO equity_samples VALUES ('P9', 'x', 0)",
          NIL.format(3).replace("P5", "P9"))
    assert flipped(path) == PASSED


def test_the_second_tournament_has_a_lawful_sample_at_two(path):
    second(path)
    events = [GOOD[0], prize_event("P5", 4, 2, 4, 451, 3451)]
    bindings = at_five(unit_index=2, next_seq=4, bank_cents=3000)
    db = sqlite3.connect(path)
    assert db.execute("SELECT seq FROM equity_samples WHERE trajectory_id = 'P5' ORDER BY seq").fetchall() == [
        (0,), (2,)]  # opening, and the first tournament's prize of nothing: a lawful sample below the next number
    db.close()
    found = flipped(path, events=events, bindings=bindings)
    assert found.ok and found.prizes[1] == CheckedPrize(5, "P5", 4, 5, 451, 3451)
    force(path, "INSERT INTO equity_samples VALUES ('P5', 4, 0)")
    refused(flipped(path, events=events, bindings=bindings), "stray_sample", "seats[seat=5].equity_sample")


NEW_COLUMNS = [(table, column) for table in ("equity_samples", "postings") for column in ("trajectory_id", "seq")]


@pytest.mark.parametrize("verdict", [sqlite3.SQLITE_DENY, sqlite3.SQLITE_IGNORE])
@pytest.mark.parametrize("table, column", NEW_COLUMNS)
def test_the_new_columns_not_really_read_make_the_books_unverifiable(path, table, column, verdict):
    force(path, "INSERT INTO equity_samples VALUES ('P5', 3, 0)", NIL.format(3))
    before = Path(path).read_bytes()
    run = Run(path)
    refused(run.check(), "stray_sample", "seats[seat=5].equity_sample")  # prepared while all could be read
    blind = Deny(run.ledger._db, table, column=column, verdict=verdict)
    refused(run.check(), "ledger_unverifiable", "ledger")
    assert not run.ledger._db.in_transaction and run.writes() == []
    blind.off()
    refused(run.check(), "stray_sample", "seats[seat=5].equity_sample")  # the same connection: the true answer again
    run.close()
    assert Path(path).read_bytes() == before


@pytest.mark.parametrize("table", ["equity_samples", "postings"])
def test_a_shadow_of_the_new_tables_does_not_hide_or_invent_a_stray_row(path, table):
    row = "('P5', 3, 0)" if table == "equity_samples" else "('P5', 3, 0, 'MTT_POOL', 'MTT_POOL', 1)"
    code, field = ("stray_sample", "equity_sample") if table == "equity_samples" else ("stray_posting", "postings")
    run = Run(path)
    db = run.ledger._db
    db.execute(f"CREATE TEMP TABLE {table} AS SELECT * FROM main.{table}")
    db.execute(f"INSERT INTO temp.{table} VALUES {row}")  # only in the shadow: the books are clean
    assert run.check() == PASSED
    db.execute(f"DELETE FROM temp.{table} WHERE seq = 3")
    db.execute("PRAGMA foreign_keys = OFF")
    db.execute(f"INSERT INTO main.{table} VALUES {row}")  # only in the books: the shadow is clean
    shadow = db.execute(f"SELECT * FROM temp.{table} ORDER BY 1, 2, 3").fetchall()
    run.statements.clear()
    refused(run.check(), code, f"seats[seat=5].{field}")
    assert run.writes() == [] and not db.in_transaction
    assert db.execute(f"SELECT * FROM temp.{table} ORDER BY 1, 2, 3").fetchall() == shadow
    run.close()
    refused(once(path), code, f"seats[seat=5].{field}")


def test_a_row_committed_by_another_connection_after_the_first_read_is_seen_next_time(path):
    force(path, "PRAGMA journal_mode = WAL")
    run = Run(path)
    real = run.ledger._db

    class Between:
        """Before the samples are read, another connection commits a stray sample."""

        done = False

        def execute(self, sql, *args):
            if "equity_samples" in sql and not self.done:
                self.done = True
                other = sqlite3.connect(path)
                other.execute("PRAGMA foreign_keys = ON")
                other.execute("INSERT INTO equity_samples VALUES ('P5', 3, 0)")
                other.commit()
                other.close()
            return real.execute(sql, *args)

        @property
        def in_transaction(self):
            return real.in_transaction

    run.ledger._db = proxy = Between()
    assert run.check() == PASSED and proxy.done  # the snapshot taken at the first read is what is judged
    refused(run.check(), "stray_sample", "seats[seat=5].equity_sample")
    run.ledger._db = real
    assert run.writes() == [] and not real.in_transaction
    run.close()
    refused(once(path), "stray_sample", "seats[seat=5].equity_sample")


def test_invalid_input_and_a_callers_transaction_still_send_nothing(path):
    force(path, "INSERT INTO equity_samples VALUES ('P5', 3, 0)")
    run = Run(path)
    assert not run.check(remaining=1).ok and run.statements == []
    run.ledger._db.execute("BEGIN")
    run.statements.clear()
    refused(run.check(), "ledger_unverifiable", "ledger.transaction")
    assert run.statements == [] and run.ledger._db.in_transaction
    run.ledger._db.execute("ROLLBACK")
    run.close()
