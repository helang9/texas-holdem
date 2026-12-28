"""CASH-03D: the first small trial through its one entry - made-up clock, stand-in supervisors, temporary books.

Issue #1, plan 8142605557; review 8144974326 (P2). Nothing here starts a
process or measures a speed. The training's opponents are a snapshot of
their own, in none of the evaluation's lineups; the settling is the stand-in
of test_cash_scenarios.py. The figures are these fixed hands' arithmetic.
"""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from agents.seat_policy import PRESSURE, snapshot
from training import cash_flow
from training.cash_scenarios import Scenario, ScenarioRun, scenario_sources
from training.cash_trial import UNMETERED, first_trial
from training.evaluation_report import LINEUPS
from training.evaluation_run import EvaluationRun, tables
from training.t0_entry import Plan, run_in_progress
from training.trial_guard import Budget, Roles, Supervised, TrialBook

from .test_cash_scenarios import FUNDING, SHA, check, settle
from .test_evaluation_run import manifest as base_manifest
from .test_evaluation_run import plans
from .test_referee_record import RULES

pytestmark = pytest.mark.usefixtures("stand_in_books")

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
        self.own = 1.0

    def meter(self):
        return self.own, 0.0


class Watch:
    """A supervisor that calls the step here; each call costs `cost` seconds of the one process's meter."""

    def __init__(self, clock, run_id, cost=0.25):
        self.task, self.version, self.run_id = TASK, SHA, run_id
        self.clock, self.cost, self.calls = clock, cost, []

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
        self.calls.append(value)
        return Supervised("returned", value, True, 0)


class Made:
    """Everything one trial is made of, as its caller fixed it."""

    def __init__(self, tmp_path, labels=BETTER, candidate=TRIAL, name="t0.db", beside=TRAINER, lined=LINED, **change):
        self.path = str(tmp_path / name)
        self.clock = Clock()
        self.plan = Plan("cash", TASK, SHA, "run-t", self.path, enabled=True, first=True)
        self.evaluation_plan = Plan("cash", TASK, SHA, "run-e", self.path, enabled=True)
        self.scenarios = scenarios_of(labels, beside=beside)
        self.manifest, self.snapshots = locked(candidate)
        self.locked = {"trial": (self.manifest, self.snapshots), "parent": locked(PRESSURE)}
        self.plans = plans()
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
        self.watch = Watch(self.clock, "run-t"), Watch(self.clock, "run-e")
        self.change = change

    def renamed(self, training="run-t2", evaluation="run-e2"):
        """The same trial under other run ids: plans, runs and supervisors alike."""
        self.plan, self.evaluation_plan = replace(self.plan, run_id=training), replace(self.evaluation_plan, run_id=evaluation)
        self.training._run_id = self.watch[0].run_id = training
        self.watch[1].run_id = evaluation
        for one in self.evaluations.values():
            one._run_id = evaluation
        return self

    def wanted(self):
        return {end: {"manifest": self.locked[end][0], "snapshots": self.locked[end][1], "rules": RULES, "plans": self.plans}
                for end in ("trial", "parent")}

    def measures(self, chunk):
        return {"meter": self.clock.meter, "outer_meter": self.clock.meter, "clock": lambda: self.clock.own, "cores": lambda: 1,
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
        try:
            with patch.object(cash_flow, "settle_run", settle), patch.object(cash_flow, "check_session", check):
                found = first_trial(self.plan, book, "a", **asked)
            return found, book.trials()
        finally:
            book.close()


@pytest.fixture(scope="module")
def whole(tmp_path_factory):
    made = Made(tmp_path_factory.mktemp("trial"))
    return made, *made.run()


def test_the_whole_trial_is_two_runs_in_one_book_and_a_report_of_what_was_really_played(whole):
    made, found, trials = whole
    assert found.valid is True and found.reason is None and found.candidate == TRIAL.id and found.unmetered == UNMETERED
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
    assert (found.valid, found.reason) == (False, "training:opponents_shared") and found.training.outcome.status == "refused"
    assert trials == [] and made.training.permits == () and made.evaluation.permits == () and found.report is None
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


def slowed(made, monkeypatch, seconds):
    from training import cash_trial

    real = cash_trial.paired_update

    def update(*args):
        made.clock.own += seconds  # the update takes this long by the process's meter
        return real(*args)

    monkeypatch.setattr(cash_trial, "paired_update", update)


def test_what_the_update_and_the_freeze_cost_is_in_the_evaluation_s_account(tmp_path, monkeypatch, whole):
    made = Made(tmp_path)
    slowed(made, monkeypatch, 2.0)
    found, trials = made.run()
    plain = whole[2]
    assert found.valid is True and trials[1][6] == plain[1][6] + 2000  # to the millisecond of the made-up meter
    assert abs(trials[0][6] - plain[0][6]) < 1000  # the training's own: unchanged but for the real cost of the first questions
    assert found.report == whole[1].report


def test_an_update_that_takes_more_than_the_evaluation_may_use_leaves_no_report(tmp_path, monkeypatch):
    made = Made(tmp_path)
    slowed(made, monkeypatch, 2000.0)
    found, trials = made.run()
    assert (found.valid, found.reason, found.report) == (False, "evaluation:cpu_overrun", None)
    assert found.candidate == TRIAL.id and found.update_text is not None  # what was gathered is kept
    assert trials[1][:3] == ("cash:a-evaluation", "failed", "cpu_overrun") and trials[1][5] == 0 and made.evaluation.permits == ()
    assert made.training.permits == (1, 2, 3, 4) and trials[0][5] == 4  # the permits used stay used


def test_a_meter_that_went_back_between_the_runs_starts_no_evaluation_and_nothing_after_it(tmp_path, monkeypatch):
    made = Made(tmp_path)
    slowed(made, monkeypatch, -5.0)
    found, trials = made.run()
    assert (found.valid, found.report) == (False, None) and found.reason.startswith("evaluation:")
    assert found.evaluation.outcome.status == "refused" and made.evaluation.permits == () and [row[0] for row in trials] == ["cash:a"]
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
    try:
        with patch.object(cash_flow, "settle_run", failing), patch.object(cash_flow, "check_session", check):
            found = first_trial(made.plan, book, "a", training=made.training, expected={
                "root": ROOT, "groups": made.manifest["groups"], "scenarios": made.scenarios, "evaluation_hands": 2},
                parent=PRESSURE, parameter="open_bps", value=5000, evaluation_plan=made.evaluation_plan, evaluation=made.evaluations,
                evaluation_expected=made.wanted(),
                evaluation_budget=Budget(60, 180), training_supervisor=made.watch[0], evaluation_supervisor=made.watch[1],
                measures=made.measures(1), evaluating=made.measures(7))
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
        watch.calls.append(value)
        return Supervised("returned", value, True, 500)

    watch.call = call
    made.clock.meter = lambda: (made.clock.own, kids[0])
    found, trials = made.run(chunk=(4, 180))
    # 700 of the made-up meter - and, on top, what this process really spent on the questions before the start,
    # which the entry charges to the training (a few milliseconds here; not a measurement of anything).
    assert 700 <= found.training.outcome.cpu_ms == trials[0][6] < 1700 and found.training.outcome.hands == 4
    before = found.training.outcome.cpu_ms - 700
    plain = Made(tmp_path, name="plain.db").run()[0]
    assert abs(plain.training.outcome.cpu_ms - 250 - before) < 1000  # the same questions, the same order of cost
