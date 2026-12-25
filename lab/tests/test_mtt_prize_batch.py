"""D02-03D: one hand's prizes booked all together or not at all.

Cases from Issue #1, comment 8044230920, on real temporary files that are
closed and reopened. Ten players opened with 10000 and paid 2500 (pool 2250,
fee 250): 7500 left, next sequence number 2. Virtual whole cents, figures
written by hand.
"""

import copy
import itertools
import sqlite3
from pathlib import Path

import pytest

from database.mtt_ledger import MttLedger, Result, entry_event, open_event, prize_event
from database.mtt_prize_batch import PrizeBatch, book_prizes
from database.mtt_prize_check import CheckedPrize, SeatBinding

from .test_mtt_busts import BUTTON, PRIZES
from .test_mtt_prize_check import MIXED, TIE, bound, owner, prize
from .test_mtt_table_check import ACCEPTED, FAULT_ROW, GOOD, Deny, alter, dump, second
from .test_mtt_table_check import path as path  # noqa: PLC0414 - the fixture: ten accounts entered

PAID = (CheckedPrize(2, "P2", 4, 5, 450, 7950), CheckedPrize(5, "P5", 4, 5, 451, 7951))
WRITES = ("INSERT", "UPDATE", "DELETE", "REPLACE", "CREATE", "DROP", "ALTER", "PRAGMA", "SAVEPOINT")


class Run:
    def __init__(self, file):
        self.file, self.ledger, self.statements = file, MttLedger(file), []
        self.submits = []
        honest = self.ledger.submit
        self.ledger.submit = lambda event: (self.submits.append(event), honest(event))[1]
        self.ledger._db.set_trace_callback(self.statements.append)

    def book(self, events=GOOD, bindings=None, button=BUTTON, remaining=5, seats=TIE, prizes=PRIZES):
        bindings = bound(seats) if bindings is None else bindings
        kept = copy.deepcopy((events, bindings, seats))
        found = book_prizes(remaining, button, seats, prizes, bindings, events, self.ledger)
        assert (events, bindings, seats) == kept and self.submits == []  # never through submit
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
        return found, run.writes(), run.commits()
    finally:
        run.close()


def untouched(file, **how):
    """One call that must leave the file exactly as it was; returns the answer."""
    before, content = Path(file).read_bytes(), dump(file)
    found, _, commits = once(file, **how)
    assert commits == [] and found.prizes == () and found.booked == 0 and not found.ok
    assert Path(file).read_bytes() == before and dump(file) == content
    return found


def refused(found, code, place):
    assert found == PrizeBatch(False, code, place, (), 0)


def books(file, *owners):
    ledger = MttLedger(file)
    try:
        return [(ledger.balances(t)["BANK"], ledger.balances(t)["MTT_POOL"], ledger.balances(t)["MTT_FEE"],
                 ledger.summary(t).settled_events, ledger.summary(t).unsettled_event, ledger.summary(t).event_count)
                for t in owners]
    finally:
        ledger.close()


def direct(file, events):
    """A copy of the file with the events booked one by one through the ledger itself."""
    copy_ = file + ".direct"
    Path(copy_).write_bytes(Path(file).read_bytes())
    ledger = MttLedger(copy_)
    for event in events:
        assert ledger.submit(event) == ACCEPTED
    ledger.close()
    return dump(copy_)


# -------------------------------------------------------------- acceptance


def test_two_level_players_are_paid_in_one_commit(path):
    expected = direct(path, GOOD)
    survivors = books(path, "P1", "P3", "P4", "P0")
    found, writes, commits = once(path)
    assert found == PrizeBatch(True, "ok", "", PAID, 2) and len(commits) == 1 and writes
    # bank, pool, fee, settled, awaiting, events
    assert books(path, "P2", "P5") == [(7950, 1800, 250, 1, None, 3), (7951, 1799, 250, 1, None, 3)]
    assert books(path, "P1", "P3", "P4", "P0") == survivors == [(7500, 2250, 250, 0, 1, 2)] * 4
    db = sqlite3.connect(path)
    assert db.execute("SELECT trajectory_id, next_seq, settled, unsettled_event FROM trajectories"
                      " WHERE trajectory_id IN ('P2', 'P5') ORDER BY 1").fetchall() == [("P2", 3, 1, None),
                                                                                         ("P5", 3, 1, None)]
    assert db.execute("SELECT trajectory_id, seq, place, bank_after_cents FROM events WHERE type = 'PRIZE'"
                      " ORDER BY 1").fetchall() == [("P2", 2, 4, 7950), ("P5", 2, 4, 7951)]
    db.close()
    assert dump(path) == expected  # exactly what the ledger writes when given them one by one


