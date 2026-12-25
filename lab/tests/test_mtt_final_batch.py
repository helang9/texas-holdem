"""D02-03J: the last hand's prizes, the winner's included, booked in one transaction.

Cases from Issue #1, comment 8061220963, on the synthetic table of comment
7927358466. Ten accounts P0..P9 paid 2250 + 250 from 10000: bankroll 7500,
pool 2250, fee 250, next sequence number 2. Virtual whole cents; expected
figures are written out by hand.
"""

import copy
import sqlite3
from pathlib import Path

import pytest

from database.mtt_final_batch import FinalBatch, book_final
from database.mtt_final_table import check_final_table
from database.mtt_ledger import MttLedger, entry_event, open_event, prize_event
from database.mtt_prize_check import CheckedPrize, SeatBinding

from .test_mtt_final_hand import (
    PRIZES,
    THREE,
    THREE_EVENTS,
    THREE_PASSED,
    TWO,
    TWO_EVENTS,
    TWO_PASSED,
)
from .test_mtt_prize_batch import WRITES, Dying, books, direct
from .test_mtt_prize_check import bound, prize
from .test_mtt_table_check import ACCEPTED, dump, force
from .test_mtt_table_check import path as path  # noqa: PLC0414 - the fixture: ten accounts entered

TWO_OK = FinalBatch(True, "ok", "", TWO_PASSED, 17500, 2)
THREE_OK = FinalBatch(True, "ok", "", THREE_PASSED, 21599, 3)
ENTERED = (7500, 2250, 250, 0, 1, 2)  # bankroll, pool, fee, settled, awaiting settlement, events


class Run:
    """The file freshly opened; statements, calls of the ledger's rules and of `submit` recorded."""

    def __init__(self, file):
        self.ledger, self.statements, self.decided, self.submits = MttLedger(file), [], [], []
        honest, submit = self.ledger._decide, self.ledger.submit
        self.ledger._decide = lambda event: (self.decided.append(event.trajectory_id), honest(event))[1]
        self.ledger.submit = lambda event: (self.submits.append(event), submit(event))[1]
        self.ledger._db.set_trace_callback(self.statements.append)

    def book(self, seats=TWO, events=TWO_EVENTS, bindings=None, button=3, prizes=PRIZES, remaining=None):
        bindings = bound(seats) if bindings is None else bindings
        kept = copy.deepcopy((seats, events, bindings))
        found = book_final(len(seats) if remaining is None else remaining, button, seats, prizes, bindings, events,
                           self.ledger)
        assert (seats, events, bindings) == kept and self.submits == []  # never through submit
        return found

    def writes(self):
        return [s for s in self.statements if s.split()[0].upper() in WRITES]

    def commits(self):
        return [s for s in self.statements if s.split()[0].upper() == "COMMIT"]

    def close(self):
        self.ledger._db.set_trace_callback(None)
        self.ledger.close()


def once(file, **how):
    run = Run(file)
    try:
        found = run.book(**how)
        assert not run.ledger._db.in_transaction
        return found, run
    finally:
        run.close()


def stopped(file, code, place, sql=True, **how):
    """Refused with nothing put to the ledger's rules; the file is exactly as it was. Both input orders."""
    before, content = Path(file).read_bytes(), dump(file)
    seats, events = how.get("seats", TWO), how.get("events", TWO_EVENTS)
    bindings = how.get("bindings") or bound(seats)
    for flip in (False, True):
        given = {**how, "events": events[::-1], "bindings": bindings[::-1]} if flip else {**how, "bindings": bindings}
        found, run = once(file, **given)
        assert found == FinalBatch(False, code, place, (), None, 0)
        assert run.decided == [] and run.writes() == [] and run.commits() == []
        assert bool(run.statements) is sql
    assert Path(file).read_bytes() == before and dump(file) == content


def next_seqs(file, *owners):
    db = sqlite3.connect(file)
    try:
        return [db.execute("SELECT next_seq FROM trajectories WHERE trajectory_id = ?", (o,)).fetchone()[0]
                for o in owners]
    finally:
        db.close()


def count(file, table, where="1"):
    db = sqlite3.connect(file)
    try:
        return db.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}").fetchone()[0]
    finally:
        db.close()


