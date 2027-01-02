"""CASH-03A: scenarios at tables of their own, on derived sources, as one metered run.

Issue #1, plan 8142605557. Fixed small fixtures: the stand-in table, virtual
cents, a trial book in a temporary file, a supervisor that calls the step in
this process, a meter and a clock that are numbers. The settling is a
stand-in that gives the figures of the run it is handed; the real books are in
test_cash_scenarios_store.py, which needs the cash-game chain.
"""

import copy
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from agents.seat_policy import PRESSURE, STATION
from training import cash_flow, cash_sources
from training.cash_flow import FlowError
from training.cash_scenarios import Receipt, Scenario, ScenarioRun, scenario_sources
from training.cash_sources import derive
from training.evaluation_report import LINEUPS
from training.hand_evidence import BadEvidence
from training.t0_entry import Plan, run_in_progress
from training.trial_guard import Budget, Roles, Supervised, TrialBook

from .test_referee_record import RULES
from .test_seat_table import FUNDING, LINEUP

pytestmark = pytest.mark.usefixtures("stand_in_books", "stand_in_calls")

SHA, ROOT = "e" * 40, 1
LABELS = ("hand-63", "hand-64")
GROUPS = {lineup: [0] for lineup in LINEUPS}  # the fixed design: every lineup, one group
EVAL = (4, 5)


def scenario(label, **change):
    accounts = SimpleNamespace(session_id="S-" + label, seats=tuple((seat, f"{label}-P{seat}") for seat in range(6)), first_hand_seq=2)
    return replace(Scenario(label, "T-" + label, FUNDING, 5, RULES, tuple(LINEUP), 0, accounts), **change)


def planned(labels=LABELS, **change):
    return [scenario(label, **change) for label in labels]


def seeds_of(scenarios, root=ROOT):
    return tuple(scenario_sources(root, one)["deal"].seed for one in scenarios)


def roles_of(scenarios, root=ROOT):
    return Roles(seeds_of(scenarios, root), EVAL, (STATION.id,), ("station-b",))


def settle(dealt, plan, funding, store, ledger, api):
    """The figures of the run handed in, as the batch path gives them: seat, account, equity after every hand, net."""
    scores, again = [], {(rebuy.hand_no, rebuy.seat) for rebuy in dealt.rebuys}
    for seat, (bankroll, _) in enumerate(funding):
        path, stands, at = [(0, bankroll)], bankroll, plan.first_hand_seq
        for hand in dealt.hands:
            at += (hand["hand_no"], seat) in again  # a buy-in before the hand takes a sequence number of the seat's own
            stands += hand["report"]["net"][seat]
            path.append((at, stands))
            at += 1
        scores.append(SimpleNamespace(seat=seat, trajectory_id=plan.seats[seat][1], equity_cents=tuple(path), net_cents=stands - bankroll))
    return SimpleNamespace(ok=True, code="complete", scores=tuple(scores), rake_cents=dealt.rake_cents)


def check(store, session_id, hands):
    return SimpleNamespace(status="matched")


class Inside:
    def __init__(self, cost=0.25):
        self.task, self.version, self.run_id = "CASH-03 scenarios", SHA, "run-1"
        self.own, self.cost, self.calls = 1.0, cost, []

    def ready(self):
        return True

    def call(self, step, args, cpu_left, wall_left):
        try:
            value = step(*args)
        except Exception as failed:  # noqa: BLE001
            self.own += self.cost
            self.calls.append(getattr(failed, "code", "raised"))
            return Supervised("raised", None, True, 0)
        self.own += self.cost
        self.calls.append(len(value.permits) if type(value) is Receipt else value)  # what the entry is told
        return Supervised("returned", value, True, 0)

    def meter(self):
        return self.own, 0.0


def entry(path):
    return Plan("cash", "CASH-03 scenarios", SHA, "run-1", path, enabled=True, first=True)


def ran(tmp_path, scenarios=None, roles=None, groups=GROUPS, root=ROOT, budget=None, chunk=1, cost=0.25, name="t0.db", settling=None):
    """One run of the scenarios through the entry: (record, the run, the supervisor, the book's path)."""
    scenarios = planned() if scenarios is None else scenarios
    path = str(tmp_path / name)
    made = ScenarioRun(root, scenarios, roles_of(scenarios, root) if roles is None else roles, groups, [(None, None)] * len(scenarios),
                       None, run_id="run-1", trial_id="cash:a", live=lambda run_id, trial_id: run_in_progress(path, run_id, trial_id))
    book, inside = TrialBook(path), Inside(cost)
    try:
        with patch.object(cash_flow, "settle_run", settling or settle), patch.object(cash_flow, "check_session", check):
            record = made.run(entry(path), book, "a", budget or Budget(60, len(scenarios)), supervisor=inside, meter=inside.meter,
                              outer_meter=lambda: (inside.own, 0.0), clock=lambda: inside.own, cores=lambda: 1, chunk=chunk)
    finally:
        book.close()
    return record, made, inside, path


def expected(scenarios=None, root=ROOT, path=None, **change):
    return {"entry": entry(path), "run_id": "run-1", "trial_id": "cash:a", "root": root, "groups": GROUPS,
            "scenarios": planned() if scenarios is None else scenarios, **change}