def test_any_order_of_events_and_bindings_gives_the_same_books(path, tmp_path):
    expected = direct(path, GOOD)
    original = Path(path).read_bytes()
    for i, (events, bindings) in enumerate(itertools.product(itertools.permutations(GOOD),
                                                             itertools.permutations(bound(TIE)))):
        if i % 7:
            continue  # every seventh of the 240 orders, on a fresh copy each
        file = str(tmp_path / f"copy{i}.db")
        Path(file).write_bytes(original)
        found, _, commits = once(file, events=list(events), bindings=list(bindings))
        assert found == PrizeBatch(True, "ok", "", PAID, 2) and len(commits) == 1
        assert dump(file) == expected


def test_the_mixed_hand_with_a_prize_of_zero(path):
    events = [prize(0, 4, 451), prize(2, 4, 450), prize(5, 6, 0)]
    before = dump(path)
    expected = direct(path, events)
    found, _, commits = once(path, events=events[::-1], seats=MIXED, remaining=6, bindings=bound(MIXED)[::-1])
    assert found.ok and found.booked == 3 and len(commits) == 1
    assert [(p.seat, p.prize_cents, p.bank_after_cents) for p in found.prizes] == [(0, 451, 7951), (2, 450, 7950),
                                                                                   (5, 0, 7500)]
    after = dump(path)
    assert after == expected
    added = {name: len(after[name]) - len(before[name]) for name in after}
    assert added == {"trajectories": 0, "events": 3, "postings": 2, "balances": 0, "equity_samples": 3,
                     "fault_audit": 0}
    assert books(path, "P0", "P2", "P5") == [(7951, 1799, 250, 1, None, 3), (7950, 1800, 250, 1, None, 3),
                                             (7500, 2250, 250, 1, None, 3)]
    assert books(path, "P1", "P3", "P4") == [(7500, 2250, 250, 0, 1, 2)] * 3


def test_nobody_out_is_checked_and_nothing_is_written(path):
    seats = [(1, 3000, 2900), (3, 5000, 5100), (4, 2000, 2000)]
    before = Path(path).read_bytes()
    found, writes, commits = once(path, events=[], seats=seats)
    assert found == PrizeBatch(True, "ok", "", (), 0) and writes == [] and commits == []
    assert Path(path).read_bytes() == before
    alter(path, "UPDATE trajectories SET suspended = 1 WHERE trajectory_id = 'P4'")
    refused(untouched(path, events=[], seats=seats), "trajectory_suspended", "seats[seat=4].suspended")


def test_the_second_tournament(path):
    second(path)
    events = [GOOD[0], prize_event("P5", 4, 2, 4, 451, 3451)]
    found, _, _ = once(path, events=events, bindings=bound(TIE, s5={"unit_index": 2, "next_seq": 4,
                                                                   "bank_cents": 3000}))
    assert found.ok and found.booked == 2
    assert books(path, "P5") == [(3451, 4049, 500, 2, None, 5)]


# ----------------------------------------------------- refused: nothing booked


@pytest.mark.parametrize("how, code, place", [
    ({"events": [prize(2, 4, 451), prize(5, 4, 450)]}, "wrong_posting", "busts[seat=2].postings[0].amount_cents"),
    ({"events": [prize(2, 4, 450), prize(5, 5, 451)]}, "wrong_place", "busts[seat=5].place"),
    ({"events": GOOD[:1]}, "prize_missing", "busts[seat=5]"),
    ({"remaining": 4}, "players_exceed_remaining", "remaining"),
])
def test_what_the_pure_check_refuses_never_reaches_the_ledger(path, how, code, place):
    run = Run(path)
    refused(run.book(**how), code, place)
    assert run.statements == []
    run.close()


def test_a_survivor_suspended_after_an_earlier_check_passed(path):
    from database.mtt_table_check import check_table

    ledger = MttLedger(path)
    assert check_table(5, BUTTON, TIE, PRIZES, bound(TIE), GOOD, ledger).ok
    assert ledger.submit(entry_event("P3", 1, 1, 2400, 100, 7500)) == Result("fault", "key_conflict")
    ledger.close()
    refused(untouched(path), "trajectory_suspended", "seats[seat=3].suspended")


def test_one_already_paid_is_not_completed_and_all_paid_is_not_repeated(path):
    ledger = MttLedger(path)
    assert ledger.submit(GOOD[0]) == ACCEPTED
    ledger.close()
    refused(untouched(path), "prize_already_booked", "seats[seat=2].prize")  # the other is not made up
    assert books(path, "P2", "P5") == [(7950, 1800, 250, 1, None, 3), (7500, 2250, 250, 0, 1, 2)]
    ledger = MttLedger(path)
    assert ledger.submit(GOOD[1]) == ACCEPTED
    ledger.close()
    refused(untouched(path), "prize_already_booked", "seats[seat=2].prize")


