"""CASH-03D: the first small trial through its one entry - made-up clock, stand-in supervisors, temporary books.

Issue #1, plan 8142605557; review 8144974326 (P2). Nothing here starts a
process or measures a speed. The training's opponents are a snapshot of
their own, in none of the evaluation's lineups; the settling is the stand-in
of test_cash_scenarios.py. The figures are these fixed hands' arithmetic.
"""

import copy
import json
from dataclasses import dataclass, replace
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from agents.seat_policy import PRESSURE, snapshot
from training import cash_flow
from training.cash_scenarios import Receipt, Scenario, ScenarioRun, scenario_sources
from training.cash_trial import (
    ENDS,
    evaluation_inputs,
    first_trial,
    simulated_first_trial,
    training_inputs,
)
from training.evaluation_report import LINEUPS
from training.evaluation_run import EvaluationRun, tables
from training.evaluation_run import evaluated as real_evaluated
from training.first_trial_drill import FIRST_BUDGET
from training.hand_evidence import BadEvidence
from training.prestart_check import Listed
from training.t0_entry import Plan, charge_after, run_in_progress
from training.trial_guard import Budget, Roles, Supervised, TrialBook

from .test_cash_scenarios import FUNDING, SHA, check, settle
from .test_evaluation_run import manifest as base_manifest
from .test_evaluation_run import plans
from .test_referee_record import RULES

pytestmark = pytest.mark.usefixtures("stand_in_books", "stand_in_calls")

ROOT = 11
TRAINER = snapshot("station", call_price_bps=3000, call_strength_bps=5000, raise_bps=9500)  # in no lineup of the evaluation
TRIAL = PRESSURE.changed("open_bps", 5000)
BETTER, WORSE, TIE = ("hand-8", "hand-28"), ("hand-84", "hand-102"), ("hand-1", "hand-2")
LINED = tuple(sorted({frozen.id for five in LINEUPS.values() for frozen in five}))
TASK = "CASH-03 first trial"


def scenarios_of(labels, parent=PRESSURE, trial=TRIAL, beside=TRAINER):
    found = []
    for label in labels:
        for arm, hero in (("parent", parent), ("trial", trial)):
            accounts = SimpleNamespace(session_id=f"S-{label}-{arm}", seats=tuple((seat, f"{label}-{arm}-P{seat}") for seat in range(6)),
                                       first_hand_seq=2)
            found.append(Scenario(label, f"T-{label}-{arm}", FUNDING, 5, RULES, (hero, *[beside] * 5), 0, accounts, arm=arm))
    return found


def locked(candidate=TRIAL, **change):
    snapshots = {"initial": PRESSURE, "incumbent": PRESSURE, "candidate": candidate}
    return base_manifest(snapshots={arm: one.id for arm, one in snapshots.items()}, **change), snapshots


class Clock:
    def __init__(self):
        self.own, self.kids, self.late = 1.0, 0.0, 0.0  # this process, its children, and how far the wall clock runs ahead

    def meter(self):
        return self.own, self.kids

    def wall(self):
        return self.own + self.late


class Watch:
    """A supervisor that calls the step here; each call costs `cost` seconds of the one process's meter."""

    def __init__(self, clock, run_id, cost=0.25):
        self.task, self.version, self.run_id = TASK, SHA, run_id
        self.clock, self.cost, self.calls = clock, cost, []
        self.group_us, self.inside = 0, 0.0  # what the supervisor reads of its group, and what the children's count shows of it
        self.records, self.lacking = [], ()  # CASH-06C: no call recorded yet; what its system lacks

    @property
    def system(self):
        return SimpleNamespace(run_id=self.run_id)  # the run its groups are made under

    def missing(self):
        return self.lacking

    def ready(self):
        return True

    def call(self, step, args, cpu_left, wall_left):
        try:
            value = step(*args)
        except Exception as failed:  # noqa: BLE001
            self.clock.own += self.cost
            self.calls.append(getattr(failed, "code", "raised"))
            return Supervised("raised", None, True, 0)
        self.clock.own += self.cost
        self.clock.kids += self.inside  # what the children's count shows of the call, if anything
        self.clock.late += self.group_us / 1_000_000  # a group's time passes on the wall clock
        self.calls.append(len(value.permits) if type(value) is Receipt else value)  # what the entry is told
        # CASH-04C: `inside` is what the children's count shows of this call's group - that much of it was waited for
        waited = min(round(self.inside * 1_000_000), self.group_us) if self.group_us and self.inside else None
        return Supervised("returned", value, True, self.group_us, waited)


class Made:
    """Everything one trial is made of, as its caller fixed it."""

    def __init__(self, tmp_path, labels=BETTER, candidate=TRIAL, name="t0.db", beside=TRAINER, lined=LINED, given=None,
                 sessions=None, watch=None, **change):
        self.path = str(tmp_path / name)
        self.clock = Clock()
        self.plan = Plan("cash", TASK, SHA, "run-t", self.path, enabled=True, first=True)
        self.evaluation_plan = Plan("cash", TASK, SHA, "run-e", self.path, enabled=True)
        self.scenarios = scenarios_of(labels, beside=beside)
        self.manifest, self.snapshots = locked(candidate, **(given or {}))
        self.locked = {"trial": (self.manifest, self.snapshots), "parent": locked(PRESSURE, **(given or {}))}
        self.plans = plans() if sessions is None else sessions(plans())
        laid = tables(self.manifest, self.snapshots, RULES, self.plans)
        self.deals = tuple(dict.fromkeys(seed for one in laid for seed in one["seeds"]))
        self.train_seeds = tuple(dict.fromkeys(scenario_sources(ROOT, one)["deal"].seed for one in self.scenarios))
        live = lambda run_id, trial_id: run_in_progress(self.path, run_id, trial_id)
        self.training = ScenarioRun(ROOT, self.scenarios, Roles(self.train_seeds, self.deals, (beside.id,), lined),
                                    self.manifest["groups"], [(None, None)] * len(self.scenarios), None, run_id="run-t",
                                    trial_id="cash:a", live=live, evaluation_hands=2)
        self.evaluations = {end: EvaluationRun(*self.locked[end], RULES, self.plans, Roles(self.deals, self.train_seeds, lined, (beside.id,)),
                                               [(None, None)] * 90, None, run_id="run-e", trial_id="cash:a-evaluation", live=live)
                            for end in ("trial", "parent")}
        self.evaluation = self.evaluations["trial"]
        self.watch = (watch or Watch)(self.clock, "run-t"), (watch or Watch)(self.clock, "run-e")
        self.change = change
        self.listed()  # CASH-06C: the plans name what their runs are given, from the start

    def renamed(self, training="run-t2", evaluation="run-e2"):
        """The same trial under other run ids: plans, runs and supervisors alike."""
        self.plan, self.evaluation_plan = replace(self.plan, run_id=training), replace(self.evaluation_plan, run_id=evaluation)
        self.training._run_id = self.watch[0].run_id = training
        self.watch[1].run_id = evaluation
        for one in self.evaluations.values():
            one._run_id = evaluation
        return self

    def listed(self, asked=None, name="a", **change):
        """CASH-06C: the plans given what their runs are, and the two lines of a list that says the same; `change`
        is of the evaluation's line. Plans that already name inputs are left as they are."""
        asked = asked or {}
        scenarios, parent = asked.get("expected", {}).get("scenarios", self.scenarios), asked.get("parent", PRESSURE)
        wanted = asked.get("evaluation_expected") or self.wanted()
        budget = asked.get("evaluation_budget", Budget(60, 180))
        try:
            lays = {end: tables(wanted[end]["manifest"], wanted[end]["snapshots"], wanted[end]["rules"], wanted[end]["plans"]) for end in ENDS}
            names = (training_inputs(asked.get("expected", {}).get("root", ROOT), scenarios, parent, asked.get("parameter", "open_bps"),
                                     asked.get("value", 5000)), evaluation_inputs({end: wanted[end]["manifest"] for end in ENDS}, lays))
            played = sum(len(one["seeds"]) for one in lays["trial"])
        except Exception:  # noqa: BLE001 - a trial made wrong on purpose: its plans name nothing
            names, played = ((), ()), 0
        plans = [self.plan, asked.get("evaluation_plan", self.evaluation_plan)]
        filled = getattr(self, "_filled", ((), ()))  # what was put in here before: put in again, as the trial is now
        for number in (0, 1):
            if type(plans[number]) is Plan and plans[number].inputs in ((), filled[number]):
                plans[number] = replace(plans[number], inputs=names[number])
        self._filled = names
        self.plan = plans[0]
        if "evaluation_plan" not in asked:
            self.evaluation_plan = plans[1]
        try:
            lines = (Listed("cash", plans[0].task, plans[0].version, plans[0].run_id, f"cash:{name}", plans[0].depends_on, plans[0].inputs,
                            FIRST_BUDGET.cpu_seconds, len(scenarios), True),
                     replace(Listed("cash", plans[1].task, plans[1].version, plans[1].run_id, f"cash:{name}-evaluation", plans[1].depends_on,
                                    plans[1].inputs, budget.cpu_seconds, played), **change))
        except Exception:  # noqa: BLE001
            lines = None
        return plans[1], lines

    def wanted(self):
        return {end: {"manifest": self.locked[end][0], "snapshots": self.locked[end][1], "rules": RULES, "plans": self.plans}
                for end in ("trial", "parent")}

    def measures(self, chunk):
        return {"meter": self.clock.meter, "outer_meter": self.clock.meter, "clock": self.clock.wall, "cores": lambda: 1,
                "chunk": chunk}

    def run(self, chunk=(4, 7), **change):
        book = TrialBook(self.path)
        asked = {
            "training": self.training, "expected": {"root": ROOT, "groups": self.manifest["groups"], "scenarios": self.scenarios,
                                                    "evaluation_hands": 2},
            "parent": PRESSURE, "parameter": "open_bps", "value": 5000, "evaluation_plan": self.evaluation_plan,
            "evaluation": self.evaluations, "evaluation_expected": self.wanted(),
            "evaluation_budget": Budget(60, 180), "training_supervisor": self.watch[0], "evaluation_supervisor": self.watch[1],
            "measures": self.measures(chunk[0]), "evaluating": self.measures(chunk[1]), **self.change, **change}
        if "listed" not in asked:
            asked["evaluation_plan"], asked["listed"] = self.listed(asked)
        # CASH-06C: records handed in by a test are a fixture's, and go in by the entry for fixtures - whose answers
        # say so. `made_up=False` asks the project's own entry all the same.
        # CASH-08B: the project's own entry begins nothing without the project's files read and its host seen, and
        # no fixture has those: every trial here goes in by the entry for fixtures unless `made_up=False` asks.
        entry = simulated_first_trial if asked.pop("made_up", True) else first_trial
        try:
            with patch.object(cash_flow, "settle_run", settle), patch.object(cash_flow, "check_session", check):
                found = entry(self.plan, book, "a", **asked)
            assert found.made_up is (entry is simulated_first_trial)
            return found, book.trials()
        finally:
            book.close()


@pytest.fixture(scope="module")
def whole(tmp_path_factory):
    made = Made(tmp_path_factory.mktemp("trial"))
    return made, *made.run()


def test_the_whole_trial_is_two_runs_in_one_book_and_a_report_of_what_was_really_played(whole):
    made, found, trials = whole
    assert found.valid is True and found.reason is None and found.candidate == TRIAL.id
    assert found.training.outcome.hands == 4 and found.evaluation.outcome.hands == 180
    assert [row[0] for row in trials] == ["cash:a", "cash:a-evaluation"] and [row[5] for row in trials] == [4, 180]
    assert made.training.permits == (1, 2, 3, 4) and len(made.evaluation.permits) == 180
    assert sum(made.watch[0].calls) == 4 and sum(made.watch[1].calls) == 180
    assert found.report["scored"] is True and found.report["calibrated"] is False and found.report["verdict"] == "insufficient_evidence"
    assert '"kept":true' in found.update_text.replace(" ", "") or "kept" in found.update_text


def test_the_report_is_of_the_runs_own_records_and_the_update_of_the_runs_own_hands(whole):
    made, found, _ = whole
    from training.evaluation_run import evaluated
    from training.paired_update import paired_update

    ours = {"root": ROOT, "groups": made.manifest["groups"], "scenarios": made.scenarios, "evaluation_hands": 2, "entry": made.plan,
            "run_id": "run-t", "trial_id": "cash:a"}
    update = paired_update(made.training, ours, PRESSURE, "open_bps", 5000)[0]
    assert update.text() == found.update_text and update.kept is True
    assert (update.parent_net, update.trial_net) == (3160, 14613)  # hand-8 and hand-28 against the training's own opponent
    theirs = {"manifest": made.manifest, "snapshots": made.snapshots, "rules": RULES, "plans": made.plans,
              "entry": made.evaluation_plan, "run_id": "run-e", "trial_id": "cash:a-evaluation"}
    assert evaluated(made.evaluation, theirs)[0] == found.report
    # The partitions really are apart: no seed and no opponent of one is the other's.
    assert not set(made.train_seeds) & set(made.deals) and TRAINER.id not in LINED and len(made.deals) == 10


@pytest.mark.parametrize("chunk", [(1, 1), (3, 180), (4, 50)])
def test_whatever_the_chunks_the_trial_is_the_same_trial(tmp_path, whole, chunk):
    made = Made(tmp_path)
    found, trials = made.run(chunk=chunk)
    assert found.valid is True and found.update_text == whole[1].update_text and found.report == whole[1].report
    assert [row[5] for row in trials] == [4, 180] and made.training.permits == (1, 2, 3, 4)


@pytest.mark.parametrize("labels, nets", [(WORSE, (-700, -1900)), (TIE, None)], ids=["worse", "tie"])
def test_a_trial_version_that_is_not_strictly_better_leaves_the_parent_and_the_parent_is_what_is_evaluated(tmp_path, labels, nets):
    """Review 8145483454: strictly better takes the trial version on, a tie or a loss the parent - loaded from the
    update's own text either way. The evaluation locked for the other outcome is never opened."""
    from training.candidate_update import load_update

    made = Made(tmp_path, labels)
    found, trials = made.run()
    assert (found.valid, found.reason, found.candidate, found.kept) == (True, None, PRESSURE.id, False)
    update = load_update(found.update_text)
    assert update.kept is False and update.after() == PRESSURE and (nets is None or (update.parent_net, update.trial_net) == nets)
    if nets is None:
        assert update.parent_net == update.trial_net  # a tie keeps the parent
    assert [row[0] for row in trials] == ["cash:a", "cash:a-evaluation"] and [row[5] for row in trials] == [4, 180]
    assert made.evaluations["trial"].permits == () and made.evaluations["trial"].state == "open"
    assert len(made.evaluations["parent"].permits) == 180
    arms = found.report["arms"]
    assert arms["candidate"] == arms["incumbent"] == arms["initial"]  # the parent against itself: an A/A, and said to be one
    assert all(value == 0 for value in found.report["versus"]["incumbent"].values() if value is not None)


def test_the_snapshot_evaluated_is_the_one_loaded_from_the_update_s_text_and_no_other(tmp_path, monkeypatch):
    """An update that cannot be read back, or that reads back as another, evaluates nothing."""
    from training import cash_trial

    made = Made(tmp_path)
    monkeypatch.setattr(cash_trial, "load_update", lambda text: (_ for _ in ()).throw(cash_trial.Refused("bad_update")))
    found, trials = made.run()
    assert (found.valid, found.reason) == (False, "freeze:update_not_reloaded") and [row[0] for row in trials] == ["cash:a"]
    assert made.evaluations["trial"].permits == () and made.evaluations["parent"].permits == () and found.report is None
    monkeypatch.undo()
    other = Made(tmp_path, name="b.db")
    real = cash_trial.load_update
    monkeypatch.setattr(cash_trial, "load_update", lambda text: replace(real(text), kept=False, after_text=real(text).before_text))
    found, trials = other.run()  # read back as "parent kept" where the update in hand kept the trial
    assert (found.valid, found.reason) == (False, "freeze:not_the_frozen_snapshot") and [row[0] for row in trials] == ["cash:a"]
    assert other.evaluations["trial"].permits == () and other.evaluations["parent"].permits == ()