def evidence(made, record, path, plan=None):
    return made.verified_evidence(expected(path=path) if plan is None else {**plan, "entry": plan["entry"] if plan["entry"].book_path else entry(path)})


def refused(tmp_path, code, **how):
    record, made, inside, _ = ran(tmp_path, **how)
    assert made.permits == () and made.result is None and record.outcome.hands == 0
    if code == "bad_roles":  # two deals alike are two training seeds alike: the entry refuses the roles, the step is not called
        assert inside.calls == [] and record.outcome.status == "refused" and made.state == "open"
    else:
        assert inside.calls == [code] and made.state == "failed" and record.outcome.status == "failed"
    return made


@pytest.mark.parametrize("chunk", [1, 2])
def test_two_scenarios_are_one_registration_one_permit_each_and_tables_of_their_own(tmp_path, chunk):
    record, made, inside, path = ran(tmp_path, chunk=chunk)
    assert record.outcome.status in ("completed", "stopped") and record.outcome.hands == 2 and record.halted is False
    assert made.permits == (1, 2) and made.state == "settled" and sum(n for n in inside.calls) == 2
    book = TrialBook(path)
    try:
        assert [row[0] for row in book.trials()] == ["cash:a"]  # the entry was opened once, not once a scenario
    finally:
        book.close()
    found = evidence(made, record, path)
    assert len(found) == 2
    for (mine, rebuilt, totals), flow, one in zip(found, made.flows, planned(), strict=True):
        (hand,), _ = flow.evidence
        assert hand["hand_no"] == 1 and hand["table"] == one.table and list(hand["stacks"]) == [20000] * 6  # a new table, new stacks
        assert hand["seed"] == mine["deal"].seed and flow.built["streams"] == tuple(stream.seed for stream in mine["streams"])
        assert len(rebuilt) == 1 and sum(totals["net"]) == -totals["rake"]


def test_the_reviewed_example_is_dealt_from_the_high_63_bits_in_the_wired_path(tmp_path):
    """Plan 8142605557: `training_sources(1, "hand-63")` gives the deal 11013015225519973353, which no role takes."""
    record, made, _, path = ran(tmp_path)
    first = made.sources[0]
    assert first["deal"] == derive(1, "training", "hand-63", "deal") and first["deal"].derived == 11013015225519973353
    assert first["deal"].seed == 5506507612759986676 != 11013015225519973353 % 2**32
    (hand,), _ = made.flows[0].evidence
    assert hand["seed"] == 5506507612759986676 and roles_of(planned()).train_seeds[0] == 5506507612759986676
    assert first["streams"][0].seed == derive(1, "training", "hand-63", "seat", 0).derived >> 1
    assert evidence(made, record, path)[0][0] == first


def test_the_same_plan_run_twice_gives_the_same_evidence_and_no_difference_at_any_seat(tmp_path):
    """A/A: two books, two runs of one plan."""
    one, two = ran(tmp_path, name="a.db"), ran(tmp_path, name="b.db", chunk=2)
    first, second = evidence(one[1], one[0], one[3]), evidence(two[1], two[0], two[3])
    assert first == second
    assert [flow.evidence for flow in one[1].flows] == [flow.evidence for flow in two[1].flows]
    for (_, _, mine), (_, _, theirs) in zip(first, second, strict=True):
        assert [a - b for a, b in zip(mine["net"], theirs["net"], strict=True)] == [0] * 6


def test_a_scenario_does_not_carry_stacks_or_memory_into_the_next(tmp_path):
    """The second scenario alone, in a run of its own, plays the hand it plays after the first."""
    both, alone = ran(tmp_path, name="a.db"), ran(tmp_path, planned(LABELS[1:]), name="b.db")
    assert both[1].flows[1].evidence == alone[1].flows[0].evidence


def collide(monkeypatch, pairs):
    real = cash_sources.source  # the derivation that `evaluation_sources` and `hand_sources` both go through
    monkeypatch.setattr(cash_sources, "source", lambda root, purpose, *path: pairs.get((purpose, path), real(root, purpose, *path)))


COLLISIONS = {
    "two deals one seed": ({("training", ("hand-63", "deal")): 2, ("training", ("hand-64", "deal")): 3}, "bad_roles"),
    "a deal and a stream of another scenario": ({("training", ("hand-63", "deal")): 2, ("training", ("hand-64", "seat", 4)): 3},
                                                "source_collision"),
    "two streams of one table": ({("training", ("hand-63", "seat", 0)): 2, ("training", ("hand-63", "seat", 1)): 3}, "source_collision"),
    "a deal and a sealed opponent": ({("training", ("hand-64", "deal")): 2, ("sealed", ("tight_weak", 0, "opponent", 2, 3)): 3},
                                     "source_shared"),
    "a stream and an evaluation deal": ({("training", ("hand-63", "seat", 5)): 2, ("evaluation", ("tight_weak", 0, "deal")): 3},
                                        "source_shared"),
}