def test_sent_again_after_success_pays_nobody_twice(path):
    assert once(path)[0].ok
    refused(untouched(path), "prize_already_booked", "seats[seat=2].prize")
    ledger = MttLedger(path)  # and the ledger's own resend of one event is still a duplicate
    assert ledger.submit(GOOD[0]) == Result("duplicate_ignored", "duplicate_ignored")
    assert ledger.submit(prize(5, 4, 450)) == Result("fault", "key_conflict")
    ledger.close()


@pytest.mark.parametrize("sql, code, place", [
    ("UPDATE trajectories SET next_seq = 6 WHERE trajectory_id = 'P5'", "seq_mismatch", "seats[seat=5].next_seq"),
    ("UPDATE balances SET cents = 7499 WHERE trajectory_id = 'P1' AND account = 'BANK'",
     "balance_mismatch", "seats[seat=1].bank_balance"),
    (FAULT_ROW.format("P4"), "trajectory_fault", "seats[seat=4].fault"),
    ("DELETE FROM trajectories WHERE trajectory_id = 'P3'", "trajectory_missing", "seats[seat=3].trajectory"),
])
def test_books_that_are_not_as_bound(path, sql, code, place):
    alter(path, sql)
    refused(untouched(path), code, place)


def test_the_callers_transaction_is_not_used_and_not_ended(path):
    run = Run(path)
    db = run.ledger._db
    db.execute("CREATE TEMP TABLE caller (x)")
    db.execute("BEGIN")
    db.execute("INSERT INTO caller VALUES (1)")
    run.statements.clear()
    refused(run.book(), "ledger_unverifiable", "ledger.transaction")
    assert run.statements == [] and db.in_transaction and db.execute("SELECT x FROM caller").fetchall() == [(1,)]
    db.execute("ROLLBACK")
    assert run.book().ok
    run.close()


def test_the_ledger_refusing_the_second_event_takes_the_first_back(path):
    """What only the ledger's own rules catch: seat 5's prize would overdraw nothing but is refused by a rule."""
    run = Run(path)
    honest = run.ledger._decide
    calls = []

    def decide(event):
        calls.append(event.trajectory_id)
        return honest(event) if len(calls) == 1 else Result("rejected", "suspended")

    run.ledger._decide = decide
    refused(run.book(), "booking_refused", "busts[seat=5].suspended")
    assert calls == ["P2", "P5"] and run.commits() == [] and not run.ledger._db.in_transaction
    run.close()
    assert books(path, "P2", "P5") == [(7500, 2250, 250, 0, 1, 2)] * 2


# ------------------------------------------------- interruptions and recovery


class Crash(Exception):
    pass


def test_an_exception_after_the_first_seat_is_written(path):
    before, content = Path(path).read_bytes(), dump(path)
    run = Run(path)
    honest = run.ledger._decide
    seen = []

    def decide(event):
        if seen:
            assert run.ledger._db.execute("SELECT cents FROM balances WHERE trajectory_id = 'P2'"
                                          " AND account = 'BANK'").fetchone() == (7950,)  # written, not committed
            raise Crash
        seen.append(event)
        return honest(event)

    run.ledger._decide = decide
    refused(run.book(), "batch_not_booked", "busts[seat=5]")
    assert not run.ledger._db.in_transaction and run.commits() == []
    run.close()
    assert Path(path).read_bytes() == before and dump(path) == content
    found, _, commits = once(path)  # after recovery the whole hand is booked, once
    assert found == PrizeBatch(True, "ok", "", PAID, 2) and len(commits) == 1


class Proxy:
    """The ledger's connection with one statement interfered with."""

    def __init__(self, real, word, mode):
        self.real, self.word, self.mode, self.hit = real, word, mode, 0

    def execute(self, sql, *args):
        if sql.split()[0] == self.word and not self.hit:
            self.hit += 1
            if self.mode == "before":
                raise sqlite3.OperationalError("disk I/O error: secret")
            if self.mode == "after":
                self.real.execute(sql, *args)
                raise sqlite3.OperationalError("connection lost: secret")
            if self.mode == "crash":
                raise Crash
        return self.real.execute(sql, *args)

    def executemany(self, sql, rows):
        return self.real.executemany(sql, rows)

    @property
    def in_transaction(self):
        return self.real.in_transaction


