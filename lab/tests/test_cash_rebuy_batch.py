"""CASH-01 step 4: a whole stored session booked in one call; each file read a fixed number of times.

Issue #1, comments 8126962273 and 8128229048. Real temporary files, virtual
cents, big blind 200; the two-seat and six-seat sessions are those of
test_cash_rebuy_progress, the longer ones are made here by folding the
button. Nothing is timed: readings, replays and rows are counted.

Needs the cash ledger of PR #4 at 57a4449 outside the checkout; see
test_cash_feed for CASH_LEDGER_FILE. Without it everything here is skipped.
"""

import sqlite3
from pathlib import Path

import pytest

from database import cash_rebuy_batch
from database.cash_rebuy_batch import BatchBooked, book_all
from database.cash_rebuy_resume import resume_one
from database.hand_store import HandStore

from .test_cash_feed import cl
from .test_cash_rebuy import after, dealt, plan
from .test_cash_rebuy_leave import booked, everyone
from .test_cash_rebuy_progress import ONE, Session, rows, six
from .test_cash_rebuy_step import WRITES
from .test_cash_reconcile import dump

pytestmark = pytest.mark.skipif(cl is None, reason="CASH_LEDGER_FILE not set (cash ledger of PR #4)")

ENTRIES = ("register_table", "submit", "submit_hand")
JOURNALS = pytest.mark.parametrize("journal", ["DELETE", "WAL"])


DEEP = ((20000, 20000), (20000, 20000))


def chain(hands):
    """`hands` records for two seats that start with 20000 each: the button folds its small blind every hand."""
    records, stacks, button = [], (20000, 20000), 0
    for hand_no in range(1, hands + 1):
        records.append(dealt(stacks, button, 41 + hand_no, [(button, "fold")], hand_no))
        stacks, button = after(records[-1]), 1 - button
    return records


def long(tmp_path, hands):
    return Session(tmp_path, chain(hands), plan(hands), DEEP)


class Run:
    """Both files freshly opened; the target's entries and the statements on it recorded; `wrap` may stand in."""

    def __init__(self, session, wrap=None, api=None, journal=None):
        self.session, self.api = session, api or cl
        if journal:
            for path in (session.src, session.dst):
                db = sqlite3.connect(path)
                assert db.execute(f"PRAGMA journal_mode={journal}").fetchone()[0].upper() == journal
                db.close()
        self.store, self.ledger = HandStore(session.src), cl.CashLedger(session.dst)
        self.calls, self.statements = [], []
        for name in ENTRIES:
            honest = getattr(self.ledger, name)

            def entry(step, honest=honest, name=name):
                kind = "table" if name == "register_table" else "hand" if name == "submit_hand" else step.type
                self.calls.append(kind)
                return wrap(honest, step, len(self.calls)) if wrap else honest(step)

            setattr(self.ledger, name, entry)
        self.ledger._db.set_trace_callback(self.statements.append)

    def book(self):
        found = book_all(self.store, self.ledger, self.session.plan, self.session.funding, self.api)
        assert not self.store._db.in_transaction and not self.ledger._db.in_transaction
        return found

    def writes(self):
        return [s for s in self.statements if s.split()[0] in WRITES]

    def close(self):
        self.ledger._db.set_trace_callback(None)
        self.store.close()
        self.ledger.close()


def one(session, **how):
    """One call in a 'new process': (answer, entry calls, write statements on the target)."""
    run = Run(session, **how)
    try:
        return run.book(), run.calls, run.writes()
    finally:
        run.close()


def stepwise(session):
    """The figures `resume_one` ends on, in a target of its own next to the session's."""
    path = str(session.dir / "stepwise.db")
    store, ledger = HandStore(session.src), cl.CashLedger(path)
    try:
        for _ in range(400):
            found = resume_one(store, ledger, session.plan, session.funding, cl)
            assert found.ok
            if found.code == "complete":
                return found, dump(path)
    finally:
        store.close()
        ledger.close()
        Path(path).unlink()
    raise AssertionError("did not finish")


# ------------------------------------------------------------------ the whole session at once


def test_two_seats_from_an_empty_ledger_in_one_call(tmp_path):
    session = Session(tmp_path)
    source = Path(session.src).read_bytes()
    found, calls, _ = one(session)
    assert found.ok and found.code == "complete" and found.sent == 10
    assert calls == ["table", "OPEN", "BUYIN", "OPEN", "BUYIN", "hand", "BUYIN", "hand", "CLOSE", "CLOSE"]
    assert [s.net_cents for s in found.scores] == [280, -300] and found.rake_cents == 20
    slow, rows = stepwise(session)
    assert (found.scores, found.rake_cents) == (slow.scores, slow.rake_cents)
    assert dump(session.dst) == everyone(session) == rows and Path(session.src).read_bytes() == source