@pytest.mark.parametrize("how", list(COLLISIONS))
def test_seeds_really_used_that_fall_together_refuse_the_run_before_its_first_permit(tmp_path, monkeypatch, how):
    """The derived values differ; `>> 1` gives one seed. Nothing is drawn again and nothing is dealt."""
    pairs, code = COLLISIONS[how]
    collide(monkeypatch, pairs)
    made = refused(tmp_path, code)
    assert made.flows is None and made.sources is None


def test_a_seed_of_the_roles_evaluation_that_a_stream_uses_refuses_the_run(tmp_path):
    scenarios = planned()
    stream = scenario_sources(ROOT, scenarios[1])["streams"][3].seed
    refused(tmp_path, "source_shared", roles=Roles(seeds_of(scenarios), (4, stream), (STATION.id,), ("station-b",)))


DESIGNS = {
    "the sealed partition's lineup left out": {lineup: [0] for lineup in LINEUPS if lineup != "tight_weak"},
    "no design": None,
    "an empty one": {},
    "a lineup with no group": {**GROUPS, "tight_weak": []},
    "groups that can be read once": {**GROUPS, "tight_weak": iter([0])},
    "a lineup that is none": {**GROUPS, "another": [0]},
    "a group twice": {**GROUPS, "tight_weak": [0, 0]},
}


@pytest.mark.parametrize("how", list(DESIGNS))
def test_a_design_that_does_not_name_every_lineup_starts_nothing(tmp_path, monkeypatch, how):
    """Review 8143915667: with the sealed sources left out of a list handed in, a training deal that falls on a
    sealed opponent's seed was dealt and settled. The other partitions are derived here, from a whole design."""
    collide(monkeypatch, {("training", ("hand-63", "deal")): 2, ("sealed", ("tight_weak", 0, "opponent", 2, 3)): 3})
    refused(tmp_path, "bad_design", groups=DESIGNS[how], name="a.db")
    refused(tmp_path, "source_shared", name="b.db")  # the whole design: the collision is seen


def test_a_group_the_design_adds_is_held_against_the_training_too(tmp_path, monkeypatch):
    collide(monkeypatch, {("training", ("hand-64", "seat", 2)): 2, ("screening", ("strong_baseline", 7, "tested", 4)): 3})
    assert ran(tmp_path, name="a.db")[1].state == "settled"  # group 7 is not in the design: nothing falls together
    refused(tmp_path, "source_shared", groups={**GROUPS, "strong_baseline": [0, 7]}, name="b.db")


@pytest.mark.parametrize("how", ["the other way round", "one twice", "one short", "a seed of another root", "a seed one off"])
def test_roles_whose_training_seeds_are_not_the_scenarios_deals_in_order_refuse_the_run(tmp_path, how):
    a, b = seeds_of(planned())
    seeds = {"the other way round": (b, a), "one short": (a,), "a seed of another root": (a, seeds_of(planned(), 2)[1]),
             "one twice": (a, a), "a seed one off": (a, b + 1)}[how]
    try:
        roles = Roles(seeds, EVAL, (STATION.id,), ("station-b",))
        record, made, _, _ = ran(tmp_path, roles=roles)
    except FlowError:
        return
    assert made.permits == () and made.result is None and record.outcome.hands == 0 and record.outcome.status in ("failed", "refused")


def test_scenarios_that_cannot_be_told_apart_or_are_not_scenarios_refuse_the_run(tmp_path):
    for n, bad in enumerate((planned(("hand-63", "hand-63")), [scenario("hand-63"), scenario("hand-64", plan=SimpleNamespace(session_id="S-hand-63"))],
                             [scenario("hand-63", hero=6)], [scenario("hand-63", lineup=tuple(LINEUP[:5]))], iter(planned()))):
        made = ScenarioRun(ROOT, bad, Roles((1,), EVAL, (STATION.id,), ("b",)), GROUPS, [(None, None)], None, run_id="run-1", trial_id="cash:a",
                           live=lambda *_: True)
        with pytest.raises(FlowError) as raised:
            made._step(1, (1,), (STATION.id,), lambda: True)
        assert raised.value.code == "bad_scenarios" and made.state == "failed", n


def test_opponents_who_do_not_sit_refuse_the_run(tmp_path):
    scenarios = planned()
    refused(tmp_path, "opponents_differ", roles=Roles(seeds_of(scenarios), EVAL, (STATION.id, "another"), ("station-b",)))


def test_a_run_stopped_before_its_second_scenario_gives_no_evidence(tmp_path):
    record, made, _, path = ran(tmp_path, budget=Budget(60, 1))
    assert record.outcome.hands == 1 and made.permits == (1,) and made.state in ("open", "short") and made.result is None
    with pytest.raises(BadEvidence) as raised:
        evidence(made, record, path)
    assert raised.value.code == "run_not_settled"


def test_a_run_that_went_over_its_budget_gives_no_evidence_though_every_scenario_settled(tmp_path):
    """Review 8143441762, for the scenarios: 61 s a call against 60."""
    record, made, _, path = ran(tmp_path, chunk=2, cost=61.0)
    assert (record.outcome.status, record.outcome.code) == ("failed", "cpu_overrun") and made.state == "settled"
    with pytest.raises(BadEvidence) as raised:
        evidence(made, record, path)
    assert raised.value.code == "run_not_whole"


