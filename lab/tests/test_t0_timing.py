"""CASH-04D: the fixed T0 timing case, read with made-up readings. Nothing is timed here.

Issue #1, plan 8153211340. The settling is a stand-in (the real books are in test_t0_timing_store.py); the
supervisor calls the step in this process; the meter and the clock are numbers.
"""

import dataclasses
import json
import sqlite3
from dataclasses import replace
from fractions import Fraction
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from database.referee_rebuy_deal import Rebuy, deal_rebuy_session
from training import cash_flow
from training.first_trial_drill import FIRST_BUDGET
from training.ledger_audit import ON_RECORD, Earlier, audit
from training.prestart_check import Listed
from training.t0_entry import Plan, charge_after, run_t0
from training.t0_timing import (
    ARMS,
    CALLER,
    CASE,
    MISSING,
    SHOVE,
    Timing,
    arm_inputs,
    simulated_timing,
    timing,
)
from training.trial_guard import Budget, Roles, Supervised, TrialBook

from .test_cash_scenarios import check, settle
from .test_referee_rebuy_ledger import FUNDING, NET, RUN
from .test_referee_record import RULES
from .test_seat_table import table

pytestmark = pytest.mark.usefixtures("stand_in_books", "stand_in_calls")

SHA = "f" * 40
FEED = SimpleNamespace(session_id="S", seats=tuple((seat, f"P{seat}") for seat in range(6)), first_hand_seq=2)


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "t0.db")


class Inside:
    """A supervisor that calls the step here; each call shows `cost` seconds more of this process on the one meter."""

    def __init__(self, clock, run_id, cost):
        self.task, self.version, self.run_id, self.clock, self.cost, self.calls = CASE.task, SHA, run_id, clock, cost, []
        self.system, self.records = SimpleNamespace(run_id=run_id), []  # CASH-06B: the run its groups are made under; no call yet

    def missing(self):
        return ()

    def ready(self):
        return True

    def call(self, step, args, cpu_left, wall_left):
        try:
            value = step(*args)
        except Exception:  # noqa: BLE001
            self.clock.own += self.cost
            self.calls.append("raised")
            return Supervised("raised", None, True, 0)
        self.clock.own += self.cost
        self.calls.append(value)
        return Supervised("returned", value, True, 0)


def lines(run_ids=("speed-a", "speed-b"), feeds=None, version=SHA, depends_on=(), **change):
    """The two arms as a list would have them (CASH-06B); `change` is of arm b's line."""
    feeds = feeds or (FEED, FEED)
    found = [Listed("speed", CASE.task, version, run_ids[number], f"speed:t0-{arm}", depends_on, arm_inputs(arm, feeds[number]),
                    CASE.budget.cpu_seconds, CASE.budget.hands) for number, arm in enumerate(ARMS)]
    return found[0], replace(found[1], **change)


def ran(path, costs=(0.25, 0.25), chunk=1, run_ids=("speed-a", "speed-b"), settling=settle, before=None, **more):
    clock = SimpleNamespace(own=1.0, kids=0.0, late=0.0)  # `late`: what the wall clock is ahead of the processor
    watch = tuple(Inside(clock, run_id, cost) for run_id, cost in zip(run_ids, costs, strict=True))
    if "under" in more:  # the run arm b's groups are really made under
        watch[1].system.run_id = more.pop("under")
    clock.counted, clock.less, clock.shown = 0, {}, {}  # the meter's readings, counted; `less`: what a test has one of them show less by

    def meter():
        clock.counted += 1
        if clock.counted in clock.shown:  # what a test has this one reading do, or be
            said = clock.shown[clock.counted]
            return said(clock) if callable(said) else said
        own, kids = clock.less.get(clock.counted, (0.0, 0.0))
        return clock.own - own, clock.kids - kids

    clock.reads, clock.said = 0, {}  # the wall clock's readings, counted; `said`: what a test has one of them answer

    def wall():
        clock.reads += 1
        if callable(clock.said.get(clock.reads)):
            clock.said[clock.reads](clock)
        return clock.said.get(clock.reads, clock.own + clock.late) if not callable(clock.said.get(clock.reads)) else clock.own + clock.late

    measures = {"meter": meter, "outer_meter": meter, "clock": wall, "cores": lambda: 1, "chunk": chunk}
    book = TrialBook(path)
    if before is not None:
        before(clock, book)
    try:
        with patch.object(cash_flow, "settle_run", settling), patch.object(cash_flow, "check_session", check):
            # CASH-06B: a fixture's records go in by the entry for fixtures, and what comes back says so; `made_up=False`
            # asks the project's own entry, which is bound to the project's records whatever it is handed.
            entry = simulated_timing if more.pop("made_up", True) else timing
            found = entry(book, SHA, run_ids, (FEED, FEED), ((None, None), (None, None)), None, watch, (dict(measures), dict(measures)),
                          **{"enabled": True, "history": (), "listed": lines(run_ids), **more})
            assert found.made_up is (entry is simulated_timing)
        try:
            trials = book.trials()
        except Exception:  # noqa: BLE001 - a test that closed the book under the timing
            trials = None
        return found, trials, watch, clock
    finally:
        book.close()


def test_the_case_is_the_six_seat_run_of_seeds_60_and_61_dealt_by_the_seats_own_decisions():
    assert (CASE.funding, CASE.rules, CASE.seeds, CASE.button, CASE.nets) == (FUNDING, RULES, (60, 61), 5, NET)
    assert CASE.lineup == (SHOVE.id,) + (CALLER.id,) * 5 and CASE.budget == Budget(60, 2) and ARMS == ("a", "b")
    dealt = deal_rebuy_session(CASE.table, CASE.funding, CASE.button, CASE.rules, CASE.seeds, table((SHOVE,) + (CALLER,) * 5, CASE.streams))
    assert dealt == RUN and dealt.hands == RUN.hands  # hand for hand the scripted run: seat 0 all in, everyone calls, twice
    assert dealt.rebuys == tuple(Rebuy(2, seat, 20000, 480000, 460000) for seat in CASE.again) and CASE.again == (0, 2, 3, 4, 5)
    assert dealt.rake_cents == CASE.rake == 1200 and sum(CASE.nets) == -1200
    assert not set(CASE.seeds) & set(CASE.apart)


def test_closed_by_default_nothing_is_opened_registered_or_called(path):
    class Untouched:
        def __getattr__(self, name):
            raise AssertionError(f"touched: {name}")

    nothing = Untouched()
    for more in ({}, {"enabled": False}, {"enabled": 1}, {"enabled": "yes"}):
        assert timing(nothing, SHA, nothing, nothing, nothing, nothing, nothing, nothing, **more) == Timing(False, "closed")
    assert Timing(False, "closed").missing == MISSING and len(MISSING) == 6


@pytest.mark.parametrize("chunk", [1, 2])
@pytest.mark.parametrize("costs", [(0.25, 0.25), (0.125, 0.5)])
def test_two_arms_of_one_lineup_differ_at_no_seat_and_the_cost_read_adds_up(path, chunk, costs):
    found, trials, watch, _ = ran(path, costs, chunk)
    assert found.valid is True and found.reason is None and found.nets == (NET, NET) and found.difference == (0,) * 6
    calls = 2 // chunk
    wanted = tuple(round(cost * 1000) * calls for cost in costs)  # made-up: so many calls at so much - no machine's time
    assert found.hands == (2, 2) and found.cost_ms == wanted == (trials[0][6], trials[1][6]) == found.trial_ms
    assert found.per_hand_ms == tuple(Fraction(ms, 2) for ms in wanted) and all(type(x) is Fraction for x in found.per_hand_ms)
    assert [len(one.calls) for one in watch] == [calls, calls] and [row[5] for row in trials] == [2, 2]
    assert found.used_ms == sum(wanted)  # the speed share: both trials, and nothing beside them here
    assert [row[0] for row in trials] == ["speed:t0-a", "speed:t0-b"] and [one.plan.kind for one in found.records] == ["speed", "speed"]


def test_a_timing_does_not_take_the_first_trial_s_start_or_the_cash_share(path):
    found, _, _, clock = ran(path)
    assert found.valid is True
    book = TrialBook(path)
    seen = audit(book, ())
    assert seen.first_taken is False and seen.used_ms["cash"] == 0 and seen.used_ms["speed"] == 1000 and seen.stops == ()
    assert book._db.execute("SELECT count(*) FROM once").fetchall() == [(0,)]
    # and the first small trial can still be registered in this book afterwards
    watch = Inside(clock, "run-1", 0.25)
    watch.task = "CASH-03 first trial"
    meter = lambda: (clock.own, 0.0)
    first = run_t0(Plan("cash", watch.task, SHA, "run-1", path, enabled=True, first=True), book, "a", Budget(10, 1),
                   Roles((1,), (2,), ("x",), ("y",)), lambda *args: 0, supervisor=watch, meter=meter, outer_meter=meter,
                   clock=lambda: clock.own, cores=lambda: 1)
    assert first.outcome.status == "completed" and audit(book, ()).first_taken is True
    book.close()


def test_bound_to_the_records_on_file_a_timing_is_refused_for_the_speed_share_is_not_known(path):
    found, trials, watch, _ = ran(path, history=ON_RECORD)
    assert (found.valid, found.reason, trials) == (False, "a:balance_unknown", []) and [one.calls for one in watch] == [[], []]
    assert found.records == ()  # known before either arm is begun