def test_an_error_at_the_commit_before_it_happens(path):
    before, content = Path(path).read_bytes(), dump(path)
    run = Run(path)
    real = run.ledger._db
    run.ledger._db = Proxy(real, "COMMIT", "before")
    found = run.book()
    refused(found, "ledger_unverifiable", "ledger")
    assert not real.in_transaction and "secret" not in repr(found)
    run.ledger._db = real
    run.close()
    assert Path(path).read_bytes() == before and dump(path) == content
    assert once(path)[0] == PrizeBatch(True, "ok", "", PAID, 2)


def test_an_exception_that_is_not_the_databases_just_before_the_commit(path):
    before, content = Path(path).read_bytes(), dump(path)
    run = Run(path)
    real = run.ledger._db
    run.ledger._db = Proxy(real, "COMMIT", "crash")
    with pytest.raises(Crash):
        run.book()
    assert not real.in_transaction  # rolled back before the exception went on
    run.ledger._db = real
    run.close()
    assert Path(path).read_bytes() == before and dump(path) == content
    assert once(path)[0].booked == 2


def test_committed_but_the_answer_lost(path):
    expected = direct(path, GOOD)
    run = Run(path)
    real = run.ledger._db
    run.ledger._db = Proxy(real, "COMMIT", "after")
    found = run.book()
    assert found == PrizeBatch(False, "batch_unconfirmed", "ledger.commit", (), None)  # neither booked nor undone
    assert "secret" not in repr(found) and len(run.commits()) == 1  # not tried again
    run.ledger._db = real
    run.close()
    assert dump(path) == expected  # reopened: the whole hand is there
    refused(untouched(path), "prize_already_booked", "seats[seat=2].prize")  # sent again: nobody is paid twice
    assert dump(path) == expected


def test_a_killed_process_leaves_all_or_nothing(path, tmp_path):
    import subprocess
    import sys

    child = (
        "import os, sys\n"
        "from database.mtt_ledger import MttLedger\n"
        "from database.mtt_prize_batch import book_prizes\n"
        "from tests.test_mtt_table_check import GOOD\n"
        "from tests.test_mtt_prize_check import TIE, bound\n"
        "from tests.test_mtt_busts import PRIZES\n"
        "ledger = MttLedger(sys.argv[1]); honest = ledger._decide; seen = []\n"
        "def decide(event):\n"
        "    if sys.argv[2] == 'mid' and seen: os._exit(9)\n"
        "    seen.append(event); return honest(event)\n"
        "ledger._decide = decide\n"
        "found = book_prizes(5, 3, TIE, PRIZES, bound(TIE), GOOD, ledger)\n"
        "os._exit(7 if found.ok else 8)\n"
    )
    content, expected = dump(path), direct(path, GOOD)
    done = subprocess.run([sys.executable, "-c", child, path, "mid"], cwd=Path(__file__).parents[1], check=False)
    assert done.returncode == 9 and dump(path) == content  # killed with one seat written: nothing is there
    done = subprocess.run([sys.executable, "-c", child, path, "end"], cwd=Path(__file__).parents[1], check=False)
    assert done.returncode == 7 and dump(path) == expected  # killed right after the commit: all of it is


@pytest.mark.parametrize("table", ["trajectories", "events", "postings", "balances", "equity_samples", "fault_audit"])
def test_a_table_that_cannot_be_read_stops_the_hand(path, table):
    before = Path(path).read_bytes()
    run = Run(path)
    deny = Deny(run.ledger._db, table=table)
    refused(run.book(), "ledger_unverifiable", "ledger")
    assert not run.ledger._db.in_transaction and run.commits() == []
    deny.off()
    assert Path(path).read_bytes() == before and run.book().ok
    run.close()


def test_a_fault_owner_that_is_not_really_read_stops_the_hand(path):
    alter(path, FAULT_ROW.format("P3"))
    run = Run(path)
    blind = Deny(run.ledger._db, "fault_audit", column="trajectory_id", verdict=sqlite3.SQLITE_IGNORE)
    refused(run.book(), "ledger_unverifiable", "ledger")
    blind.off()
    refused(run.book(), "trajectory_fault", "seats[seat=3].fault")
    run.close()