def test_six_seats_and_five_rebuys_are_the_rows_and_figures_of_the_step_path(tmp_path):
    session = six(tmp_path)
    found, calls, _ = one(session)
    slow, rows = stepwise(session)
    assert found == BatchBooked(True, "complete", "", 26, slow.scores, slow.rake_cents)
    assert calls[-6:] == ["CLOSE"] * 6 and dump(session.dst) == rows


def test_a_finished_session_is_only_read_however_often(tmp_path):
    session = booked(tmp_path, (0, 1))
    before, first = Path(session.dst).read_bytes(), None
    for _ in range(3):
        found, calls, writes = one(session)
        first = first or found
        assert found == first and found.ok and found.sent == 0 and calls == [] and writes == []
    assert Path(session.dst).read_bytes() == before and [s.net_cents for s in first.scores] == [280, -300]


@pytest.mark.parametrize("k", range(9))
def test_from_every_prefix_of_the_steps_only_the_rest_is_sent(tmp_path, k):
    session = Session(tmp_path)
    session.target(session.steps[:k])
    found, calls, _ = one(session)
    assert found.ok and found.sent == len(calls) == 10 - k and dump(session.dst) == everyone(session)


@pytest.mark.parametrize("left", [(0,), (0, 1), (0, 1, 2, 3, 4)])
def test_from_seats_already_gone_only_the_other_departures_are_sent(tmp_path, left):
    session = booked(tmp_path, left, session=six(tmp_path))
    found, calls, _ = one(session)
    assert found.ok and calls == ["CLOSE"] * (6 - len(left)) and dump(session.dst) == everyone(session)


def test_a_seat_gone_out_of_turn_is_not_what_any_run_leaves_but_is_taken_as_gone(tmp_path):
    session = booked(tmp_path, (1,))  # seat 1 left before seat 0: every row is a right one
    found, calls, _ = one(session)
    assert found.ok and calls == ["CLOSE"] and [s.net_cents for s in found.scores] == [280, -300]


# ------------------------------------------------------------------------ nothing is sent


@pytest.mark.parametrize("k, statement, code", [
    (8, "UPDATE balances SET cents = cents + 1 WHERE trajectory_id = 'A' AND account = 'TABLE'", "value_mismatch"),
    (5, "DELETE FROM events WHERE trajectory_id = 'B' AND seq = 1", "value_mismatch"),  # read as a shorter run
    (3, "INSERT INTO hands VALUES ('T', 9, 'x')", "extra_row"),
])
def test_a_target_that_is_no_run_of_the_steps_is_sent_nothing(tmp_path, k, statement, code):
    session = Session(tmp_path)
    session.target(session.steps[:k]).sql(statement)
    before = Path(session.dst).read_bytes()
    found, calls, writes = one(session)
    assert (found.ok, found.code, found.sent, found.scores, found.rake_cents) == (False, code, 0, (), None)
    assert calls == [] and writes == [] and Path(session.dst).read_bytes() == before


def test_a_source_that_does_not_check_out_is_not_booked(tmp_path):
    session = Session(tmp_path)
    cl.CashLedger(session.dst).close()
    db = sqlite3.connect(session.src)
    db.execute("UPDATE hand_seats SET won = won + 1 WHERE session_id = 'S' AND hand_no = 2 AND seat = 0")
    db.commit()
    db.close()
    found, calls, writes = one(session)
    assert not found.ok and found.sent == 0 and found.scores == () and calls == [] and writes == []


def test_another_plan_or_funding_is_refused_before_the_target_is_looked_at(tmp_path):
    session = Session(tmp_path)
    cl.CashLedger(session.dst).close()
    before = dump(session.dst)
    store, ledger = HandStore(session.src), cl.CashLedger(session.dst)
    for plan_, funding in ((plan(2, first_hand_seq=3), ONE), (plan(3), ONE), (session.plan, ((200, 200), (399, 200))),
                           (session.plan, [list(pair) for pair in ONE])):
        found = book_all(store, ledger, plan_, funding, cl)
        assert not found.ok and found.sent == 0 and found.scores == ()
    store.close()
    ledger.close()
    assert dump(session.dst) == before
    assert one(session)[0].ok