# -------------------------------------------------------------- acceptance


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
def test_heads_up_both_prizes_in_one_commit(path, journal):
    force(path, f"PRAGMA journal_mode = {journal}")
    expected = direct(path, TWO_EVENTS)  # the same events through the ledger one by one, on a copy
    found, run = once(path)
    assert found == TWO_OK and run.decided == ["P3", "P5"] and len(run.commits()) == 1
    assert run.statements[0].startswith("BEGIN IMMEDIATE")
    assert books(path, "P3", "P5") == [(18500, -8750, 250, 1, None, 3), (14000, -4250, 250, 1, None, 3)]
    assert next_seqs(path, "P3", "P5") == [3, 3]
    assert dump(path) == expected  # reopened: the six tables are those of the single bookings
    assert books(path, "P2", "P9") == [ENTERED, ENTERED]  # nobody else touched


def test_three_left_winner_first_then_the_two_who_share_second(path):
    expected = direct(path, THREE_EVENTS)
    found, run = once(path, seats=THREE, events=THREE_EVENTS)
    assert found == THREE_OK and run.decided == ["P3", "P2", "P5"] and len(run.commits()) == 1
    assert books(path, "P3", "P2", "P5") == [(18500, -8750, 250, 1, None, 3), (12799, -3049, 250, 1, None, 3),
                                             (12800, -3050, 250, 1, None, 3)]
    assert next_seqs(path, "P3", "P2", "P5") == [3, 3, 3]
    db = sqlite3.connect(path)
    assert db.execute("SELECT trajectory_id, place FROM events WHERE type = 'PRIZE' ORDER BY 1").fetchall() == [
        ("P2", 2), ("P3", 1), ("P5", 2)]  # both of the pair are booked as second
    db.close()
    assert dump(path) == expected


def test_any_order_of_events_and_bindings_gives_the_same_books(path, tmp_path):
    import itertools

    wanted = None
    for i, (events, bindings) in enumerate(itertools.product(itertools.permutations(THREE_EVENTS),
                                                             itertools.permutations(bound(THREE)))):
        file = str(tmp_path / f"copy{i}.db")
        Path(file).write_bytes(Path(path).read_bytes())
        found, run = once(file, seats=THREE, events=list(events), bindings=list(bindings))
        assert found == THREE_OK and run.decided == ["P3", "P2", "P5"]
        wanted = wanted or dump(file)
        assert dump(file) == wanted


def test_a_table_with_the_first_prize_only(path):
    events = [prize(3, 1, 11000), prize(5, 2, 0)]
    had = {table: count(path, table) for table in ("events", "postings", "equity_samples")}
    found, run = once(path, events=events, prizes=(11000,))
    assert found == FinalBatch(True, "ok", "", (CheckedPrize(3, "P3", 1, 1, 11000, 18500),
                                               CheckedPrize(5, "P5", 2, 2, 0, 7500)), 11000, 2)
    assert len(run.commits()) == 1
    assert count(path, "events", "type = 'PRIZE'") == 2  # two prize events,
    assert {table: count(path, table) - had[table] for table in had} == {
        "events": 2, "postings": 1, "equity_samples": 2}  # one posting, two samples
    assert books(path, "P3", "P5") == [(18500, -8750, 250, 1, None, 3), (7500, 2250, 250, 1, None, 3)]


def test_a_player_in_a_later_tournament_of_its_own(path):
    from .test_mtt_table_check import second

    second(path)
    bindings = bound(TWO, s5={"unit_index": 2, "next_seq": 4, "bank_cents": 3000})
    events = [TWO_EVENTS[0], prize_event("P5", 4, 2, 2, 6500, 9500)]
    found, _ = once(path, events=events, bindings=bindings)
    assert found.ok and found.prizes[1] == CheckedPrize(5, "P5", 2, 2, 6500, 9500)
    assert books(path, "P5") == [(9500, -2000, 500, 2, None, 5)]  # 3000 + 6500; two entries of 2250 less 6500


def others():
    """Places 3 to 10 of the ten, paid one by one earlier in the tournament: 4099 + 501 + 400 = 5000."""
    seats = (2, 0, 1, 4, 6, 7, 8, 9)
    return [prize(seat, place, PRIZES[place - 1] if place <= 5 else 0) for place, seat in enumerate(seats, start=3)]