def test_the_two_locked_evaluations_are_one_design_with_the_two_snapshots_the_update_may_leave(tmp_path):
    made = Made(tmp_path)
    wanted = made.wanted()
    wanted["parent"] = {**wanted["parent"], "manifest": {**wanted["parent"]["manifest"], "principal": 40000}}
    nothing_begun(made, *made.run(evaluation_expected=wanted), "freeze:another_design")
    made = Made(tmp_path, name="b.db")
    nothing_begun(made, *made.run(evaluation={"trial": made.evaluations["trial"], "parent": made.evaluations["trial"]}),
                  "evaluation:not_this_run")
    made = Made(tmp_path, name="c.db")
    nothing_begun(made, *made.run(evaluation=made.evaluations["trial"]), "evaluation:not_this_run")
    made = Made(tmp_path, name="d.db")
    wanted = made.wanted()
    nothing_begun(made, *made.run(evaluation_expected={"trial": wanted["trial"], "parent": wanted["trial"]}),
                  "freeze:not_the_frozen_snapshot")  # the plan for a kept parent names the trial version as its candidate
    made = Made(tmp_path, name="e.db")
    nothing_begun(made, *made.run(evaluation_expected=made.wanted()["trial"]), "freeze:bad_input")


def nothing_begun(made, found, trials, reason):
    assert (found.valid, found.reason, found.training, found.report) == (False, reason, None, None), found.reason
    assert trials == [] and made.training.permits == () and made.evaluation.permits == ()
    assert made.watch[0].calls == [] and made.watch[1].calls == []


def test_another_candidate_than_the_one_this_update_tries_is_refused_before_anything_is_registered(tmp_path):
    """Review 8144974326 (P2): the manifest and the snapshots both say 2000 - in step with each other - and the
    update tries 5000. What would be evaluated is not what the training could leave."""
    made = Made(tmp_path, candidate=PRESSURE.changed("open_bps", 2000))
    nothing_begun(made, *made.run(), "freeze:not_the_frozen_snapshot")
    made = Made(tmp_path, name="b.db")
    nothing_begun(made, *made.run(value=2000), "freeze:not_the_frozen_snapshot")
    made = Made(tmp_path, name="c.db")
    nothing_begun(made, *made.run(parent=TRIAL), "freeze:not_the_frozen_snapshot")
    made = Made(tmp_path, name="d.db")
    nothing_begun(made, *made.run(value=5200), "freeze:not_the_frozen_snapshot")  # the parent's own value: nothing is tried


def test_training_opponents_that_sit_in_an_evaluation_lineup_start_nothing(tmp_path):
    """Review 8144974326 (P2): STATION sits in strong_baseline. The guard's refusal is kept, not got round by a name."""
    from agents.seat_policy import STATION

    made = Made(tmp_path, beside=STATION)
    found, trials = made.run()
    nothing_begun(made, found, trials, "freeze:opponents_shared")  # by the guard's own rule, and before the first start is taken
    # And a placeholder name for the evaluation's opponents instead of who really sits there is no way round.
    made = Made(tmp_path, name="b.db", beside=STATION, lined=("someone-else",))
    nothing_begun(made, *made.run(), "freeze:partitions_not_apart")
    made = Made(tmp_path, name="c.db", lined=(*LINED[:-1], "someone-else"))
    nothing_begun(made, *made.run(), "freeze:partitions_not_apart")


def test_the_two_partitions_must_name_each_other_and_one_design(tmp_path):
    made = Made(tmp_path)
    for one in made.evaluations.values():  # the evaluation keeps clear of other seeds than the training's
        one._roles = Roles(made.deals, (4, 5), LINED, (TRAINER.id,))
    nothing_begun(made, *made.run(), "freeze:partitions_not_apart")
    made = Made(tmp_path, name="b.db")
    made.training._roles = Roles(made.train_seeds, made.deals[:9], (TRAINER.id,), LINED)  # the training does not know one of the deals
    nothing_begun(made, *made.run(), "freeze:partitions_not_apart")
    made = Made(tmp_path, name="c.db")
    for n, change in enumerate(({"root": 12}, {"evaluation_hands": 3}, {"groups": {**made.manifest["groups"], "tight_weak": [1]}})):
        made = Made(tmp_path, name=f"c{n}.db")
        expected = {"root": ROOT, "groups": made.manifest["groups"], "scenarios": made.scenarios, "evaluation_hands": 2, **change}
        nothing_begun(made, *made.run(expected=expected), "freeze:another_design")


STATIC = {
    "a measure that is none": ({"measures": {"meters": lambda: (0.0, 0.0)}}, "training:bad_measure"),
    "a chunk that is no count": ({"evaluating": {"chunk": 0}}, "evaluation:bad_chunk"),
    "a meter without its outer one": ({"measures": {"meter": lambda: (0.0, 0.0)}}, "training:outer_start_missing"),
    "an evaluation budget too short for its hands": ({"evaluation_budget": Budget(60, 179)}, "evaluation:budget_short"),
    "an evaluation budget of two cores": ({"evaluation_budget": Budget(60, 180, 2)}, "evaluation:bad_budget"),
    "a parent that is no snapshot": ({"parent": "pressure"}, "freeze:bad_input"),
    "nothing expected": ({"expected": {}}, "freeze:bad_input"),
}


@pytest.mark.parametrize("how", list(STATIC))
def test_what_is_wrong_before_the_start_takes_neither_the_first_start_nor_a_permit(tmp_path, how):
    change, reason = STATIC[how]
    made = Made(tmp_path)
    nothing_begun(made, *made.run(**change), reason)
    again = Made(tmp_path)  # and the book is as it was: the whole trial still runs on it
    assert again.run()[0].valid is True


def test_plans_and_runs_that_are_not_this_trial_s_start_nothing(tmp_path):
    for n, (change, reason) in enumerate((
            (lambda made: setattr(made, "plan", replace(made.plan, first=False)), "training:not_first_cash"),
            (lambda made: setattr(made, "evaluation_plan", replace(made.evaluation_plan, first=True)), "evaluation:bad_plan"),
            (lambda made: setattr(made, "evaluation_plan", replace(made.evaluation_plan, run_id="run-t")), "evaluation:bad_plan"),
            (lambda made: setattr(made, "evaluation_plan", replace(made.evaluation_plan, version="f" * 40)), "evaluation:another_version"),
            (lambda made: setattr(made, "evaluation_plan", replace(made.evaluation_plan, book_path=made.path + "x")), "evaluation:bad_plan"),
            (lambda made: setattr(made.training, "_run_id", "run-x"), "training:not_this_run"),
            (lambda made: setattr(made.evaluation, "_trial_id", "cash:a"), "evaluation:not_this_run"),
            (lambda made: setattr(made, "training", made.evaluation), "training:not_this_run"),
            (lambda made: setattr(made.watch[1], "run_id", "run-t"), "evaluation:version_mismatch"))):
        made = Made(tmp_path, name=f"{n}.db")
        change(made)
        nothing_begun(made, *made.run(), reason)


def slowed(made, monkeypatch, seconds, late=0.0, kids=0.0):
    from training import cash_trial

    real = cash_trial.paired_update

    def update(*args):
        made.clock.own += seconds  # the update takes this long by the process's meter
        made.clock.late += late  # and this much longer by the wall clock alone
        made.clock.kids += kids  # and its children this long
        return real(*args)

    monkeypatch.setattr(cash_trial, "paired_update", update)


def test_what_the_update_and_the_freeze_cost_is_booked_to_the_training_s_run_and_limits_the_evaluation_too(tmp_path, monkeypatch, whole):
    """Review 8147712514: booked once - to the training's run, as it is spent, the reading moved on - and held
    against both limits."""
    made = Made(tmp_path)
    slowed(made, monkeypatch, 2.0)
    found, trials = made.run()
    plain = whole[2]
    assert found.valid is True and trials[1][6] == plain[1][6]  # not in the evaluation's trial: to the millisecond of the made-up meter
    assert booked(made.path, "run-t")[0] == ("run-t", 2000, 0, 0) and found.training.outside_ms == 2000  # taken over since
    assert abs(trials[0][6] - plain[0][6]) < 1000  # the training's own: unchanged but for the real cost of the first questions
    assert found.report == whole[1].report
    monkeypatch.undo()
    made = Made(tmp_path, name="b.db")  # 54 seconds of update and 6.5 of evaluation: more than the evaluation's 60
    slowed(made, monkeypatch, 54.0)
    found, trials = made.run()
    # The evaluation is started with the six seconds left (review 8148416051): no permit past them.
    assert (found.valid, found.reason, found.report) == (False, "evaluation:cpu_limit", None)
    assert trials[1][5] < 180 and trials[1][6] <= 6000 and len(made.watch[1].calls) < 26
    monkeypatch.undo()
    made = Made(tmp_path, name="c.db")  # all the evaluation may use, before it starts: none is started
    slowed(made, monkeypatch, 59.75)
    found, trials = made.run()
    assert (found.valid, found.reason) == (False, "freeze:over_limit") and made.watch[1].calls == [] and len(trials) == 1


def test_an_update_that_takes_more_than_the_evaluation_may_use_leaves_no_report(tmp_path, monkeypatch):
    made = Made(tmp_path)
    slowed(made, monkeypatch, 2000.0)
    found, trials = made.run()
    # Review 8145994092: the update and the freeze are held to the first trial's limit here, before an evaluation is started.
    assert (found.valid, found.reason, found.report) == (False, "freeze:over_limit", None)
    assert found.candidate == TRIAL.id and found.update_text is not None  # what was gathered is kept
    assert [row[0] for row in trials] == ["cash:a"] and made.evaluation.permits == () and made.watch[1].calls == []
    assert made.training.permits == (1, 2, 3, 4) and trials[0][5] == 4  # the permits used stay used


def test_a_meter_that_went_back_between_the_runs_starts_no_evaluation_and_nothing_after_it(tmp_path, monkeypatch):
    made = Made(tmp_path)
    slowed(made, monkeypatch, -5.0)
    found, trials = made.run()
    assert (found.valid, found.report, found.reason) == (False, None, "freeze:usage_unknown")
    assert found.evaluation is None and made.evaluation.permits == () and [row[0] for row in trials] == ["cash:a"]
    monkeypatch.undo()
    again = Made(tmp_path)  # new objects, new run ids, the same book: nothing starts on it
    again.renamed()
    found, trials = again.run()
    assert found.valid is False and again.training.permits == () and [row[0] for row in trials] == ["cash:a"]


def test_an_evaluation_that_goes_over_or_is_cut_short_leaves_no_report_and_keeps_what_it_used(tmp_path):
    made = Made(tmp_path)
    made.watch[1].cost = 61.0  # its first call of seven hands costs more than its 60 seconds
    found, trials = made.run()
    assert (found.valid, found.reason, found.report) == (False, "evaluation:cpu_overrun", None)
    assert trials[1][:3] == ("cash:a-evaluation", "failed", "cpu_overrun") and trials[1][5] == 7 and len(made.evaluation.permits) == 7
    assert found.training.outcome.hands == 4 and found.candidate == TRIAL.id


def test_a_training_that_fails_on_its_way_keeps_its_permits_and_nothing_follows(tmp_path):
    made = Made(tmp_path)
    asked = []

    def failing(*args):
        asked.append(1)
        return settle(*args) if len(asked) < 3 else SimpleNamespace(ok=False, code="target_closed")

    book = TrialBook(made.path)
    later, lines = made.listed()
    try:
        with patch.object(cash_flow, "settle_run", failing), patch.object(cash_flow, "check_session", check):
            found = simulated_first_trial(made.plan, book, "a", training=made.training, expected={
                "root": ROOT, "groups": made.manifest["groups"], "scenarios": made.scenarios, "evaluation_hands": 2},
                parent=PRESSURE, parameter="open_bps", value=5000, evaluation_plan=later, evaluation=made.evaluations,
                evaluation_expected=made.wanted(),
                evaluation_budget=Budget(60, 180), training_supervisor=made.watch[0], evaluation_supervisor=made.watch[1],
                measures=made.measures(1), evaluating=made.measures(7), listed=lines)
        trials = book.trials()
    finally:
        book.close()
    assert (found.valid, found.reason) == (False, "training:step_failed") and found.update_text is None and found.report is None
    assert made.training.permits == (1, 2, 3) and trials[0][5] == 3 and [row[0] for row in trials] == ["cash:a"]
    assert made.evaluation.permits == () and made.watch[1].calls == []


@pytest.mark.parametrize("renamed", [False, True], ids=["the same run ids", "new run ids"])
def test_a_trial_is_not_started_again_on_its_book_under_the_same_ids_or_under_new_ones(tmp_path, renamed):
    first = Made(tmp_path)
    assert first.run()[0].valid is True
    again = Made(tmp_path)  # nothing of the first call's objects: new runs, new supervisors, a new connection
    if renamed:
        again.renamed()
    found, trials = again.run()
    assert (found.valid, found.reason) == (False, "training:trial_exists" if renamed else "training:run_started_before")
    assert again.training.permits == () and again.evaluation.permits == () and [row[5] for row in trials] == [4, 180]


def test_a_parent_s_200_ms_and_a_group_s_500_in_the_children_s_count_are_700_of_the_training(tmp_path):
    """Plan 8142605557: the parent's own 200 ms and the group's 500 ms, which the children's count shows too."""
    made = Made(tmp_path)
    kids = [0.0]
    watch = made.watch[0]

    def call(step, args, cpu_left, wall_left):
        value = step(*args)
        made.clock.own += 0.2
        kids[0] += 0.5
        watch.calls.append(len(value.permits))
        return Supervised("returned", value, True, 500_000, 500_000)  # microseconds; all of it waited for (review 8154846407)

    watch.call = call
    made.clock.meter = lambda: (made.clock.own, kids[0])
    found, trials = made.run(chunk=(4, 180))
    assert found.valid is True and found.training.outcome.cpu_ms == trials[0][6] == 700 and found.training.outcome.hands == 4


@pytest.mark.parametrize("shown", [0.5, 0.0], ids=["in the children's count too", "in the group's reading alone"])
@pytest.mark.parametrize("said", [True, False], ids=["what was waited for is said", "nothing said of it"])
def test_the_parent_s_200_ms_and_the_group_s_500000_microseconds_are_exactly_700_ms(tmp_path, monkeypatch, shown, said):
    """Review 8145994092 (P2): `Supervised.cpu_us` is microseconds - 500 of them is half a millisecond, and a margin
    of a second let 500 ms be counted twice. This process's own cost before the start is held at nothing here, so
    the account is the made-up meter's to the millisecond: 200 + 500, the group's time once, whichever shows it."""
    from training import cash_trial, first_trial_drill

    for module in (cash_trial, first_trial_drill):
        monkeypatch.setattr(module, "process_meter", lambda: (5.0, 0.0))
    made = Made(tmp_path)
    kids = [0.0]
    watch = made.watch[0]

    def call(step, args, cpu_left, wall_left):
        value = step(*args)
        made.clock.own += 0.2
        kids[0] += shown
        watch.calls.append(len(value.permits))
        return Supervised("returned", value, True, 500_000, round(shown * 1_000_000) if said else None)

    watch.call = call
    made.clock.meter = lambda: (made.clock.own, kids[0])
    found, trials = made.run(chunk=(4, 180))
    if shown and not said:  # CASH-04C: both counts rose and nothing says how much of one is the other - stopped
        assert (found.valid, found.reason, found.report) == (False, "training:usage_unknown", None)
        assert trials[0][1] == "unknown" and trials[0][6] == 1_799_000 and made.watch[1].calls == [] and len(trials) == 1
        return
    assert found.training.outcome.cpu_ms == trials[0][6] == 700 and found.training.outcome.hands == 4 and watch.calls == [4, 0][:len(watch.calls)]


# --- review 8145994092 -------------------------------------------------------------------------------------------------


def booked(path, run="run-e"):
    """(the run's tail, the reading it left) as the book has them."""
    import sqlite3

    db = sqlite3.connect(path)
    try:
        return (db.execute("SELECT * FROM tail WHERE run_id = ?", (run,)).fetchone(),
                db.execute("SELECT * FROM handover WHERE run_id = ?", (run,)).fetchone())
    finally:
        db.close()


def after_the_report(made, monkeypatch, act):
    """Have `act` happen when the report has been made and before the entry gives anything out."""
    from training import cash_trial

    monkeypatch.undo()  # one at a time
    real = cash_trial.evaluated

    def then(*args):
        found = real(*args)
        act()
        return found

    monkeypatch.setattr(cash_trial, "evaluated", then)