@pytest.mark.parametrize("action, table", [
    (sqlite3.SQLITE_INSERT, "events"), (sqlite3.SQLITE_INSERT, "postings"), (sqlite3.SQLITE_INSERT, "equity_samples"),
    (sqlite3.SQLITE_UPDATE, "balances"), (sqlite3.SQLITE_UPDATE, "trajectories"),
])
def test_a_write_that_is_silently_not_done_books_nothing(path, action, table):
    before, content = Path(path).read_bytes(), dump(path)
    run = Run(path)
    db = run.ledger._db
    db.set_authorizer(lambda act, first, *_: sqlite3.SQLITE_IGNORE if (act, first) == (action, table)
                      else sqlite3.SQLITE_OK)
    found = run.book()
    assert not found.ok and found.booked == 0 and found.prizes == ()
    assert found.code in ("batch_not_booked", "ledger_unverifiable") and run.commits() == []
    assert not db.in_transaction
    db.set_authorizer(None)
    run.close()
    assert Path(path).read_bytes() == before and dump(path) == content
    assert once(path)[0].booked == 2


def test_another_connection_cannot_write_between_the_check_and_the_commit(path):
    run = Run(path)
    other = MttLedger(path)
    other._db.execute("PRAGMA busy_timeout = 0")
    honest = run.ledger._decide
    blocked = []

    def decide(event):
        try:
            other.submit(prize(5, 4, 451))
        except sqlite3.OperationalError as error:
            blocked.append(str(error))
        return honest(event)

    run.ledger._decide = decide
    assert run.book().ok and len(blocked) == 2 and all("locked" in text for text in blocked)
    other.close()
    run.close()


# ----------------------------------------------------------- the storage edge

M = 2**63 - 1
THREE = [(2, 1000, 0), (5, 1000, 0), (3, 5000, 7000)]  # N = 3, button 3: places 2-3 pay 6500 + 4099 = 10599


def edge(tmp_path, start):
    file = str(tmp_path / "edge.db")
    ledger = MttLedger(file)
    for seat, cents in ((2, 10000), (3, 10000), (5, start)):
        assert ledger.submit(open_event(owner(seat), cents, (2500,), 1000)) == ACCEPTED
        assert ledger.submit(entry_event(owner(seat), 1, 1, 2250, 250, cents - 2500)) == ACCEPTED
    ledger.close()
    bindings = [SeatBinding(2, "P2", 1, 2, 7500), SeatBinding(3, "P3", 1, 2, 7500),
                SeatBinding(5, "P5", 1, 2, start - 2500)]
    events = [prize(2, 2, 5299), prize_event("P5", 2, 1, 2, 5300, start - 2500 + 5300)]
    return file, {"remaining": 3, "seats": THREE, "bindings": bindings, "events": events}


def test_the_largest_balance_the_file_can_hold_is_booked(tmp_path):
    file, how = edge(tmp_path, M - 2800)
    found, _, commits = once(file, **how)
    assert found.ok and found.booked == 2 and len(commits) == 1
    assert [(p.seat, p.prize_cents, p.bank_after_cents) for p in found.prizes] == [(2, 5299, 12799), (5, 5300, M)]
    assert books(file, "P2", "P5") == [(12799, -3049, 250, 1, None, 3), (M, -3050, 250, 1, None, 3)]


def test_one_cent_more_is_refused_whole(tmp_path):
    file, how = edge(tmp_path, M - 2799)
    refused(untouched(file, **how), "amount_out_of_range", "busts[seat=5].bank_balance")
    assert books(file, "P2") == [(7500, 2250, 250, 0, 1, 2)]
    # what booking them one by one does with the same hand: the first is in, the second raises
    ledger = MttLedger(file)
    assert ledger.submit(how["events"][0]) == ACCEPTED
    with pytest.raises(OverflowError):
        ledger.submit(how["events"][1])
    ledger.close()
    assert books(file, "P2")[0][0] == 12799


# --------------------- first review: the pool's lower edge, outcomes that are not seen

K = 2**63


def pool_edge(tmp_path, d):
    """Seat 5 is account A in its third tournament with the pool at -K + 5300 - d; all by ordinary bookings."""
    file = str(tmp_path / f"pool{d}.db")
    v = K - 9618 + d
    ledger = MttLedger(file)
    for seat in (2, 3):
        assert ledger.submit(open_event(owner(seat), 10000, (2500,), 1000)) == ACCEPTED
        assert ledger.submit(entry_event(owner(seat), 1, 1, 2250, 250, 7500)) == ACCEPTED
    for event in (open_event("A", 20480, (20480, 250000, 2500), 1000), entry_event("A", 1, 1, 18432, 2048, 0),
                  prize_event("A", 2, 1, 1, 250000, 250000), entry_event("A", 3, 2, 225000, 25000, 0),
                  prize_event("A", 4, 2, 1, v, v), entry_event("A", 5, 3, 2250, 250, v - 2500)):
        assert ledger.submit(event) == ACCEPTED
    assert ledger.balances("A")["MTT_POOL"] == -K + 5300 - d
    ledger.close()
    bindings = [SeatBinding(2, "P2", 1, 2, 7500), SeatBinding(3, "P3", 1, 2, 7500), SeatBinding(5, "A", 3, 6, v - 2500)]
    events = [prize(2, 2, 5299), prize_event("A", 6, 3, 2, 5300, v + 2800)]
    return file, {"remaining": 3, "seats": THREE, "bindings": bindings, "events": events}