# ---------------------------------------------------------- an entry that does not go through


class Receipt:
    def __init__(self, status, code):
        self.status, self.code = status, code


def refusing(at, how):
    def wrap(honest, step, number):
        if number != at:
            return honest(step)
        if how == "raises":
            raise RuntimeError("MARK-7 As Kd")
        if how == "refused":
            return Receipt("rejected", "bad_event")
        if how == "half":
            return Receipt("accepted", "duplicate_ignored")
        return None  # no receipt at all

    return wrap


PLACES = ["table", "seats[0].open", "seats[0].buyin", "seats[1].open", "seats[1].buyin", "hand[1]", "hand[2].stacks[1]",
          "hand[2]", "seats[0].close", "seats[1].close"]


@pytest.mark.parametrize("how, code", [("raises", "step_outcome_unknown"), ("refused", "step_not_accepted"),
                                       ("half", "step_outcome_unknown"), ("none", "step_outcome_unknown")])
@pytest.mark.parametrize("at", [1, 6, 7, 9, 10])
def test_the_first_entry_that_is_not_accepted_stops_the_call_and_both_paths_go_on_from_there(tmp_path, at, how, code):
    session = Session(tmp_path)
    found, calls, _ = one(session, wrap=refusing(at, how))
    assert found == BatchBooked(False, code, PLACES[at - 1], at) and len(calls) == at  # nothing after it was sent
    assert "MARK" not in repr(found)
    store, ledger = HandStore(session.src), cl.CashLedger(session.dst)
    step = resume_one(store, ledger, session.plan, session.funding, cl)  # the step path knows where it is
    store.close()
    ledger.close()
    assert step.ok and step.code == "advanced"
    again, calls, _ = one(session)
    assert again.ok and again.sent == len(calls) == 10 - at and dump(session.dst) == everyone(session)


def lying(at):
    """An entry that answers `accepted` twice over for the `at`-th thing sent, and writes nothing."""
    def wrap(honest, step, number):
        return Receipt("accepted", "accepted") if number == at else honest(step)

    return wrap


def finish(session, how):
    """A new process goes on, by the batch entry or step by step; the ten tables it ends with."""
    if how == "batch":
        found, _, _ = one(session)
        assert found.ok
        return found.scores, found.rake_cents, dump(session.dst)
    store, ledger = HandStore(session.src), cl.CashLedger(session.dst)
    try:
        for _ in range(400):
            found = resume_one(store, ledger, session.plan, session.funding, cl)
            assert found.ok, found
            if found.code == "complete":
                return found.scores, found.rake_cents, dump(session.dst)
    finally:
        store.close()
        ledger.close()
    raise AssertionError("did not finish")


@JOURNALS
@pytest.mark.parametrize("how", ["batch", "steps"])
@pytest.mark.parametrize("at", range(1, 11))
def test_an_accepted_entry_that_is_not_in_the_file_stops_the_call_there_and_either_path_goes_on(tmp_path, journal, how, at):
    """Review 8129000724: a buy-in answered `accepted` and not written was built on, and the books could not go on."""
    session = Session(tmp_path)
    run = Run(session, wrap=lying(at), journal=journal)
    found = run.book()
    kept = run.calls
    run.close()
    assert found == BatchBooked(False, "step_unconfirmed", PLACES[at - 1], at) and len(kept) == at  # nothing after it
    assert rows(session.dst, "events") == sum(1 for kind in kept[:at - 1] if kind != "table") + (at > 6) + (at > 8)
    scores, rake, tables = finish(session, how)
    assert [s.net_cents for s in scores] == [280, -300] and rake == 20 and tables == everyone(session)


@JOURNALS
@pytest.mark.parametrize("how", ["batch", "steps"])
@pytest.mark.parametrize("at", [3, 14, 17, 20, 23])
def test_the_same_at_six_seats_with_five_rebuys(tmp_path, journal, how, at):
    session = six(tmp_path)
    run = Run(session, wrap=lying(at), journal=journal)
    found = run.book()
    kept = run.calls
    run.close()
    assert (found.ok, found.code, found.sent, found.scores) == (False, "step_unconfirmed", at, ()) and len(kept) == at
    _, _, tables = finish(session, how)
    assert tables == everyone(session)