def test_what_the_records_and_the_report_cost_is_read_before_anything_is_given_out(tmp_path, monkeypatch, whole):
    """P1: 61 seconds on the meter after the report was made and before the entry returned - the account still
    6500 ms, the reading left at 7.75 - and a valid, scored report came back."""
    made = Made(tmp_path)
    after_the_report(made, monkeypatch, lambda: setattr(made.clock, "own", made.clock.own + 0.3))
    found, trials = made.run()
    assert (found.valid, found.pending_ms) == (True, 300) and found.report == whole[1].report  # within the budget: said, and judged
    assert booked(made.path) == (("run-e", 300, 0, 2), ("run-e", made.clock.own, 0.0, 60000))  # in the book, the reading moved on
    assert found.evaluation.outside_ms == 300 and found.evaluation.over is False
    with patch.object(cash_flow, "settle_run", settle), patch.object(cash_flow, "check_session", check):  # and still borne out
        assert real_evaluated(made.evaluation, {**made.wanted()["trial"], "entry": made.evaluation_plan, "run_id": "run-e",
                                                "trial_id": "cash:a-evaluation"})[0] == found.report
    book = TrialBook(made.path)
    try:  # asked again, and after 200 ms more: only what was spent since is added - nothing twice, nothing missed
        assert charge_after(book, "run-e", made.clock.meter) == (0, False)
        made.clock.own += 0.2
        assert charge_after(book, "run-e", made.clock.meter) == (200, False)
        assert charge_after(book, "run-t", made.clock.meter) is None and charge_after(book, "run-x", made.clock.meter) is None
    finally:
        book.close()
    assert booked(made.path) == (("run-e", 500, 0, 2), ("run-e", made.clock.own, 0.0, 60000))
    again = Made(tmp_path).renamed()  # the book opened again by another entry: nothing starts, and nothing is charged again
    again.clock.own = made.clock.own + 5.0
    assert again.run()[0].valid is False and booked(made.path)[0] == ("run-e", 500, 0, 2)

    made = Made(tmp_path, name="over.db")
    after_the_report(made, monkeypatch, lambda: setattr(made.clock, "own", made.clock.own + 61.0))
    found, trials = made.run()
    assert (found.valid, found.reason, found.report, found.pending_ms) == (False, "report:over_limit", None, 61000)
    assert found.evaluation.outcome.hands == 180 and [row[5] for row in trials] == [4, 180]  # what was used stays used
    assert booked(made.path) == (("run-e", 61000, 1, 2), ("run-e", made.clock.own, 0.0, 60000))  # charged in full, and marked over
    # Exactly at the limit is within it; a millisecond more is not.
    spent = found.evaluation.outcome.cpu_ms + found.evaluation.outside_ms - 61000
    for name, more, valid in (("at.db", 60000 - spent, True), ("past.db", 60001 - spent, False)):
        made = Made(tmp_path, name=name)
        after_the_report(made, monkeypatch, lambda made=made, more=more: setattr(made.clock, "own", made.clock.own + more / 1000))
        found, _ = made.run()
        assert (found.valid, found.report is not None, found.pending_ms) == (valid, valid, more), name

    made = Made(tmp_path, name="back.db")  # the meter shows less than the evaluation left
    after_the_report(made, monkeypatch, lambda: setattr(made.clock, "own", made.clock.own - 0.5))
    found, _ = made.run()
    # no report; what the other count shows is booked all the same (review 8150191362) - here nothing
    assert (found.valid, found.reason, found.report, found.pending_ms) == (False, "report:usage_unknown", None, 0)
    assert booked(made.path)[0] == ("run-e", 0, 1, 2)  # how much is not known: the run is marked over, its reading left as it was

    made = Made(tmp_path, name="lost.db")  # the meter cannot be read any more

    def lost():
        made.clock.meter = lambda: (_ for _ in ()).throw(OSError("gone"))

    after_the_report(made, monkeypatch, lost)
    found, _ = made.run(evaluating={**made.measures(7), "meter": lambda: made.clock.meter()})
    assert (found.valid, found.reason, found.report) == (False, "report:usage_unknown", None)


def test_the_update_and_the_freeze_are_held_to_the_first_trial_s_limit(tmp_path, monkeypatch):
    from training.first_trial_drill import FIRST_BUDGET

    made = Made(tmp_path, name="b.db")
    slowed(made, monkeypatch, float(FIRST_BUDGET.cpu_seconds))  # with the training's own 250 ms, past it
    found, trials = made.run(evaluation_budget=Budget(FIRST_BUDGET.cpu_seconds, 180))
    assert (found.valid, found.reason) == (False, "freeze:over_limit") and [row[0] for row in trials] == ["cash:a"]
    assert made.evaluations["trial"].permits == () and made.watch[1].calls == []


class Apart(Watch):
    """A supervisor that calls the step on a copy of the run, as another process would have to: nothing the call
    does is in the run it was asked of but what the receipt brings back."""

    def call(self, step, args, cpu_left, wall_left):
        clone = copy.deepcopy(step.__self__)
        try:
            value = getattr(clone, step.__name__)(*args)
        except Exception as failed:  # noqa: BLE001
            self.clock.own += self.cost
            self.calls.append(getattr(failed, "code", "raised"))
            return Supervised("raised", None, True, 0)
        self.clock.own += self.cost
        self.calls.append(len(value.permits))
        return Supervised("returned", self.sent(value), True, 0)

    def sent(self, receipt):
        return copy.deepcopy(receipt)


@pytest.mark.parametrize("chunk", [(1, 1), (4, 7), (3, 5)], ids=["hand by hand", "as before", "across tables"])
def test_calls_made_on_copies_of_the_run_come_to_the_same_trial_as_calls_made_on_the_run(tmp_path, whole, chunk):
    """P1: chunk 1 on copies - four calls, each the first table again, four hands booked, the run itself empty,
    `snapshot:run_not_settled`. Every call now hands back a receipt, the run deals its hands again from what it had
    confirmed and takes them over only when they are the same: the next call starts from there. Tables of the
    training hand by hand (a call a table), and the evaluation's two hands a table within a call and across calls."""
    made = Made(tmp_path, watch=Apart)
    found, trials = made.run(chunk=chunk)
    assert found.valid is True and [row[5] for row in trials] == [4, 180]
    assert (found.update_text, found.report) == (whole[1].update_text, whole[1].report)
    assert made.training.permits == (1, 2, 3, 4) and len(made.evaluation.permits) == 180
    assert sum(made.watch[0].calls) == 4 and sum(made.watch[1].calls) == 180


class Dropping(Apart):
    def sent(self, receipt):
        return len(receipt.permits)  # the number alone, as the entry is told it: no receipt


class Stale(Apart):
    def sent(self, receipt):
        self.first = getattr(self, "first", receipt)
        return self.first  # the first call's receipt, every time


class Another(Apart):
    def sent(self, receipt):
        return replace(receipt, run_id="run-x")


class Swapped(Apart):
    def sent(self, receipt):
        return replace(receipt, tables=tuple((n, hands[::-1], *rest) for n, hands, *rest in receipt.tables))


class Twice(Watch):
    def call(self, step, args, cpu_left, wall_left):
        step(*args)  # a call nobody took the receipt of ...
        return super().call(step, args, cpu_left, wall_left)  # ... and the run is asked to go on


@pytest.mark.parametrize("watch, calls, hands, code", [
    (Dropping, 1, 1, "step_failed"), (Another, 1, 1, "step_failed"), (Stale, 2, 2, "step_failed"), (Twice, 1, 1, "step_failed")],
    ids=["no receipt", "another run's", "out of order", "one not taken over"])
def test_a_call_whose_receipt_is_missing_unknown_or_out_of_order_is_the_last_call(tmp_path, watch, calls, hands, code):
    """A call that returned with nothing this run can take over is a step that failed: what it was permitted stays booked."""
    made = Made(tmp_path, watch=watch)
    found, trials = made.run(chunk=(1, 1))
    assert (found.valid, found.reason, found.update_text, found.report) == (False, f"training:{code}", None, None)
    assert len(made.watch[0].calls) == calls and trials[0][5] == hands  # the permits given stay charged; no further one is asked
    assert made.training.state == "failed" and made.watch[1].calls == [] and [row[0] for row in trials] == ["cash:a"]


def test_a_receipt_whose_hands_are_not_what_the_run_deals_again_is_not_taken_over(tmp_path):
    made = Made(tmp_path, watch=Swapped)
    found, trials = made.run(chunk=(4, 7))  # the training's tables have one hand each: untouched by the swap
    assert found.reason == "evaluation:step_failed" and found.report is None
    assert len(made.watch[1].calls) == 1 and trials[1][5] == 7 and made.evaluations["trial"].state == "failed"


def test_a_tested_seat_that_lawfully_ran_out_is_not_a_run_cut_short(tmp_path):
    """P1: the principal 39999 in the manifest and the runs alike. Ninety tables ended, nine with the tested seat
    out of chips after one hand: 171 permits, 171 hands in the book - and the entry said `evaluation:hands_short`."""
    given = {"principal": 39999}
    made = Made(tmp_path, given=given)
    found, trials = made.run()
    assert (found.valid, found.reason) == (True, None) and [row[5] for row in trials] == [4, 171]
    flows = made.evaluation.flows
    assert sum(flow.busted is not None for flow in flows) == 9 and len(made.evaluation.permits) == 171
    for arm in found.report["arms"].values():  # the planned hands stay the denominator: 60 a version, nine tenths completed
        assert tuple(str(arm[key]) for key in ("bb100_planned", "completion", "bust")) == ("10382/15", "9/10", "1/10")


@pytest.mark.parametrize("fault, reason", [
    (lambda run: setattr(run._flows[0], "_busted", 1), "evaluation:run_not_settled"),  # said to have run out, with both its hands
    (lambda run: run._flows.pop(), "evaluation:run_not_settled"),  # a table fewer
    (lambda run: setattr(run._flows[18], "_permits", [1, 1]), "evaluation:permits_differ"),  # a permit twice
    (lambda run: setattr(run._flows[18], "_hands", run._flows[18]._hands[:1]), "evaluation:run_not_settled"),  # a hand gone
], ids=["a made-up bust", "a table fewer", "a permit twice", "a hand gone"])
def test_only_a_lawful_bust_accounts_for_fewer_hands(tmp_path, monkeypatch, fault, reason):
    real = EvaluationRun.run

    def run(self, *args, **more):
        record = real(self, *args, **more)
        fault(self)
        return record

    monkeypatch.setattr(EvaluationRun, "run", run)
    made = Made(tmp_path)
    found, trials = made.run()
    assert (found.valid, found.reason, found.report) == (False, reason, None) and trials[1][5] == 180


def test_an_evaluation_stopped_at_a_limit_is_cut_short_and_nothing_else(tmp_path):
    made = Made(tmp_path)
    made.watch[1].cost = 25.0  # seven hands a call: the third call would take it past its 60 seconds
    found, trials = made.run()
    assert (found.valid, found.report, found.reason) == (False, None, "evaluation:cpu_limit") and 0 < trials[1][5] < 180


def first_mark(path):
    import sqlite3

    db = sqlite3.connect(path)
    try:
        return db.execute("SELECT name FROM sqlite_master WHERE name = 'once'").fetchall() and db.execute("SELECT * FROM once").fetchall()
    finally:
        db.close()


def test_what_is_wrong_with_a_plan_as_it_stands_is_found_before_the_first_start_is_taken(tmp_path):
    """P1: the last session's plan put in twice - the training took four permits before the evaluation said
    `bad_books`; and roles whose evaluation seeds are None raised a TypeError. Both are refusals now, with nothing
    asked of either run and the first start not used: the same book starts the trial once it is put right."""
    made = Made(tmp_path, sessions=lambda plans: [*plans[:-1], plans[-2]])
    found, trials = made.run()
    nothing_begun(made, found, trials, "evaluation:bad_books")
    assert not first_mark(made.path)
    made = Made(tmp_path)
    made.training._roles = Roles(made.train_seeds, None, (TRAINER.id,), LINED)
    found, trials = made.run()
    nothing_begun(made, found, trials, "freeze:bad_roles")
    assert not first_mark(made.path)
    made = Made(tmp_path)  # put right, on the same book: its first start
    found, trials = made.run()
    assert found.valid is True and [row[5] for row in trials] == [4, 180] and len(first_mark(made.path)) == 1
    # Once a run was entered, what goes wrong is booked and the first start stays used.
    made = Made(tmp_path, name="b.db", watch=Dropping)
    assert made.run(chunk=(1, 1))[0].reason == "training:step_failed" and len(first_mark(made.path)) == 1
    again = Made(tmp_path, name="b.db").renamed()
    found, trials = again.run()
    assert found.valid is False and again.training.permits == () and [row[0] for row in trials] == ["cash:a"]


# --- review 8147002392 -------------------------------------------------------------------------------------------------

OTHER = PRESSURE.changed("open_bps", 2000)


def test_a_run_made_with_another_candidate_or_scenarios_in_another_order_is_refused_before_the_first_start(tmp_path):
    """P1: the expectation said 5000 and the evaluation run handed in was made with 2000 - 4 + 180 permits before
    `run_differs`; the expected scenarios with two pairs changed over - 4 permits before `sources_differ`."""
    made = Made(tmp_path)
    made.evaluations["trial"] = Made(tmp_path, name="o.db", candidate=OTHER).evaluations["trial"]
    found, trials = made.run()
    nothing_begun(made, found, trials, "evaluation:plan_differs")
    assert not first_mark(made.path) and made.evaluations["parent"].permits == ()
    made = Made(tmp_path)
    turned = [*made.scenarios[2:], *made.scenarios[:2]]
    found, trials = made.run(expected={"root": ROOT, "groups": made.manifest["groups"], "scenarios": turned, "evaluation_hands": 2})
    nothing_begun(made, found, trials, "training:plan_differs")
    assert not first_mark(made.path)
    found, trials = Made(tmp_path).run()  # as it should be, on the same book: its first start
    assert found.valid is True and len(first_mark(made.path)) == 1


def test_what_the_caller_s_expectation_is_made_to_say_once_the_runs_are_on_changes_nothing(tmp_path, whole):
    """P1: at the evaluation's first call the caller's expectation was made to name 2000, id and snapshot - and a
    valid report came back for a candidate that never sat. The entry holds the runs to its own copies."""
    made = Made(tmp_path)
    wanted, scenarios = made.wanted(), list(made.scenarios)
    ours = {"root": ROOT, "groups": made.manifest["groups"], "scenarios": scenarios, "evaluation_hands": 2}
    watch, real = made.watch[1], made.watch[1].call

    def call(*args):
        for end in ("trial", "parent"):
            wanted[end]["manifest"]["snapshots"]["candidate"] = OTHER.id
            wanted[end]["snapshots"]["candidate"] = OTHER
        scenarios.reverse()
        ours["root"] = ROOT + 1
        return real(*args)

    watch.call = call
    found, _ = made.run(evaluation_expected=wanted, expected=ours)
    assert wanted["trial"]["snapshots"]["candidate"] == OTHER and ours["root"] == ROOT + 1  # it was done
    assert found.valid is True and found.candidate == TRIAL.id and found.report == whole[1].report
    sat = {flow.built["lineup"][flow.built["hero"]] for flow in made.evaluation.flows if flow.built["table"].endswith("/candidate")}
    assert sat == {TRIAL.id}


def test_a_candidate_s_seat_that_holds_another_version_gives_no_report(tmp_path, monkeypatch):
    from training import cash_trial

    made = Made(tmp_path)
    real = cash_trial.evaluated

    def then(run, *args):
        found = real(run, *args)
        flow = next(flow for flow in run._flows if flow._built["table"].endswith("/candidate"))
        seats = list(flow._built["lineup"])
        seats[flow._built["hero"]] = OTHER.id
        flow._built["lineup"] = tuple(seats)
        return found

    monkeypatch.setattr(cash_trial, "evaluated", then)
    found, _ = made.run()
    assert (found.valid, found.reason, found.report) == (False, "report:not_the_frozen_snapshot", None)


class Saying(Watch):
    """A supervisor that calls the step and then says of the call what it is made to say."""

    said = ()

    def call(self, step, args, cpu_left, wall_left):
        told = super().call(step, args, cpu_left, wall_left)
        return replace(told, **dict(self.said))