PLANS = {
    "another entry plan": (lambda: {**expected(), "entry": Plan("cash", "CASH-03 scenarios", "d" * 40, "run-1", "x", enabled=True, first=True)},
                           "another_run"),
    "another design": (lambda: expected(groups={**GROUPS, "tight_weak": [0, 1]}), "design_differs"),
    "the scenarios the other way round": (lambda: expected(planned(LABELS[::-1])), "sources_differ"),
    "another root": (lambda: expected(root=2), "sources_differ"),
    "another label": (lambda: expected(planned(("hand-63", "hand-65"))), "sources_differ"),
    "one scenario": (lambda: expected(planned(LABELS[:1])), "bad_expectation"),
    "another run": (lambda: expected(run_id="run-2"), "run_differs"),
    "the hero's bankroll 20000": (lambda: expected(planned(funding=((20000, 20000), *FUNDING[1:]))), "run_differs"),
    "the hero another version": (lambda: expected(planned(lineup=(PRESSURE.changed("open_bps", 5000), *LINEUP[1:]))), "run_differs"),
    "another seat the hero's": (lambda: expected(planned(hero=1)), "run_differs"),
    "another session": (lambda: expected([scenario("hand-63", plan=SimpleNamespace(session_id="X")), scenario("hand-64")]), "run_differs"),
    "another table": (lambda: expected([scenario("hand-63", table="U"), scenario("hand-64")]), "run_differs"),
    "no scenarios": (lambda: expected([]), "bad_expectation"),
}


@pytest.mark.parametrize("how", list(PLANS))
def test_the_evidence_is_only_the_planned_run_s(tmp_path, how):
    record, made, _, path = ran(tmp_path)
    plan, code = PLANS[how]
    with pytest.raises(BadEvidence) as raised:
        evidence(made, record, path, plan())
    assert raised.value.code == code


def test_a_run_of_another_plan_stands_under_its_own_and_not_under_this_one(tmp_path):
    theirs = planned(LABELS[::-1])
    record, made, _, path = ran(tmp_path, theirs)
    assert len(evidence(made, record, path, expected(theirs))) == 2
    with pytest.raises(BadEvidence):
        evidence(made, record, path)


def test_a_scenario_s_hand_or_talk_changed_after_the_run_gives_no_evidence(tmp_path):
    record, made, _, path = ran(tmp_path)
    kept = copy.deepcopy(made.flows[1]._talks)
    made.flows[1]._talks[0] = made.flows[0]._talks[0]
    with pytest.raises(BadEvidence):
        evidence(made, record, path)
    made.flows[1]._talks[:] = kept
    made.flows[0]._hands[0], made.flows[1]._hands[0] = made.flows[1]._hands[0], made.flows[0]._hands[0]
    with pytest.raises(BadEvidence):
        evidence(made, record, path)


def test_the_run_is_not_started_under_another_plan_or_name(tmp_path):
    scenarios = planned()
    made = ScenarioRun(ROOT, scenarios, roles_of(scenarios), GROUPS, [(None, None)] * 2, None, run_id="run-1", trial_id="cash:a", live=lambda *_: True)
    path = str(tmp_path / "t0.db")
    for plan, name in ((Plan("cash", "t", SHA, "run-2", path, enabled=True, first=True), "a"),
                       (Plan("cash", "t", SHA, "run-1", path, enabled=True, first=True), "b")):
        with pytest.raises(FlowError) as raised:
            made.run(plan, None, name, Budget(60, 2))
        assert raised.value.code == "run_differs"


def test_a_plan_that_is_not_enabled_starts_nothing(tmp_path):
    """Closed unless opened: the plan's own default."""
    scenarios = planned()
    path = str(tmp_path / "t0.db")
    made = ScenarioRun(ROOT, scenarios, roles_of(scenarios), GROUPS, [(None, None)] * 2, None, run_id="run-1", trial_id="cash:a",
                       live=lambda run_id, trial_id: run_in_progress(path, run_id, trial_id))
    book, inside = TrialBook(path), Inside()
    try:
        record = made.run(Plan("cash", inside.task, SHA, "run-1", path, first=True), book, "a", Budget(60, 2), supervisor=inside,
                          meter=inside.meter, outer_meter=lambda: (inside.own, 0.0), clock=lambda: inside.own, cores=lambda: 1, chunk=1)
    finally:
        book.close()
    assert record.outcome.status == "refused" and inside.calls == [] and made.state == "open" and made.permits == ()


def test_two_deals_that_fall_together_are_refused_by_the_step_too(monkeypatch):
    """Without the entry's own check of the roles: the plan itself says source_collision."""
    collide(monkeypatch, {("training", ("hand-63", "deal")): 2, ("training", ("hand-64", "deal")): 3})
    asked = []
    made = ScenarioRun(ROOT, planned(), Roles((1, 1), EVAL, (STATION.id,), ("b",)), GROUPS, [(None, None)] * 2, None, run_id="run-1",
                       trial_id="cash:a", live=lambda *_: True)
    with pytest.raises(FlowError) as raised:
        made._step(2, (1, 1), (STATION.id,), lambda: asked.append(1) or True)
    assert raised.value.code in ("bad_roles", "source_collision") and asked == [] and made.flows is None


