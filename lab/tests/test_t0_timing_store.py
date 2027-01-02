"""CASH-04D on the files of the cash-game chain: the fixed case, stored, booked and read back. Nothing is timed.

Needs `lab/database/*.py` of #20 and `cash_ledger.py` of #4, which are not part of this branch; without them this
module is skipped. Temporary files, virtual cents; the supervisor calls the step in this process and the meter
and the clock are numbers.
"""

import os
import sqlite3
from fractions import Fraction
from types import SimpleNamespace

import pytest

hand_store = pytest.importorskip("database.hand_store", reason="database/hand_store.py of #20 is not in this branch")
cl = pytest.importorskip("database.cash_ledger", reason="database/cash_ledger.py of #4 is not in this branch")
feed = pytest.importorskip("database.cash_feed", reason="database/cash_feed.py of #20 is not in this branch")

from training.ledger_audit import audit
from training.t0_timing import CASE, simulated_timing
from training.trial_guard import TrialBook

from .test_referee_rebuy_ledger import NET
from .test_referee_rebuy_ledger_store import fresh
from .test_referee_submit_store import opened, rows
from .test_t0_timing import SHA, Inside, lines

JOURNALS = pytest.mark.parametrize("journal", ["DELETE", "WAL"])
RULES = (("sb", 100), ("bb", 200), ("ante", 0), ("rake_bps", 500), ("cap", 600))

pytestmark = pytest.mark.usefixtures("stand_in_calls")  # the hands are dealt here, by no supervisor: no record of any call


def plan_of(arm):
    return feed.FeedPlan(f"S-t0-{arm}", "T", 2, RULES, tuple((seat, f"T0-{arm}-{seat}") for seat in range(6)), 2)


def ran(tmp_path, journal, chunk=1, cost=0.25, paths=None, plans=None, book="t0.db", clock=None, **more):
    files = []
    for arm in "ab":
        (tmp_path / arm).mkdir(exist_ok=True)
        if not (tmp_path / arm / "hands.db").exists():
            fresh(tmp_path / arm, journal)
        files.append((str(tmp_path / arm / "hands.db"), str(tmp_path / arm / "ledger.db")))
    files = files if paths is None else paths(files)
    books = [(opened(src), cl.CashLedger(dst)) for src, dst in files]  # every one a connection of its own
    clock = clock or SimpleNamespace(own=1.0)
    watch = tuple(Inside(clock, run_id, cost) for run_id in ("speed-a", "speed-b"))
    meter = lambda: (clock.own, 0.0)
    measures = {"meter": meter, "outer_meter": meter, "clock": lambda: clock.own, "cores": lambda: 1, "chunk": chunk}
    path = str(tmp_path / book)
    book = TrialBook(path)
    try:
        found = simulated_timing(book, SHA, ("speed-a", "speed-b"), plans or (plan_of("a"), plan_of("b")), books, cl, watch,
                                 (dict(measures), dict(measures)),
                                 **{"enabled": True, "history": (), "listed": lines(feeds=plans or (plan_of("a"), plan_of("b"))), **more})
        return found, book.trials(), files, path
    finally:
        book.close()
        for store, ledger in books:
            store.close()
            ledger.close()