@pytest.mark.parametrize("said, code, halted", [
    ({"ended": "unknown"}, "supervisor_failed", True),  # a state the guard does not know: whether the step runs still is not known
    ({"group_gone": False}, "group_not_stopped", True),
    ({"ended": "raised", "value": None}, "step_failed", False),
    ({"cpu_us": -1}, "supervisor_failed", True),
], ids=["unknown", "group not gone", "raised", "no reading"])
def test_what_a_supervisor_says_reaches_the_guard_as_it_was_said(tmp_path, monkeypatch, said, code, halted):
    """P1: `ended="unknown"` went to the guard as a step that raised - 250 ms booked and the book left open, where
    the guard's own answer is `supervisor_failed`, the trial unknown, the whole budget held and the book halted."""
    from training import cash_trial, first_trial_drill

    for module in (cash_trial, first_trial_drill):
        monkeypatch.setattr(module, "process_meter", lambda: (5.0, 0.0))
    watch = type("Told", (Saying,), {"said": tuple(said.items())})
    made = Made(tmp_path, watch=watch)
    found, trials = made.run(chunk=(1, 1))
    assert (found.valid, found.reason, found.report) == (False, f"training:{code}", None)
    assert found.training.halted is halted and len(made.watch[0].calls) == 1 and made.watch[1].calls == []
    if halted:  # the guard's own: the trial not known, all of its budget held - hands and all but the reserve of its time
        assert trials[0][1] == "unknown" and (trials[0][5], trials[0][6]) == (4, 1_799_000)
    else:
        assert trials[0][1:3] == ("failed", "step_failed") and (trials[0][5], trials[0][6]) == (1, 250)
    again = Made(tmp_path).renamed()  # opened again: nothing starts
    found, trials = again.run()
    assert found.valid is False and again.training.permits == () and [row[0] for row in trials] == ["cash:a"]


class Forging(Apart):
    """Calls on copies; the receipt of the call numbered `at` (of this supervisor's) is changed by `forge` on the way."""

    at, forge, where = 1, None, "run-t"

    def sent(self, receipt):
        self.seen = getattr(self, "seen", 0) + 1
        mine = self.seen == self.at and self.run_id == self.where
        return type(self).forge(copy.deepcopy(receipt)) if mine else copy.deepcopy(receipt)


def table_changed(receipt, index, **change):
    keys = ("number", "hands", "talks", "permits", "busted", "state", "result")
    tables = list(receipt.tables)
    row = dict(zip(keys, tables[index], strict=True))
    row.update({key: make(row[key]) for key, make in change.items()})
    tables[index] = tuple(row[key] for key in keys)
    return replace(receipt, tables=tuple(tables))


def a_cent_more(result):
    result.scores[0].net_cents += 1
    return result


@pytest.mark.parametrize("phase, at, forge, hands", [
    (0, 1, lambda receipt: table_changed(receipt, 0, permits=lambda permits: (True,)), 1),
    (0, 1, lambda receipt: table_changed(receipt, 0, result=a_cent_more), 1),
    (0, 2, lambda receipt: table_changed(receipt, 0, hands=lambda hands: ()), 2),  # a table settled with no hand
    (1, 2, lambda receipt: table_changed(receipt, 0, talks=lambda talks: ((), *talks[1:])), 14),  # the hand confirmed a call before
    (1, 2, lambda receipt: table_changed(receipt, 0, permits=lambda permits: (True, 2)), 14),
    (1, 1, lambda receipt: table_changed(receipt, 1, result=a_cent_more), 7),
], ids=["a flag for a permit", "a cent more settled", "no hand", "the confirmed hand's talk", "a flag in the table across calls",
        "a cent more in the evaluation"])
def test_a_receipt_that_does_not_agree_with_itself_or_with_what_was_confirmed_ends_the_run_there(tmp_path, phase, at, forge, hands):
    """P1: (1,) made (True,) in the first training receipt, or the first hand's talk of the table that lies across
    two calls emptied in the second evaluation receipt - 180 hands and a valid report; a cent more for seat 0 in
    the first training receipt - found only after all four permits. Each is now the last call of its run: what it
    was permitted stays booked, and nothing more is asked."""
    made = Made(tmp_path, watch=type("Forged", (Forging,), {"at": at, "forge": forge, "where": ("run-t", "run-e")[phase]}))
    found, trials = made.run(chunk=(1, 7))
    stage = ("training", "evaluation")[phase]
    assert (found.valid, found.report, found.reason) == (False, None, f"{stage}:step_failed")
    assert trials[phase][5] == hands and len(made.watch[phase].calls) == at and len(trials) == phase + 1
    assert (made.training, made.evaluation)[phase].state == "failed"


def test_the_wall_clock_holds_the_update_the_freeze_and_the_report_too(tmp_path, monkeypatch):
    """P1: 1801 seconds of the wall clock alone during the update, and 180 evaluation permits were given and scored;
    61 seconds of it alone after the report, and the report was given out."""
    made = Made(tmp_path)
    slowed(made, monkeypatch, 0.0, late=1801.0)
    found, trials = made.run()
    assert (found.valid, found.reason, found.report) == (False, "freeze:over_limit", None)
    assert [row[0] for row in trials] == ["cash:a"] and made.watch[1].calls == [] and made.evaluation.permits == ()
    assert booked(made.path, "run-t")[0][2] == 1 and found.training.over is True  # marked over: no success, and the book says so
    monkeypatch.undo()
    made = Made(tmp_path, name="at.db")
    slowed(made, monkeypatch, 0.0, late=1790.0)  # inside the first limit, and not the evaluation's time
    assert made.run()[0].valid is True
    monkeypatch.undo()
    made = Made(tmp_path, name="back.db")
    slowed(made, monkeypatch, 0.0, late=-5.0)
    found, _ = made.run()
    assert (found.valid, found.reason) == (False, "freeze:usage_unknown") and made.watch[1].calls == []

    made = Made(tmp_path, name="report.db")
    after_the_report(made, monkeypatch, lambda: setattr(made.clock, "late", made.clock.late + 61.0))
    found, _ = made.run()
    assert (found.valid, found.reason, found.report) == (False, "report:over_limit", None)
    assert booked(made.path)[0] == ("run-e", 0, 1, 2) and found.evaluation.over is True


def test_children_s_time_after_the_report_that_no_group_s_reading_explains_is_charged(tmp_path, monkeypatch):
    """P1: 61 seconds more in the children's count after the report, every group's reading nothing - the reading
    left was moved to (7.75, 61) and the tail stayed 0, with a valid report."""
    made = Made(tmp_path)
    after_the_report(made, monkeypatch, lambda: setattr(made.clock, "kids", made.clock.kids + 61.0))
    found, _ = made.run()
    assert (found.valid, found.reason, found.report, found.pending_ms) == (False, "report:over_limit", None, 61000)
    assert booked(made.path) == (("run-e", 61000, 1, 2), ("run-e", made.clock.own, 61.0, 60000))
    made = Made(tmp_path, name="b.db")
    after_the_report(made, monkeypatch, lambda: setattr(made.clock, "kids", made.clock.kids + 0.4))
    found, _ = made.run()
    assert (found.valid, found.pending_ms) == (True, 400) and booked(made.path)[0] == ("run-e", 400, 0, 2)


def test_what_a_failed_way_out_cost_is_booked_to_the_run_it_was_spent_on(tmp_path, monkeypatch):
    """P1: an update of 2000 seconds - `freeze:over_limit`, the training's tail 0, not over, its reading still 1.25;
    the evidence failing 2 seconds after the evaluation - its tail 0 and its reading 7.75 with the meter at 9.75."""
    from training import cash_trial

    made = Made(tmp_path)
    slowed(made, monkeypatch, 2000.0)
    found, trials = made.run()
    assert (found.valid, found.reason) == (False, "freeze:over_limit") and [row[0] for row in trials] == ["cash:a"]
    assert booked(made.path, "run-t") == (("run-t", 2_000_000, 1, 2), ("run-t", made.clock.own, 0.0, 1_800_000))
    assert found.training.outside_ms == 2_000_000 and found.training.over is True
    book = TrialBook(made.path)
    try:  # asked again: nothing more to book, nothing booked twice
        assert charge_after(book, "run-t", made.clock.meter) == (0, True)
    finally:
        book.close()
    again = Made(tmp_path).renamed()
    again.clock.own = made.clock.own + 3.0
    assert again.run()[0].valid is False and booked(made.path, "run-t")[0] == ("run-t", 2_000_000, 1, 2)
    monkeypatch.undo()

    made = Made(tmp_path, name="b.db")
    real = cash_trial.evaluated

    def failing(*args):
        real(*args)
        made.clock.own += 2.0
        raise BadEvidence("settled_differs")

    monkeypatch.setattr(cash_trial, "evaluated", failing)
    found, trials = made.run()
    assert (found.valid, found.reason, found.report) == (False, "evaluation:settled_differs", None)
    assert booked(made.path) == (("run-e", 2000, 0, 2), ("run-e", made.clock.own, 0.0, 60000))
    assert found.evaluation.outside_ms == 2000 and [row[5] for row in trials] == [4, 180]
    monkeypatch.undo()

    made = Made(tmp_path, name="c.db")  # a failure that is no stage's code: booked all the same, and passed on

    def broken(*args):
        made.clock.own += 1.5
        raise RuntimeError("no")

    monkeypatch.setattr(cash_trial, "evaluated", broken)
    with pytest.raises(RuntimeError):
        made.run()
    assert booked(made.path)[0] == ("run-e", 1500, 0, 2)


def test_what_the_kind_has_left_goes_down_with_what_is_booked_after_the_report(tmp_path, monkeypatch):
    """P1: 300 ms booked after the report and `kind_left_ms` as before it: 43200000 - 250 - 6500 - 300 = 43192950."""
    from training import cash_trial, first_trial_drill

    for module in (cash_trial, first_trial_drill):
        monkeypatch.setattr(module, "process_meter", lambda: (5.0, 0.0))
    made = Made(tmp_path)
    after_the_report(made, monkeypatch, lambda: setattr(made.clock, "own", made.clock.own + 0.3))
    for module in (cash_trial, first_trial_drill):  # `after_the_report` starts from a clean slate
        monkeypatch.setattr(module, "process_meter", lambda: (5.0, 0.0))
    found, trials = made.run()
    assert found.valid is True and (trials[0][6], trials[1][6], found.pending_ms) == (250, 6500, 300)
    assert found.evaluation.kind_left_ms == 43_200_000 - 250 - 6500 - 300 == 43_192_950


# --- review 8147712514 -------------------------------------------------------------------------------------------------


def no_cost_before(monkeypatch):
    from training import cash_trial, first_trial_drill

    for module in (cash_trial, first_trial_drill):
        monkeypatch.setattr(module, "process_meter", lambda: (5.0, 0.0))


@pytest.mark.parametrize("update_kids, group_us, inside, after, valid, evaluation_ms", [
    (0.5, 500_000, 0.0, 59.0, False, 750),  # two uses at two times: 500 + 250 + 500 + 59000 = 60250
    (0.0, 500_000, 0.5, 59.0, True, 750),  # the children's count shows the group's time, in the same call: once
    (0.5, 0, 0.0, 59.0, True, 250),  # the update's children alone
    (0.0, 500_000, 0.0, 59.0, True, 750),  # the group alone
    (0.5, 500_000, 0.0, 58.75, True, 750),  # exactly the evaluation's 60000
    (0.5, 500_000, 0.0, 58.751, False, 750),  # a millisecond more
], ids=["two uses", "one use seen twice", "children only", "group only", "at the limit", "a millisecond over"])
def test_children_s_time_in_the_update_is_not_taken_for_a_group_s_time_in_the_evaluation(tmp_path, monkeypatch, update_kids,
                                                                                        group_us, inside, after, valid, evaluation_ms):
    """P1: 500 ms of the children's count during the update and, later, a group of 500000 microseconds in the one
    evaluation call - the guard charges a call the greater of the two, the evaluation measured from the training's
    reading, and 59750 ms was booked for 60250: a valid report. The update is booked when it is spent and the
    reading moved on; the group's time is then the call's own."""
    made = Made(tmp_path)
    slowed(made, monkeypatch, 0.0, late=update_kids, kids=update_kids)
    after_the_report(made, monkeypatch, lambda: setattr(made.clock, "own", made.clock.own + after))
    slowed(made, monkeypatch, 0.0, late=update_kids, kids=update_kids)  # `after_the_report` starts from a clean slate
    no_cost_before(monkeypatch)
    made.watch[1].group_us, made.watch[1].inside = group_us, inside
    found, trials = made.run(chunk=(4, 180))
    frozen, last = round(update_kids * 1000), round(after * 1000)
    assert (trials[0][6], trials[1][6]) == (250, evaluation_ms)
    assert booked(made.path, "run-t")[0] == ("run-t", frozen, 0, 0)
    assert booked(made.path)[0] == ("run-e", last, int(not valid), 2)
    assert (found.valid, found.report is not None, found.reason) == (valid, valid, None if valid else "report:over_limit")
    assert found.evaluation.kind_left_ms == 43_200_000 - 250 - frozen - evaluation_ms - last
    again = Made(tmp_path).renamed()  # opened again: nothing starts, nothing is booked again
    again.clock.own = made.clock.own + 1.0
    assert again.run()[0].valid is False and booked(made.path)[0] == ("run-e", last, int(not valid), 2)


def test_a_clock_or_a_meter_that_shows_less_than_it_showed_stops_the_trial_where_it_is(tmp_path, monkeypatch):
    """P1: the wall clock from 2.25 back to 1.75 during the update, from 8.75 to 8.25 at the report - each still
    above where its stage began - and a meter that read 3.25 after the update and 1.25 at the evaluation's door,
    which is what the training had left: three valid reports."""
    made = Made(tmp_path)
    made.watch[0].cost = 1.25  # the training comes back at 2.25
    slowed(made, monkeypatch, 0.0, late=-0.5)
    found, trials = made.run()
    assert (found.valid, found.reason, found.report) == (False, "freeze:usage_unknown", None)
    assert made.watch[1].calls == [] and made.evaluation.permits == () and [row[0] for row in trials] == ["cash:a"]
    assert booked(made.path, "run-t")[0][2] == 1  # what it used is not known to be within the limit
    again = Made(tmp_path).renamed()
    assert again.run()[0].valid is False and again.training.permits == ()

    made = Made(tmp_path, name="b.db")
    after_the_report(made, monkeypatch, lambda: setattr(made.clock, "late", made.clock.late - 0.5))
    found, trials = made.run()
    assert (found.valid, found.reason, found.report) == (False, "report:usage_unknown", None)
    assert booked(made.path)[0][2] == 1 and [row[5] for row in trials] == [4, 180]
    monkeypatch.undo()

    made = Made(tmp_path, name="c.db")
    slowed(made, monkeypatch, 2.0)  # the freeze reads 3.25 ...
    real = EvaluationRun.run

    def run(self, *args, **more):
        made.clock.own = 1.25  # ... and the evaluation's door what the training left
        return real(self, *args, **more)

    monkeypatch.setattr(EvaluationRun, "run", run)
    found, trials = made.run()
    assert found.valid is False and found.report is None and found.reason.startswith("evaluation:")
    assert made.watch[1].calls == [] and made.evaluation.permits == () and [row[0] for row in trials] == ["cash:a"]
    assert booked(made.path, "run-t")[0][1] == 2000  # what was known is booked
    monkeypatch.undo()
    again = Made(tmp_path, name="c.db").renamed()
    assert again.run()[0].valid is False and again.training.permits == ()