@pytest.mark.parametrize("books", [[(None, None)], [(None, None)] * 3, None, iter([(None, None)] * 2), [(None,), (None, None)]])
def test_books_that_are_not_a_pair_for_each_scenario_refuse_the_run(books):
    scenarios = planned()
    made = ScenarioRun(ROOT, scenarios, roles_of(scenarios), GROUPS, books, None, run_id="run-1", trial_id="cash:a", live=lambda *_: True)
    with pytest.raises(FlowError) as raised:
        made._step(1, seeds_of(scenarios), (STATION.id,), lambda: True)
    assert raised.value.code == "bad_books" and made.flows is None


def test_one_store_or_one_ledger_for_two_scenarios_refuses_the_run():
    scenarios, store, ledger = planned(), object(), object()
    for books in ([(store, ledger), (store, object())], [(store, ledger), (object(), ledger)], [(store, store), (object(), object())],
                  [(store, ledger), (ledger, object())]):
        made = ScenarioRun(ROOT, scenarios, roles_of(scenarios), GROUPS, books, None, run_id="run-1", trial_id="cash:a", live=lambda *_: True)
        with pytest.raises(FlowError) as raised:
            made._step(1, seeds_of(scenarios), (STATION.id,), lambda: True)
        assert raised.value.code == "bad_books"


# ------------------------------------------------------------------------------------ review 8143915667

def test_a_run_that_went_over_cannot_borrow_the_whole_run_of_the_same_name_in_another_book(tmp_path):
    """Two books, both run-1 / cash:a: A whole, B over. Nothing of A's is taken in for B - the record is B's own,
    the book is the one B was registered in - and B naming A's entry plan is another run."""
    from training.hand_evidence import book_error

    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    a_record, a, _, a_path = ran(tmp_path / "a", chunk=2)
    b_record, b, _, b_path = ran(tmp_path / "b", chunk=2, cost=61.0)
    assert len(a.verified_evidence(expected(path=a_path))) == 2
    for plan, code in ((expected(path=b_path), "run_not_whole"), (expected(path=a_path), "another_run")):
        with pytest.raises(BadEvidence) as raised:
            b.verified_evidence(plan)
        assert raised.value.code == code
    with pytest.raises(BadEvidence) as raised:
        a.verified_evidence(expected(path=b_path))
    assert raised.value.code == "another_run"
    # The check itself, with what could be put together by hand:
    assert book_error(a_record, entry(a_path), "cash:a", 2, Budget(60, 2)) is None
    assert book_error(a_record, entry(b_path), "cash:a", 2, Budget(60, 2)) == "another_run"  # A's record is not of B's plan
    as_b = replace(a_record, plan=entry(b_path))  # A's success, said to be of B's book
    assert book_error(as_b, entry(b_path), "cash:a", 2, Budget(60, 2)) == "book_differs"
    assert book_error(b_record, entry(b_path), "cash:a", 2, Budget(60, 2)) == "run_not_whole"
    other = replace(entry(a_path), version="d" * 40)  # the successful record with another version
    assert book_error(replace(a_record, plan=other), other, "cash:a", 2, Budget(60, 2)) == "book_differs"
    assert book_error(replace(a_record, plan=other), entry(a_path), "cash:a", 2, Budget(60, 2)) == "another_run"
    assert book_error(a_record, replace(entry(a_path), inputs=("seeds",)), "cash:a", 2, Budget(60, 2)) == "another_run"
    assert book_error(a_record, entry(a_path), "cash:b", 2, Budget(60, 2)) == "another_run"
    assert book_error(a_record, entry(a_path), "cash:a", 3, Budget(60, 2)) == "hands_differ"
    assert book_error(a_record, entry(str(tmp_path / "none.db")), "cash:a", 2, Budget(60, 2)) == "another_run"


def test_the_same_book_opened_again_bears_the_run_out_and_a_later_refusal_is_not_its_record(tmp_path):
    record, made, _, path = ran(tmp_path)
    book = TrialBook(path)
    book.close()
    assert len(evidence(made, record, path)) == 2 and len(evidence(made, record, path)) == 2
    book = TrialBook(path)
    try:
        again = made.run(entry(path), book, "a", Budget(60, 2))  # asked again: refused, and its refusal is not the run's record
    finally:
        book.close()
    assert again.outcome.status == "refused" and made._entry[2] is record and len(evidence(made, record, path)) == 2


STORY = (  # review 8145483454 - runs and trials that do not tell one story: each a book the next entry stops on
    # the trial's row again under a name no run has: 500 ms and 4 hands charged for 250 and 2
    "INSERT INTO trial SELECT 'cash:z', state, code, budget_cpu_seconds, budget_hands, hands, cpu_ms FROM trial WHERE trial_id = 'cash:a'",
    # the same, its state not known: nothing can be summed
    "INSERT INTO trial SELECT 'cash:z', 'unknown', code, budget_cpu_seconds, budget_hands, hands, cpu_ms FROM trial WHERE trial_id = 'cash:a'",
    # a second run that says the trial is its own
    "INSERT INTO run SELECT 'run-0', task, version, kind, 0, depends_on, inputs, trial_id, state, ended FROM run WHERE run_id = 'run-1'",
    # the run's trial booked as it did not end
    "UPDATE trial SET code = 'completed' WHERE trial_id = 'cash:a'",
    "UPDATE trial SET cpu_ms = cpu_ms + 1 WHERE trial_id = 'cash:a'",
)