def test_a_first_buyin_not_written_keeps_what_was_booked_before_it(tmp_path):
    session = Session(tmp_path)
    found, calls, _ = one(session, wrap=lying(3))
    assert found == BatchBooked(False, "step_unconfirmed", "seats[0].buyin", 3) and calls == ["table", "OPEN", "BUYIN"]
    assert (rows(session.dst, "tables"), rows(session.dst, "events")) == (1, 1)  # the table and A's OPEN stay


def test_an_entry_written_otherwise_than_it_was_sent_is_not_built_on(tmp_path):
    session = Session(tmp_path)

    def altering(honest, step, number):
        answer = honest(step)
        if number == 3:
            db = sqlite3.connect(session.dst)
            db.execute("UPDATE balances SET cents = cents + 1 WHERE trajectory_id = 'A' AND account = 'TABLE'")
            db.commit()
            db.close()
        return answer

    found, calls, _ = one(session, wrap=altering)
    assert found == BatchBooked(False, "step_unconfirmed", "seats[0].buyin", 3) and len(calls) == 3


@JOURNALS
@pytest.mark.parametrize("how", ["batch", "steps"])
@pytest.mark.parametrize("off", [0, 1])
def test_the_same_books_with_a_row_elsewhere_in_the_file_go_on_and_a_cent_off_does_not(tmp_path, journal, how, off):
    """Review 8129333948: A's SEED balance moved from rowid 1 to 5 is the same ledger; the entry check read it as another."""
    session = Session(tmp_path)
    run = Run(session, wrap=lying(3), journal=journal)  # leaves the table and A's OPEN
    assert run.book().sent == 3
    run.close()
    db = sqlite3.connect(session.dst)
    assert db.execute("SELECT rowid FROM balances WHERE trajectory_id = 'A' AND account = 'SEED'").fetchall() == [(1,)]
    db.execute("UPDATE balances SET rowid = 5, cents = cents + ? WHERE trajectory_id = 'A' AND account = 'SEED'", (off,))
    db.commit()
    db.close()
    if off:
        found, calls, _ = one(session)
        assert (found.ok, found.scores, calls) == (False, (), []) and found.code == "value_mismatch"
        return
    if how == "batch":
        found, calls, _ = one(session)
        assert found.ok and found.sent == len(calls) == 8
        assert [s.net_cents for s in found.scores] == [280, -300] and found.rake_cents == 20
    else:
        scores, rake, _ = finish(session, how)
        assert [s.net_cents for s in scores] == [280, -300] and rake == 20
    assert by_key(session.dst) == by_key_of_everyone(session)