def test_a_pairing_or_a_design_that_cannot_hold_is_refused_before_the_first_start(tmp_path):
    """P1: the trial seats of the training set to 2000, run and expectation alike, with 5000 the value tried; or the
    training run made for one evaluation hand where two are expected - each used the first start and four permits."""
    made = Made(tmp_path)
    made.scenarios = scenarios_of(BETTER, trial=OTHER)
    made.training = ScenarioRun(ROOT, made.scenarios, made.training._roles, made.manifest["groups"], [(None, None)] * 4, None,
                                run_id="run-t", trial_id="cash:a", live=made.training._live, evaluation_hands=2)
    found, trials = made.run()
    nothing_begun(made, found, trials, "training:bad_pairing")
    assert not first_mark(made.path)
    made = Made(tmp_path)
    made.training = ScenarioRun(ROOT, made.scenarios, made.training._roles, made.manifest["groups"], [(None, None)] * 4, None,
                                run_id="run-t", trial_id="cash:a", live=made.training._live, evaluation_hands=1)
    found, trials = made.run()
    nothing_begun(made, found, trials, "training:plan_differs")
    assert not first_mark(made.path)
    made = Made(tmp_path)
    turned = [made.scenarios[1], made.scenarios[0], *made.scenarios[2:]]  # the trial version's table before the parent's
    made.training = ScenarioRun(ROOT, turned, made.training._roles, made.manifest["groups"], [(None, None)] * 4, None,
                                run_id="run-t", trial_id="cash:a", live=made.training._live, evaluation_hands=2)
    found, trials = made.run(expected={"root": ROOT, "groups": made.manifest["groups"], "scenarios": turned, "evaluation_hands": 2})
    nothing_begun(made, found, trials, "training:bad_pairing")
    found, trials = Made(tmp_path).run()  # put right, on the same book: its first start
    assert found.valid is True and len(first_mark(made.path)) == 1


@pytest.mark.parametrize("act", [lambda runs: runs.__setitem__("trial", runs["parent"]), lambda runs: runs.clear(),
                                 lambda runs: runs.__setitem__("trial", None)], ids=["pointed at the parent's", "emptied", "none"])
def test_the_runs_evaluated_are_the_two_that_were_checked_whatever_the_caller_s_mapping_holds_later(tmp_path, whole, act):
    """P1: `evaluation["trial"]` pointed at the parent's run before the training's first call returned - 180
    permits, then `run_differs`; the mapping emptied - a KeyError."""
    made = Made(tmp_path)
    runs = dict(made.evaluations)
    real = made.watch[0].call

    def call(*args):
        said = real(*args)
        act(runs)
        return said

    made.watch[0].call = call
    found, trials = made.run(evaluation=runs)
    assert found.valid is True and found.report == whole[1].report and [row[5] for row in trials] == [4, 180]
    assert made.evaluations["parent"].permits == () and len(made.evaluations["trial"].permits) == 180


@pytest.mark.parametrize("watch", [Watch, Apart], ids=["on the run itself", "on a copy"])
def test_a_table_settled_a_cent_out_ends_the_run_at_that_call_on_either_path(tmp_path, watch):
    """P1: the stand-in books gave seat 0 a cent more for the first table. On a copy the receipt was refused after
    one hand; on the run itself receipt and memory agreed, and all four permits were used before the evidence
    said `settled_differs`."""
    made = Made(tmp_path, watch=watch)
    asked = []

    def out(*args):
        found = settle(*args)
        asked.append(1)
        if len(asked) == 1:
            found.scores[0].net_cents += 1
        return found

    book = TrialBook(made.path)
    later, lines = made.listed()
    try:
        with patch.object(cash_flow, "settle_run", out), patch.object(cash_flow, "check_session", check):
            found = simulated_first_trial(made.plan, book, "a", training=made.training, expected={
                "root": ROOT, "groups": made.manifest["groups"], "scenarios": made.scenarios, "evaluation_hands": 2},
                parent=PRESSURE, parameter="open_bps", value=5000, evaluation_plan=later, evaluation=made.evaluations,
                evaluation_expected=made.wanted(), evaluation_budget=Budget(60, 180), training_supervisor=made.watch[0],
                evaluation_supervisor=made.watch[1], measures=made.measures(1), evaluating=made.measures(7), listed=lines)
        trials = book.trials()
    finally:
        book.close()
    assert (found.valid, found.reason, found.report) == (False, "training:step_failed", None)
    assert trials[0][5] == 1 and len(made.watch[0].calls) == 1 and len(asked) == 1 and made.watch[1].calls == []
    assert made.training.state == "failed" and found.training.outcome.cpu_ms < 1250


# --- review 8148416051 -------------------------------------------------------------------------------------------------


def test_children_s_time_while_the_trial_is_closed_is_in_the_run_s_account(tmp_path, monkeypatch):
    """P1: 500 ms on the children's count and the wall clock as the evaluation's trial was closed in the book. The
    reading left for the next run moved past them and the tail did not have them: 59750 ms booked for 60250."""
    made = Made(tmp_path)
    after_the_report(made, monkeypatch, lambda: setattr(made.clock, "own", made.clock.own + 59.0))
    slowed(made, monkeypatch, 0.5)
    no_cost_before(monkeypatch)
    real = TrialBook.settle

    def settle_then(self, trial_id, *args):
        done = real(self, trial_id, *args)
        if trial_id != "cash:a":
            made.clock.kids, made.clock.late = made.clock.kids + 0.5, made.clock.late + 0.5
        return done

    monkeypatch.setattr(TrialBook, "settle", settle_then)
    found, trials = made.run(chunk=(4, 180))
    assert (trials[0][6], trials[1][6]) == (250, 250) and booked(made.path, "run-t")[0] == ("run-t", 500, 0, 0)
    assert booked(made.path)[0] == ("run-e", 59500, 1, 2)
    assert (found.valid, found.reason, found.report) == (False, "report:over_limit", None)
    assert found.evaluation.kind_left_ms == 43_139_500
    again = Made(tmp_path).renamed()
    again.clock.own = made.clock.own + 1.0
    assert again.run()[0].valid is False and booked(made.path)[0] == ("run-e", 59500, 1, 2)


@pytest.mark.parametrize("between, group_us, inside, cpu_ms", [
    (0.5, 500_000, 0.0, 1500),  # children's time between the calls, then a group's in the second: two uses
    (0.0, 500_000, 0.5, 1000),  # the group's time, shown by the children's count in its own call: one
    (0.5, 0, 0.0, 1000), (0.0, 500_000, 0.0, 1000)], ids=["between and then a group", "one group seen twice", "between", "group"])
def test_children_s_time_between_two_calls_is_not_taken_for_the_next_group_s(tmp_path, monkeypatch, between, group_us, inside, cpu_ms):
    """P1: the first group reported nothing; the children's count and the wall clock rose 500 ms before the second
    call, whose group then reported 500000 microseconds: 1000 ms booked for 1500."""
    made = Made(tmp_path)
    no_cost_before(monkeypatch)
    real, calls, reads = made.watch[1].call, [], []

    def call(*args):
        calls.append(1)
        if len(calls) == 2:
            made.watch[1].group_us, made.watch[1].inside = group_us, inside
        return real(*args)

    def meter():
        if len(calls) == 1 and made.watch[1].calls:  # the first group is back ...
            reads.append(1)
            if len(reads) == 2:  # ... and has been read once: the rise is seen at the next reading, before the second call
                made.clock.kids, made.clock.late = made.clock.kids + between, made.clock.late + between
        return made.clock.own, made.clock.kids

    made.watch[1].call, made.clock.meter = call, meter
    found, trials = made.run(chunk=(4, 90))
    assert len(calls) == 2 and trials[1][5:7] == (180, cpu_ms) and found.valid is True
    assert found.evaluation.kind_left_ms == 43_200_000 - 250 - cpu_ms - found.training.outside_ms - found.evaluation.outside_ms


@pytest.mark.parametrize("which", [0, 1], ids=["own", "children"])
def test_a_meter_that_dips_and_comes_back_does_not_bring_the_trial_back(tmp_path, monkeypatch, which):
    """P1: 3.25 at the freeze; 1.25 at the evaluation's door and at its first reading under the lock; 3.25 again at
    the second. 180 permits and a report - and the same with the children's count 2, 0, 2."""
    made = Made(tmp_path)
    slowed(made, monkeypatch, 2.0, kids=2.0 * which)
    dip = [0]

    def meter():
        now = [made.clock.own, made.clock.kids]
        if dip[0] > 0:
            dip[0] -= 1
            now[which] -= 2.0
        return tuple(now)

    made.clock.meter = meter
    real = EvaluationRun.run

    def run(self, *args, **more):
        dip[0] = 2
        return real(self, *args, **more)

    monkeypatch.setattr(EvaluationRun, "run", run)
    found, trials = made.run(chunk=(4, 180))
    assert found.valid is False and found.report is None and found.reason.startswith("evaluation:")
    assert made.watch[1].calls == [] and made.evaluation.permits == () and [row[0] for row in trials] == ["cash:a"]
    monkeypatch.undo()
    again = Made(tmp_path).renamed()
    assert again.run()[0].valid is False and again.training.permits == ()


@pytest.mark.parametrize("kind, cost, reason", [(ScenarioRun, 1.25, "freeze:usage_unknown"), (EvaluationRun, 0.25, "report:usage_unknown")],
                         ids=["training", "evaluation"])
def test_the_wall_clock_the_guard_read_is_the_one_this_entry_reads_next(tmp_path, monkeypatch, kind, cost, reason):
    """P1: 2.25 at the guard's last reading of the training, 1.75 at this entry's first after it (2.50 and 2.00
    for the evaluation): each kept its own last reading, and a report was given."""
    made = Made(tmp_path)
    made.watch[0].cost = cost
    real = kind.run

    def run(self, *args, **more):
        if type(self) is not kind:
            return real(self, *args, **more)
        said = real(self, *args, **more)
        made.clock.late -= 0.5
        return said

    monkeypatch.setattr(kind, "run", run)
    found, _ = made.run(chunk=(4, 180))
    assert (found.valid, found.reason, found.report) == (False, reason, None)
    assert (made.watch[1].calls == []) is (kind is ScenarioRun)
    assert booked(made.path, "run-t" if kind is ScenarioRun else "run-e")[0][2] == 1
    monkeypatch.undo()
    assert Made(tmp_path).renamed().run()[0].valid is False


def test_an_evaluation_with_less_left_than_it_needs_to_close_is_not_started(tmp_path, monkeypatch):
    """P1: 59750 ms of update, 250 ms left - and the two calls were told 59000000 and 58750000 microseconds, all
    180 permits were given, and only then `report:over_limit`."""
    made = Made(tmp_path)
    slowed(made, monkeypatch, 59.75)
    no_cost_before(monkeypatch)
    found, trials = made.run(chunk=(4, 90))
    assert (found.valid, found.reason, found.report) == (False, "freeze:over_limit", None)
    assert made.watch[1].calls == [] and made.evaluation.permits == () and [row[0] for row in trials] == ["cash:a"]
    assert booked(made.path, "run-t")[0] == ("run-t", 59750, 0, 2)  # booked, and still the last run's: none took it over
    monkeypatch.undo()
    assert Made(tmp_path).renamed().run()[0].valid is False


def test_a_way_out_that_failed_is_held_to_the_same_limit(tmp_path, monkeypatch):
    """P1: the evidence raised `settled_differs` at the end, 60250 ms used with the update's - and the evaluation's
    tail said it was not over."""
    from training import cash_trial

    made = Made(tmp_path)
    slowed(made, monkeypatch, 58.0)
    no_cost_before(monkeypatch)

    def failing(*args):
        made.clock.own += 2.0
        raise BadEvidence("settled_differs")

    monkeypatch.setattr(cash_trial, "evaluated", failing)
    found, trials = made.run(chunk=(4, 180))
    assert (found.valid, found.reason, found.report) == (False, "evaluation:settled_differs", None)
    assert trials[1][5:7] == (180, 250) and booked(made.path)[0] == ("run-e", 2000, 1, 2)
    assert booked(made.path, "run-t")[0] == ("run-t", 58000, 0, 0)
    monkeypatch.undo()
    made = Made(tmp_path, name="b.db")  # the same with room: not over
    slowed(made, monkeypatch, 5.0)
    no_cost_before(monkeypatch)
    monkeypatch.setattr(cash_trial, "evaluated", failing)
    found, trials = made.run(chunk=(4, 180))
    assert found.reason == "evaluation:settled_differs" and booked(made.path)[0] == ("run-e", 2000, 0, 2)


class Held:
    """What stands for a hand store or a ledger here: the connection it writes by."""

    def __init__(self, path):
        import sqlite3

        self._db = sqlite3.connect(path)


@pytest.mark.parametrize("how", ["one connection", "one file", "a link", "apart"])
@pytest.mark.parametrize("end", ["trial", "parent"])
def test_the_training_and_an_evaluation_do_not_write_one_hand_store(tmp_path, how, end):
    """P1: the first evaluation table's source store was the first training table's; a valid report, and one file
    with the hands of both partitions."""
    import os

    made = Made(tmp_path)
    ours = Held(tmp_path / "s.db")
    ours._db.execute("CREATE TABLE t (x)")
    ours._db.commit()
    os.link(tmp_path / "s.db", tmp_path / "l.db")
    theirs = {"one connection": ours, "one file": Held(tmp_path / "s.db"), "a link": Held(tmp_path / "l.db"),
              "apart": Held(tmp_path / "o.db")}[how]
    theirs._db.execute("CREATE TABLE IF NOT EXISTS u (x)")
    theirs._db.commit()
    made.training._books = ((ours, None), *made.training._books[1:])
    run = made.evaluations[end]
    run._books = ((theirs, None), *run._books[1:])
    found, trials = made.run()
    try:
        if how == "apart":
            assert found.reason != "freeze:books_shared"
        else:
            nothing_begun(made, found, trials, "freeze:books_shared")
            assert not first_mark(made.path)
    finally:
        ours._db.close()
        theirs._db.close()


# --- review 8149406490 -------------------------------------------------------------------------------------------------


def default_readers(made, monkeypatch):
    """Nothing handed in but the chunk and the cores: every module's own meter and clock are the made-up ones."""
    import time

    from training import cash_trial, first_trial_drill, t0_entry

    for module in (cash_trial, first_trial_drill, t0_entry):
        monkeypatch.setattr(module, "process_meter", lambda: made.clock.meter())
    for module in (cash_trial, first_trial_drill):
        monkeypatch.setattr(module, "wall_clock", lambda: made.clock.wall())
    monkeypatch.setattr(time, "monotonic", lambda: made.clock.wall())
    made.measures = lambda chunk: {"cores": lambda: 1, "chunk": chunk}


def test_the_default_readers_measure_like_the_ones_handed_in(tmp_path, monkeypatch, whole):
    made = Made(tmp_path)
    default_readers(made, monkeypatch)
    found, trials = made.run(chunk=(4, 180))
    assert found.valid is True and found.report == whole[1].report and [row[5:7] for row in trials] == [(4, 250), (180, 250)]


@pytest.mark.parametrize("which", [0, 1], ids=["own", "children"])
def test_a_default_meter_that_dips_and_comes_back_stops_the_trial(tmp_path, monkeypatch, which):
    """P1: with the default readers the entries below took the plain functions, and this entry's history of them
    was its own alone: 3.25, 1.25, 1.25, 3.25 - 180 permits and a report."""
    made = Made(tmp_path)
    slowed(made, monkeypatch, 2.0, kids=2.0 * which)
    dip = [0]

    def meter():
        now = [made.clock.own, made.clock.kids]
        if dip[0] > 0:
            dip[0] -= 1
            now[which] -= 2.0
        return tuple(now)

    made.clock.meter = meter
    default_readers(made, monkeypatch)
    real = EvaluationRun.run

    def run(self, *args, **more):
        dip[0] = 2
        return real(self, *args, **more)

    monkeypatch.setattr(EvaluationRun, "run", run)
    found, trials = made.run(chunk=(4, 180))
    assert found.valid is False and found.report is None
    assert made.watch[1].calls == [] and made.evaluation.permits == () and [row[0] for row in trials] == ["cash:a"]


@pytest.mark.parametrize("kind, reason", [(ScenarioRun, "freeze:usage_unknown"), (EvaluationRun, "report:usage_unknown")],
                         ids=["training", "evaluation"])
def test_a_default_wall_clock_that_goes_back_as_a_run_returns_stops_the_trial(tmp_path, monkeypatch, kind, reason):
    made = Made(tmp_path)
    made.watch[0 if kind is ScenarioRun else 1].group_us = 1_000_000
    default_readers(made, monkeypatch)
    real = kind.run

    def run(self, *args, **more):
        if type(self) is not kind:
            return real(self, *args, **more)
        said = real(self, *args, **more)
        made.clock.late -= 0.5
        return said

    monkeypatch.setattr(kind, "run", run)
    found, _ = made.run(chunk=(4, 180))
    assert (found.valid, found.reason, found.report) == (False, reason, None)
    assert (made.watch[1].calls == []) is (kind is ScenarioRun)