def test_a_book_changed_after_the_run_does_not_bear_it_out(tmp_path):
    import sqlite3

    record, made, _, path = ran(tmp_path)
    for sql, code in (("UPDATE run SET version = 'd'", "book_differs"), ("UPDATE tail SET over = 1", "run_not_cleared"),
                      ("INSERT INTO anomaly (run_id, own, children) VALUES ('run-1', 1.0, 0.0)", "run_not_cleared"),
                      ("UPDATE trial SET hands = 1", "book_differs"),
                      # review 8144437254 - one thing changed at a time, each a contradiction in the book:
                      ("UPDATE tail SET ms = 61000", "run_not_cleared"),  # 61 s outside the trial, and not marked over
                      ("INSERT INTO unconfirmed VALUES ('cash:a')", "run_not_cleared"),
                      ("DELETE FROM once", "book_differs"),
                      ("DELETE FROM handover", "run_not_cleared"),
                      ("UPDATE trial SET budget_hands = 1", "book_differs"),
                      ("UPDATE trial SET budget_cpu_seconds = 60", "book_differs"),
                      ("UPDATE run SET state = 'cleared'", "run_not_cleared"),  # cleared, and still held with its reading beside it
                      ("UPDATE tail SET held = 0", "run_not_cleared"),
                      ("UPDATE tail SET held = 1", "run_not_cleared"),
                      ("UPDATE handover SET limit_ms = 120000", "run_not_cleared"),
                      ("UPDATE once SET version = 'd'", "book_differs"),
                      ("DELETE FROM tail", "run_not_cleared"),
                      # review 8144699584 - what the next entry stops on, and the record's own reading:
                      ("UPDATE once SET name = 'other'", "book_differs"),
                      ("UPDATE handover SET own = -1", "run_not_cleared"),
                      ("UPDATE handover SET children = -1", "run_not_cleared"),
                      ("UPDATE handover SET own = 'x'", "run_not_cleared"),
                      ("UPDATE tail SET ms = 1", "run_not_cleared"),  # the record says 0 outside the trial
                      ("INSERT INTO once VALUES ('other', 'cash:z', 't', 'v', 'run-9')", "book_differs"),
                      ("INSERT INTO handover VALUES ('run-9', -1, 0, 1000)", "run_not_cleared"),
                      # review 8144974326 - rows of a run that is not there: the next entry stops on them
                      ("INSERT INTO handover VALUES ('run-9', 1.25, 0, 60000)", "run_not_cleared"),
                      ("INSERT INTO tail VALUES ('run-9', 0, 0, 0)", "run_not_cleared"),
                      *((sql, "book_differs") for sql in STORY)):
        db = sqlite3.connect(path)
        kept = "\n".join(db.iterdump())
        db.execute(sql)
        db.commit()
        db.close()
        with pytest.raises(BadEvidence) as raised:
            evidence(made, record, path)
        assert raised.value.code == code, sql
        (tmp_path / "t0.db").unlink()
        db = sqlite3.connect(path)
        db.executescript(kept)
        db.close()
    assert len(evidence(made, record, path)) == 2


def test_rows_given_as_lists_are_refused_and_what_is_changed_outside_later_is_not_played(tmp_path):
    """Review 8143915667: the second scenario's funding rows were lists, and its hero's bankroll was changed from
    500000 to 20000 after the first call returned."""
    listed = [scenario("hand-63"), scenario("hand-64", funding=tuple([500000, 20000] for _ in range(6)))]
    refused(tmp_path, "bad_scenarios", scenarios=listed, name="a.db")
    given = planned()
    path = str(tmp_path / "b.db")
    made = ScenarioRun(ROOT, given, roles_of(given), GROUPS, [(None, None)] * 2, None, run_id="run-1", trial_id="cash:a",
                       live=lambda run_id, trial_id: run_in_progress(path, run_id, trial_id))
    given[1] = scenario("hand-64", funding=((20000, 20000), *FUNDING[1:]))  # the caller's list, after the run was made
    book, inside = TrialBook(path), Inside()
    try:
        with patch.object(cash_flow, "settle_run", settle), patch.object(cash_flow, "check_session", check):
            record = made.run(entry(path), book, "a", Budget(60, 2), supervisor=inside, meter=inside.meter,
                              outer_meter=lambda: (inside.own, 0.0), clock=lambda: inside.own, cores=lambda: 1, chunk=1)
    finally:
        book.close()
    assert record.outcome.hands == 2 and made.flows[1].built["funding"] == FUNDING
    assert len(made.verified_evidence(expected(path=path))) == 2  # under the plan as it was fixed
    with pytest.raises(BadEvidence):
        made.verified_evidence(expected(given, path=path))