def pool(file):
    db = sqlite3.connect(file)
    try:
        return db.execute("SELECT SUM(cents) FROM balances WHERE account = 'MTT_POOL'").fetchone()[0]
    finally:
        db.close()


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
def test_the_whole_field_one_by_one_stops_half_way_in_one_batch_does_not(path, tmp_path, journal):
    force(path, f"PRAGMA journal_mode = {journal}")
    ledger = MttLedger(path)
    for event in others():
        assert ledger.submit(event) == ACCEPTED
    assert check_final_table(2, 3, TWO, PRIZES, bound(TWO), TWO_EVENTS, ledger).ok
    ledger.close()
    assert pool(path) == 22500 - 5000 == 17500
    single = str(tmp_path / "single.db")
    Path(single).write_bytes(Path(path).read_bytes())
    ledger = MttLedger(single)  # one by one, and stopped before the second
    assert ledger.submit(TWO_EVENTS[0]) == ACCEPTED
    ledger.close()
    assert books(single, "P3", "P5") == [(18500, -8750, 250, 1, None, 3), ENTERED] and pool(single) == 6500
    stopped(single, "prize_already_booked", "seats[seat=3].prize")  # and the batch does not complete it
    found, _ = once(path)
    assert found == TWO_OK and pool(path) == 0  # the whole field's pool is paid out


# ------------------------------------------------- refused before anything is read


def test_what_needs_no_books_sends_no_statement(path):
    stopped(path, "prize_missing", "winner[seat=3]", sql=False, events=TWO_EVENTS[1:])
    stopped(path, "players_elsewhere", "remaining", sql=False, remaining=3)
    stopped(path, "winner_short", "winner[seat=3].before", sql=False, seats=[(3, 1, 3), (5, 2, 0)])
    stopped(path, "several_left", "seats", sql=False, seats=[(3, 60000, 70000), (5, 40000, 30000)])


def test_the_callers_transaction_is_not_used_and_not_ended(path):
    run = Run(path)
    run.ledger._db.execute("BEGIN")
    run.statements.clear()
    assert run.book() == FinalBatch(False, "ledger_unverifiable", "ledger.transaction", (), None, 0)
    assert run.statements == [] and run.decided == [] and run.ledger._db.in_transaction
    run.ledger._db.execute("ROLLBACK")
    assert run.book() == TWO_OK
    run.close()


# ------------------------------------------------------ refused under the write lock


def test_a_stray_sample_that_appeared_after_the_check_passed(path):
    ledger = MttLedger(path)
    assert check_final_table(2, 3, TWO, PRIZES, bound(TWO), TWO_EVENTS, ledger).ok
    ledger.close()
    other = sqlite3.connect(path)
    other.execute("PRAGMA foreign_keys = ON")
    other.execute("INSERT INTO equity_samples VALUES ('P5', 3, 0)")
    other.commit()
    other.close()
    stopped(path, "stray_sample", "seats[seat=5].equity_sample")


def test_wrong_in_binding_and_event_alike_is_caught_from_the_books(path):
    bindings = bound(TWO, s5={"next_seq": 3})
    stopped(path, "seq_mismatch", "seats[seat=5].next_seq", bindings=bindings,
            events=[TWO_EVENTS[0], prize_event("P5", 3, 1, 2, 6500, 14000)])
    bindings = bound(TWO, s3={"bank_cents": 7501})
    stopped(path, "balance_mismatch", "seats[seat=3].entry_balance", bindings=bindings,
            events=[prize_event("P3", 2, 1, 1, 11000, 18501), TWO_EVENTS[1]])


def test_all_booked_is_not_booked_again(path):
    assert once(path)[0] == TWO_OK
    content = dump(path)
    stopped(path, "prize_already_booked", "seats[seat=3].prize")
    assert dump(path) == content and books(path, "P3", "P5") == [(18500, -8750, 250, 1, None, 3),
                                                                 (14000, -4250, 250, 1, None, 3)]