def test_a_count_that_goes_back_does_not_take_the_other_s_rise_with_it(tmp_path, monkeypatch):
    """P1: (1, 1) at the door and (0.75, 2) under the lock: `quota_unknown`, no note, the highest still (0, 0) - and
    the same book, opened under another name at (3, 3), gave a report."""
    import sqlite3

    made = Made(tmp_path)
    readings = [(1.0, 1.0), (1.0, 1.0), (0.75, 2.0)]
    count = [0]

    def meter():
        count[0] += 1
        return readings[min(count[0], len(readings)) - 1]

    made.clock.meter = meter
    no_cost_before(monkeypatch)
    found, trials = made.run()
    assert found.valid is False and found.reason.startswith("training:") and trials == [] and made.watch[0].calls == []
    db = sqlite3.connect(made.path)
    noted = db.execute("SELECT own, children FROM anomaly").fetchall()
    db.close()
    assert len(noted) == 1 and noted[0][0] >= 1.0 and noted[0][1] == 2.0  # the highest of each, kept
    again = Made(tmp_path).renamed()
    again.clock.own, again.clock.kids = 3.0, 3.0
    found, trials = again.run()
    assert found.valid is False and again.training.permits == () and trials == []


def test_a_count_that_goes_back_after_the_evaluation_is_closed_leaves_the_other_s_rise_booked(tmp_path, monkeypatch):
    """P1: 58 seconds of update, two left; as the evaluation's trial was closed the own count rose two seconds and
    the children's fell from 1 to 0.75: 1750 ms held, of 2000 known."""
    made = Made(tmp_path)
    made.clock.kids = 1.0
    slowed(made, monkeypatch, 58.0)
    no_cost_before(monkeypatch)
    real = TrialBook.settle

    def settle_then(self, trial_id, *args):
        done = real(self, trial_id, *args)
        if trial_id != "cash:a":
            made.clock.own, made.clock.kids = made.clock.own + 2.0, 0.75
        return done

    monkeypatch.setattr(TrialBook, "settle", settle_then)
    found, trials = made.run(chunk=(4, 180))
    assert found.valid is False and found.report is None and trials[1][5:7] == (180, 250)
    assert booked(made.path)[0][1] >= 2000
    monkeypatch.undo()
    again = Made(tmp_path).renamed()
    again.clock.own, again.clock.kids = made.clock.own + 1.0, 3.0
    assert again.run()[0].valid is False and again.training.permits == ()


def test_a_count_that_goes_back_inside_a_call_stops_the_evaluation_there(tmp_path, monkeypatch):
    made = Made(tmp_path)
    made.clock.kids = 1.0
    made.watch[1].inside = -0.25
    found, trials = made.run(chunk=(4, 90))
    assert found.valid is False and found.report is None and len(made.watch[1].calls) == 1
    assert trials[1][6] >= 250 and Made(tmp_path).renamed().run()[0].valid is False


@pytest.mark.parametrize("where, seconds, run, over", [("evaluated", 61.0, "run-e", 1), ("evaluated", 1.0, "run-e", 0),
                                                       ("paired_update", 1801.0, "run-t", 1), ("paired_update", 1.0, "run-t", 0)])
@pytest.mark.parametrize("raised", [BadEvidence("settled_differs"), RuntimeError("x")], ids=["evidence", "anything"])
def test_a_way_out_that_failed_is_held_to_the_stage_s_wall_clock(tmp_path, monkeypatch, where, seconds, run, over, raised):
    """P1: 61 seconds on the wall clock alone before the evidence was refused - over when it was not refused, not
    over when it was; and 1801 before the update failed."""
    from training import cash_trial

    made = Made(tmp_path)

    def failing(*args):
        made.clock.late += seconds
        raise raised

    monkeypatch.setattr(cash_trial, where, failing)
    try:
        found = made.run(chunk=(4, 180))[0]
    except RuntimeError:
        found = None
    assert found is None or (found.valid is False and found.report is None)
    assert booked(made.path, run)[0][2] == over
    monkeypatch.undo()
    assert Made(tmp_path).renamed().run()[0].valid is False and booked(made.path, run)[0][2] == over


class Flaky:
    """A connection that fails its first question."""

    def __init__(self, db):
        self._db, self.failed = db, False

    def execute(self, *args):
        if not self.failed:
            self.failed = True
            raise OSError("not now")
        return self._db.execute(*args)

    def close(self):
        self._db.close()


@pytest.mark.parametrize("how", ["stat", "database_list"])
@pytest.mark.parametrize("theirs", ["s.db", "o.db"], ids=["one file", "apart"])
def test_a_store_whose_file_cannot_be_told_just_now_is_not_taken_to_be_apart(tmp_path, monkeypatch, how, theirs):
    """P1: two connections to one source file, and the first `stat` of it failing once: told apart by the objects
    they were, and one file had the hands of both partitions."""
    import os

    made = Made(tmp_path)
    ours, other = Held(tmp_path / "s.db"), Held(tmp_path / theirs)
    if how == "stat":
        real, failed = os.stat, []

        def stat(path, *args, **more):
            if not failed and str(path).endswith("s.db"):
                failed.append(1)
                raise OSError("not now")
            return real(path, *args, **more)

        monkeypatch.setattr(os, "stat", stat)
    else:
        ours._db = Flaky(ours._db)
    made.training._books = ((ours, None), *made.training._books[1:])
    made.evaluations["trial"]._books = ((other, None), *made.evaluations["trial"]._books[1:])
    found, trials = made.run()
    monkeypatch.undo()
    try:
        nothing_begun(made, found, trials, "freeze:books_unknown")
        assert not first_mark(made.path)
        found, trials = made.run()  # told now: one file is refused as shared, two pass this
        if theirs == "s.db":
            nothing_begun(made, found, trials, "freeze:books_shared")
        else:
            assert found.reason not in ("freeze:books_unknown", "freeze:books_shared")
    finally:
        ours._db.close()
        other._db.close()


# --- review 8150191362 -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("what, read, by, valid", [
    ("own", 2, -0.25, False), ("children", 2, -0.25, False), ("wall", 2, -0.25, False),  # the second reading alone
    ("own", 3, 0.25, False),  # 1, 1, 1.25 - and 1 again under the lock
    ("own", None, 0.0, True)], ids=["own dips", "children dip", "wall dips", "own ahead, then back", "steady"])
def test_every_reading_of_a_source_from_the_entry_on_is_one_history(tmp_path, monkeypatch, what, read, by, valid):
    """P1: with the default readers, a count or the clock at 0.75 for its second reading alone - 4 + 180 permits and
    a scored report: this entry's first reading was taken beside the history, and the start reckoned from others."""
    made = Made(tmp_path)
    made.clock.kids = 1.0
    count = {"meter": 0, "wall": 0}
    plain_meter, plain_wall = made.clock.meter, made.clock.wall

    def meter():
        count["meter"] += 1
        now = list(plain_meter())
        if what != "wall" and count["meter"] == read:
            now[what == "children"] += by
        return tuple(now)

    def wall():
        count["wall"] += 1
        return plain_wall() + (by if what == "wall" and count["wall"] == read else 0.0)

    made.clock.meter, made.clock.wall = meter, wall
    default_readers(made, monkeypatch)
    found, trials = made.run(chunk=(4, 180))
    if valid:
        assert found.valid is True and [row[5:7] for row in trials] == [(4, 250), (180, 250)]
        return
    assert found.valid is False and found.report is None
    assert made.watch[0].calls == made.watch[1].calls == [] and made.training.permits == () and made.evaluation.permits == ()
    assert [row[5] for row in trials] in ([], [0])


def test_what_the_checks_before_the_first_start_cost_is_in_the_training_s_account(tmp_path, monkeypatch, whole):
    made = Made(tmp_path)
    count = [0]
    plain = made.clock.meter

    def meter():
        count[0] += 1
        if count[0] == 2:
            made.clock.own += 0.25  # between the entry's first reading and its second: the checks
        return plain()

    made.clock.meter = meter
    default_readers(made, monkeypatch)
    found, trials = made.run(chunk=(4, 180))
    assert found.valid is True and found.report == whole[1].report and [row[5:7] for row in trials] == [(4, 500), (180, 250)]


def noted(path):
    import sqlite3

    db = sqlite3.connect(path)
    try:
        return db.execute("SELECT run_id, own, children FROM anomaly").fetchall()
    finally:
        db.close()


@pytest.mark.parametrize("own, kids, back", [(1.0, -0.25, True), (-0.125, 1.0, True), (1.0, 0.0, False)],
                         ids=["children back", "own back", "neither"])
@pytest.mark.parametrize("where", ["update", "report", "report fails"])
def test_a_count_that_goes_back_at_the_freeze_or_the_report_leaves_the_other_s_rise_booked(tmp_path, monkeypatch, own, kids, back, where):
    """P1: (1.25, 1) to (2.25, 0.75) before the update came back, or (1.5, 1) to (2.5, 0.75) before the report did:
    refused, the tail 0 ms, and the reading left for the next run where it had been."""
    from training import cash_trial

    made = Made(tmp_path)
    made.clock.kids = 1.0
    no_cost_before(monkeypatch)
    late = max(-own, 0.0)  # the wall clock goes on

    def act():
        made.clock.own, made.clock.kids, made.clock.late = made.clock.own + own, made.clock.kids + kids, made.clock.late + late

    if where == "update":
        slowed(made, monkeypatch, own, late=late, kids=kids)
    elif where == "report":
        after_the_report(made, monkeypatch, act)
        no_cost_before(monkeypatch)
    else:
        def failing(*args):
            act()
            raise BadEvidence("settled_differs")

        monkeypatch.setattr(cash_trial, "evaluated", failing)
    found, _ = made.run(chunk=(4, 180))
    run = "run-t" if where == "update" else "run-e"
    tail, left = booked(made.path, run)
    assert tail[1] == 1000 and tail[2] == int(back)
    if left is None:  # taken over by the evaluation that followed
        assert where == "update" and not back
    else:
        assert left[1:3] == (max(made.clock.own, made.clock.own - own), max(made.clock.kids, made.clock.kids - kids))
    assert noted(made.path) == ([(run, left[1], left[2])] if back else [])
    if back or where == "report fails":
        assert found.valid is False and found.report is None
        if back and where != "report fails":
            assert found.reason == ("freeze" if where == "update" else "report") + ":usage_unknown"
        assert (made.watch[1].calls == []) is (where == "update")
    else:
        assert found.valid is True
    monkeypatch.undo()
    again = Made(tmp_path).renamed()
    again.clock.own, again.clock.kids = made.clock.own + 5.0, made.clock.kids + 5.0
    assert again.run()[0].valid is False and again.training.permits == ()
    assert booked(made.path, run)[0] == tail  # taken over or not: not booked again


@pytest.mark.parametrize("fails", [None, 1, 2, 3, 4, "database_list"])
@pytest.mark.parametrize("side", ["training", "trial"])
def test_two_tables_of_one_run_do_not_write_one_store_though_its_file_cannot_be_told_at_first(tmp_path, monkeypatch, side, fails):
    """P1: the first two training tables on two connections to one source file. Refused as `bad_books` - unless
    the run's own look at the file failed once: then each was taken for the thing it was, and one file had the
    hands of both tables."""
    import os

    made = Made(tmp_path)
    one, two = Held(tmp_path / "s.db"), Held(tmp_path / "s.db")
    one._db.execute("CREATE TABLE t (x)")
    one._db.commit()
    real, asked = os.stat, []

    def stat(path, *args, **more):
        if str(path).endswith("s.db"):
            asked.append(1)
            if len(asked) == fails:
                raise OSError("not now")
        return real(path, *args, **more)

    if fails == "database_list":
        two._db = Flaky(two._db)
    else:
        monkeypatch.setattr(os, "stat", stat)
    run = made.training if side == "training" else made.evaluations["trial"]
    run._books = ((one, None), (two, None), *run._books[2:])
    found, trials = made.run()
    monkeypatch.undo()
    try:
        assert found.reason in ("freeze:books_unknown", ("training" if side == "training" else "evaluation") + ":bad_books")
        nothing_begun(made, found, trials, found.reason)
        assert not first_mark(made.path)
    finally:
        one._db.close()
        two._db.close()


def test_the_two_evaluations_of_which_one_runs_may_share_a_store(tmp_path):
    made = Made(tmp_path)
    one, two = Held(tmp_path / "s.db"), Held(tmp_path / "s.db")
    one._db.execute("CREATE TABLE t (x)")
    one._db.commit()
    for end, held in (("trial", one), ("parent", two)):
        made.evaluations[end]._books = ((held, None), *made.evaluations[end]._books[1:])
    found, _ = made.run()
    one._db.close()
    two._db.close()
    assert found.reason not in ("freeze:books_unknown", "freeze:books_shared", "evaluation:bad_books")


# --- review 8151154716 -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("late, over", [(1799.75, True), (1799.625, False), (10.0, False)], ids=["an eighth over", "at the limit", "within"])
@pytest.mark.parametrize("fails", [False, True], ids=["returns", "raises"])
@pytest.mark.parametrize("two", [False, True], ids=["one reader", "two readers"])
def test_the_first_trial_s_wall_clock_runs_from_the_start_its_entry_is_timed_from(tmp_path, monkeypatch, late, over, fails, two):
    """P1: the clock read 1.000 first and 1.125 at its second reading; 0.250 of training; 1799.750 more by the
    wall clock alone before the update came back: 1800.125 seconds from the start, 1800.000 from the second
    reading - not over, 180 permits and a scored report."""
    from training import cash_trial

    made = Made(tmp_path)
    count, plain = [0], made.clock.wall

    def wall():
        count[0] += 1
        if count[0] == 2:
            made.clock.late += 0.125
        return plain()

    made.clock.wall = wall
    if two:  # the same clock under two readers (review 8151776750)
        plain_measures = made.measures
        made.measures = lambda chunk: {**plain_measures(chunk), **({"outer_clock": lambda: wall()} if chunk == 4 else {})}
    if fails:
        def failing(*args):
            made.clock.late += late
            raise BadEvidence("settled_differs")

        monkeypatch.setattr(cash_trial, "paired_update", failing)
    else:
        slowed(made, monkeypatch, 0.0, late=late)
    found, _ = made.run(chunk=(4, 180))
    assert booked(made.path, "run-t")[0][2] == int(over)
    if over or fails:
        assert found.valid is False and found.report is None and made.watch[1].calls == [] and made.evaluation.permits == ()
        assert not over or fails or found.reason == "freeze:over_limit"
    else:
        assert found.valid is True
    monkeypatch.undo()
    assert Made(tmp_path).renamed().run()[0].valid is False and booked(made.path, "run-t")[0][2] == int(over)


@pytest.mark.parametrize("odd", [(None, float("nan")), (float("nan"), None), (None, 1e25), (1e25, None), (None, float("inf")), (None, "x"),
                                 (None, 10**309), (10**309, None), (None, 10**308)],
                         ids=["children nan", "own nan", "children huge", "own huge", "children inf", "children no number",
                              "children past a float", "own past a float", "children a huge int"])
@pytest.mark.parametrize("where", ["update", "report", "report fails"])
def test_a_count_that_is_no_reading_leaves_the_other_s_rise_booked_and_the_book_stopped(tmp_path, monkeypatch, odd, where):
    """P1: (1.25, 1) to (2.25, NaN) after the update, or (1.5, 1) to (2.5, NaN) after the report: no report - and a
    tail of 0 ms, the reading left where it was, no note. With 1e25 for a count the booking raised, and the run
    was not even marked over."""
    from training import cash_trial

    made = Made(tmp_path)
    made.clock.kids = 1.0
    no_cost_before(monkeypatch)
    shown, plain = [None, None], made.clock.meter

    def meter():
        return tuple(now if put is None else put for now, put in zip(plain(), shown))

    made.clock.meter = meter

    def act():
        if odd[0] is None:
            made.clock.own += 1.0
        else:
            made.clock.kids, made.clock.late = made.clock.kids + 1.0, made.clock.late + 1.0
        shown[:] = odd

    if where == "update":
        real = cash_trial.paired_update

        def update(*args):
            found = real(*args)
            act()
            return found

        monkeypatch.setattr(cash_trial, "paired_update", update)
    elif where == "report":
        after_the_report(made, monkeypatch, act)
        no_cost_before(monkeypatch)
    else:
        def failing(*args):
            act()
            raise BadEvidence("settled_differs")

        monkeypatch.setattr(cash_trial, "evaluated", failing)
    found, _ = made.run(chunk=(4, 180))
    run = "run-t" if where == "update" else "run-e"
    tail, left = booked(made.path, run)
    assert found.valid is False and found.report is None and (made.watch[1].calls == []) is (where == "update")
    assert tail[1:3] == (1000, 1) and left[1:3] == (made.clock.own, made.clock.kids)  # the highest of each that can be told
    assert noted(made.path) == [(run, made.clock.own, made.clock.kids)]
    monkeypatch.undo()
    again = Made(tmp_path).renamed()
    again.clock.own, again.clock.kids = made.clock.own + 5.0, made.clock.kids + 5.0
    assert again.run()[0].valid is False and again.training.permits == () and booked(made.path, run)[0] == tail
    book = TrialBook(made.path)  # asked again, with a meter that reads well: nothing twice
    try:
        assert charge_after(book, run, lambda: (made.clock.own, made.clock.kids)) == (0, True)
    finally:
        book.close()
    assert booked(made.path, run)[0] == tail