def test_a_design_changed_after_the_run_was_made_is_not_the_run_s(tmp_path):
    groups = {lineup: [0] for lineup in LINEUPS}
    scenarios = planned()
    made = ScenarioRun(ROOT, scenarios, roles_of(scenarios), groups, [(None, None)] * 2, None, run_id="run-1", trial_id="cash:a",
                       live=lambda *_: True)
    groups["tight_weak"].append(1)
    del groups["strong_baseline"]
    assert made._groups == {lineup: (0,) for lineup in LINEUPS}


@pytest.mark.parametrize("change", [{"button": 6}, {"button": -1}, {"table": ""}])
def test_a_second_table_that_cannot_be_dealt_stops_the_run_before_the_first_writes(tmp_path, change):
    """Review 8143915667: the second scenario's button 6."""
    asked = []

    def settling(*args):
        asked.append(1)
        return settle(*args)

    scenarios = [scenario("hand-63"), scenario("hand-64", **change)]
    record, made, inside, _ = ran(tmp_path, scenarios, settling=settling)
    assert made.permits == () and made.done == 0 and asked == [] and record.outcome.hands == 0
    assert inside.calls in (["deal_failed"], ["bad_table"], ["bad_scenarios"]) and made.state == "failed"


def test_a_permit_is_counted_when_it_is_given_though_the_scenario_then_fails_to_settle(tmp_path):
    """Review 8143915667: the second settling fails - two hands in the trial's row, and two permits, one scenario done."""
    asked = []

    def settling(*args):
        asked.append(1)
        return settle(*args) if len(asked) == 1 else SimpleNamespace(ok=False, code="target_closed")

    record, made, inside, path = ran(tmp_path, chunk=2, settling=settling)
    assert made.permits == (1, 2) and made.done == 1 and made.state == "failed" and made.result is None
    assert record.outcome.status == "failed" and record.outcome.hands == 2 and inside.calls == ["settle_failed"]
    with pytest.raises(BadEvidence) as raised:
        evidence(made, record, path)
    assert raised.value.code == "run_not_settled"


class Held:
    """Something with a connection of its own to a file, as a store or a ledger has."""

    def __init__(self, path):
        import sqlite3

        self._db = sqlite3.connect(str(path))


def test_two_connections_to_one_file_are_one_book_and_refuse_the_run_with_no_permit(tmp_path):
    """Review 8143915667: one source opened twice passed, and one target for both failed only at the second scenario."""
    scenarios = planned()

    def made_with(books):
        made = ScenarioRun(ROOT, scenarios, roles_of(scenarios), GROUPS, books, None, run_id="run-1", trial_id="cash:a", live=lambda *_: True)
        asked = []
        try:
            with patch.object(cash_flow, "settle_run", settle), patch.object(cash_flow, "check_session", check):
                made._step(2, seeds_of(scenarios), (STATION.id,), lambda: asked.append(1) or True)
        except FlowError as failed:
            return failed.code, asked
        return made.state, asked

    file = {name: tmp_path / f"{name}.db" for name in "abcd"}
    assert made_with([(Held(file["a"]), Held(file["b"])), (Held(file["c"]), Held(file["d"]))]) == ("settled", [1, 1])
    for books in ([(Held(file["a"]), Held(file["b"])), (Held(file["a"]), Held(file["d"]))],  # one source, two connections
                  [(Held(file["a"]), Held(file["b"])), (Held(file["c"]), Held(file["b"]))],  # one target
                  [(Held(file["a"]), Held(file["a"])), (Held(file["c"]), Held(file["d"]))],  # a store that is its own ledger
                  [(Held(file["a"]), Held(file["b"])), (Held(file["b"]), Held(file["d"]))]):
        assert made_with(books) == ("bad_books", [])
    (tmp_path / "link.db").symlink_to(file["a"])
    assert made_with([(Held(file["a"]), Held(file["b"])), (Held(tmp_path / "link.db"), Held(file["d"]))]) == ("bad_books", [])


def test_scenarios_that_share_a_label_without_being_arms_of_it_are_refused(tmp_path):
    """CASH-03B: one label twice is one deal twice - allowed only as named arms of one table."""
    refused(tmp_path, "bad_scenarios", scenarios=[scenario("hand-63"), scenario("hand-63", table="U", plan=SimpleNamespace(
        session_id="X", seats=tuple((seat, f"x-P{seat}") for seat in range(6)), first_hand_seq=2))], roles=Roles(
            seeds_of(planned(LABELS[:1])), EVAL, (STATION.id,), ("station-b",)))


def followed(path, inside, kind="cash", ahead=0.0):
    """A later run in the same book - run-2, not a first one, the empty step, one hand - by the same meter."""
    from training.first_trial_drill import empty_training
    from training.t0_entry import run_t0

    inside.own += ahead
    inside.run_id = "run-2"
    book = TrialBook(path)
    try:
        return run_t0(Plan(kind, inside.task, SHA, "run-2", path, enabled=True), book, "b", Budget(60, 1),
                      Roles((9,), (8,), ("x",), ("y",)), empty_training, supervisor=inside, meter=inside.meter,
                      outer_meter=lambda: (inside.own, 0.0), clock=lambda: inside.own, cores=lambda: 1, chunk=1)
    finally:
        book.close()