def kinds(file):
    db = sqlite3.connect(file)
    try:
        return {row[0] for row in db.execute("SELECT typeof(cents) FROM balances")}
    finally:
        db.close()


@pytest.mark.parametrize("mode", ["DELETE", "WAL"])
def test_the_lowest_pool_balance_the_file_can_hold(tmp_path, mode):
    file, how = pool_edge(tmp_path, 0)
    alter(file, f"PRAGMA journal_mode = {mode}")
    found, _, commits = once(file, **how)
    assert found.ok and found.booked == 2 and len(commits) == 1
    ledger = MttLedger(file)
    assert ledger.balances("A")["MTT_POOL"] == -K and type(ledger.balances("A")["MTT_POOL"]) is int
    assert ledger.balances("P2")["BANK"] == 12799
    ledger.close()
    assert kinds(file) == {"integer"}


@pytest.mark.parametrize("mode", ["DELETE", "WAL"])
@pytest.mark.parametrize("d", [1, 2048, 2049])
def test_a_pool_balance_below_that_is_refused_whole(tmp_path, d, mode):
    file, how = pool_edge(tmp_path, d)  # at d = 2048 the float SQLite would keep is exactly the right size
    alter(file, f"PRAGMA journal_mode = {mode}")
    content = dump(file)
    found, _, commits = once(file, **how)
    assert found == PrizeBatch(False, "amount_out_of_range", "busts[seat=5].pool_balance", (), 0) and commits == []
    assert dump(file) == content and kinds(file) == {"integer"}
    assert books(file, "P2") == [(7500, 2250, 250, 0, 1, 2)]


def test_a_float_among_the_balances_is_not_taken_for_a_whole_number(path):
    alter(path, "UPDATE balances SET cents = -1e19 WHERE trajectory_id = 'P5' AND account = 'MTT_POOL'")
    refused(untouched(path), "balance_mismatch", "seats[seat=5].pool_balance")  # D02-03Q: found seat by seat


def test_the_written_books_are_compared_in_kind_as_well_as_in_value(path):
    """With the check before writing put out of action, the comparison before the commit still stops a float."""
    from database import mtt_prize_batch

    assert mtt_prize_batch._same({t: [(1, -K)] for t in mtt_prize_batch._ALL},
                                 {t: [(1, -K)] for t in mtt_prize_batch._ALL})
    assert not mtt_prize_batch._same({t: [(1, float(-K - 2048))] for t in mtt_prize_batch._ALL},
                                     {t: [(1, -K - 2048)] for t in mtt_prize_batch._ALL})


def test_through_to_the_commit_a_float_written_is_caught(tmp_path, monkeypatch):
    from database import mtt_prize_batch

    file, how = pool_edge(tmp_path, 2048)
    content = dump(file)
    monkeypatch.setattr(mtt_prize_batch, "_amount_error", lambda before, prize: None)
    found, _, commits = once(file, **how)
    assert found == PrizeBatch(False, "batch_not_booked", "ledger.written", (), 0) and commits == []
    assert dump(file) == content


class Dying(Proxy):
    """At the COMMIT the connection is lost, before or after the commit really happens; then it is closed."""

    def execute(self, sql, *args):
        if sql.split()[0] == "COMMIT":
            self.hit += 1
            if self.mode == "after":
                self.real.execute(sql, *args)
            self.real.close()
            raise sqlite3.OperationalError("connection lost: secret")
        return self.real.execute(sql, *args)


@pytest.mark.parametrize("mode, there", [("before", False), ("after", True)])
def test_a_connection_lost_at_the_commit_is_unconfirmed_either_way(path, mode, there):
    content, expected = dump(path), direct(path, GOOD)
    ledger = MttLedger(path)
    ledger._db = proxy = Dying(ledger._db, "COMMIT", mode)
    found = book_prizes(5, BUTTON, TIE, PRIZES, bound(TIE), GOOD, ledger)
    assert found == PrizeBatch(False, "batch_unconfirmed", "ledger.commit", (), None)
    assert proxy.hit == 1 and "secret" not in repr(found)  # not tried again
    assert dump(path) == (expected if there else content)  # reopened: the books say which it was
    if there:
        refused(untouched(path), "prize_already_booked", "seats[seat=2].prize")
    else:
        assert once(path)[0] == PrizeBatch(True, "ok", "", PAID, 2)
    assert dump(path) == expected