# --- review 8151776750 -------------------------------------------------------------------------------------------------


def test_two_clocks_that_cannot_tell_one_time_register_nothing(tmp_path):
    made = Made(tmp_path)
    plain = made.measures
    made.measures = lambda chunk: {**plain(chunk), **({"outer_clock": lambda: made.clock.wall() + 100.0} if chunk == 4 else {})}
    found, trials = made.run()
    nothing_begun(made, found, trials, "training:clocks_differ")
    assert not first_mark(made.path)


@pytest.mark.parametrize("where", ["update", "report", "report fails"])
def test_a_wall_clock_that_is_no_number_does_not_keep_what_the_meter_shows_from_the_book(tmp_path, monkeypatch, where):
    """P1: the wall clock at 10**309 from before the update, or the report, came back, and a second more on the
    meter: an OverflowError out of the entry, and a tail of 0 ms, not over."""
    from training import cash_trial

    made = Made(tmp_path)
    no_cost_before(monkeypatch)
    odd, plain = [], made.clock.wall
    made.clock.wall = lambda: 10**309 if odd else plain()

    def act():
        made.clock.own += 1.0
        odd.append(1)

    if where == "update":
        real = cash_trial.paired_update

        def update(*args):
            found = real(*args)
            act()
            return found

        monkeypatch.setattr(cash_trial, "paired_update", update)
    elif where == "report":
        after_the_report(made, monkeypatch, act)
        no_cost_before(monkeypatch)
    else:
        def failing(*args):
            act()
            raise BadEvidence("settled_differs")

        monkeypatch.setattr(cash_trial, "evaluated", failing)
    found, _ = made.run(chunk=(4, 180))
    run = "run-t" if where == "update" else "run-e"
    tail = booked(made.path, run)[0]
    assert found.valid is False and found.report is None and tail[1:3] == (1000, 1)
    assert (made.watch[1].calls == []) is (where == "update")
    monkeypatch.undo()
    assert Made(tmp_path).renamed().run()[0].valid is False and booked(made.path, run)[0] == tail


def test_charge_after_takes_a_count_no_float_can_hold_for_no_reading(tmp_path, whole):
    made = Made(tmp_path)
    found, _ = made.run()
    assert found.valid is True
    before = booked(made.path)[0]
    book = TrialBook(made.path)
    try:
        assert charge_after(book, "run-e", lambda: (made.clock.own + 1.0, 10**309)) == (1000, True)
        assert charge_after(book, "run-e", lambda: (made.clock.own + 1.0, 10**309)) == (0, True)
    finally:
        book.close()
    assert booked(made.path)[0] == ("run-e", before[1] + 1000, 1, 2) and noted(made.path) == [("run-e", made.clock.own + 1.0, 0.0)]


# --- review 8152607273 -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("third, valid", [(1.0, False), (0.875, False), (1.125, True), (1.25, True)],
                         ids=["back to the first", "behind the first", "equal", "on"])
def test_two_readers_of_one_clock_are_held_to_one_order_before_the_first_start(tmp_path, third, valid):
    """P1: `clock` and `outer_clock` reading one clock: 1.000 to the outer one, 1.125 to the other, 1.000 to the
    outer one again, 1.125 under the lock. Neither reader went back by itself: 4 + 180 permits and a report."""
    made = Made(tmp_path)
    count, plain = [0], made.clock.wall

    def wall():
        count[0] += 1
        return {1: 1.0, 2: 1.125, 3: third}.get(count[0], plain() + 0.25)

    made.clock.wall = wall
    plain_measures = made.measures
    made.measures = lambda chunk: {**plain_measures(chunk), **({"outer_clock": lambda: wall()} if chunk == 4 else {})}
    found, trials = made.run(chunk=(4, 180))
    if valid:
        assert found.valid is True and [row[5] for row in trials] == [4, 180]
    else:
        nothing_begun(made, found, trials, "training:usage_unknown")
        assert not first_mark(made.path)


@pytest.mark.parametrize("dip, valid", [(0.125, False), (0.0, True)], ids=["behind", "equal"])
def test_two_readers_of_one_clock_are_held_to_one_order_at_the_evaluation_s_door(tmp_path, dip, valid):
    """P1: 1.375 where this entry opened the evaluation, 1.250 at its own outer reading right after, 1.375 again
    under the lock: 180 permits and a report."""
    made = Made(tmp_path)
    asked, plain_measures = [], made.measures

    def outer():
        asked.append(1)
        return made.clock.wall() - (dip if len(asked) == 1 else 0.0)

    made.measures = lambda chunk: {**plain_measures(chunk), **({"outer_clock": outer} if chunk == 180 else {})}
    found, trials = made.run(chunk=(4, 180))
    if valid:
        assert found.valid is True and [row[5] for row in trials] == [4, 180]
        return
    assert found.valid is False and found.report is None and trials[0][5] == 4
    assert made.watch[1].calls == [] and made.evaluation.permits == () and [row[5] for row in trials][1:] in ([], [0])
    assert Made(tmp_path).renamed().run()[0].valid is False


# --- review 8153211340 -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("phase, as_meter", [("evaluation", True), ("evaluation", False), ("training", True), ("training", False)],
                         ids=["a clock as the evaluation's meter", "a meter as the evaluation's clock",
                              "a clock as the training's meter", "a meter as the training's clock"])
def test_a_reader_handed_in_as_a_meter_here_and_a_clock_there_registers_nothing(tmp_path, phase, as_meter):
    """P2: the evaluation's `meter` and `outer_meter` set to the training's clock: KeyError('high') before the
    registration. Refused by name."""
    made = Made(tmp_path)
    plain = made.measures

    def measures(chunk):
        given = plain(chunk)
        if (chunk == 180) is (phase == "evaluation"):
            if as_meter:
                given["meter"] = given["outer_meter"] = made.clock.wall
            else:
                given["clock"] = made.clock.meter
        return given

    made.measures = measures
    found, trials = made.run(chunk=(4, 180))
    assert found.reason in ("training:bad_measure", "evaluation:bad_measure")  # the phase whose readers show it first
    nothing_begun(made, found, trials, found.reason)
    assert not first_mark(made.path)
    assert Made(tmp_path).run(chunk=(4, 180))[0].valid is True  # put right, on the same book


# --- review 8153667372 -------------------------------------------------------------------------------------------------


@dataclass
class Reader:
    """A reader that can be called and cannot be hashed."""

    clock: object

    def __call__(self):
        return self.clock.wall()


@pytest.mark.parametrize("how", ["the default clock as a meter", "the default meter as a clock", "a reader that cannot be told"])
def test_a_default_reader_misused_or_one_that_cannot_be_told_registers_nothing(tmp_path, how):
    """P2: the training's clock left out and the evaluation's meters set to the default clock: KeyError('high');
    one reader, a dataclass that cannot be hashed, as the training's clock and the evaluation's meters: TypeError."""
    from training import cash_trial

    made = Made(tmp_path)
    plain = made.measures
    odd = Reader(made.clock)

    def measures(chunk):
        given = plain(chunk)
        if how == "the default clock as a meter":
            if chunk == 4:
                del given["clock"]
            else:
                given["meter"] = given["outer_meter"] = cash_trial._default_clock
        elif how == "the default meter as a clock":
            if chunk == 4:
                del given["meter"], given["outer_meter"]
            else:
                given["clock"] = cash_trial._default_meter
        elif chunk == 4:
            given["clock"] = odd
        else:
            given["meter"] = given["outer_meter"] = odd
        return given

    made.measures = measures
    found, trials = made.run(chunk=(4, 180))
    assert found.reason in ("training:bad_measure", "evaluation:bad_measure")
    nothing_begun(made, found, trials, found.reason)
    assert not first_mark(made.path) and Made(tmp_path).run(chunk=(4, 180))[0].valid is True


# ------------------------------------------------------------------------------------------------- review 8155651642


@pytest.mark.parametrize("which", ["training", "evaluation"])
def test_a_trial_one_of_whose_runs_is_on_record_takes_no_permit_and_not_the_first_start(tmp_path, which):
    """P1: the evaluation's run id is one the records beside the book hold. Four training permits were given, then
    `evaluation:run_on_record`: no report, the one first start used, and the same trial under another run id
    refused `training:trial_exists`."""
    from training.ledger_audit import ON_RECORD, audit

    made = Made(tmp_path)
    taken = ON_RECORD[0].run_id
    made.renamed(*(("run-t", taken) if which == "evaluation" else (taken, "run-e")))
    found, trials = made.run(chunk=(4, 180))
    assert (found.valid, found.reason, found.report, trials) == (False, f"{which}:run_on_record", None, [])
    assert made.watch[0].calls == [] and made.watch[1].calls == []
    book = TrialBook(made.path)
    assert audit(book, ON_RECORD).first_taken is False
    book.close()
    again = Made(tmp_path).renamed("run-t", "run-e")  # free names: the whole trial, four hands and a hundred and eighty
    found, trials = again.run(chunk=(4, 180))
    assert found.valid is True and (trials[0][5], trials[1][5]) == (4, 180)


@pytest.mark.parametrize("name", ["cash:a", "cash:a-evaluation"])
def test_a_trial_name_on_record_stops_both_runs_before_either(tmp_path, name):
    from training.ledger_audit import Earlier

    made = Made(tmp_path)
    record = Earlier("speed", "an earlier day", SHA, name, 5, True)
    found, trials = made.run(chunk=(4, 180), measures={**made.measures(4), "history": [record]})
    if found.reason == "training:trial_on_record" or found.reason == "evaluation:trial_on_record":
        assert (found.valid, found.report, trials) == (False, None, []) and made.watch[0].calls == [] and made.watch[1].calls == []
    else:  # not the name this trial gives its evaluation: nothing in the way
        assert found.valid is True and name != "cash:a"


def test_records_given_for_the_trial_are_read_once_and_after_its_start(tmp_path):
    made = Made(tmp_path)
    read = []

    class Records:
        def __iter__(self):
            read.append(made.clock.own)
            made.clock.own += 0.125
            return iter(())

    found, trials = made.run(chunk=(4, 180), measures={**made.measures(4), "history": Records()})
    (tmp_path / "plain").mkdir()
    rows = Made(tmp_path / "plain").run(chunk=(4, 180))[1]
    assert found.valid is True and len(read) == 1 and trials[0][6] == rows[0][6] + 125


# ------------------------------------------------------------------------------------------------- review 8156346681


def _records(what):
    from training.ledger_audit import ON_RECORD, Earlier

    return {"none": (), "on file": ON_RECORD, "the evaluation's run": (Earlier("cash", "earlier", SHA, "run-e", 5, True),),
            "the share used up": (Earlier("cash", "earlier", SHA, "old", 43_200_000, True),),
            "a use not known whole": (Earlier("cash", "earlier", SHA, "old", 5, False),)}[what]


def not_even_registered(made, found, trials, reason):
    from training.ledger_audit import audit

    assert (found.valid, found.reason, found.report, trials) == (False, reason, None, [])
    assert made.watch[0].calls == [] and made.watch[1].calls == []
    book = TrialBook(made.path)
    assert audit(book, ()).first_taken is False and audit(book, ()).names == ()  # no run, no trial, no first start
    book.close()


@pytest.mark.parametrize("theirs", ["the evaluation's run", "the share used up", "a use not known whole"])
@pytest.mark.parametrize("side", ["the evaluation's, the training's none", "the training's, the evaluation's none"])
def test_records_given_to_both_runs_that_are_not_one_thing_start_nothing(tmp_path, theirs, side):
    """P1: the evaluation's records named its run id, or showed the share used up; the training's were empty and
    took their place: 4 + 180 permits, a report, the first start used."""
    made = Made(tmp_path)
    given = (_records("none"), _records(theirs)) if side.startswith("the evaluation") else (_records(theirs), _records("none"))
    found, trials = made.run(chunk=(4, 180), measures={**made.measures(4), "history": given[0]},
                             evaluating={**made.measures(180), "history": given[1]})
    not_even_registered(made, found, trials, "evaluation:history_differs")


@pytest.mark.parametrize("theirs, reason", [("the evaluation's run", "evaluation:run_on_record"),
                                            ("the share used up", "training:share_exhausted"),
                                            ("a use not known whole", "training:balance_unknown")])
@pytest.mark.parametrize("side", ["measures", "evaluating", "both"])
def test_one_set_of_records_from_either_side_or_the_same_from_both_is_held_to_before_anything(tmp_path, theirs, reason, side):
    made = Made(tmp_path)
    records = _records(theirs)
    more = {"measures": {**made.measures(4), **({"history": records} if side != "evaluating" else {})},
            "evaluating": {**made.measures(180), **({"history": records} if side != "measures" else {})}}
    found, trials = made.run(chunk=(4, 180), **more)
    not_even_registered(made, found, trials, reason)


@pytest.mark.parametrize("side", ["measures", "evaluating", "both", "neither"])
def test_records_that_stand_in_nobody_s_way_from_any_side_are_the_whole_trial(tmp_path, side):
    made = Made(tmp_path)
    records = _records("none")
    more = {"measures": {**made.measures(4), **({"history": records} if side in ("measures", "both") else {})},
            "evaluating": {**made.measures(180), **({"history": records} if side in ("evaluating", "both") else {})}}
    found, trials = made.run(chunk=(4, 180), **more)
    assert found.valid is True and (trials[0][5], trials[1][5]) == (4, 180)


# ------------------------------------------------------------------------------------------------- review 8157444699


@pytest.mark.parametrize("training, evaluation", [("run-t", "cash:a"), ("cash:a-evaluation", "run-e"), ("run-t", "run-t"),
                                                  ("cash:a", "run-e"), ("run-t", "cash:a-evaluation")])
def test_names_of_the_two_runs_that_are_each_other_s_start_nothing_and_put_right_the_same_book_serves(tmp_path, training, evaluation):
    """P1: the evaluation's run id was the name the training's trial is registered under (and the other way
    round): the training ran - 4 permits, a trial, the first start taken - and only then was the evaluation refused."""
    from training.ledger_audit import audit

    made = Made(tmp_path).renamed(training, evaluation)
    found, trials = made.run(chunk=(4, 180))
    reason = "evaluation:bad_plan" if training == evaluation else "evaluation:names_cross"  # one run id for both was refused before
    assert (found.valid, found.reason, found.report, trials) == (False, reason, None, [])
    assert made.watch[0].calls == [] and made.watch[1].calls == []
    book = TrialBook(made.path)
    assert audit(book, ()).first_taken is False and audit(book, ()).names == ()
    book.close()
    again = Made(tmp_path)  # the same book, the names put right
    found, trials = again.run(chunk=(4, 180))
    assert found.valid is True and (trials[0][5], trials[1][5]) == (4, 180)


# ------------------------------------------------------------------------------------------------- review 8158505423


def other_readers(made, first=None, wall=None):
    """The evaluation's readers: other callables on the same counts. `first`, `wall`: what the first reading of
    the meter, of the wall clock, is less by than it should be - once; the next is right again."""
    state = {"meter": 0, "wall": 0}

    def meter():
        state["meter"] += 1
        own, kids = made.clock.meter()
        return (own - first[0], kids - first[1]) if first and state["meter"] == 1 else (own, kids)

    def clock():
        state["wall"] += 1
        return made.clock.wall() - (wall if wall and state["wall"] == 1 else 0)

    given = made.measures(180)
    if first is not None:
        given["meter"] = given["outer_meter"] = meter
    if wall is not None:
        given["clock"] = clock
    return given