def test_an_interruption_after_the_first_seat_is_written(path):
    before, content = Path(path).read_bytes(), dump(path)
    run = Run(path)
    honest = run.ledger._decide

    def decide(event):
        if event.trajectory_id == "P5":
            raise RuntimeError("stopped before the runner-up")
        return honest(event)

    run.ledger._decide = decide
    assert run.book() == FinalBatch(False, "batch_not_booked", "busts[seat=5]", (), None, 0)
    assert run.decided == ["P3"] and run.writes() != [] and run.commits() == []  # the winner was written, then undone
    assert not run.ledger._db.in_transaction
    run.close()
    assert Path(path).read_bytes() == before and dump(path) == content
    assert once(path)[0] == TWO_OK  # afterwards the whole hand is booked, once


def test_an_error_between_the_last_write_and_the_commit(path):
    content = dump(path)
    run = Run(path)
    real = run.ledger._db

    class Failing:
        def execute(self, sql, *args):
            if sql.startswith("COMMIT"):
                raise sqlite3.OperationalError("disk I/O error: secret")
            return real.execute(sql, *args)

        executemany = real.executemany
        in_transaction = property(lambda self: real.in_transaction)

    run.ledger._db = Failing()
    found = run.book()
    assert found == FinalBatch(False, "ledger_unverifiable", "ledger", (), None, 0)  # seen to be rolled back
    run.ledger._db = real
    assert run.decided == ["P3", "P5"] and not real.in_transaction
    run.close()
    assert dump(path) == content and once(path)[0] == TWO_OK


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("mode, there", [("before", False), ("after", True)])
def test_a_connection_lost_at_the_commit_is_unconfirmed_either_way(path, mode, there, journal):
    force(path, f"PRAGMA journal_mode = {journal}")
    content, expected = dump(path), direct(path, TWO_EVENTS)
    ledger = MttLedger(path)
    ledger._db = proxy = Dying(ledger._db, "COMMIT", mode)
    found = book_final(2, 3, TWO, PRIZES, bound(TWO), TWO_EVENTS, ledger)
    assert found == FinalBatch(False, "batch_unconfirmed", "ledger.commit", (), None, None)
    assert proxy.hit == 1 and "secret" not in repr(found)  # not tried again
    assert dump(path) == (expected if there else content)  # reopened: none of it, or all of it
    if there:
        stopped(path, "prize_already_booked", "seats[seat=3].prize")  # sent again: nobody is paid twice
    else:
        assert once(path)[0] == TWO_OK
    assert dump(path) == expected


# ----------------------------------------------------------- the storage edge

M = 2**63 - 1


def edge(tmp_path, start):
    file = str(tmp_path / "edge.db")
    ledger = MttLedger(file)
    for seat, cents in ((3, 10000), (5, start)):
        assert ledger.submit(open_event(f"P{seat}", cents, (2500,), 1000)) == ACCEPTED
        assert ledger.submit(entry_event(f"P{seat}", 1, 1, 2250, 250, cents - 2500)) == ACCEPTED
    ledger.close()
    bindings = [SeatBinding(3, "P3", 1, 2, 7500), SeatBinding(5, "P5", 1, 2, start - 2500)]
    events = [TWO_EVENTS[0], prize_event("P5", 2, 1, 2, 6500, start - 2500 + 6500)]
    return file, {"bindings": bindings, "events": events}


def test_the_largest_balance_the_file_can_hold_is_booked(tmp_path):
    file, how = edge(tmp_path, M - 4000)
    found, _ = once(file, **how)
    assert found.ok and found.booked == 2 and found.prizes[1] == CheckedPrize(5, "P5", 2, 2, 6500, M)
    assert books(file, "P3", "P5") == [(18500, -8750, 250, 1, None, 3), (M, -4250, 250, 1, None, 3)]


def test_one_cent_more_is_refused_before_the_winner_is_written(tmp_path):
    file, how = edge(tmp_path, M - 3999)
    ledger = MttLedger(file)
    assert check_final_table(2, 3, TWO, PRIZES, how["bindings"], how["events"], ledger).ok  # the check cannot tell
    ledger.close()
    stopped(file, "amount_out_of_range", "busts[seat=5].bank_balance", **how)
    assert books(file, "P3") == [ENTERED]
    single = file + ".single"
    Path(single).write_bytes(Path(file).read_bytes())
    ledger = MttLedger(single)  # one by one: the winner is in, the runner-up raises
    assert ledger.submit(how["events"][0]) == ACCEPTED
    with pytest.raises(OverflowError):
        ledger.submit(how["events"][1])
    ledger.close()
    assert books(single, "P3")[0][0] == 18500