def test_arms_that_are_not_two_runs_of_their_own_start_nothing(path):
    assert ran(path, run_ids=("speed-a", "speed-a"))[0] == Timing(False, "bad_arms", made_up=True)
    book = TrialBook(path)
    meter = lambda: (1.0, 0.0)
    given = {"meter": meter, "outer_meter": meter, "clock": lambda: 1.0}
    none = ((None, None), (None, None))
    try:
        shared = (object(), object())
        ask = lambda books=none, measures=(given, given), history=(): timing(
            book, SHA, ("a", "b"), (FEED, FEED), books, None, (None, None), measures, enabled=True, history=history)
        assert ask(books=(shared, shared)) == Timing(False, "books_unreadable")
        assert ask(measures=({**given, "history": ()}, given)) == Timing(False, "bad_arms")
        assert ask(measures=({**given, "outer_start": ((1.0, 0.0), 1.0)}, given)) == Timing(False, "bad_arms")
        assert ask(measures=({}, given)) == Timing(False, "bad_arms")  # no readers: no start to charge from
        assert ask(history=5) == Timing(False, "bad_history")
        assert book.trials() == []
    finally:
        book.close()


@pytest.mark.parametrize("arm", [0, 1])
def test_an_arm_that_does_not_settle_as_the_case_stops_the_timing_without_a_cost(path, arm):
    asked = []

    def settling(dealt, plan, funding, store, ledger, api):
        asked.append(1)
        found = settle(dealt, plan, funding, store, ledger, api)
        if len(asked) != arm + 1:
            return found
        scores = (replace_net(found.scores[0], found.scores[0].net_cents + 1), *found.scores[1:])
        return SimpleNamespace(ok=True, code="complete", scores=scores, rake_cents=found.rake_cents)

    found, trials, _, _ = ran(path, settling=settling)
    assert found.valid is False and found.reason.startswith("ab"[arm] + ":") and found.cost_ms == () and found.per_hand_ms == ()
    assert len(trials) == arm + 1 and len(found.records) == arm + 1


def replace_net(score, net):
    return SimpleNamespace(**{**vars(score), "net_cents": net})


def test_an_arm_cut_short_or_refused_is_no_timing(path):
    found, trials, watch, _ = ran(path, costs=(40.0, 0.25))  # the first arm's second hand would pass its sixty seconds
    assert found.valid is False and found.reason.startswith("a:") and len(found.records) == 1 and watch[1].calls == []
    assert found.cost_ms == () and found.used_ms is None and trials[0][5] < 2
    again, rows, _, _ = ran(path)  # the same run ids again: refused, nothing run again
    assert again.valid is False and again.reason.startswith("a:") and rows == trials


def test_a_record_is_a_plain_frozen_thing():
    with pytest.raises(AttributeError):
        Timing(False, "closed").valid = True
    assert replace(CASE, hands=3) != CASE


# ------------------------------------------------------------------------------------------------- #59's trial, on a temporary book