def state_of(path):
    import sqlite3

    db = sqlite3.connect(path)
    try:
        return (db.execute("SELECT state FROM run WHERE run_id = 'run-1'").fetchall(),
                db.execute("SELECT ms, over, held FROM tail WHERE run_id = 'run-1'").fetchall(),
                db.execute("SELECT run_id FROM handover").fetchall())
    finally:
        db.close()


def test_a_run_taken_over_by_the_next_one_in_the_same_book_is_still_borne_out(tmp_path):
    """Review 8144437254: a lawful hand-over - ended and held becomes cleared and not held, the reading left moves
    on to the next run - and the first run's evidence was refused as not cleared."""
    record, made, inside, path = ran(tmp_path, chunk=2)
    assert state_of(path) == ([("ended",)], [(0, 0, 2)], [("run-1",)]) and len(evidence(made, record, path)) == 2
    later = followed(path, inside)
    assert later.outcome.hands == 1 and later.halted is False
    assert state_of(path) == ([("cleared",)], [(0, 0, 0)], [("run-2",)])
    assert len(evidence(made, record, path)) == 2


def test_a_run_found_over_when_it_is_taken_over_gives_no_evidence(tmp_path):
    """The time between the reading a run left and a run of another kind is the first run's: 100 s of it are over 60."""
    record, made, inside, path = ran(tmp_path, chunk=2)
    assert len(evidence(made, record, path)) == 2
    followed(path, inside, kind="mtt", ahead=100.0)
    state = state_of(path)
    assert state[0] == [("cleared",)] and state[1][0][0] >= 100000 and state[1][0][1:] == (1, 0)
    with pytest.raises(BadEvidence) as raised:
        evidence(made, record, path)
    assert raised.value.code == "run_not_cleared"


def test_a_little_time_added_at_a_hand_over_stays_within_the_budget_and_the_evidence(tmp_path):
    record, made, inside, path = ran(tmp_path, chunk=2)
    followed(path, inside, kind="mtt", ahead=2.0)
    state = state_of(path)
    assert state[0] == [("cleared",)] and state[1] == [(2000, 0, 0)] and len(evidence(made, record, path)) == 2


@pytest.mark.parametrize("change", [{"first_hand_seq": 3}, {"first_hand_seq": 0}])
def test_a_second_settling_plan_the_batch_path_will_refuse_stops_the_run_before_the_first_permit(tmp_path, change):
    """Review 8144437254: the second scenario's feed plan begins at sequence 3 - the first was settled, then the second failed."""
    asked = []

    def settling(*args):
        asked.append(1)
        return settle(*args)

    second = scenario("hand-64")
    vars(second.plan).update(change)
    record, made, inside, _ = ran(tmp_path, [scenario("hand-63"), second], settling=settling)
    assert inside.calls == ["bad_plan"] and made.permits == () and made.done == 0 and asked == [] and record.outcome.hands == 0


def test_a_hard_link_to_a_file_is_that_file(tmp_path):
    """Review 8144437254: the second source opened by a hard link to the first settled both scenarios."""
    import os

    scenarios = planned()
    files = [tmp_path / f"{name}.db" for name in "abcd"]
    first = [(Held(files[0]), Held(files[1])), (Held(files[2]), Held(files[3]))]
    for one in first:
        for held in one:
            held._db.execute("CREATE TABLE t (x)")  # the files are there
            held._db.commit()
    os.link(files[0], tmp_path / "hard.db")
    for books, wanted in ((first, "settled"), ([first[0], (Held(tmp_path / "hard.db"), first[1][1])], "bad_books")):
        made = ScenarioRun(ROOT, scenarios, roles_of(scenarios), GROUPS, books, None, run_id="run-1", trial_id="cash:a", live=lambda *_: True)
        asked = []
        try:
            with patch.object(cash_flow, "settle_run", settle), patch.object(cash_flow, "check_session", check):
                made._step(2, seeds_of(scenarios), (STATION.id,), lambda asked=asked: asked.append(1) or True)
            found = made.state
        except FlowError as failed:
            found = failed.code
        assert (found, asked) == (wanted, [1, 1] if wanted == "settled" else [])


def test_permits_changed_after_the_settling_are_not_the_run_s(tmp_path):
    """Review 8145483454: a table's own permits emptied, renumbered or made a flag with the run's total untouched -
    and the run's first permit made True - still gave both hands' evidence."""
    record, made, _, path = ran(tmp_path, chunk=2)
    assert len(evidence(made, record, path)) == 2

    def refused():
        with pytest.raises(BadEvidence) as raised:
            evidence(made, record, path)
        assert raised.value.code == "permits_differ"

    first = made.flows[0]
    for forged in ([], [99], [True], [1, 1], [2]):
        kept, first._permits = first._permits, forged
        refused()
        first._permits = kept
    for forged in ([True, 2], [2, 1], [1], [1, 2, 3], [1.0, 2], [1, 1]):
        kept, made._permits = made._permits, forged
        refused()
        made._permits = kept
    made._done = 1
    refused()
    made._done = 2
    assert len(evidence(made, record, path)) == 2  # as it was: borne out again