@JOURNALS
@pytest.mark.parametrize("chunk", [1, 2])
def test_the_case_on_real_books_two_arms_alike_five_buy_in_again_rake_1200(tmp_path, journal, chunk):
    found, trials, files, path = ran(tmp_path, journal, chunk)
    assert found.valid is True and found.nets == (NET, NET) == (CASE.nets, CASE.nets) and found.difference == (0,) * 6
    assert found.hands == (2, 2) and found.cost_ms == (500 // chunk, 500 // chunk) == (trials[0][6], trials[1][6])
    assert found.per_hand_ms == (Fraction(250, chunk),) * 2 and found.used_ms == 1000 // chunk
    assert CASE.entries == 26 and written(files) == [(2, 26), (2, 26)]  # both arms: two hands newly stored, 26 entries
    for src, dst in files:
        assert len(rows(src)["hands"]) == 2
        db = sqlite3.connect(dst)
        assert db.execute("SELECT count(*) FROM trajectories").fetchone()[0] == 6
        assert db.execute("SELECT count(*) FROM hands").fetchone()[0] == 2
        db.close()
    book = TrialBook(path)
    seen = audit(book, ())
    assert seen.first_taken is False and seen.used_ms["cash"] == 0 and seen.stops == ()
    book.close()


def written(files):
    found = []
    for src, dst in files:
        db = sqlite3.connect(dst)
        units = db.execute("SELECT (SELECT count(*) FROM tables) + (SELECT count(*) FROM hands)"
                           " + (SELECT count(*) FROM events WHERE type != 'HAND_RESULT')").fetchone()[0]
        db.close()
        found.append((len(rows(src)["hands"]), units))
    return found


@JOURNALS
@pytest.mark.parametrize("how", ["b's store is a's", "b's ledger is a's", "both of b's are a's", "b's store under another name"])
def test_arms_that_do_not_each_have_two_files_of_their_own_begin_nothing(tmp_path, journal, how):
    """P1: b's store opened by a connection of its own on a's file - valid, four hands in the one file; both arms on one
    pair of files - valid, b having written nothing: (2, 26) and (0, 0)."""
    def paths(files):
        (a_src, a_dst), (b_src, b_dst) = files
        if how == "b's store is a's":
            return [files[0], (a_src, b_dst)]
        if how == "b's ledger is a's":
            return [files[0], (b_src, a_dst)]
        if how == "both of b's are a's":
            return [files[0], files[0]]
        if how == "b's store under another name":
            os.symlink(a_src, tmp_path / "alias.db")
            return [files[0], (str(tmp_path / "alias.db"), b_dst)]
        return [(a_src, a_dst), (a_src, a_dst)]

    plans = (plan_of("a"), plan_of("a")) if how.startswith("both") else None
    found, trials, files, _ = ran(tmp_path, journal, paths=paths, plans=plans)
    assert (found.valid, found.reason, found.records, found.cost_ms, trials) == (False, "books_shared", (), (), [])
    assert all(one == (0, 0) for one in written(files))  # no permit, nothing written anywhere


@JOURNALS
@pytest.mark.parametrize("filled", ["both arms", "arm a", "arm b"])
def test_books_that_already_hold_the_case_are_not_timed(tmp_path, journal, filled):
    """P1: both arms' books filled with the case beforehand and handed to another trial book: (0, 0) written by each,
    and a valid timing of a flow that stored and booked nothing."""
    first, _, files, _ = ran(tmp_path, journal)
    assert first.valid is True and written(files) == [(2, 26), (2, 26)]
    for arm in {"both arms": "", "arm a": "b", "arm b": "a"}[filled]:  # that arm gets empty books again
        for name in os.listdir(tmp_path / arm):
            os.remove(tmp_path / arm / name)
    found, trials, files, _ = ran(tmp_path, journal, book="t1.db")
    assert (found.valid, found.reason, found.records, found.cost_ms, trials) == (False, "books_not_empty", (), (), [])
    assert written(files) == [(2, 26) if filled != "arm b" else (0, 0), (2, 26) if filled != "arm a" else (0, 0)]


@JOURNALS
def test_asked_again_nothing_is_dealt_stored_or_booked_again(tmp_path, journal):
    found, trials, files, _ = ran(tmp_path, journal)
    again, rows_again, files, _ = ran(tmp_path, journal)
    assert found.valid is True and again.valid is False and again.reason == "a:run_on_record" and rows_again == trials
    assert [len(rows(src)["hands"]) for src, _ in files] == [2, 2]


def sessions(files):
    """Every session id written to either arm's files, whatever table holds it."""
    found = set()
    for pair in files:
        for file in pair:
            db = sqlite3.connect(file)
            try:
                for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
                    if "session_id" in [row[1] for row in db.execute(f"PRAGMA table_info({table})")]:
                        found |= {row[0] for row in db.execute(f"SELECT DISTINCT session_id FROM {table}")}
            finally:
                db.close()
    return found


@JOURNALS
@pytest.mark.parametrize("then", ["another feed for arm b", "arm b's taken away", "one more", "none for arm b"])
def test_a_feed_put_in_the_caller_s_list_as_the_records_are_read_is_not_what_is_run(tmp_path, journal, then):
    """P1 (review 8174635870): the lines made from the two feed plans; as the records were read, arm b's plan in the
    caller's list was changed for one of another session. Arm b was listed and registered with the first and dealt
    from the second: valid, and `S-changed` in the books. The pairs are fixed before anything is read."""
    from dataclasses import replace

    from .test_t0_timing import spent

    plans = [plan_of("a"), plan_of("b")]
    listed = lines(feeds=tuple(plans))

    def records():
        yield from spent(120_000)
        if then == "another feed for arm b":
            plans[1] = replace(plans[1], session_id="S-changed")
        elif then == "arm b's taken away":
            del plans[1]
        elif then == "one more":
            plans.append(replace(plans[1], session_id="S-changed"))
        else:
            plans[1] = None

    found, trials, files, _ = ran(tmp_path, journal, 2, plans=plans, listed=listed, history=records())
    assert found.valid is True and found.made_up is True and len(trials) == 2
    assert sessions(files) == {"S-t0-a", "S-t0-b"}  # dealt from what was listed, and from nothing else


@JOURNALS
def test_a_feed_changed_before_the_call_is_not_the_one_listed(tmp_path, journal):
    from dataclasses import replace

    from .test_t0_timing import spent

    plans = [plan_of("a"), plan_of("b")]
    listed = lines(feeds=tuple(plans))
    plans[1] = replace(plans[1], session_id="S-changed")
    found, trials, files, _ = ran(tmp_path, journal, 2, plans=plans, listed=listed, history=spent(120_000))
    assert (found.valid, found.reason, trials) == (False, "b:inputs:differs", []) and sessions(files) == set()


# ------------------------------------------------ what reading the arms again costs is counted (review 8177947356)


def read_again_at_a_cost(monkeypatch, clock, at, seconds):
    """The real reading again of an arm, counted; the `at`-th costs `seconds` of the one meter before it answers."""
    from training import t0_timing

    real, calls = t0_timing._reads_again, []

    def reads_again(pair, flow):
        calls.append(1)
        said = real(pair, flow)
        if len(calls) == at:
            clock.own += seconds
        return said

    monkeypatch.setattr(t0_timing, "_reads_again", reads_again)
    return calls


def left_of(path, left=120_000):
    from training.ledger_audit import audit

    from .test_t0_timing import spent

    book = TrialBook(path)
    try:
        return audit(book, spent(left)).left_ms["speed"]
    finally:
        book.close()


@JOURNALS
@pytest.mark.parametrize("at", [None, 1, 2, 3, 4])
def test_every_reading_again_of_an_arm_is_counted_to_an_arm(tmp_path, journal, monkeypatch, at):
    """P1 (review 8177947356): 120000 ms left, two hands a call, 500 ms for both arms. An eighth of a second more at
    one reading again of an arm: 625 ms, by the result and by the book reopened. The arms were read again twice
    more after the last reading, and what the fifth or sixth cost was in no one's count - valid at 500 ms, with
    119500 left. There are four, all counted."""
    from .test_t0_timing import spent

    clock = SimpleNamespace(own=1.0)
    calls = read_again_at_a_cost(monkeypatch, clock, at, 0.125)
    found, trials, _, path = ran(tmp_path, journal, 2, history=spent(120_000), clock=clock)
    used = 500 if at is None else 625
    assert len(calls) == 4 and found.valid is True and found.used_ms == used
    assert [row[0] for row in trials] == ["speed:t0-a", "speed:t0-b"] and left_of(path) == 120_000 - used  # booked once, and all of it


@JOURNALS
@pytest.mark.parametrize("at", [3, 4])
def test_a_reading_again_that_takes_an_arm_past_its_limit_is_no_valid_timing(tmp_path, journal, monkeypatch, at):
    """... and sixty seconds at one of them: arm b is at 60250 ms, past its sixty seconds - no valid timing, and all
    of it booked."""
    from .test_t0_timing import spent

    clock = SimpleNamespace(own=1.0)
    calls = read_again_at_a_cost(monkeypatch, clock, at, 60.0)
    found, trials, _, path = ran(tmp_path, journal, 2, history=spent(120_000), clock=clock)
    assert len(calls) <= 4 and found.valid is False and found.used_ms is None and len(trials) == 2
    assert left_of(path) is None or left_of(path) <= 120_000 - 60_500  # all of it booked - or the book stopped on it


@JOURNALS
@pytest.mark.parametrize("at", [1, 2, 3, 4])
def test_a_reading_again_that_fails_is_no_valid_timing_and_is_not_done_twice(tmp_path, journal, monkeypatch, at):
    from training import t0_timing

    from .test_t0_timing import spent

    real, calls = t0_timing._reads_again, []

    def reads_again(pair, flow):
        calls.append(1)
        return real(pair, flow) and len(calls) != at

    monkeypatch.setattr(t0_timing, "_reads_again", reads_again)
    found, _, _, path = ran(tmp_path, journal, 2, history=spent(120_000))
    assert at <= len(calls) <= 4 and found.valid is False and found.used_ms is None  # and none after the last reading
    assert left_of(path) is None or 0 < 120_000 - left_of(path) <= 500  # what was used, once


# ---------------------------------------- nothing is opened or read after the last reading (review 8178472751)


def raw_at_a_cost(monkeypatch, clock, at, seconds):
    """The real reading of a file whole, counted wherever it is called from; the `at`-th costs `seconds` first."""
    from training import chunk_handover, t0_timing

    real, calls = chunk_handover._raw, []

    def raw(path):
        calls.append(1)
        said = real(path)
        if len(calls) == at:
            clock.own += seconds
        return said

    monkeypatch.setattr(chunk_handover, "_raw", raw)
    monkeypatch.setattr(t0_timing, "_raw", raw)
    return calls


@JOURNALS
def test_every_whole_reading_of_an_arm_s_file_is_counted_to_an_arm(tmp_path, journal, monkeypatch):
    """P1 (review 8178472751): after the last reading each arm's files were marked once more by reading every page
    of the four of them, on connections opened for it: an eighth of a second at the 27th of 30 such readings was
    in no one's count. Whatever reading of a file it is that costs it, it is booked - and after the last reading
    no file is opened: which files they are and when each was last written is all that is looked at."""
    from .test_t0_timing import spent

    (tmp_path / "plain").mkdir()
    clock = SimpleNamespace(own=1.0)
    calls = raw_at_a_cost(monkeypatch, clock, None, 0)
    found, _, _, path = ran(tmp_path / "plain", journal, 2, history=spent(120_000), clock=clock)
    assert found.valid is True and found.used_ms == 500 and left_of(path) == 119_500
    every = len(calls)
    assert every >= 20
    for at in range(1, every + 1):
        (tmp_path / str(at)).mkdir()
        clock = SimpleNamespace(own=1.0)
        del calls[:]
        monkeypatch.undo()
        calls = raw_at_a_cost(monkeypatch, clock, at, 0.125)
        found, _, _, path = ran(tmp_path / str(at), journal, 2, history=spent(120_000), clock=clock)
        assert (len(calls), found.valid, found.used_ms, left_of(path)) == (every, True, 625, 119_375), at


@JOURNALS
def test_a_whole_reading_that_takes_arm_b_past_its_limit_is_no_valid_timing(tmp_path, journal, monkeypatch):
    """... and sixty seconds at the last of them: arm b at 60250 ms - no valid timing, 60500 booked."""
    from .test_t0_timing import spent

    (tmp_path / "plain").mkdir()
    clock = SimpleNamespace(own=1.0)
    calls = raw_at_a_cost(monkeypatch, clock, None, 0)
    ran(tmp_path / "plain", journal, 2, history=spent(120_000), clock=clock)
    every = len(calls)
    monkeypatch.undo()
    clock = SimpleNamespace(own=1.0)
    calls = raw_at_a_cost(monkeypatch, clock, every, 60.0)
    found, trials, _, path = ran(tmp_path, journal, 2, history=spent(120_000), clock=clock)
    assert len(calls) == every and found.valid is False and found.used_ms is None and len(trials) == 2
    assert left_of(path) in (None, 59_500)  # all of it booked - or the book stopped on it


# ------------------------------------------------------------- after the permit, called here (review 8193721090)


def stream_drawn(flow):
    flow._deal.agents[0]._stream.random()


def stream_another(flow):
    from random import Random

    flow._deal.agents[0]._stream = Random(107)


def accounts_crossed(flow):
    from .test_entries_read import other_accounts

    other_accounts(flow)


def at_the_arm(monkeypatch, arm, change, when):
    """`change(flow)` at arm's first call: before it is made ("before"), or when its first permit has been given."""
    real, seen = Inside.call, []

    def call(self, step, args, *more):
        if self.run_id != ("speed-a", "speed-b")[arm] or (seen and when != "second") or len(seen) > 1:
            return real(self, step, args, *more)
        seen.append(1)
        if when == "second":
            if len(seen) == 2:
                change(step.__self__.flow)
            return real(self, step, args, *more)
        flow, permit, given = step.__self__.flow, args[-1], []
        if when == "before":
            change(flow)
            return real(self, step, args, *more)

        def asked(*said):
            answer = permit(*said)
            if answer is True:
                given.append(1)
                if len(given) == 1:
                    change(flow)
            return answer

        return real(self, step, (*args[:-1], asked), *more)

    monkeypatch.setattr(Inside, "call", call)


def hands_in(files):
    had = []
    for store, _ in files:
        db = sqlite3.connect(store)
        try:
            had.append(db.execute("SELECT count(*) FROM hands").fetchone()[0])
        finally:
            db.close()
    return had


@pytest.mark.parametrize("change", [stream_drawn, stream_another, accounts_crossed])
@pytest.mark.parametrize("arm, chunk", [(0, 2), (1, 1), (0, 1), (1, 2)])
def test_an_arm_s_table_changed_when_its_first_permit_is_given_deals_and_writes_nothing(tmp_path, monkeypatch, change, arm, chunk):
    """The permit is for the hand as it stood when it was asked: a seat's stream drawn from once more, or another,
    or the accounts the table settles to each other's, once the permit is given - the hand is not dealt, no permit
    follows, the arm's table is not written and there is no valid result. The permit stays used. Arm a's failing
    starts no arm b; arm b's leaves arm a's two hands."""
    at_the_arm(monkeypatch, arm, change, "given")
    found, trials, files, _ = ran(tmp_path, "WAL", chunk=chunk)
    assert found.valid is False and found.cost_ms == () and found.nets == (), found.reason
    assert [row[5] for row in trials] == [2, 1][1 - arm:] and hands_in(files) == [2 * arm, 0]


@pytest.mark.parametrize("arm, chunk", [(0, 2), (1, 1)])
def test_an_arm_s_table_set_to_other_accounts_before_its_first_call_gets_no_permit(tmp_path, monkeypatch, arm, chunk):
    at_the_arm(monkeypatch, arm, accounts_crossed, "before")
    found, trials, files, _ = ran(tmp_path, "WAL", chunk=chunk)
    assert found.valid is False and found.cost_ms == () and found.nets == (), found.reason
    assert [row[5] for row in trials] == [2, 0][1 - arm:] and hands_in(files) == [2 * arm, 0]


@pytest.mark.parametrize("arm", [0, 1])
def test_a_feed_plan_that_cannot_be_written_down_begins_neither_arm(tmp_path, arm):
    """A number of hands that is 2.0 and not 2: no plan an order can carry. Said so before either arm is begun -
    by a code, not by raising - and nothing is registered."""
    from dataclasses import replace

    plans = [plan_of("a"), plan_of("b")]
    plans[arm] = replace(plans[arm], planned_hands=2.0)
    found, trials, files, _ = ran(tmp_path, "WAL", plans=tuple(plans))
    assert (found.valid, found.reason) == (False, f"{'ab'[arm]}:bad_plan") and trials == [] and hands_in(files) == [0, 0]


# ------------------------------------------------------------- the hands after the first (review 8194249020)


def later_seed_another(flow):
    flow._seeds = (60, 62)


def later_seed_gone(flow):
    flow._seeds = (60,)


def a_seed_more(flow):
    flow._seeds = (60, 61, 62)


@pytest.mark.parametrize("change", [later_seed_another, later_seed_gone, a_seed_more])
@pytest.mark.parametrize("arm", [0, 1])
def test_an_arm_whose_later_seeds_are_changed_when_its_first_permit_is_given_deals_and_writes_nothing(tmp_path, monkeypatch, change, arm):
    """The first hand's seed as it was; the second another, gone, or one more after it - the list and the plan as
    they were. The table's whole schedule is what it began with or no hand is dealt: one permit stays used, no
    second, and the arm's table is not written - not, as it was, both hands and then a failure."""
    at_the_arm(monkeypatch, arm, change, "given")
    found, trials, files, _ = ran(tmp_path, "WAL", chunk=2)
    assert found.valid is False and found.cost_ms == () and found.nets == (), found.reason
    assert [row[5] for row in trials] == [2, 1][1 - arm:] and hands_in(files) == [2 * arm, 0]


@pytest.mark.parametrize("change", [stream_drawn, stream_another])
@pytest.mark.parametrize("arm", [0, 1])
def test_an_arm_s_seat_changed_between_its_two_calls_gets_no_second_permit(tmp_path, monkeypatch, change, arm):
    """A hand to a call: the first call done, and before the second is made a seat's stream is drawn from once
    more, or is another. The second hand goes on from what the first left or is not dealt: no second permit, the
    arm's table not settled, no valid result - not, as it was, a valid timing with every seat's difference nought."""
    at_the_arm(monkeypatch, arm, change, "second")
    found, trials, files, _ = ran(tmp_path, "WAL", chunk=1)
    assert found.valid is False and found.cost_ms == () and found.nets == (), found.reason
    assert [row[5] for row in trials] == [2, 1][1 - arm:] and hands_in(files) == [2 * arm, 0]


@pytest.mark.parametrize("hands", [True, "2", 0, 1, 3, 2.0])
@pytest.mark.parametrize("arm", [0, 1])
def test_a_feed_plan_of_another_number_of_hands_begins_neither_arm(tmp_path, arm, hands):
    """... and a number of hands that can be written down and is not the case's two - True, "2", 0, 1, 3: what the
    table would refuse at its first hand is said before either arm is registered."""
    from dataclasses import replace

    plans = [plan_of("a"), plan_of("b")]
    plans[arm] = replace(plans[arm], planned_hands=hands)
    found, trials, files, _ = ran(tmp_path, "WAL", plans=tuple(plans))
    assert (found.valid, found.reason) == (False, f"{'ab'[arm]}:bad_plan") and trials == [] and hands_in(files) == [0, 0]


# ------------------------------------------------------------- the opening, and what is gone on with (8195055113)


def button_moved(flow):
    flow._run = (*flow._run[:2], 4, *flow._run[3:])


def first_seat_another_s(flow):
    flow._lineup = (flow._lineup[1], *tuple(flow._lineup)[1:])


def first_stream_another(flow):
    flow._streams = (107, *tuple(flow._streams)[1:])


@pytest.mark.parametrize("change", [button_moved, first_seat_another_s, first_stream_another])
@pytest.mark.parametrize("arm, chunk", [(0, 2), (1, 1)])
def test_an_arm_s_table_changed_before_it_is_begun_gets_no_permit(tmp_path, monkeypatch, change, arm, chunk):
    """Called here, the table is begun at its first call - from what it then holds. Its button, the snapshot of
    its first seat or that seat's stream, changed before: the table to be begun is not the case's, and no permit is
    given - not, as it was, two hands settled to other seats and then refused."""
    at_the_arm(monkeypatch, arm, change, "before")
    found, trials, files, _ = ran(tmp_path, "WAL", chunk=chunk)
    assert found.valid is False and found.cost_ms == () and found.nets == (), found.reason
    assert [row[5] for row in trials] == [2, 0][1 - arm:] and hands_in(files) == [2 * arm, 0]


def later_seed_of_another_kind(flow):
    flow._seeds = (60, 61.0)


@pytest.mark.parametrize("arm", [0, 1])
def test_a_later_seed_that_equals_the_case_s_and_is_not_it_gets_no_second_permit(tmp_path, monkeypatch, arm):
    at_the_arm(monkeypatch, arm, later_seed_of_another_kind, "given")
    found, trials, files, _ = ran(tmp_path, "WAL", chunk=2)
    assert found.valid is False and found.cost_ms == () and found.nets == (), found.reason
    assert [row[5] for row in trials] == [2, 1][1 - arm:] and hands_in(files) == [2 * arm, 0]


def referee_gone(flow):
    flow._deal = None


@pytest.mark.parametrize("arm", [0, 1])
def test_a_table_that_has_begun_and_has_no_referee_is_not_begun_again(tmp_path, monkeypatch, arm):
    at_the_arm(monkeypatch, arm, referee_gone, "second")
    found, trials, files, _ = ran(tmp_path, "WAL", chunk=1)
    assert found.valid is False and found.cost_ms == () and found.nets == (), found.reason
    assert [row[5] for row in trials] == [2, 1][1 - arm:] and hands_in(files) == [2 * arm, 0]


def test_a_table_copied_whole_goes_on_and_one_copied_flat_does_not():
    """What is noted of a table is noted of that table: a copy made whole is noted as it is made, when the table
    stands where its last hand left it; a flat copy is a table of which nothing is noted, and deals no hand."""
    import copy

    from training import cash_flow

    class Table(cash_flow.FullFlow):
        def __init__(self):
            self._deal, self._at, self._seeds, self._hands = SimpleNamespace(agents=[]), {"stacks": [1]}, (60, 61), []

    table = Table()
    cash_flow._LEFT[table] = (cash_flow._playing(table._deal, table._at), cash_flow._exact(table._seeds))
    assert cash_flow._LEFT.get(copy.deepcopy(table)) is not None and cash_flow._LEFT.get(copy.copy(table)) is None
    assert copy.copy(table)._next(lambda: True) == "inputs_changed"
    table._seeds = (60, 61.0)
    assert cash_flow._LEFT.get(copy.deepcopy(table)) is None


# ------------------------------------------------------------- the table as it is made (review 8195947181)


def cap_lowered(flow):
    from dataclasses import replace

    run = flow._run
    flow._run = (*run[:3], replace(run[3], cap=500) if hasattr(run[3], "cap") else {**run[3], "cap": 500})


def as_it_is_made(monkeypatch, arm, change):
    """`change(flow)` on the arm's table when it has just been made, before the entry reads anything off it."""
    from training import t0_timing

    real = t0_timing.TableRun

    def made(*args, **more):
        table = real(*args, **more)
        if more["trial_id"] == f"speed:t0-{'ab'[arm]}":
            change(table.flow)
        return table

    monkeypatch.setattr(t0_timing, "TableRun", made)


@pytest.mark.parametrize("change", [button_moved, first_seat_another_s, first_stream_another, cap_lowered, later_seed_another])
@pytest.mark.parametrize("arm", [0, 1])
def test_an_arm_s_table_that_is_not_the_case_s_as_it_is_made_is_not_registered(tmp_path, monkeypatch, change, arm):
    """What the entry holds its table to is the case, said before anything is read off the table: a table whose
    button, first seat, first stream, rules or schedule are others when it has just been made was what the entry
    noted, and then went by. The arm is not registered, no permit is given and nothing is written."""
    as_it_is_made(monkeypatch, arm, change)
    found, trials, files, _ = ran(tmp_path, "WAL", chunk=2)
    assert found.valid is False and found.cost_ms == () and found.nets == () and found.reason == f"{'ab'[arm]}:inputs_changed", found.reason
    assert [row[5] for row in trials] == [2][:arm] and hands_in(files) == [2 * arm, 0]