def test_the_first_trial_of_hand_8_and_hand_28_is_the_same_whatever_the_evaluation_s_chunk(tmp_path):
    """Four permits of training, ninety tables of evaluation: chunks (4, 7) and (4, 180) must agree on the nets, the
    snapshot that was frozen and the report - and on what was booked, hand for hand."""
    from training.candidate_update import load_update

    from .test_cash_trial import BETTER, Made

    found = {}
    for chunk in ((4, 7), (4, 180)):
        (tmp_path / str(chunk[1])).mkdir()
        made = Made(tmp_path / str(chunk[1]), labels=BETTER)
        assert BETTER == ("hand-8", "hand-28")
        trial, rows = made.run(chunk=chunk)
        assert trial.valid is True and (rows[0][5], rows[1][5]) == (4, 180) and len(made.training.permits) == 4
        assert len(made.watch[0].calls) == 1 and len(made.watch[1].calls) == -(-180 // chunk[1])
        update = load_update(trial.update_text)
        found[chunk] = ((update.parent_net, update.trial_net), trial.update_text, trial.candidate, trial.kept, trial.report,
                        [row[:6] for row in rows])
    assert found[(4, 7)] == found[(4, 180)] and found[(4, 7)][0] == (3160, 14613) and found[(4, 7)][3] is True


# ------------------------------------------------------------------------------------------------- review 8156797047


class Slow:
    """Records, none of them, that cost their reader time."""

    def __init__(self, clock, seconds):
        self.clock, self.seconds, self.read = clock, seconds, 0

    def __iter__(self):
        self.read += 1
        self.clock.own += self.seconds
        return iter(())


def used(path, history=()):
    book = TrialBook(path)
    try:
        return audit(book, history).used_ms["speed"]
    finally:
        book.close()


def test_what_reading_the_records_costs_is_arm_a_s(path):
    """P1: 125 ms spent reading the records were nobody's: 1000 where 1125 was spent."""
    slow = []
    found, trials, _, _ = ran(path, before=lambda clock, book: slow.append(Slow(clock, 0.125)), history=Lazy(slow))
    assert found.valid is True and slow[-1].read == 1
    assert found.cost_ms == (625, 500) and found.trial_ms == (625, 500) and found.per_hand_ms == (Fraction(625, 2), Fraction(250))
    assert found.used_ms == 1125 == used(path) and trials[0][6] == 625


class Lazy:
    """The records of the Slow made last - the clock is only there once the run is being set up."""

    def __init__(self, made):
        self.made = made

    def __iter__(self):
        return iter(self.made[-1])


def test_records_that_take_arm_a_s_whole_budget_to_read_leave_no_permit_and_no_cost(path):
    slow = []
    found, trials, watch, _ = ran(path, before=lambda clock, book: slow.append(Slow(clock, 61.0)), history=Lazy(slow))
    assert found.valid is False and found.reason.startswith("a:") and [one.calls for one in watch] == [[], []]
    assert found.cost_ms == () and trials[0][5] == 0 and trials[0][6] >= 60_000 and used(path) >= 61_000  # what is known is kept


def evidence_costing(monkeypatch, arm, spend):
    """`FullFlow.verified_evidence` as it is, and `spend(clock)` done before it answers - for the arm named."""
    from training.cash_flow import FullFlow

    real, state = FullFlow.verified_evidence, {}

    def verified(self, expected):
        found = real(self, expected)
        if self._trial_id == f"speed:t0-{arm}":
            spend(state["clock"])
        return found

    monkeypatch.setattr(FullFlow, "verified_evidence", verified)
    return lambda clock, book: state.update(clock=clock, book=book)


@pytest.mark.parametrize("arm", ["a", "b"])
@pytest.mark.parametrize("count", ["own", "kids"])
def test_what_checking_an_arm_s_evidence_costs_is_that_arm_s(path, monkeypatch, arm, count):
    """P1: 125 ms in the check of b's evidence were in no account; in a's, they were booked to b."""
    before = evidence_costing(monkeypatch, arm, lambda clock: setattr(clock, count, getattr(clock, count) + 0.125))
    found, trials, _, clock = ran(path, before=before)
    cost = (625, 500) if arm == "a" else (500, 625)
    assert found.valid is True and found.cost_ms == cost and found.trial_ms == (500, 500) == (trials[0][6], trials[1][6])
    assert found.per_hand_ms == tuple(Fraction(ms, 2) for ms in cost) and found.used_ms == 1125 == used(path)
    # whoever takes the book over next is not charged it again, and neither is the timing
    book = TrialBook(path)
    watch = Inside(clock, "run-1", 0.25)
    meter = lambda: (clock.own, clock.kids)
    later = run_t0(Plan("cash", CASE.task, SHA, "run-1", path, enabled=True), book, "x", Budget(10, 1), Roles((1,), (2,), ("x",), ("y",)),
                   lambda *args: 0, supervisor=watch, meter=meter, outer_meter=meter, clock=lambda: clock.own + clock.late, cores=lambda: 1)
    assert later.outcome.status == "completed" and audit(book, ()).used_ms["speed"] == 1125
    book.close()


@pytest.mark.parametrize("arm", ["a", "b"])
@pytest.mark.parametrize("what", ["sixty seconds of processor", "sixty-one seconds on the wall clock alone"])
def test_an_arm_that_goes_over_its_budget_after_its_trial_is_no_timing(path, monkeypatch, arm, what):
    """P1: sixty seconds more in the check of b's evidence, or sixty-one on the wall clock: valid, `over=False`."""
    spend = (lambda clock: setattr(clock, "own", clock.own + 60.0)) if what.startswith("sixty seconds") else \
        (lambda clock: setattr(clock, "late", clock.late + 61.0))
    found, _, watch, _ = ran(path, before=evidence_costing(monkeypatch, arm, spend))
    assert (found.valid, found.reason, found.cost_ms, found.per_hand_ms, found.used_ms) == (False, f"{arm}:over", (), (), None)
    assert len(found.records) == "ab".index(arm) + 1 and (watch[1].calls == []) is (arm == "a")
    if what.startswith("sixty seconds"):
        assert used(path) == 60_500 + (500 if arm == "b" else 0)  # booked all the same, to the arm it was spent on


def test_an_arm_whose_evidence_fails_is_still_charged_what_the_check_cost(path, monkeypatch):
    from training.cash_flow import FullFlow
    from training.hand_evidence import BadEvidence

    real, state = FullFlow.verified_evidence, {}

    def verified(self, expected):
        if self._trial_id == "speed:t0-b":
            state["clock"].own += 0.125
            raise BadEvidence("MARK-3")
        return real(self, expected)

    monkeypatch.setattr(FullFlow, "verified_evidence", verified)
    found, _, _, _ = ran(path, before=lambda clock, book: state.update(clock=clock))
    assert (found.valid, found.reason, found.cost_ms) == (False, "b:MARK-3", ()) and used(path) == 1125


@pytest.mark.parametrize("how", ["the book is closed", "the last look fails", "the last look finds a stop", "the last look finds another sum"])
def test_no_cost_is_given_out_when_the_book_cannot_be_read_back_whole(path, monkeypatch, how):
    """P1: the book's connection closed after b's evidence, or the last audit failing or finding a stop: valid, a cost
    a hand for both arms, `used_ms=None`."""
    import sqlite3

    import training.t0_timing as module

    real, looks, state = module.audit, [], {}

    def looked(book, history, **how_far):
        looks.append(1)
        found = real(book, history, **how_far)
        if len(looks) < 2 or how == "the book is closed":
            return found
        if how == "the last look fails":
            raise sqlite3.OperationalError("MARK-5")
        if how == "the last look finds a stop":
            return replace(found, stops=(("halted", "MARK-5"),))
        return replace(found, used_ms={**found.used_ms, "speed": found.used_ms["speed"] + 1})

    monkeypatch.setattr(module, "audit", looked)
    before = lambda clock, book: state.update(book=book)
    if how == "the book is closed":
        before = evidence_costing(monkeypatch, "b", lambda clock: state["book"].close())
        hook = before

        def before(clock, book):
            hook(clock, book)
            state.update(book=book)
    found, _, _, _ = ran(path, before=before)
    assert found.valid is False and found.cost_ms == () and found.per_hand_ms == () and found.used_ms is None
    assert found.reason == ("book_differs" if how.endswith("another sum") else "b:book_differs") and len(found.records) == 2


@pytest.mark.parametrize("taken, reason", [("speed-b", "b:run_on_record"), ("speed:t0-b", "b:trial_on_record"),
                                           ("speed-a", "a:run_on_record"), ("speed:t0-a", "a:trial_on_record")])
def test_a_name_of_either_arm_on_record_begins_neither(path, taken, reason):
    """P2: arm b's run id was on record: arm a was run, its two permits given and its hands written, before that was said."""
    from training.ledger_audit import Earlier

    record = Earlier("speed", "older", SHA, taken, 30, True)
    found, trials, watch, _ = ran(path, history=(record,))
    assert (found.valid, found.reason, found.records, trials) == (False, reason, (), []) and [one.calls for one in watch] == [[], []]
    free, trials, _, _ = ran(path, history=(Earlier("speed", "older", SHA, "speed-c", 30, True),))
    assert free.valid is True and len(trials) == 2 and free.used_ms == 1000


# ------------------------------------------------------------------------------------------------- review 8157444699


@pytest.mark.parametrize("run_ids, reason", [(("speed-a", "speed:t0-a"), "b:names_cross"), (("speed:t0-b", "speed-b"), "b:names_cross"),
                                             (("speed:t0-a", "speed-b"), "b:names_cross"), (("speed-a", "speed:t0-b"), "b:names_cross")])
def test_one_arm_s_run_called_as_a_trial_of_the_timing_is_begins_neither(path, run_ids, reason):
    """P2: arm b's run called as arm a's trial is: arm a's two hands were dealt before that was said."""
    found, trials, watch, _ = ran(path, run_ids=run_ids)
    assert (found.valid, found.reason, found.records, trials) == (False, reason, (), []) and [one.calls for one in watch] == [[], []]


def b_starts_at(path, monkeypatch, what="wall"):
    """Arm b's first reading of the wall clock: the one after arm a is closed."""
    import training.t0_timing as module

    real, at, state = module.charge_after, [], {}
    counted = state.setdefault("counted", [])

    def charged(book, run_id, meter, **more):
        found = real(book, run_id, meter, **more)
        at.append(state["clock"].reads + 1)
        counted.append(state["clock"].counted + 1)
        return found

    monkeypatch.setattr(module, "charge_after", charged)
    found, _, _, _ = ran(path, before=lambda clock, book: state.update(clock=clock))
    monkeypatch.setattr(module, "charge_after", real)
    assert found.valid is True
    return at[0] if what == "wall" else counted[0]


@pytest.mark.parametrize("more", [60.0, 61.0])
def test_a_wall_clock_that_is_at_arm_b_s_limit_by_its_second_reading_gives_b_no_permit(tmp_path, monkeypatch, more):
    """P1: b's first reading 1.5, and sixty seconds more from its second on: both of b's permits were given before
    `b:over` was said - b was timed from its entry's reading, not from the timing's."""
    first = b_starts_at(str(tmp_path / "way.db"), monkeypatch)

    def before(clock, book):
        clock.said[first + 1] = lambda clock: setattr(clock, "late", clock.late + more)

    found, trials, watch, _ = ran(str(tmp_path / "t0.db"), before=before)
    assert found.valid is False and found.reason.startswith("b:") and found.cost_ms == () and watch[1].calls == []
    assert len(watch[0].calls) == 2 and trials[0][5] == 2 and (len(trials) == 1 or trials[1][5] == 0)


@pytest.mark.parametrize("where, back", [("b's second reading", 0.125), ("a's last reading to b's first", 0.125)])
def test_a_wall_clock_that_goes_back_about_arm_b_s_start_begins_no_arm_b(tmp_path, monkeypatch, where, back):
    """P1: b's first three readings 1.625, 1.5, 1.625 - valid; a's last reading 1.5 and b's first 1.375 - b went on."""
    first = b_starts_at(str(tmp_path / "way.db"), monkeypatch)
    path = str(tmp_path / "t0.db")
    number = first + 1 if where.startswith("b's") else first

    found, trials, watch, _ = ran(path, before=lambda clock, book: clock.said.update({number: 1.5 - back}))
    assert found.valid is False and found.cost_ms == () and watch[1].calls == [] and len(trials) == 1
    assert found.reason in ("a:usage_unknown", "b:quota_unknown", "b:usage_unknown")
    if where.startswith("a's"):  # arm a, which was begun and closed, is marked where that is kept
        book = TrialBook(path)
        assert book._db.execute("SELECT over FROM tail WHERE run_id = 'speed-a'").fetchall() == [(1,)]
        book.close()


def test_a_wall_clock_that_goes_back_as_arm_b_s_evidence_is_checked_is_no_timing(path, monkeypatch):
    """P1: at the end of the check of b's evidence the wall clock went from 2.0 to 1.875: valid, 1000 ms."""
    before = evidence_costing(monkeypatch, "b", lambda clock: setattr(clock, "late", clock.late - 0.125))
    found, _, _, _ = ran(path, before=before)
    assert (found.valid, found.reason, found.cost_ms) == (False, "b:over", ())
    book = TrialBook(path)
    assert book._db.execute("SELECT over FROM tail WHERE run_id = 'speed-b'").fetchall() == [(1,)]
    book.close()


def test_a_wall_clock_that_stands_still_or_goes_on_is_a_timing(path, monkeypatch):
    still = evidence_costing(monkeypatch, "b", lambda clock: None)
    assert ran(path, before=still)[0].valid is True


def last_look(monkeypatch, then):
    """`t0_timing.audit` as it is, and at its second call - the last look - `then(clock)` first."""
    import training.t0_timing as module

    real, looks, state = module.audit, [], {}

    def looked(book, history, **how_far):
        looks.append(1)
        if len(looks) == 2:
            then(state["clock"])
        return real(book, history, **how_far)

    monkeypatch.setattr(module, "audit", looked)
    return lambda clock, book: state.update(clock=clock)


def test_what_the_last_look_at_the_book_costs_is_arm_b_s(path, monkeypatch):
    """P1: 125 ms spent in the last audit were in no account: 1000 where 1125 was spent."""
    found, _, _, clock = ran(path, before=last_look(monkeypatch, lambda clock: setattr(clock, "own", clock.own + 0.125)))
    assert found.valid is True and found.cost_ms == (500, 625) and found.used_ms == 1125 == used(path)
    assert found.per_hand_ms == (Fraction(250), Fraction(625, 2))
    book = TrialBook(path)  # and whoever takes the book over next is not charged them again
    watch = Inside(clock, "run-1", 0.25)
    meter = lambda: (clock.own, clock.kids)
    later = run_t0(Plan("cash", CASE.task, SHA, "run-1", path, enabled=True), book, "x", Budget(10, 1), Roles((1,), (2,), ("x",), ("y",)),
                   lambda *args: 0, supervisor=watch, meter=meter, outer_meter=meter, clock=lambda: clock.own + clock.late, cores=lambda: 1)
    assert later.outcome.status == "completed" and audit(book, ()).used_ms["speed"] == 1125
    book.close()


@pytest.mark.parametrize("what", ["own", "late"])
def test_a_last_look_that_takes_arm_b_over_its_budget_is_no_timing(path, monkeypatch, what):
    more = 60.0 if what == "own" else 61.0
    found, _, _, _ = ran(path, before=last_look(monkeypatch, lambda clock: setattr(clock, what, getattr(clock, what) + more)))
    assert (found.valid, found.reason, found.cost_ms, found.used_ms) == (False, "b:over", (), None)
    assert used(path) == (61_000 if what == "own" else 1000)


def test_a_last_look_that_fails_is_still_charged_to_arm_b(path, monkeypatch):
    import sqlite3

    def then(clock):
        clock.own += 0.125
        raise sqlite3.OperationalError("MARK-7")

    found, _, _, _ = ran(path, before=last_look(monkeypatch, then))
    assert (found.valid, found.reason, found.cost_ms) == (False, "b:book_differs", ()) and used(path) == 1125


# ------------------------------------------------------------------------------------------------- review 8158505423


def taken_over(path, clock, journal=None, who=("cash", "run-1", "x", True), change=None, **more):
    """Another run, the first of its kind, entered on the book by the same meter: its record and whether it was called."""
    book = TrialBook(path)
    watch = Inside(clock, who[1], 0.25)
    meter = lambda: (clock.own, clock.kids)
    given = arm_inputs(who[2][-1], FEED) if who[2] in ("t0-a", "t0-b") else ()  # an arm's run is given what the timing gives it
    plan = dataclasses.replace(Plan(who[0], CASE.task, SHA, who[1], path, inputs=given, first=who[3], enabled=True), **(change or {}))
    watch.task, watch.version = plan.task, plan.version  # the supervisor is the changed plan's own
    try:
        record = run_t0(plan, book, who[2], FIRST_BUDGET, Roles((1,), (2,), ("x",), ("y",)),
                        lambda *args: 0, supervisor=watch, meter=meter, outer_meter=meter, clock=lambda: clock.own + clock.late,
                        cores=lambda: 1, **more)
        return record, watch.calls, audit(book, ())
    finally:
        book.close()


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("less, lasting, kept", [((0.125, 0.0), 1, 500), ((0.0, 0.125), 1, 500), ((0.125, 0.0), 400, 500),
                                                 ((0.0, 0.125), 400, 500), ((0.125, -0.125), 1, 625), ((-0.125, 0.125), 1, 625)])
def test_a_count_that_steps_back_between_the_arms_begins_no_arm_b_and_stops_the_book(tmp_path, monkeypatch, journal, less, lasting, kept):
    """P1: arm a's last reading (1.5, 0); arm b's first 0.125 less in one count, the next right again. This timing
    stopped - and the book, opened again, showed no stop and a share left: another run took the first start on it.
    `lasting`: for how many readings. A count that is 0.125 more with it, and stays so, is a's: 625."""
    first = b_starts_at(str(tmp_path / "way.db"), monkeypatch, "meter")
    path = str(tmp_path / "t0.db")

    def before(clock, book):
        book._db.execute(f"PRAGMA journal_mode = {journal}")
        for n in range(first, first + lasting):
            clock.less[n] = tuple(x if x > 0 else 0.0 for x in less)
        for n in range(first, first + 400):  # the count that is more stays more
            if min(less) < 0:
                clock.less[n] = tuple(x if n < first + lasting or x < 0 else 0.0 for x in less)

    found, trials, watch, clock = ran(path, before=before)
    assert (found.valid, found.reason, found.cost_ms, found.used_ms) == (False, "a:usage_unknown", (), None)
    assert len(watch[0].calls) == 2 and watch[1].calls == [] and len(trials) == 1 and trials[0][6] == 500
    record, calls, seen = taken_over(path, clock)
    assert (record.outcome.status, record.outcome.code, calls) == ("refused", "halted", [])
    assert seen.stops != () and seen.first_taken is False and seen.left_ms["speed"] is None and seen.used_ms["speed"] == kept
    book = TrialBook(path)
    assert book._db.execute("SELECT run_id FROM anomaly").fetchall() == [("speed-a",)]
    assert book._db.execute("SELECT over FROM tail WHERE run_id = 'speed-a'").fetchall() == [(1,)]
    book.close()


def test_a_timing_that_went_well_leaves_a_book_another_run_can_start_on_and_is_not_charged_again(path):
    found, _, _, clock = ran(path)
    record, calls, seen = taken_over(path, clock)
    assert found.valid is True and record.outcome.status == "completed" and len(calls) == 1
    assert seen.stops == () and seen.first_taken is True and seen.used_ms["speed"] == 1000


@pytest.mark.parametrize("what", ["own", "late"])
def test_an_arm_over_its_budget_with_a_use_that_is_known_does_not_stop_the_book(path, monkeypatch, what):
    """A limit passed is not a reading that cannot be trusted: the use is known, and the book goes on."""
    more = 60.0 if what == "own" else 61.0
    found, _, _, clock = ran(path, before=last_look(monkeypatch, lambda clock: setattr(clock, what, getattr(clock, what) + more)))
    monkeypatch.undo()
    record, calls, seen = taken_over(path, clock)
    assert found.reason == "b:over" and seen.stops == () and record.outcome.status == "completed" and len(calls) == 1


def test_counts_that_stand_still_between_the_arms_are_a_timing(tmp_path, monkeypatch):
    first = b_starts_at(str(tmp_path / "way.db"), monkeypatch, "meter")
    found, _, _, _ = ran(str(tmp_path / "t0.db"), before=lambda clock, book: clock.less.update({first: (0.0, 0.0)}))
    assert found.valid is True and found.used_ms == 1000


@pytest.mark.parametrize("bad", ["", None, ["speed-b"], 5, True])
@pytest.mark.parametrize("side", [0, 1])
def test_a_run_id_no_plan_can_be_made_of_on_either_side_begins_neither_arm(path, bad, side):
    """P2: arm b's run id empty or none: arm a's two permits were given and 500 ms booked before `b:bad_plan`; a
    list raised."""
    run_ids = ("speed-a", bad) if side else (bad, "speed-b")
    found, trials, watch, _ = ran(path, run_ids=run_ids)
    assert (found.valid, found.reason, found.records, trials) == (False, f"{'ab'[side]}:bad_plan", (), [])
    assert [one.calls for one in watch] == [[], []]


# ------------------------------------------------------------------------------------------------- review 8160068315


def stopped_and_not_to_be_started_on(path, clock, found, trials, watch, kept=500, reason="a:usage_unknown"):
    assert (found.valid, found.reason, found.cost_ms, found.used_ms) == (False, reason, (), None)
    assert len(watch[0].calls) == 2 and watch[1].calls == [] and len(trials) == 1 and trials[0][6] == 500
    record, calls, seen = taken_over(path, clock)
    assert (record.outcome.status, calls) == ("refused", []) and record.outcome.code in ("halted", "settle_unconfirmed")
    assert seen.stops != () and seen.first_taken is False and seen.left_ms["speed"] is None and seen.used_ms["speed"] == kept


def raising(clock):
    raise OSError("MARK-9")


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("shown", [lambda clock: (clock.own, float("inf")), lambda clock: (float("inf"), clock.kids), raising,
                                   lambda clock: (clock.own, None), lambda clock: (float("nan"), clock.kids), lambda clock: None])
def test_a_first_reading_of_arm_b_that_is_no_reading_leaves_the_book_stopped(tmp_path, monkeypatch, journal, shown):
    """P1: arm b's first reading (1.5, infinity), or the meter raising once, and right again after: this timing
    stopped, and the book, opened again, showed no stop - the infinity kept as the highest could not be written
    down, and the meter that raised was not seen to."""
    first = b_starts_at(str(tmp_path / "way.db"), monkeypatch, "meter")
    path = str(tmp_path / "t0.db")

    def before(clock, book):
        book._db.execute(f"PRAGMA journal_mode = {journal}")
        clock.shown[first] = shown

    found, trials, watch, clock = ran(path, before=before)
    stopped_and_not_to_be_started_on(path, clock, found, trials, watch)


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("answer", [sqlite3.SQLITE_DENY, sqlite3.SQLITE_IGNORE])
@pytest.mark.parametrize("table", ["anomaly", "unconfirmed", "both"])
def test_a_note_of_the_step_back_that_cannot_be_written_leaves_the_book_stopped_all_the_same(tmp_path, monkeypatch, journal, answer, table):
    """P1: arm b's first reading 0.125 less, and from then on the book's connection let no row into `anomaly`: the
    tail was marked over, no note was there, and the book opened again let another run take the first start.
    The mark the book is held open by between the arms was written before that reading was taken. With that one
    refused instead - from before arm a - arm b is not begun either."""
    first = b_starts_at(str(tmp_path / "way.db"), monkeypatch, "meter")
    path = str(tmp_path / "t0.db")

    def refuse(book, names):
        book._db.set_authorizer(lambda action, one, *rest: answer if action == sqlite3.SQLITE_INSERT and one in names else sqlite3.SQLITE_OK)

    def stepping(clock, book):
        refuse(book, ("anomaly",) if table == "anomaly" else ("anomaly", "unconfirmed"))
        return clock.own - 0.125, clock.kids

    def before(clock, book):
        book._db.execute(f"PRAGMA journal_mode = {journal}")
        if table == "unconfirmed":
            refuse(book, ("unconfirmed",))  # the mark itself cannot be written: nothing is read, nothing begun after arm a
        else:
            clock.shown[first] = lambda clock: stepping(clock, book)

    found, trials, watch, clock = ran(path, before=before)
    if table == "unconfirmed":
        # (the guard's own closing of arm a's trial needs that mark too: arm a does not get as far as arm b's start)
        assert (found.valid, found.cost_ms, found.used_ms) == (False, (), None) and found.reason.startswith("a:") and watch[1].calls == []
        return
    refused = answer == sqlite3.SQLITE_DENY  # (told to pass it over it fails nowhere: there is no note, and that is all)
    stopped_and_not_to_be_started_on(path, clock, found, trials, watch, reason="a:line_lost" if refused else "a:usage_unknown")
    book = TrialBook(path)
    assert book._db.execute("SELECT count(*) FROM anomaly").fetchall() == [(0,)] and the_mark(book.unconfirmed(), refused and table == "anomaly")
    book.close()


def test_a_timing_that_goes_well_leaves_no_mark_between_its_arms(path):
    found, _, _, _ = ran(path)
    book = TrialBook(path)
    assert found.valid is True and book.unconfirmed() == [] and audit(book, ()).stops == ()
    book.close()


# ------------------------------------------------------------------------------------------------- review 8160330965


def the_mark(rows, refused=False):
    """Whether the book's marks are the one mark between the arms: arm a's run, as left, to arm b's run - and, where a
    statement of the entry's own was `refused`, the one that says so (CASH-10C: whatever failed once stops the book)."""
    rows = [row[0] if type(row) is tuple else row for row in rows]
    if refused:
        said = [row for row in rows if row.startswith('["account_differs", "speed-a"')]
        assert len(said) == 1
        rows.remove(said[0])
    return len(rows) == 1 and json.loads(rows[0])[:4] == ["speed:t0-a", "speed-a", "speed-b", "speed:t0-b"] and len(json.loads(rows[0])) == 7


def book_as_it_stands(path):
    db = sqlite3.connect(path)
    try:
        return {table: db.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
                for table in ("run", "handover", "once", "tail", "unconfirmed", "trial")}
    finally:
        db.close()


def letting_go_fails(book, how):
    """From now on, on the book's connection: the mark between the arms cannot be deleted - or is deleted, and the
    reading of the marks that follows is refused, once."""
    state = {"deleted": False, "refused": False}

    def judge(action, one, *rest):
        if action == sqlite3.SQLITE_DELETE and one == "unconfirmed":
            state["deleted"] = True
            return sqlite3.SQLITE_DENY if how == "the delete is refused" else sqlite3.SQLITE_OK
        if how == "the reading after it is refused" and state["deleted"] and not state["refused"] and action == sqlite3.SQLITE_SELECT:
            state["refused"] = True
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    book._db.set_authorizer(judge)


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("how", ["the reading after it is refused", "the delete is refused"])  # (SQLite deletes all the same when told to pass a delete over)
@pytest.mark.parametrize("more, kept", [((0.0, 0.0), 500), ((0.125, 0.0), 625), ((0.0, 0.125), 625)])
@pytest.mark.parametrize("history", [None, ()])
def test_a_mark_between_the_arms_that_is_not_seen_gone_is_still_there(tmp_path, monkeypatch, journal, how, more, kept, history):
    """P1: arm b's first reading was good; the mark was deleted and the delete committed, and the reading of the marks
    after it failed. `a:usage_unknown`, arm b not begun - and the book, opened again, had no mark and no stop: another
    run completed on it and took the first start. With 125 ms more shown by that first reading, they were in no account.
    P2: a run entered then with no records bound was refused - having cleared arm a's run and registered its own."""
    first = b_starts_at(str(tmp_path / "way.db"), monkeypatch, "meter")
    path = str(tmp_path / "t0.db")

    def reading(clock, book):
        letting_go_fails(book, how)
        clock.own, clock.kids = clock.own + more[0], clock.kids + more[1]  # used since arm a was closed, and it stays
        return clock.own, clock.kids

    def before(clock, book):
        book._db.execute(f"PRAGMA journal_mode = {journal}")
        clock.shown[first] = lambda clock: reading(clock, book)

    found, trials, watch, clock = ran(path, before=before)
    assert (found.valid, found.cost_ms, found.used_ms) == (False, (), None) and found.reason == "a:line_lost"
    assert len(watch[0].calls) == 2 and watch[1].calls == [] and len(trials) == 1
    stood = book_as_it_stands(path)
    assert the_mark(stood["unconfirmed"], refused=True) and [row[0] for row in stood["run"]] == ["speed-a"] and stood["once"] == []
    record, calls, seen = taken_over(path, clock, **({} if history is None else {"history": history}))
    assert (record.outcome.status, calls) == ("refused", []) and record.outcome.code in ("halted", "settle_unconfirmed", "halted:settle_unconfirmed")
    assert seen.stops != () and seen.first_taken is False and seen.left_ms["speed"] is None and seen.used_ms["speed"] == kept
    assert book_as_it_stands(path) == stood  # arm a's run as it was, its reading left, no run registered, the marks


@pytest.mark.parametrize("more, cost", [((0.0, 0.0), (500, 500)), ((0.125, 0.0), (500, 625)), ((0.0, 0.125), (500, 625))])
def test_a_mark_that_is_let_go_leaves_a_book_to_go_on_with_and_what_was_used_between_the_arms_is_arm_b_s_once(tmp_path, monkeypatch, more, cost):
    first = b_starts_at(str(tmp_path / "way.db"), monkeypatch, "meter")
    path = str(tmp_path / "t0.db")

    def reading(clock):
        clock.own, clock.kids = clock.own + more[0], clock.kids + more[1]
        return clock.own, clock.kids

    found, _, _, clock = ran(path, before=lambda clock, book: clock.shown.update({first: reading}))
    assert found.valid is True and found.cost_ms == cost and found.used_ms == sum(cost)
    record, calls, seen = taken_over(path, clock, history=())
    assert record.outcome.status == "completed" and len(calls) == 1 and seen.used_ms["speed"] == sum(cost) and seen.stops == ()


# ------------------------------------------------------------------------------------------------- review 8160613013


def a_s_account(path):
    book = TrialBook(path)
    try:
        seen = audit(book, ())
        return seen.used_ms["speed"], seen.left_ms["speed"], seen.stops != (), seen.first_taken, [row[0] for row in book._db.execute("SELECT run_id FROM run")]
    finally:
        book.close()


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("more", [(0.125, 0.0), (0.0, 0.125)])
@pytest.mark.parametrize("then", ["raises", "an infinity", "less again"])
def test_what_arm_b_s_first_reading_showed_is_kept_when_its_entry_then_turns_it_away(tmp_path, monkeypatch, journal, more, then):
    """P1: arm b's first reading, a good one, showed 125 ms used since arm a was closed; the entry's next reading
    raised, once. `b:quota_unknown` - and the book kept (1.5, 0): 500 ms, no stop, and another run took the first
    start on it by a count lower than was shown."""
    first = b_starts_at(str(tmp_path / "way.db"), monkeypatch, "meter")
    path = str(tmp_path / "t0.db")

    def before(clock, book):
        book._db.execute(f"PRAGMA journal_mode = {journal}")
        clock.shown[first] = lambda clock: (clock.own + more[0], clock.kids + more[1])
        clock.shown[first + 1] = raising if then == "raises" else (lambda clock: (clock.own, float("inf"))) if then == "an infinity" \
            else (lambda clock: (clock.own, clock.kids))

    found, trials, watch, clock = ran(path, before=before)
    assert found.valid is False and found.cost_ms == () and found.reason.startswith("b:") and watch[1].calls == [] and len(trials) == 1
    assert a_s_account(path) == (625, None, True, False, ["speed-a"])
    stood = book_as_it_stands(path)
    record, calls, _ = taken_over(path, clock, history=())
    assert (record.outcome.status, calls) == ("refused", []) and book_as_it_stands(path) == stood


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("how", ["the reading after it is refused", "the delete is refused"])
@pytest.mark.parametrize("first_shows, then_shows, kept", [
    ((0.125, 0.0), "raises", 625), ((0.125, 0.0), (0.0, 0.0), 625),  # the next reading is none, or back where arm a left it
    ((0.125, 0.0), (0.0, 0.25), 875),  # each count by what it is known to have reached: 500 + 125 + 250
    ((0.125, 0.0), (0.25, 0.0), 750),  # the same count further on: once
    ((0.0, 0.125), (0.0, 0.25), 750),
])
def test_what_the_readings_between_the_arms_showed_is_kept_when_the_mark_cannot_be_let_go(tmp_path, monkeypatch, journal, how, first_shows,
                                                                                         then_shows, kept):
    """P2: the mark could not be seen gone; the book was stopped, but what was booked depended on reading the meter
    again - which raised, or showed (1.5, 0) again: 500 where at least 625 was known."""
    first = b_starts_at(str(tmp_path / "way.db"), monkeypatch, "meter")
    path = str(tmp_path / "t0.db")

    def reading(clock, book):
        letting_go_fails(book, how)
        return clock.own + first_shows[0], clock.kids + first_shows[1]

    def before(clock, book):
        book._db.execute(f"PRAGMA journal_mode = {journal}")
        clock.shown[first] = lambda clock: reading(clock, book)
        clock.shown[first + 1] = raising if then_shows == "raises" else lambda clock: (clock.own + then_shows[0], clock.kids + then_shows[1])

    found, trials, watch, clock = ran(path, before=before)
    assert (found.valid, found.cost_ms) == (False, ()) and found.reason.startswith("b:") and watch[1].calls == [] and len(trials) == 1
    assert a_s_account(path) == (kept, None, True, False, ["speed-a"])
    stood = book_as_it_stands(path)
    record, calls, _ = taken_over(path, clock, history=())
    assert (record.outcome.status, calls) == ("refused", []) and book_as_it_stands(path) == stood


# ------------------------------------------------------------------------------------------------- review 8160918635


def stays(clock, more):
    clock.own, clock.kids = clock.own + more[0], clock.kids + more[1]  # used since arm a was closed, and it stays
    return clock.own, clock.kids


class CutOff(BaseException):
    pass


def cut_off(clock):
    raise CutOff


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("at", [0, 1])  # arm b's own first reading; its entry's first reading under the lock
@pytest.mark.parametrize("history", [None, ()])
def test_a_measurement_cut_off_between_the_arms_leaves_the_book_stopped(tmp_path, monkeypatch, journal, at, history):
    """P1: the mark was taken away, and committed, before arm b's entry had taken arm a's run over. Cut off there,
    the book opened again had no mark, no note, arm a's reading at (1.5, 1): another run took the first start."""
    first = b_starts_at(str(tmp_path / "way.db"), monkeypatch, "meter")
    path = str(tmp_path / "t0.db")

    def before(clock, book):
        book._db.execute(f"PRAGMA journal_mode = {journal}")
        clock.shown[first] = cut_off if at == 0 else lambda clock: stays(clock, (0.125, 0.0))
        clock.shown[first + 1] = cut_off

    with pytest.raises(CutOff):
        ran(path, before=before)
    stood = book_as_it_stands(path)
    assert the_mark(stood["unconfirmed"]) and [row[0] for row in stood["run"]] == ["speed-a"] and stood["once"] == []
    used, left, stopped, taken, _ = a_s_account(path)
    assert used >= 500 and (left, stopped, taken) == (None, True, False)

    class Clock:
        own, kids, late = 1.5, 1.0, 100.0  # the process that was cut off is gone; another, by a count that shows less

    record, calls, _ = taken_over(path, Clock, **({} if history is None else {"history": history}))
    assert (record.outcome.status, calls) == ("refused", []) and book_as_it_stands(path) == stood


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("history", [None, ()])
@pytest.mark.parametrize("where", ["at arm b's first reading", "as arm b's entry is called"])
def test_another_run_that_comes_between_the_arms_on_another_connection_is_turned_away_and_arm_b_goes_on(tmp_path, monkeypatch, journal, history,
                                                                                                    where):
    """P1, without anything cut off: where the mark used to be gone and arm b's entry not yet called, another run on
    another connection completed and took the first start - and arm b was then told its meter had gone back."""
    import training.t0_entry as entry

    first = b_starts_at(str(tmp_path / "way.db"), monkeypatch, "meter")
    path = str(tmp_path / "t0.db")
    came, clocks, real = [], [], entry.run_t0

    def comes(clock):
        stood = book_as_it_stands(path)
        record, calls, _ = taken_over(path, clock, **({} if history is None else {"history": history}))
        came.append((record.outcome.status, calls, book_as_it_stands(path) == stood, stood["unconfirmed"]))

    def reading(clock):
        now = stays(clock, (0.125, 0.0))
        if where == "at arm b's first reading":
            comes(clock)
        return now

    def entered(plan, *args, **more):
        if plan.run_id == "speed-b" and where == "as arm b's entry is called":
            comes(clocks[0])
        return real(plan, *args, **more)

    def before(clock, book):
        book._db.execute(f"PRAGMA journal_mode = {journal}")
        clock.shown[first] = reading
        clocks.append(clock)
        monkeypatch.setattr(entry, "run_t0", entered)

    found, _, _, clock = ran(path, before=before)
    assert [one[:3] for one in came] == [("refused", [], True)] and the_mark(came[0][3])
    assert found.valid is True and found.cost_ms == (500, 625) and found.used_ms == 1125  # the 125 ms once, and arm b's
    assert book_as_it_stands(path)["unconfirmed"] == []
    record, calls, seen = taken_over(path, clock, history=())
    assert record.outcome.status == "completed" and len(calls) == 1 and seen.used_ms["speed"] == 1125 and seen.stops == ()


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("first_shows, then_shows, kept", [
    ((0.125, 0.0), (2**1024, 0.25), 875),  # no float at all: the other count's rise is kept, 500 + 125 + 250
    ((0.125, 0.0), (2**62, 0.0), 625),  # a number no book could hold does not take the place of what was shown
    ((0.0, 0.125), (0.25, 2**1024), 875),
    ((0.0, 0.125), (0.0, 2**62), 625),
    ((0.125, 0.0), (float("inf"), 0.25), 875),
    # (review 8161661525) one a book can hold, half a second past what a run can be charged with: as little a count
    ((0.125, 0.0), (31622402, 0.25), 875), ((0.125, 0.0), (31622402, 0.0), 625),
    ((0.0, 0.125), (0.25, 31622402), 875), ((0.0, 0.125), (0.0, 31622402), 625),
    # (review 8162225121) a sixteenth of a second past the most, reckoned from what arm a left - (1.5, 1) - and
    # a sixteenth short of it reckoned from arm b's first reading: it is reckoned from where it would be charged from
    ((0.125, 0.0), (31622399.9375, 0.25), 875), ((0.125, 0.0), (31622399.9375, 0.0), 625),
    ((0.0, 0.125), (0.25, 31622399.9375), 875), ((0.0, 0.125), (0.0, 31622399.9375), 625),
])
def test_a_count_that_is_no_count_takes_neither_the_other_s_rise_nor_what_was_shown_before(tmp_path, monkeypatch, journal, first_shows, then_shows, kept):
    """P2: `(2**1024, 1.25)` overflowed where the own count was judged, and the children's rise and the mark of it were
    lost with it; `(2**62, 1)` was kept as the highest shown, and nothing could be booked by it."""
    first = b_starts_at(str(tmp_path / "way.db"), monkeypatch, "meter")
    path = str(tmp_path / "t0.db")

    def odd(clock):
        return tuple(x if type(x) is int or x == float("inf") else now + x for x, now in zip(then_shows, (clock.own, clock.kids)))

    def before(clock, book):
        book._db.execute(f"PRAGMA journal_mode = {journal}")
        clock.shown[first] = lambda clock: stays(clock, first_shows)
        clock.shown[first + 1] = odd  # once; after it the meter shows what it showed before

    found, trials, watch, clock = ran(path, before=before)
    assert found.valid is False and found.cost_ms == () and found.reason.startswith("b:") and watch[1].calls == [] and len(trials) == 1
    assert a_s_account(path) == (kept, None, True, False, ["speed-a"])
    stood = book_as_it_stands(path)
    for history in ({}, {"history": ()}):
        record, calls, _ = taken_over(path, clock, **history)
        assert (record.outcome.status, calls) == ("refused", []) and book_as_it_stands(path) == stood


# ------------------------------------------------------------------------------------------------- review 8161661525

WRONG = {"another kind": ("cash", "run-1", "x", True), "another run": ("speed", "speed-c", "t0-b", False),
         "another trial": ("speed", "speed-b", "t0-c", False)}
# (review 8162225121) arm b's run id, trial and kind - and another plan: one field of it changed
# (review 8162722153: what a run depends on is a full SHA - "other" is no plan at all, and was turned away as that)
CHANGED = {"other inputs": {"inputs": ("other",)}, "other depends_on": {"depends_on": ("c" * 40,)}, "other version": {"version": "b" * 40},
           "other task": {"task": "other-task"}, "no depends_on at all": {"depends_on": ("other",)}}
B = ("speed", "speed-b", "t0-b", False)


def the_one_mark(path):
    return book_as_it_stands(path)["unconfirmed"][0][0]


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("history", [None, ()])
@pytest.mark.parametrize("wrong", [*WRONG, *CHANGED, "the reading left has moved", "another text"])
def test_the_mark_is_taken_away_by_the_run_it_names_and_by_no_other__after_a_cut_off(tmp_path, monkeypatch, journal, history, wrong):
    """P1: cut off before arm b's entry, the book had the mark. A cash run that only passed the mark's text as
    `releasing` completed on it, took the first start, cleared arm a's run - by a count that showed less."""
    import training.t0_entry as entry

    first = b_starts_at(str(tmp_path / "way.db"), monkeypatch, "meter")
    path = str(tmp_path / "t0.db")
    real = entry.run_t0

    def entered(plan, *args, **more):
        if plan.run_id == "speed-b":
            raise CutOff
        return real(plan, *args, **more)

    def before(clock, book):
        book._db.execute(f"PRAGMA journal_mode = {journal}")
        clock.shown[first] = lambda clock: stays(clock, (0.125, 0.0))
        monkeypatch.setattr(entry, "run_t0", entered)

    with pytest.raises(CutOff):
        ran(path, before=before)
    monkeypatch.setattr(entry, "run_t0", real)
    mark = the_one_mark(path)
    assert the_mark([mark])

    class Clock:
        own, kids, late = 1.5, 1.0, 100.0

    given = {} if history is None else {"history": history}
    if wrong == "the reading left has moved":  # arm a's run was charged since: what the mark hands over is not what is there
        book = TrialBook(path)
        assert charge_after(book, "speed-a", lambda: (1.625, 1.0), over=False) is not None
        book.close()
        Clock.own = 1.625
        who = ("speed", "speed-b", "t0-b", False)
    else:
        who = B if wrong in CHANGED else WRONG.get(wrong, ("cash", "run-1", "x", True))
    stood = book_as_it_stands(path)
    record, calls, seen = taken_over(path, Clock, who=who, change=CHANGED.get(wrong), releasing="speed:t0-a" if wrong == "another text" else mark,
                                     **given)
    assert (record.outcome.status, calls) == ("refused", []) and book_as_it_stands(path) == stood
    assert seen.first_taken is False and seen.left_ms["speed"] is None and seen.stops != ()
    if wrong in CHANGED:  # turned away by the hand-over's own check - or, with what is no plan, before the book is looked at
        assert record.outcome.code == "bad_plan" if wrong == "no depends_on at all" else "settle_unconfirmed" in record.outcome.code


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
def test_the_run_the_mark_names_takes_arm_a_s_run_over_after_a_cut_off_by_the_same_meter(tmp_path, monkeypatch, journal):
    import training.t0_entry as entry

    first = b_starts_at(str(tmp_path / "way.db"), monkeypatch, "meter")
    path = str(tmp_path / "t0.db")
    real = entry.run_t0

    def entered(plan, *args, **more):
        if plan.run_id == "speed-b":
            raise CutOff
        return real(plan, *args, **more)

    def before(clock, book):
        book._db.execute(f"PRAGMA journal_mode = {journal}")
        clock.shown[first] = lambda clock: stays(clock, (0.125, 0.0))
        monkeypatch.setattr(entry, "run_t0", entered)

    with pytest.raises(CutOff):
        ran(path, before=before)
    monkeypatch.setattr(entry, "run_t0", real)

    class Clock:
        own, kids, late = 1.625, 1.0, 100.0

    record, calls, seen = taken_over(path, Clock, who=("speed", "speed-b", "t0-b", False), releasing=the_one_mark(path), history=())
    assert record.outcome.status == "completed" and len(calls) == 1 and book_as_it_stands(path)["unconfirmed"] == []
    assert seen.used_ms["speed"] >= 500 + 125 + 250 and seen.stops == ()  # arm a's, the 125 ms between the arms and this run's own call


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("history", [None, ()])
@pytest.mark.parametrize("wrong", [*WRONG, *CHANGED, "another text"])
def test_the_mark_is_taken_away_by_the_run_it_names_and_by_no_other__on_another_connection(tmp_path, monkeypatch, journal, history, wrong):
    import training.t0_entry as entry

    first = b_starts_at(str(tmp_path / "way.db"), monkeypatch, "meter")
    path = str(tmp_path / "t0.db")
    came, clocks, real = [], [], entry.run_t0

    def entered(plan, *args, **more):
        if plan.run_id == "speed-b":
            stood = book_as_it_stands(path)
            record, calls, _ = taken_over(path, clocks[0], who=B if wrong in CHANGED else WRONG.get(wrong, ("cash", "run-1", "x", True)),
                                          change=CHANGED.get(wrong), releasing="speed:t0-a" if wrong == "another text" else the_one_mark(path),
                                          **({} if history is None else {"history": history}))
            came.append((record.outcome.status, calls, book_as_it_stands(path) == stood))
            if wrong in CHANGED:
                assert record.outcome.code == "bad_plan" if wrong == "no depends_on at all" else "settle_unconfirmed" in record.outcome.code
        return real(plan, *args, **more)

    def before(clock, book):
        book._db.execute(f"PRAGMA journal_mode = {journal}")
        clock.shown[first] = lambda clock: stays(clock, (0.125, 0.0))
        clocks.append(clock)
        monkeypatch.setattr(entry, "run_t0", entered)

    found, _, _, _ = ran(path, before=before)
    assert came == [("refused", [], True)]
    assert found.valid is True and found.cost_ms == (500, 625) and found.used_ms == 1125 and book_as_it_stands(path)["unconfirmed"] == []


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("more, kept", [((0.125, 0.0), 625), ((0.0, 0.0), 500), ((0.0, 0.125), 625)])
def test_cut_off_when_arm_b_is_registered_and_has_no_trial_what_was_used_between_the_arms_can_be_told(tmp_path, monkeypatch, journal, more, kept):
    """P2: registered, the mark gone, arm a's reading taken out - and cut off before the first permit. Own count
    1 -> 1.5 -> 1.625 and 1.125 -> 1.625 -> 1.625 left the same book, row for row: 500 where 625 and 500 were used."""
    first = b_starts_at(str(tmp_path / "way.db"), monkeypatch, "meter")
    path = str(tmp_path / "t0.db")
    import training.t0_entry as entry

    real = entry._elsewhere

    def elsewhere(book):
        rows = real(book)
        if any(row[0] == "speed-b" for row in book_as_it_stands(path)["run"]):
            raise CutOff
        return rows

    def before(clock, book):
        book._db.execute(f"PRAGMA journal_mode = {journal}")
        clock.shown[first] = lambda clock: stays(clock, more)
        monkeypatch.setattr(entry, "_elsewhere", elsewhere)

    with pytest.raises(CutOff):
        ran(path, before=before)
    monkeypatch.setattr(entry, "_elsewhere", real)
    stood = book_as_it_stands(path)
    assert [(row[0], row[8]) for row in stood["run"]] == [("speed-a", "cleared"), ("speed-b", "pending")] and stood["unconfirmed"] == []
    used, _, stopped, taken, _ = a_s_account(path)
    assert (used, stopped, taken) == (kept, True, False)

    class Clock:
        own, kids, late = 1.5, 1.0, 100.0

    for history in ({}, {"history": ()}):
        record, calls, _ = taken_over(path, Clock, **history)
        assert (record.outcome.status, calls) == ("refused", []) and book_as_it_stands(path) == stood


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("first_shows, then_shows, more", [
    ((0.125, 0.0), (31622399.875, 0.0), 31622400000),  # to (31622401.5, 1): the most a run can be charged with, from (1.5, 1)
    ((0.0, 0.125), (0.0, 31622399.875), 31622400000),
    ((0.125, 0.0), (31622398.875, 0.0), 31622399000),  # a second short of it
    ((0.0, 0.125), (0.0, 31622398.875), 31622399000),
    ((0.125, 0.0), (60.375, 0.0), 60500),  # to 62: more than the budget, and a count all the same
])
def test_a_count_within_what_a_run_can_be_charged_with_is_kept_whatever_the_budget(tmp_path, monkeypatch, journal, first_shows, then_shows, more):
    first = b_starts_at(str(tmp_path / "way.db"), monkeypatch, "meter")
    path = str(tmp_path / "t0.db")

    def before(clock, book):
        book._db.execute(f"PRAGMA journal_mode = {journal}")
        clock.shown[first] = lambda clock: stays(clock, first_shows)
        clock.shown[first + 1] = lambda clock: (clock.own + then_shows[0], clock.kids + then_shows[1])  # once; then as before

    found, _, watch, clock = ran(path, before=before)
    assert found.valid is False and found.cost_ms == () and watch[1].calls == []
    used, left, stopped, taken, _ = a_s_account(path)
    assert (used, left, stopped, taken) == (500 + more, None, True, False)
    record, calls, _ = taken_over(path, clock, history=())
    assert (record.outcome.status, calls) == ("refused", [])


# ------------------------------------------------------------------------------- CASH-06B: both arms held to their list


OTHER_SHA = "e" * 40


def spent(left):
    return (Earlier("speed", "earlier", SHA, "old", 7_200_000 - left, True),)


@pytest.mark.parametrize("chunk", [1, 2])
def test_with_both_arms_budgets_left_on_a_made_up_book_the_arms_run_as_listed(path, chunk):
    """Plan 8174207159 (2): 120000 ms of the speed share left on a fixture's records - the two arms of sixty seconds
    go, by the stand-in path: seeds 60 and 61, five seats buy in again, the same nets, rake 1200, no difference;
    250 ms a reading, so 1000 or 500 for both. The cash share's first start is not touched."""
    found, trials, _, _ = ran(path, chunk=chunk, history=spent(120_000))
    assert found.valid is True and found.nets == (CASE.nets, CASE.nets) and found.difference == (0,) * 6
    assert CASE.nets == (-40000, 79400, -40000, -40000, 79400, -40000) and CASE.rake == 1200 and CASE.again == (0, 2, 3, 4, 5)
    assert found.used_ms == 1000 // chunk and found.cost_ms == (500 // chunk,) * 2 and len(trials) == 2
    for number, arm in enumerate(ARMS):  # each arm registered as it was listed: what is added, what it is given
        plan = found.records[number].plan
        assert (plan.depends_on, plan.inputs) == ((), arm_inputs(arm, FEED)) and "seeds:60-61" in plan.inputs
    book = TrialBook(path)
    try:
        seen = audit(book, spent(120_000))
        assert seen.first_taken is False and seen.used_ms["cash"] == 0 and seen.left_ms["speed"] == 120_000 - 1000 // chunk
    finally:
        book.close()


def test_one_millisecond_short_of_both_arms_budgets_begins_neither(path):
    found, trials, watch, _ = ran(path, history=spent(119_999))
    assert (found.valid, found.reason, trials, found.records) == (False, "a:share_exhausted", [], ())
    assert [one.calls for one in watch] == [[], []]


@pytest.mark.parametrize("history, reason", [
    ((), "a:records:records_left_out"), (ON_RECORD, "a:balance_unknown"), ((*ON_RECORD, *ON_RECORD), "a:balance_unknown"),
    (spent(120_000), "a:records:records_left_out"),
], ids=["no records", "the project's", "the project's twice", "a fixture's, not said to be one"])
def test_the_project_s_speed_share_has_no_balance_whatever_records_are_handed_in(path, history, reason):
    """Plan 8174207159 (2), review 8129000724: the record on file is a least of 64820 ms and no more is known. Records
    left out, empty or doubled give no balance - and a fixture's are a fixture's only when said to be."""
    found, trials, watch, _ = ran(path, history=history, made_up=False)
    assert (found.valid, found.reason, trials, found.records) == (False, reason, [], ())
    assert [one.calls for one in watch] == [[], []]


ARM_B = {
    "another commit, as good as any": ({"listed": lines(version=OTHER_SHA)}, "a:version:"),  # the list's, not the checkout's
    "another commit for arm b": ({"listed": (lines()[0], replace(lines()[1], version=OTHER_SHA))}, "b:version:differs"),
    "another commit for arm a": ({"listed": (replace(lines()[0], version=OTHER_SHA), lines()[1])}, "a:version:differs"),
    "a third line": ({"listed": (*lines(), lines()[1])}, "a:not_listed"),
    "arm b of another task": ({"listed": lines(task="another")}, "b:task:"),
    "arm b given another feed": ({"listed": lines(inputs=arm_inputs("b", SimpleNamespace(session_id="other")))}, "b:inputs:differs"),
    "arm b given arm a's": ({"listed": lines(inputs=arm_inputs("a", FEED))}, "b:inputs:differs"),
    "arm b with something added": ({"listed": (lines()[0], replace(lines()[1], depends_on=(OTHER_SHA,)))}, "b:depends_on:differs"),
    "arm b of another budget": ({"listed": lines(cpu_seconds=61)}, "b:budget:differs"),
    "arm b's trial another": ({"listed": lines(trial="speed:t0-c")}, "b:run_id:another_trial"),
    "arm b a first start": ({"listed": lines(first=True)}, "b:run_id:another_trial"),
    "arm b's groups under another run": ({"under": "speed-x"}, "b:run_id:system_of_another_run"),
    "no list": ({"listed": None}, "a:not_listed"),
    "one line": ({"listed": lines()[:1]}, "a:not_listed"),
    "lines that are not lines": ({"listed": ("a", "b")}, "both:stages:bad_input"),
}


@pytest.mark.parametrize("what", sorted(ARM_B))
def test_an_arm_that_is_not_what_its_line_of_the_list_says_begins_neither_arm(path, what):
    """Plan 8174207159 (1, 2): one thing of arm b's - or of the list - other than it should be. Arm a, by itself, is
    as listed, and is not registered: no trial in the book, no call of either supervisor, and the reason says where."""
    change, reason = ARM_B[what]
    found, trials, watch, _ = ran(path, history=spent(120_000), **change)
    assert found.valid is False and found.reason.startswith(reason) and (trials, found.records) == ([], ())
    assert [one.calls for one in watch] == [[], []] and [one.records for one in watch] == [[], []]


def test_what_is_added_to_the_checkout_is_the_plans_and_the_lists_alike(path):
    found, trials, _, _ = ran(path, history=spent(120_000), depends_on=(OTHER_SHA,), listed=lines(depends_on=(OTHER_SHA,)))
    assert found.valid is True and [one.plan.depends_on for one in found.records] == [(OTHER_SHA,)] * 2
    short, trials, _, _ = ran(path + "2", history=spent(120_000), depends_on=("abc",), listed=lines(depends_on=("abc",)))
    assert short.valid is False and trials == []  # not a full commit


def test_the_check_of_both_arms_comes_after_the_outer_reading_and_before_arm_a_is_registered(path, monkeypatch):
    from training import t0_timing

    seen, real = [], t0_timing.together

    def both(stages, book, history, made_up=False):
        seen.append((clock_of[0].counted, book.trials(), [one.plan.run_id for one in stages]))
        return real(stages, book, history, made_up=made_up)

    clock_of = []
    monkeypatch.setattr(t0_timing, "together", both)
    found, _, _, _ = ran(path, history=spent(120_000), before=lambda clock, book: clock_of.append(clock))
    assert found.valid is True and len(seen) == 1
    read, registered, runs = seen[0]
    assert read >= 1 and registered == [] and runs == ["speed-a", "speed-b"]  # the outer meter read; no trial yet


def test_the_project_s_entry_has_no_switch_for_a_fixture_s_records_and_a_fixture_s_answer_says_what_it_is(path):
    """Review 8174635870: the same empty records, and only a flag between refused and valid - and the valid answer
    not marked. The project's entry takes no such flag; the fixtures' entry marks every answer it gives."""
    import inspect

    assert "made_up" not in inspect.signature(timing).parameters and "made_up" not in inspect.signature(simulated_timing).parameters
    project, trials, watch, _ = ran(path, made_up=False)
    assert (project.valid, project.reason, project.made_up, trials) == (False, "a:records:records_left_out", False, [])
    assert [one.calls for one in watch] == [[], []]
    fixture, _, _, _ = ran(path + "2")
    assert fixture.valid is True and fixture.made_up is True
    refused, _, _, _ = ran(path + "3", run_ids=("speed-a", "speed-a"))
    assert refused == Timing(False, "bad_arms", made_up=True)  # refused, and still a fixture's answer
    with pytest.raises(TypeError):
        timing(None, SHA, None, None, None, None, None, None, enabled=True, made_up=True)


def put_in_between(path, clock, trial, at=2):
    """As the meter is read for the `at`-th time - after both arms were checked, before arm a is registered - another
    connection books a run of the speed share, 1 ms, under `trial`: whole, cleared, as the entry would leave it."""
    from .test_t0_entry import earlier as booked

    def now(clock):
        del clock.shown[at]
        other = TrialBook(path)
        try:
            booked(other, trial, 1)
        finally:
            other.close()
        return clock.own, clock.kids

    clock.shown[at] = now


@pytest.mark.parametrize("left, trial, reason", [
    (120_000, "speed:prev", "a:base_moved"), (128_000, "speed:t0-b", "a:base_moved"),
], ids=["one millisecond used by another", "arm b's trial taken by another"])
def test_what_changes_after_both_arms_were_checked_is_found_as_arm_a_is_registered_and_neither_is_called(path, left, trial, reason):
    """P1 (review 8174635870): both arms checked and clear; then, before arm a is registered, another connection
    books 1 ms of the share - 119999 left for two arms of sixty seconds - or takes arm b's trial name. Arm a was
    run, 250 ms, and only then was it found. Arm a's registration holds arm b's names and limit under its lock - and,
    before them, every row to what was read (CASH-10C): nothing new is registered, no supervisor is called."""
    found, trials, watch, clock = ran(path, history=spent(left), before=lambda clock, book: put_in_between(path, clock, trial))
    assert 2 not in clock.shown  # it was done, in between
    assert found.valid is False and found.reason == reason
    assert [one.calls for one in watch] == [[], []]
    assert [row[0] for row in trials] == [trial]  # the other's, and no trial of either arm


def test_exactly_enough_for_both_when_arm_a_is_registered_is_enough(path):
    found, trials, _, _ = ran(path, history=spent(120_000))
    assert found.valid is True and len(trials) == 2
    again, later, watch, _ = ran(path, history=spent(120_000), run_ids=("speed-c", "speed-d"))  # the arms' trial names are taken
    assert again.valid is False and [one.calls for one in watch] == [[], []] and len(later) == 2


def test_a_book_put_in_the_path_s_place_after_both_arms_were_checked_is_not_registered_in(path):
    """Review 8174635870 (3): the book the timing holds moved away and an empty one made at its path, after the check
    and before arm a is registered. Arm a's registration holds the file to the path's, under its lock."""
    import os

    def swap(clock, book):
        def now(clock):
            del clock.shown[2]
            os.rename(path, path + ".moved")
            TrialBook(path).close()
            return clock.own, clock.kids

        clock.shown[2] = now

    found, trials, watch, clock = ran(path, history=spent(120_000), before=swap)
    # found by the entry's own look at its book, before the lock; under the lock it would be `book_mismatch`
    assert 2 not in clock.shown and (found.valid, trials) == (False, []) and found.reason in ("a:book_unverifiable", "a:book_mismatch")
    assert [one.calls for one in watch] == [[], []]
    empty = TrialBook(path)
    try:
        assert empty.trials() == [] and audit(empty, ()).names == ()
    finally:
        empty.close()


@pytest.mark.parametrize("more", [0, 0.125])
@pytest.mark.parametrize("chunk, last, used", [(1, 31, 1000), (1, 32, 1000), (2, 27, 500), (2, 28, 500)])
def test_a_book_moved_away_at_the_last_reading_is_no_valid_timing(path, chunk, last, used, more):
    """P1 (review 8177017745): as the last reading was taken - arm b's closing - the book was moved away and an empty
    one made at its path. Valid, with what was used: in a book the path no longer names."""
    import os

    def swap(clock, book):
        def now(clock):
            del clock.shown[last]
            os.rename(path, path + ".moved")
            TrialBook(path).close()
            clock.own += more
            return clock.own, clock.kids

        clock.shown[last] = now

    found, _, _, clock = ran(path, chunk=chunk, history=spent(120_000), before=swap)
    # The change was made at the reading arm b was closed by, or - since the review of f0d9629 - at the one that is taken when all has
    # been looked at after that. After the last nothing is read. At the other something is to be written, were it only that the charge is
    # no longer under way (review 8282097902), and SQLite writes nothing into a book that was moved: what is not charged is read once more.
    # The last one is taken under such a record too (review 8285079439), which stays in the book that was moved, whatever was shown.
    charged = last in (31, 27)
    assert last not in clock.shown and clock.counted == last + charged
    assert (found.valid, found.reason) == (False, "a:line_lost" if charged else "a:account_differs") and len(found.records) == 2
    moved = TrialBook(path + ".moved")
    try:
        assert sum(row[6] for row in moved.trials()) == used and len(moved.trials()) == 2  # what was used stays, there
        assert [json.loads(one)[:2] for one in moved.unconfirmed()] == [["charge_open", "speed-b"]]  # ... and that one charge did not end
    finally:
        moved.close()
    empty = TrialBook(path)
    try:
        assert empty.trials() == []
    finally:
        empty.close()


@pytest.mark.parametrize("chunk, readings", [(1, 32), (2, 28)])
def test_the_last_reading_of_a_timing_is_the_one_these_cases_change_at(path, chunk, readings):
    found, _, _, clock = ran(path, chunk=chunk, history=spent(120_000))
    assert found.valid is True and clock.counted == readings