@pytest.mark.parametrize("verdict", [sqlite3.SQLITE_DENY, sqlite3.SQLITE_IGNORE])
@pytest.mark.parametrize("failure", ["crash", "before"])
def test_a_rollback_that_cannot_be_seen_to_work_is_not_called_undone(path, verdict, failure):
    content = dump(path)
    run = Run(path)
    real = run.ledger._db
    real.set_authorizer(lambda act, first, *_: verdict if (act, first) == (sqlite3.SQLITE_TRANSACTION, "ROLLBACK")
                        else sqlite3.SQLITE_OK)
    run.ledger._db = Proxy(real, "COMMIT", failure)  # an exception of the caller's, or a database error
    found = run.book()  # no exception: the transaction is still open and that is what is said
    assert found == PrizeBatch(False, "batch_unconfirmed", "ledger.transaction", (), None)
    assert real.in_transaction
    run.ledger._db = real
    run.statements.clear()
    refused(run.book(), "ledger_unverifiable", "ledger.transaction")  # tried again before cleaning up: no SQL
    assert run.statements == [] and real.in_transaction
    real.set_authorizer(None)
    real.execute("ROLLBACK /* the holder's own */")  # whoever holds the connection lifts the restriction and rolls back
    assert run.book() == PrizeBatch(True, "ok", "", PAID, 2)
    run.close()
    assert dump(path) != content


def test_an_exception_of_the_callers_still_goes_on_when_the_rollback_worked(path):
    run = Run(path)
    real = run.ledger._db
    run.ledger._db = Proxy(real, "COMMIT", "crash")
    with pytest.raises(Crash):
        run.book()
    assert not real.in_transaction
    run.ledger._db = real
    run.close()


def test_a_connection_lost_before_anything_is_written(path):
    content = dump(path)
    ledger = MttLedger(path)
    real = ledger._db

    class Gone(Proxy):
        def execute(self, sql, *args):
            if sql.split()[0] == "SELECT":
                self.real.close()
                raise sqlite3.OperationalError("connection lost: secret")
            return self.real.execute(sql, *args)

    ledger._db = Gone(real, "SELECT", "x")
    found = book_prizes(5, BUTTON, TIE, PRIZES, bound(TIE), GOOD, ledger)
    assert found == PrizeBatch(False, "batch_unconfirmed", "ledger.transaction", (), None)
    assert dump(path) == content and once(path)[0].booked == 2


# -------------------------- D02-03F: the place an event is about to go must be empty


class Watched(Run):
    """As Run, and every event put to the ledger's rules is recorded."""

    def __init__(self, file):
        super().__init__(file)
        self.decided = []
        honest = self.ledger._decide
        self.ledger._decide = lambda event: (self.decided.append(event), honest(event))[1]


def stopped(file, code, place, **how):
    """The batch refused before anything was put to the ledger; the file is exactly as it was. Both input orders."""
    before, content = Path(file).read_bytes(), dump(file)
    seats, events = how.get("seats", TIE), how.get("events", GOOD)
    for flip in (False, True):
        run = Watched(file)
        given = {**how, "events": events[::-1], "bindings": bound(seats)[::-1]} if flip else how
        found = run.book(**given)
        assert found == PrizeBatch(False, code, place, (), 0)
        assert run.decided == [] and run.writes() == [] and run.commits() == []
        assert not run.ledger._db.in_transaction
        run.close()
    assert Path(file).read_bytes() == before and dump(file) == content


def audited(file, **how):
    from database.mtt_prize_audit import audit_prizes

    how = {"remaining": 5, "seats": TIE, "events": GOOD, **how}
    ledger = MttLedger(file)
    try:
        return audit_prizes(how["remaining"], BUTTON, how["seats"], PRIZES, bound(how["seats"]), how["events"], ledger)
    finally:
        ledger.close()


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("sql, place", [
    ("INSERT INTO equity_samples VALUES ('P5', 3, 0)", "seats[seat=5].equity_sample"),
    ("INSERT INTO equity_samples VALUES ('P3', 2, 0)", "seats[seat=3].equity_sample"),
    ("INSERT INTO equity_samples VALUES ('P5', 2, 0)", "seats[seat=5].equity_sample"),
    ("INSERT INTO equity_samples VALUES ('P5', 'x', 0)", "seats[seat=5].equity_sample"),
    ("INSERT INTO equity_samples VALUES ('P1', 99, 7500)", "seats[seat=1].equity_sample"),
])
def test_a_sample_put_there_by_another_connection_after_the_audit_stops_the_batch(path, journal, sql, place):
    alter(path, f"PRAGMA journal_mode = {journal}")
    assert audited(path).state == "not_booked"
    other = sqlite3.connect(path)  # foreign keys and CHECK as the file has them
    other.execute("PRAGMA foreign_keys = ON")
    other.execute(sql)
    other.commit()
    other.close()
    stopped(path, "stray_sample", place)
    assert audited(path).state == "conflict"  # the audit and the batch agree


