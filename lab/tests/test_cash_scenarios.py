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
from training.cash_scenarios import Scenario, ScenarioRun, scenario_sources
from training.cash_sources import derive, evaluation_sources, flat
from training.hand_evidence import BadEvidence
from training.t0_entry import Plan, run_in_progress
from training.trial_guard import Budget, Roles, Supervised, TrialBook

from .test_referee_record import RULES
from .test_seat_table import FUNDING, LINEUP

SHA, ROOT = "e" * 40, 1
LABELS = ("hand-63", "hand-64")
OTHERS = evaluation_sources(ROOT, {"tight_weak": [0]})
EVAL = (4, 5)


def scenario(label, **change):
    return replace(Scenario(label, "T-" + label, FUNDING, 5, RULES, tuple(LINEUP), 0, SimpleNamespace(session_id="S-" + label)), **change)


def planned(labels=LABELS, **change):
    return [scenario(label, **change) for label in labels]


def seeds_of(scenarios, root=ROOT):
    return tuple(scenario_sources(root, one)["deal"].seed for one in scenarios)


def roles_of(scenarios, root=ROOT):
    return Roles(seeds_of(scenarios, root), EVAL, (STATION.id,), ("station-b",))


def settle(dealt, plan, funding, store, ledger, api):
    net = tuple(away + table - pair[0] for away, table, pair in zip(dealt.bank_cents, dealt.table_cents, funding, strict=True))
    return SimpleNamespace(ok=True, code="complete", scores=tuple(SimpleNamespace(net_cents=cents) for cents in net),
                           rake_cents=dealt.rake_cents)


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
        self.calls.append(value)
        return Supervised("returned", value, True, 0)

    def meter(self):
        return self.own, 0.0


def ran(tmp_path, scenarios=None, roles=None, others=OTHERS, root=ROOT, budget=None, chunk=1, cost=0.25, name="t0.db"):
    """One run of the scenarios through the entry: (record, the run, the supervisor, the book's path)."""
    scenarios = planned() if scenarios is None else scenarios
    path = str(tmp_path / name)
    made = ScenarioRun(root, scenarios, roles_of(scenarios, root) if roles is None else roles, others, [(None, None)] * len(scenarios), None,
                       run_id="run-1", trial_id="cash:a", live=lambda run_id, trial_id: run_in_progress(path, run_id, trial_id))
    book, inside = TrialBook(path), Inside(cost)
    wanted = Plan("cash", inside.task, SHA, "run-1", path, enabled=True, first=True)
    try:
        with patch.object(cash_flow, "settle_run", settle), patch.object(cash_flow, "check_session", check):
            record = made.run(wanted, book, "a", budget or Budget(60, len(scenarios)), supervisor=inside, meter=inside.meter,
                              outer_meter=lambda: (inside.own, 0.0), clock=lambda: inside.own, cores=lambda: 1, chunk=chunk)
    finally:
        book.close()
    return record, made, inside, path


def expected(scenarios=None, root=ROOT, **change):
    return {"run_id": "run-1", "trial_id": "cash:a", "root": root, "scenarios": planned() if scenarios is None else scenarios, **change}


def evidence(made, record, path, plan=None):
    book = TrialBook(path)
    try:
        return made.verified_evidence(expected() if plan is None else plan, record, book)
    finally:
        book.close()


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
    real = cash_sources.source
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
    made = refused(tmp_path, code, others=evaluation_sources(ROOT, {"tight_weak": [0]}))
    assert made.flows is None and made.sources is None


def test_a_seed_of_the_roles_evaluation_that_a_stream_uses_refuses_the_run(tmp_path):
    scenarios = planned()
    stream = scenario_sources(ROOT, scenarios[1])["streams"][3].seed
    refused(tmp_path, "source_shared", roles=Roles(seeds_of(scenarios), (4, stream), (STATION.id,), ("station-b",)))


def test_an_evaluation_source_handed_in_as_a_scenario_s_own_is_refused(tmp_path):
    """Mixing in the evaluation's: its source among the others, and the same seed as a training deal."""
    scenarios = planned()
    mine = scenario_sources(ROOT, scenarios[0])
    refused(tmp_path, "source_shared", others=[*OTHERS, *flat([mine])], name="a.db")
    refused(tmp_path, "source_not_derived", others=[replace(OTHERS[0], seed=OTHERS[0].seed + 1)], name="b.db")
    refused(tmp_path, "bad_container", others=iter(OTHERS), name="c.db")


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
        made = ScenarioRun(ROOT, bad, Roles((1,), EVAL, (STATION.id,), ("b",)), OTHERS, [(None, None)], None, run_id="run-1", trial_id="cash:a",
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
    made = ScenarioRun(ROOT, scenarios, roles_of(scenarios), OTHERS, [(None, None)] * 2, None, run_id="run-1", trial_id="cash:a", live=lambda *_: True)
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
    made = ScenarioRun(ROOT, scenarios, roles_of(scenarios), OTHERS, [(None, None)] * 2, None, run_id="run-1", trial_id="cash:a",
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
    made = ScenarioRun(ROOT, planned(), Roles((1, 1), EVAL, (STATION.id,), ("b",)), OTHERS, [(None, None)] * 2, None, run_id="run-1",
                       trial_id="cash:a", live=lambda *_: True)
    with pytest.raises(FlowError) as raised:
        made._step(2, (1, 1), (STATION.id,), lambda: asked.append(1) or True)
    assert raised.value.code in ("bad_roles", "source_collision") and asked == [] and made.flows is None


@pytest.mark.parametrize("books", [[(None, None)], [(None, None)] * 3, None, iter([(None, None)] * 2), [(None,), (None, None)]])
def test_books_that_are_not_a_pair_for_each_scenario_refuse_the_run(books):
    scenarios = planned()
    made = ScenarioRun(ROOT, scenarios, roles_of(scenarios), OTHERS, books, None, run_id="run-1", trial_id="cash:a", live=lambda *_: True)
    with pytest.raises(FlowError) as raised:
        made._step(1, seeds_of(scenarios), (STATION.id,), lambda: True)
    assert raised.value.code == "bad_books" and made.flows is None


def test_one_store_or_one_ledger_for_two_scenarios_refuses_the_run():
    scenarios, store, ledger = planned(), object(), object()
    for books in ([(store, ledger), (store, object())], [(store, ledger), (object(), ledger)], [(store, store), (object(), object())],
                  [(store, ledger), (ledger, object())]):
        made = ScenarioRun(ROOT, scenarios, roles_of(scenarios), OTHERS, books, None, run_id="run-1", trial_id="cash:a", live=lambda *_: True)
        with pytest.raises(FlowError) as raised:
            made._step(1, seeds_of(scenarios), (STATION.id,), lambda: True)
        assert raised.value.code == "bad_books"