@pytest.mark.parametrize("fault", [{"first": (0.125, 0.0)}, {"first": (0.0, 0.125)}, {"wall": 0.125}])
def test_a_count_that_steps_back_between_the_runs_under_another_callable_and_comes_up_again_is_a_step_back(tmp_path, fault):
    """P1: the evaluation read the same counts through callables of its own; its first reading was 0.125 less than the
    training's last, the second right again. 4 + 180 permits, valid, scored, nothing noted in the book."""
    from training.ledger_audit import audit

    made = Made(tmp_path)
    found, trials = made.run(chunk=(4, 180), evaluating=other_readers(made, **fault))
    assert found.valid is False and found.report is None and found.reason.split(":")[0] in ("freeze", "evaluation")
    assert made.watch[0].calls != [] and made.watch[1].calls == [] and trials[0][5] == 4 and (len(trials) == 1 or trials[1][5] == 0)
    book = TrialBook(made.path)
    seen = audit(book, ())
    assert seen.first_taken is True and seen.used_ms["cash"] >= 250  # the four hands and their known cost stay booked
    book.close()
    again, _ = Made(tmp_path).renamed().run(chunk=(4, 180))
    assert again.valid is False and again.report is None  # the first start is not to be had again


@pytest.mark.parametrize("fault", [{"first": (0.0, 0.0)}, {"wall": 0.0}, {"first": (0.0, 0.0), "wall": 0.0}])
def test_other_callables_on_the_same_counts_that_show_as_much_and_then_more_are_a_trial(tmp_path, fault):
    """The same as the training's last at first, and going up from there as the evaluation's calls are made."""
    made = Made(tmp_path)
    found, trials = made.run(chunk=(4, 180), evaluating=other_readers(made, **fault))
    assert found.valid is True and (trials[0][5], trials[1][5]) == (4, 180)


# --------------------------------------------------------------------------------- CASH-06C (plan 8174207159, item 3)
#
# Reviews 8175502618, 8175893470, 8176299883, 8177017745, 8177432439. All on a fixture's records, by the entry for
# fixtures; nothing here is the project's balance.


def cash_used(ms):
    from training.ledger_audit import Earlier

    return (Earlier("cash", "earlier", SHA, "old", ms, True),)


class Turnable(Watch):
    """A supervisor whose system a test can make another run's, and that tells a test when a call of it came back."""

    under, back = None, None

    @property
    def system(self):
        return SimpleNamespace(run_id=self.under or self.run_id)

    def call(self, step, args, cpu_left, wall_left):
        said = super().call(step, args, cpu_left, wall_left)
        if self.back is not None:
            self.back()
        return said


def counted(made, chunk, history, at=None, then=None):
    """Measures whose every reading of the meter is counted; at the `at`-th, `then()` is done first."""
    read = []

    def meter():
        read.append(1)
        if len(read) == at:
            then()
        return made.clock.meter()

    both = {"meter": meter, "outer_meter": meter, "clock": made.clock.wall, "cores": lambda: 1}
    return read, {"measures": {**both, "chunk": chunk[0], "history": history}, "evaluating": {**both, "chunk": chunk[1], "history": history}}


def test_with_41340000_ms_used_the_trial_goes_and_with_one_more_it_does_not_begin(tmp_path):
    """The cash share is 43200000 ms; the two runs' limits 1800 s and 60 s. With 41340000 used both fit, to the
    millisecond: the trial goes by the stand-in path - four hands of training, hand-8 and hand-28 at +3160 for the
    parent and +14613 for the trial, the trial kept, 180 hands of evaluation, a report that is no verdict. With
    41340001 used: nothing registered, the first start not taken."""
    made = Made(tmp_path / "fits" if (tmp_path / "fits").mkdir() is None else tmp_path)
    history = cash_used(41_340_000)
    found, trials = made.run(chunk=(4, 180), measures={**made.measures(4), "history": history},
                             evaluating={**made.measures(180), "history": history})
    assert found.valid is True and found.made_up is True and found.kept is True
    assert [(row[0], row[5]) for row in trials] == [("cash:a", 4), ("cash:a-evaluation", 180)]
    assert found.report["scored"] is True and found.report["verdict"] == "insufficient_evidence"
    assert '"parent_net": 3160' in found.update_text.replace('":', '": ').replace("  ", " ") or "3160" in found.update_text
    assert "14613" in found.update_text
    (tmp_path / "short").mkdir()
    short = Made(tmp_path / "short")
    history = cash_used(41_340_001)
    found, trials = short.run(chunk=(4, 180), measures={**short.measures(4), "history": history},
                              evaluating={**short.measures(180), "history": history})
    assert found.made_up is True and found.reason.endswith(("share_exhausted", "share_short", "share_short_for_both")), found.reason
    not_even_registered(short, found, trials, found.reason)


def changed(made, what):
    """The trial's training or evaluation made with one thing other than its list says - and the runs made to match."""
    live = lambda run_id, trial_id: run_in_progress(made.path, run_id, trial_id)

    def feed(plan, **change):
        return SimpleNamespace(**{**vars(plan), **change})

    scenarios, plans_ = list(made.scenarios), list(made.plans)
    if what == "the rake's cap":
        scenarios = [replace(one, rules=replace(one.rules, cap=1)) for one in scenarios]
    elif what == "the button":
        scenarios = [replace(scenarios[0], button=4), *scenarios[1:]]
    elif what == "a session":
        scenarios = [replace(scenarios[0], plan=feed(scenarios[0].plan, session_id="S-changed")), *scenarios[1:]]
    elif what == "a seat's account":
        seats = (scenarios[0].plan.seats[0], (1, "another"), *scenarios[0].plan.seats[2:])
        scenarios = [replace(scenarios[0], plan=feed(scenarios[0].plan, seats=seats)), *scenarios[1:]]
    elif what == "where it starts":
        scenarios = [replace(scenarios[0], plan=feed(scenarios[0].plan, first_hand_seq=3)), *scenarios[1:]]
    elif what == "an evaluation session":
        plans_ = [feed(plans_[0], session_id="S-changed"), *plans_[1:]]
    made.scenarios, made.plans = scenarios, plans_
    made.training = ScenarioRun(ROOT, scenarios, Roles(made.train_seeds, made.deals, (TRAINER.id,), LINED), made.manifest["groups"],
                                [(None, None)] * len(scenarios), None, run_id="run-t", trial_id="cash:a", live=live, evaluation_hands=2)
    made.evaluations = {end: EvaluationRun(*made.locked[end], RULES, made.plans, Roles(made.deals, made.train_seeds, LINED, (TRAINER.id,)),
                                           [(None, None)] * 90, None, run_id="run-e", trial_id="cash:a-evaluation", live=live)
                        for end in ("trial", "parent")}
    made.evaluation = made.evaluations["trial"]
    return made


@pytest.mark.parametrize("what, phase", [("the rake's cap", "training"), ("the button", "training"), ("a session", "training"),
                                         ("a seat's account", "training"), ("where it starts", "training"),
                                         ("an evaluation session", "evaluation")])
def test_a_run_made_with_one_thing_other_than_its_list_says_is_not_registered(tmp_path, what, phase):
    """P1 (review 8175502618): the list taken, then the four training tables' rake capped at 1 instead of 600 and the
    run made to match - the plan's inputs named nothing of the rules: valid, at +3449 / +15224 instead of +3160 /
    +14613. Or the first feed plan's session another. The whole rules, the button and every field of a feed plan -
    session, accounts seat by seat, where it starts - are named, for the training and for both evaluations."""
    made = Made(tmp_path)
    _, old = made.listed()
    plan, evaluation_plan = made.plan, made.evaluation_plan
    changed(made, what)
    history = cash_used(41_340_000)
    found, trials = made.run(chunk=(4, 180), listed=old, evaluation_plan=evaluation_plan,
                             measures={**made.measures(4), "history": history}, evaluating={**made.measures(180), "history": history})
    assert made.plan == plan  # the plans as listed: what changed is what the runs are given
    # a button or a start the run itself is not made with is refused as that, before its inputs are named
    assert found.reason == f"{phase}:inputs_differ" or (what in ("the button", "where it starts") and found.reason.startswith("training:"))
    not_even_registered(made, found, trials, found.reason)


@pytest.mark.parametrize("then", ["put right when the records are read", "put right at the first reading", "three lines, then two",
                                  "one line, then two"])
def test_a_list_that_was_wrong_when_handed_in_is_wrong(tmp_path, then):
    """P1 (review 8175893470): two lines handed in, the second of another whole version than its plan; as the records
    were read to their end - or the meter first read - the caller put the right line in its place: valid, 4 + 180
    permits. The lines are fixed, as copies, before anything is read: what was handed in is what is judged."""
    made = Made(tmp_path)
    _, right = made.listed()
    wrong = replace(right[1], version="2" * 40)
    lines = {"three lines, then two": [right[0], wrong, right[1]], "one line, then two": [right[0]]}.get(then, [right[0], wrong])

    def mend():
        if then == "three lines, then two":
            del lines[1]
        elif then == "one line, then two":
            lines.append(right[1])
        else:
            lines[1] = right[1]

    class Records:
        def __iter__(self):
            yield from cash_used(41_340_000)
            if then != "put right at the first reading":
                mend()

    _, more = counted(made, (4, 180), Records(), at=1 if then == "put right at the first reading" else None, then=mend)
    found, trials = made.run(chunk=(4, 180), listed=lines, **more)
    assert list(lines) == list(right)  # the caller's list was put right - after it was handed in
    not_even_registered(made, found, trials, "evaluation:version:differs" if then.startswith("put right") else "training:not_listed")


@pytest.mark.parametrize("then", ["another version for the second", "one taken away", "one more", "none in its place"])
def test_a_list_that_was_right_when_handed_in_stays_right(tmp_path, then):
    """... and the other way round: a right list changed by its caller as the records are read changes nothing."""
    made = Made(tmp_path)
    _, right = made.listed()
    lines = list(right)

    class Records:
        def __iter__(self):
            yield from cash_used(41_340_000)
            if then == "another version for the second":
                lines[1] = replace(lines[1], version="2" * 40)
            elif then == "one taken away":
                del lines[1]
            elif then == "one more":
                lines.append(lines[1])
            else:
                lines[1] = None

    records = Records()
    found, trials = made.run(chunk=(4, 180), listed=lines, measures={**made.measures(4), "history": records},
                             evaluating={**made.measures(180), "history": records})
    assert list(lines) != list(right) and found.valid is True and [row[5] for row in trials] == [4, 180]


def test_the_readings_of_a_whole_trial_are_counted(tmp_path):
    made = Made(tmp_path, watch=Turnable)
    read, more = counted(made, (4, 180), cash_used(41_340_000))
    found, _ = made.run(chunk=(4, 180), **more)
    assert found.valid is True and len(read) == READINGS, len(read)


# The readings of the meter a whole trial of chunks (4, 180) takes. The cases below change at the last, which is taken when all
# has been looked at after the last charge (review of f0d9629), and at the one before it, by which that is charged.
READINGS = 208
LAST = {"as it is charged last": READINGS - 1, "at the last reading": READINGS}


@pytest.mark.parametrize("item", ["system", "version", "task"])
@pytest.mark.parametrize("when", ["before anything", "as the training's call comes back", *LAST])
def test_the_evaluation_s_supervisor_made_another_s_is_not_evaluated_under(tmp_path, item, when):
    """P1 (reviews 8175502618, 8176299883): the evaluation's supervisor given a system of `run-x` - or another whole
    version, or task - at the first reading: nothing registered. As the training's first call comes back: the
    training's four hands stay, the evaluation is not registered and gets no permit - 180 were given to `run-x`.
    At the last reading, after all of it: what was used stays, and there is no valid trial."""
    made = Made(tmp_path, watch=Turnable)

    def turn():
        if item == "system":
            made.watch[1].under = "run-x"
        else:
            setattr(made.watch[1], item, "2" * 40 if item == "version" else "another task")
        assert getattr(made.watch[1], "under" if item == "system" else item) != {"version": SHA, "task": TASK}.get(item)

    at = {"before anything": 1, **LAST}.get(when)
    if when == "as the training's call comes back":
        made.watch[0].back = turn
    read, more = counted(made, (4, 180), cash_used(41_340_000), at=at, then=turn)
    found, trials = made.run(chunk=(4, 180), **more)
    where = {"system": "run_id:system_of_another_run", "version": "version:supervisor_of_another_version",
             "task": "task:supervisor_of_another_task"}[item]
    early = {"version": "evaluation:version:differs", "task": "evaluation:task:differs"}.get(item, f"evaluation:{where}")
    if when == "before anything":
        not_even_registered(made, found, trials, found.reason)
        assert found.reason in (f"evaluation:{where}", early, "evaluation:version_mismatch")  # the entry's own word for either
    elif when == "as the training's call comes back":
        assert (found.valid, found.reason, found.report) == (False, f"evaluation:{where}", None)
        assert [(row[0], row[5]) for row in trials] == [("cash:a", 4)] and made.watch[1].calls == []
    else:
        assert len(read) == LAST[when] and (found.valid, found.reason, found.report) == (False, f"evaluation:{where}", None)
        assert [(row[0], row[5]) for row in trials] == [("cash:a", 4), ("cash:a-evaluation", 180)]  # used, and kept


@pytest.mark.parametrize("when", ["as the training's call comes back", *LAST])
def test_a_book_moved_away_during_the_trial_is_not_reported_on(tmp_path, when):
    """P1 (review 8177017745), for the trial: the book moved away and an empty one put at its path. What was used
    stays in the book that was moved; nothing is registered in the other, and there is no valid trial."""
    import os

    made = Made(tmp_path, watch=Turnable)
    spare = str(tmp_path / "spare.db")
    TrialBook(spare).close()

    def swap():
        os.rename(made.path, made.path + ".moved")
        os.rename(spare, made.path)

    if when == "as the training's call comes back":
        made.watch[0].back = swap
    _, more = counted(made, (4, 180), cash_used(41_340_000), at=LAST.get(when), then=swap)
    found, _ = made.run(chunk=(4, 180), **more)
    # At the last charge and the last reading a record of it is in the book that is moved, and cannot be taken out there (reviews
    # 8282097902, 8285079439): that is what is said then, and it stays.
    last = when in ("as it is charged last", "at the last reading")
    assert found.valid is False and found.report is None and (found.reason in ("training:line_lost", "training:account_differs") if last else "book" in found.reason), found.reason
    moved, empty = TrialBook(made.path + ".moved"), TrialBook(made.path)
    try:
        assert not last or [json.loads(one)[:2] for one in moved.unconfirmed()] == [["charge_open", made.evaluation_plan.run_id]]
        assert empty.trials() == [] and [row[0] for row in moved.trials()][:1] == ["cash:a"]
        assert made.watch[1].calls == [] or when in LAST
    finally:
        moved.close()
        empty.close()


@pytest.mark.parametrize("trial, reason, at", [(trial, reason, at) for at in (1, 2) for trial, reason in
                                               (("cash:prev", ("share_short", "share_short_for_both")),
                                                ("cash:a-evaluation", ("trial_exists", "trial_on_record")))])
def test_what_another_books_before_the_training_is_registered_stops_both(tmp_path, trial, reason, at):
    """P1 (review 8175502618): exactly both limits left - 1860000 ms. At a reading before the training's registration
    takes the book's lock - the two this entry takes there - another connection books 1 ms of the cash share, or takes the evaluation's trial name. Whether the
    look at both runs or the training's own registration finds it: nothing of this trial is registered, no hand is
    given leave for, and the first start is not taken."""
    from training.ledger_audit import audit

    from .test_t0_entry import earlier as booked

    made = Made(tmp_path)

    def another():
        other = TrialBook(made.path)
        try:
            booked(other, trial, 1)
        finally:
            other.close()

    read, more = counted(made, (4, 180), cash_used(41_340_000), at=at, then=another)
    found, trials = made.run(chunk=(4, 180), **more)
    assert len(read) >= at and found.valid is False and found.report is None and found.reason.endswith(reason), found.reason
    assert [row[0] for row in trials] == [trial] and made.watch[0].calls == [] and made.watch[1].calls == []
    book = TrialBook(made.path)
    try:
        seen = audit(book, cash_used(41_340_000))
        assert seen.first_taken is False and set(seen.names) - {"old"} == {"old-" + trial, trial}  # the other's run and trial alone
    finally:
        book.close()