@pytest.mark.parametrize("sql", [
    "INSERT INTO postings VALUES ('P5', 3, 0, 'MTT_POOL', 'MTT_POOL', 1)",
    "INSERT INTO postings VALUES ('P5', 2, 0, 'MTT_POOL', 'BANK', 451)",
    "INSERT INTO postings VALUES ('P5', 'x', 0, 'MTT_POOL', 'MTT_POOL', 1)",
])
def test_a_posting_without_its_event_stops_the_batch(path, sql):
    alter(path, sql)  # written with foreign keys off, in the temporary file only
    stopped(path, "stray_posting", "seats[seat=5].postings")


def test_the_lowest_seat_and_the_sample_before_the_posting(path):
    alter(path, "INSERT INTO postings VALUES ('P2', 2, 0, 'MTT_POOL', 'MTT_POOL', 1)",
          "INSERT INTO equity_samples VALUES ('P5', 3, 0)")
    stopped(path, "stray_posting", "seats[seat=2].postings")  # seat 2 before seat 5
    alter(path, "INSERT INTO equity_samples VALUES ('P2', 2, 0)")
    stopped(path, "stray_sample", "seats[seat=2].equity_sample")  # at one seat, the sample first
    alter(path, "UPDATE trajectories SET suspended = 1 WHERE trajectory_id = 'P1'")
    stopped(path, "trajectory_suspended", "seats[seat=1].suspended")  # the earlier checks are still made


def test_nobody_out_with_a_stray_sample_at_the_table(path):
    seats = [(1, 3000, 2900), (3, 5000, 5100), (4, 2000, 2000)]
    alter(path, "INSERT INTO equity_samples VALUES ('P4', 2, 0)")
    stopped(path, "stray_sample", "seats[seat=4].equity_sample", events=[], seats=seats)


def test_the_mixed_hand_with_a_stray_sample_at_the_seat_that_wins_nothing(path):
    alter(path, "INSERT INTO equity_samples VALUES ('P5', 3, 7500)")
    events = [prize(0, 4, 451), prize(2, 4, 450), prize(5, 6, 0)]
    stopped(path, "stray_sample", "seats[seat=5].equity_sample", events=events, seats=MIXED, remaining=6)


def test_such_rows_at_a_player_not_in_the_hand_change_nothing(path):
    alter(path, "INSERT INTO equity_samples VALUES ('P9', 2, 0)", "INSERT INTO equity_samples VALUES ('P9', 3, 0)",
          "INSERT INTO postings VALUES ('P9', 2, 0, 'MTT_POOL', 'MTT_POOL', 1)")
    run = Watched(path)
    assert run.book() == PrizeBatch(True, "ok", "", PAID, 2) and len(run.decided) == 2 and len(run.commits()) == 1
    run.close()
    assert books(path, "P2", "P5") == [(7950, 1800, 250, 1, None, 3), (7951, 1799, 250, 1, None, 3)]
    assert audited(path).state == "complete"


def test_such_rows_at_a_player_not_in_the_mixed_hand_change_nothing(path):
    alter(path, "INSERT INTO equity_samples VALUES ('P9', 2, 0)")
    events = [prize(0, 4, 451), prize(2, 4, 450), prize(5, 6, 0)]
    found, _, commits = once(path, events=events, seats=MIXED, remaining=6)
    assert found.ok and [p.prize_cents for p in found.prizes] == [451, 450, 0] and len(commits) == 1


def test_a_rollback_that_cannot_be_seen_after_a_stray_row_is_still_unconfirmed(path):
    alter(path, "INSERT INTO equity_samples VALUES ('P5', 3, 0)")
    run = Watched(path)
    db = run.ledger._db
    db.set_authorizer(lambda act, first, *_: sqlite3.SQLITE_DENY
                      if (act, first) == (sqlite3.SQLITE_TRANSACTION, "ROLLBACK") else sqlite3.SQLITE_OK)
    assert run.book() == PrizeBatch(False, "batch_unconfirmed", "ledger.transaction", (), None)
    assert run.decided == [] and db.in_transaction
    db.set_authorizer(None)
    db.execute("ROLLBACK /* the holder's own */")
    refused(run.book(), "stray_sample", "seats[seat=5].equity_sample")
    run.close()