def by_key(path):
    db = sqlite3.connect(path)
    try:
        return {name: sorted(map(repr, db.execute(f"SELECT * FROM {name}")))
                for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")}
    finally:
        db.close()


def by_key_of_everyone(session):
    path = str(session.dir / "whole.db")
    ledger = cl.CashLedger(path)
    store = HandStore(session.src)
    try:
        assert book_all(store, ledger, session.plan, session.funding, cl).ok
    finally:
        store.close()
        ledger.close()
    return by_key(path)


class Down(BaseException):
    """The process is going down: not an error of the entry."""


@JOURNALS
@pytest.mark.parametrize("at", [1, 2, 6, 8, 9, 10])
@pytest.mark.parametrize("when", ["before", "after"])
def test_a_process_that_dies_at_an_entry_leaves_a_target_the_next_process_finishes(tmp_path, journal, at, when):
    session = Session(tmp_path)

    def dying(honest, step, number):
        if number == at:
            if when == "after":
                honest(step)
            raise Down
        return honest(step)

    run = Run(session, wrap=dying, journal=journal)
    with pytest.raises(Down):
        run.book()
    run.close()
    found, calls, _ = one(session)
    assert found.ok and len(calls) == 10 - at + (when == "before") and dump(session.dst) == everyone(session)
    assert [s.net_cents for s in found.scores] == [280, -300] and found.rake_cents == 20


# ------------------------------------------------------- counted: readings, replays and rows


class Counting:
    """The ledger module, counting the in-memory ledgers made and the entries they take."""

    def __init__(self):
        self.ledgers, self.entries = 0, 0

    def __getattr__(self, name):
        return getattr(cl, name)

    def CashLedger(self, path):
        assert path == ":memory:"
        self.ledgers += 1
        ledger = cl.CashLedger(path)
        for name in ENTRIES:
            honest = getattr(ledger, name)

            def entry(step, honest=honest):
                self.entries += 1
                return honest(step)

            setattr(ledger, name, entry)
        return ledger


def counted(session, call, monkeypatch):
    """What one way of booking costs: source walks and hands walked, target readings, trial ledgers and their entries."""
    seen = {"walks": 0, "hands": 0, "target": 0}
    walk, read = HandStore._walk, cash_rebuy_batch._read_target

    def walking(self, session_id):
        seen["walks"] += 1
        for item in walk(self, session_id):
            seen["hands"] += 1
            yield item

    monkeypatch.setattr(HandStore, "_walk", walking)
    api = Counting()
    statements = []
    store, ledger = HandStore(session.src), cl.CashLedger(session.dst)
    ledger._db.set_trace_callback(statements.append)
    sent = [0]
    for name in ENTRIES:
        honest = getattr(ledger, name)

        def entry(step, honest=honest):
            sent[0] += 1
            return honest(step)

        setattr(ledger, name, entry)
    try:
        found = call(store, ledger, session.plan, session.funding, api)
    finally:
        ledger._db.set_trace_callback(None)
        store.close()
        ledger.close()
        monkeypatch.setattr(HandStore, "_walk", walk)
    assert read is cash_rebuy_batch._read_target
    whole = [s for s in statements if s.startswith("SELECT") and "FROM main.balances ORDER BY rowid" in s]
    keyed = [s for s in statements if s.startswith("SELECT") and "FROM main.balances WHERE" in s]
    seen.update(trials=api.ledgers, replayed=api.entries, sent=sent[0], target=len(whole), keyed=len(keyed))
    return found, seen


def to_the_end(store, ledger, plan_, funding, api):
    for _ in range(400):
        found = resume_one(store, ledger, plan_, funding, api)
        assert found.ok
        if found.code == "complete":
            return found
    raise AssertionError("did not finish")


def test_the_source_is_walked_and_the_ledger_replayed_a_fixed_number_of_times_whatever_the_hands(tmp_path, monkeypatch):
    seen, figures = {}, {}
    for hands in (4, 8, 16):
        folder = tmp_path / str(hands)
        folder.mkdir()
        session = long(folder, hands)
        figures[hands], seen[hands] = counted(session, book_all, monkeypatch)
        assert figures[hands].ok and figures[hands].sent == seen[hands]["sent"] == 5 + hands + 2  # the table, two seats in, the hands, two seats out
        slow, rows = stepwise(session)
        assert (figures[hands].scores, figures[hands].rake_cents) == (slow.scores, slow.rake_cents)
        assert dump(session.dst) == rows
    # however long the session: the same number of walks of the source, readings of the target and trial ledgers
    for name in ("walks", "target", "trials"):
        assert seen[4][name] == seen[8][name] == seen[16][name], name
    assert seen[4]["target"] == 2  # all ten tables: before the first entry and after the last
    assert [seen[n]["keyed"] for n in (4, 8, 16)] == [2 + 2 + 2 * 4 + 2, 2 + 2 + 2 * 8 + 2, 2 + 2 + 2 * 16 + 2]  # by key, per seat
    # and what is walked and replayed grows by the same amount for every hand more
    for name in ("hands", "replayed"):
        assert seen[16][name] - seen[8][name] == 2 * (seen[8][name] - seen[4][name]) > 0, name
        assert seen[8][name] - seen[4][name] == 4 * (seen[4][name] - counted_once(tmp_path, monkeypatch, name)), name


_THREE = {}


def counted_once(tmp_path, monkeypatch, name):
    """The same count for a session of three hands: one hand fewer than four."""
    if not _THREE:
        folder = tmp_path / "3"
        folder.mkdir()
        found, seen = counted(long(folder, 3), book_all, monkeypatch)
        assert found.ok
        _THREE.update(seen)
    return _THREE[name]


def test_the_step_path_walks_and_replays_more_for_every_hand_there_already_is(tmp_path, monkeypatch):
    seen = {}
    for hands in (4, 8, 16):
        folder = tmp_path / f"steps{hands}"
        folder.mkdir()
        found, seen[hands] = counted(long(folder, hands), to_the_end, monkeypatch)
        assert found.ok
    for name in ("walks", "trials"):
        assert seen[16][name] > seen[8][name] > seen[4][name], name  # where `book_all` has the same number for all three
    for name in ("hands", "replayed"):  # and every eight hands more cost more than twice what four more did
        assert seen[16][name] - seen[8][name] > 2 * (seen[8][name] - seen[4][name]) > 0, name
