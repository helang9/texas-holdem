"""CASH-03D: the one entry of the first small trial - played, updated, frozen, evaluated and reported in one book.

Issue #1, plan 8142605557. NOT RELEASED: this module is exercised with a
made-up clock, a stand-in supervisor and temporary books only. No process is
started by it, nothing is timed, and no training or match has been run.

`first_trial_drill.drill` rehearsed the order of the stages on records it was
handed, with a step that deals nothing. Here the same order is kept and the
records are the runs' own:

  0 before     every static question, of both halves, before the first start
               is taken: the plans (a first cash run, and a second cash run
               of the same task, version and dependencies in the same book),
               the two runs unopened and of those plans, the measures, the
               budgets (1800 processor-seconds or 1000 training hands - one
               permit a hand - whichever comes first), the manifest and its
               tables, the snapshots of both evaluations (the incumbent is
               the parent; the candidate the parent with the one value
               changed, or the parent itself), and the two
               partitions held apart both ways: each run's roles name the
               other's seeds and the opponents that really sit at the
               other's tables, and the training derives its own picture of
               the other partitions from the very root, groups and hands the
               manifest has. Neither run id nor trial name may be taken.
  1 training   `ScenarioRun.run`: all its scenarios under ONE registration,
               the first start. The evaluation's run id and trial name are
               looked at again in the transaction that registers it.
  2 snapshot   `paired_update` on the run's own verified evidence.
  3 freeze     the update is read back from its own canonical text
               (`load_update`) and the snapshot it leaves is loaded from
               that: the trial version when it was strictly better, the
               parent on a tie or a loss (review 8145483454). Two
               evaluations were locked beforehand, one for each outcome -
               the same design, the candidate the trial version in one and
               the parent in the other; the one whose candidate is the
               snapshot loaded is run, the other is never opened.
  4 evaluation `EvaluationRun.run`: a second run in the same book, cash too,
               booked apart.
  5 report     `evaluated` on the run's own verified records - and the
               training's evidence asked for once more, now that the
               evaluation has taken its account over: a training whose
               account does not stand after the hand-over gives no report.

Neither run's step is taken out of it: each goes through its own `run`, and
that through `t0_entry.run_t0`. Nothing is opened a second time for a
scenario.

What is metered. The entry's own first readings of this process are taken
before anything handed in is touched and given to the first run as its outer
start, as in the rehearsal: the questions of stage 0 are the training's
cost. The evaluation, a run of the same kind, measures from the reading the
training left: whatever is spent between the two - update, freeze - is the
evaluation's cost, inside its trial's budget, and an update that takes more
than that budget is an evaluation that went over before its first hand. A
meter that shows less than the training left starts no evaluation and
closes the book. What is spent after the evaluation's last reading
- its records, the report, the closing of files - is in no account until
the next entry takes the book over; this module cannot close that, and says
so: `Trial.unmetered` names it.

A stage that is refused, fails, is cut short, goes over or lacks its record
stops the trial there: `valid` is False, `reason` is "<stage>:<code>", what
was gathered up to then is kept - the permits used stay used in the book -
and there is no report. Starting again is the book's to refuse: the first
trial's mark, the run ids and whatever is left unsettled are all in it.
"""

from dataclasses import dataclass, replace

from agents.seat_policy import Snapshot

from .candidate_update import Refused, load_update
from .cash_flow import FlowError
from .cash_scenarios import ScenarioRun
from .cash_sources import BadSource
from .evaluation_run import EvaluationRun, evaluated, tables
from .first_trial_drill import (
    _MEASURES,
    FIRST_BUDGET,
    _booked,
    _first,
    _handed,
    _whole,
    wall_clock,
)
from .hand_evidence import BadEvidence
from .paired_update import paired_update
from .t0_entry import Plan, Record, precheck, taken
from .trial_guard import STOPPED, Budget, Roles, process_meter

UNMETERED = "after_the_evaluation_s_last_reading"  # its records and the report: charged when the next entry takes over


@dataclass(frozen=True)
class Trial:
    valid: bool
    reason: str | None  # "<stage>:<code>" of the stage that stopped it
    training: Record | None = None
    update_text: str | None = None
    candidate: str | None = None  # the id of the frozen snapshot that was evaluated
    kept: bool | None = None  # whether that is the trial version (strictly better) or the parent (a tie or a loss)
    evaluation: Record | None = None
    report: dict | None = None
    unmetered: str = UNMETERED


def _measures(given, phase):
    given = {} if given is None else given
    if not isinstance(given, dict) or any(type(key) is not str or key not in _MEASURES for key in given):
        return None, f"{phase}:bad_measure"
    if any(key in given and not callable(given[key]) for key in ("meter", "clock", "cores", "outer_clock")):
        return None, f"{phase}:bad_measure"
    if "chunk" in given and (type(given["chunk"]) is not int or given["chunk"] < 1):
        return None, f"{phase}:bad_chunk"
    if ("meter" in given) != ("outer_meter" in given) or ("outer_meter" in given and not callable(given["outer_meter"])):
        return None, f"{phase}:outer_start_missing"
    return dict(given), None


def _unopened(run, kind, plan, name):
    return type(run) is kind and run.state == "open" and run.permits == () and run._entry is None \
        and (run._run_id, run._trial_id) == (plan.run_id, f"{plan.kind}:{name}")


ENDS = ("trial", "parent")  # what an update may leave: the trial version, or the parent


def first_trial(plan, book, name, *, training, expected, parent, parameter, value, evaluation_plan, evaluation,
                evaluation_expected, evaluation_budget, training_supervisor=None, evaluation_supervisor=None,
                measures=None, evaluating=None) -> Trial:
    """The first small trial, whole. `expected` is the training's plan as its caller fixed it - {"root", "groups",
    "scenarios"} and "evaluation_hands". `evaluation` is {"trial": an EvaluationRun, "parent": another} and
    `evaluation_expected` {"trial": ..., "parent": ...}, each the plan of its run - {"manifest", "snapshots",
    "rules", "plans"}: one design, locked twice, for the two snapshots the update may leave. The entry plans, run
    ids and trial names are put to them here."""
    received = _first(process_meter), _first(wall_clock)  # this process's own, before anything handed in is touched
    measures, code = _measures(measures, "training")
    if code:
        return Trial(False, code)
    evaluating, code = _measures(evaluating, "evaluation")
    if code:
        return Trial(False, code)
    if type(plan) is not Plan or plan.first is not True or plan.kind != "cash":
        return Trial(False, "training:not_first_cash")
    if type(evaluation_plan) is not Plan or evaluation_plan.first is not False or evaluation_plan.kind != "cash" \
            or evaluation_plan.run_id == plan.run_id or evaluation_plan.book_path != plan.book_path:
        return Trial(False, "evaluation:bad_plan")
    if (evaluation_plan.task, evaluation_plan.version, evaluation_plan.depends_on) != (plan.task, plan.version, plan.depends_on):
        return Trial(False, "evaluation:another_version")
    if type(name) is not str:
        return Trial(False, "training:bad_name")
    later = name + "-evaluation"
    if not _unopened(training, ScenarioRun, plan, name):
        return Trial(False, "training:not_this_run")
    if type(evaluation) is not dict or tuple(evaluation) != ENDS or evaluation["trial"] is evaluation["parent"] \
            or not all(_unopened(evaluation[end], EvaluationRun, evaluation_plan, later) for end in ENDS):
        return Trial(False, "evaluation:not_this_run")
    try:
        scenarios = list(expected["scenarios"])
        ours = {**{key: expected[key] for key in ("root", "groups", "scenarios")}, "evaluation_hands": expected["evaluation_hands"],
                "entry": plan, "run_id": plan.run_id, "trial_id": f"cash:{name}"}
        if type(evaluation_expected) is not dict or tuple(evaluation_expected) != ENDS:
            raise TypeError("evaluation_expected")
        both = {end: {**{key: evaluation_expected[end][key] for key in ("manifest", "snapshots", "rules", "plans")},
                      "entry": evaluation_plan, "run_id": evaluation_plan.run_id, "trial_id": f"cash:{later}"} for end in ENDS}
        lays = {end: tables(both[end]["manifest"], both[end]["snapshots"], both[end]["rules"], both[end]["plans"]) for end in ENDS}
        manifest, laid = both["trial"]["manifest"], lays["trial"]
        played = sum(len(one["seeds"]) for one in laid)
        deals = tuple(dict.fromkeys(seed for one in laid for seed in one["seeds"]))
        if type(parent) is not Snapshot:
            raise TypeError("parent")
        tried = parent.changed(parameter, value)
        leaves = {"trial": tried, "parent": parent}
        seated = {seat.id for one in laid for number, seat in enumerate(one["lineup"]) if number != one["hero"]}
        beside = {seat.id for one in scenarios for number, seat in enumerate(one.lineup) if number != one.hero}
        # One design, locked twice: the two plans differ in the candidate and in nothing else.
        one_design = all({**both["parent"]["manifest"], "snapshots": None} == {**manifest, "snapshots": None}
                         and both[end]["rules"] == both["trial"]["rules"] and list(both[end]["plans"]) == list(both["trial"]["plans"])
                         and evaluation[end]._roles == evaluation["trial"]._roles and type(evaluation[end]._roles) is Roles
                         for end in ENDS)
        frozen_before = all(both[end]["snapshots"]["incumbent"] == parent and both[end]["snapshots"]["candidate"] == leaves[end]
                            and both[end]["snapshots"]["initial"] == both["trial"]["snapshots"]["initial"] for end in ENDS)
    except Exception:  # noqa: BLE001 - whatever is wrong with what was handed in, nothing is begun on it
        return Trial(False, "freeze:bad_input")
    wanted = len(scenarios)
    if not 0 < wanted <= FIRST_BUDGET.hands:
        return Trial(False, "training:bad_schedule")
    if not frozen_before or tried == parent:
        return Trial(False, "freeze:not_the_frozen_snapshot")  # known beforehand: what would be evaluated is not this trial's
    if not one_design:
        return Trial(False, "freeze:another_design")
    mine, other = training._roles, evaluation["trial"]._roles
    if type(mine) is not Roles or type(other) is not Roles or tuple(other.train_seeds) != deals \
            or tuple(mine.eval_seeds) != deals or tuple(other.eval_seeds) != tuple(mine.train_seeds) \
            or set(mine.eval_opponents) != set(other.train_opponents) or set(other.eval_opponents) != set(mine.train_opponents) \
            or set(mine.train_opponents) != beside or set(other.train_opponents) != seated:
        # Each run names the other's seeds and opponents, and no others - and the opponents by who really sits at
        # the tables (review 8144974326): a name put in an identity's place would hide a shared opponent from the guard.
        return Trial(False, "freeze:partitions_not_apart")
    if (ours["root"], ours["evaluation_hands"]) != (manifest["root"], manifest["planned_hands"]) or ours["groups"] != manifest["groups"]:
        return Trial(False, "freeze:another_design")  # the training keeps clear of this evaluation's sources, not of another's
    if type(evaluation_budget) is not Budget or evaluation_budget.cores != 1 \
            or any(type(x) is not int or x < 1 for x in (evaluation_budget.cpu_seconds, evaluation_budget.hands)):
        return Trial(False, "evaluation:bad_budget")
    if evaluation_budget.hands < played:
        return Trial(False, "evaluation:budget_short")
    budgets = Budget(FIRST_BUDGET.cpu_seconds, wanted), Budget(evaluation_budget.cpu_seconds, played)
    if code := precheck(plan, book, name, budgets[0], training_supervisor):
        return Trial(False, f"training:{code}")
    for budget in (evaluation_budget, budgets[1]):
        if code := precheck(evaluation_plan, book, later, budget, evaluation_supervisor):
            return Trial(False, f"evaluation:{code}")
    if code := taken(book, plan, name):
        return Trial(False, f"training:{code}")
    if code := taken(book, evaluation_plan, later):
        return Trial(False, f"evaluation:{code}")
    measures["outer_start"], measures["outer_seen"] = _handed(measures, received)
    try:
        trained = training.run(plan, book, name, budgets[0], supervisor=training_supervisor,
                               with_free=((evaluation_plan.run_id, f"cash:{later}"),), **measures)
    except FlowError as failed:
        return Trial(False, f"training:{failed.code}")
    if trained.outcome.code in ("later_run_started_before", "later_trial_exists"):
        return Trial(False, "evaluation:" + trained.outcome.code[len("later_"):])
    if not _whole(trained):
        return Trial(False, f"training:{trained.outcome.code}", trained)
    if trained.over is not False:
        return Trial(False, "training:over_limit", trained)  # charged in full, and nothing is built on it
    if trained.outcome.hands != wanted:
        return Trial(False, "training:hands_short" if trained.outcome.hands < wanted else "training:hands_over", trained)
    if _booked(book, trained) != wanted:
        return Trial(False, "training:permit_not_finished", trained)
    try:
        made = paired_update(training, ours, parent, parameter, value)[0]
    except BadEvidence as failed:
        return Trial(False, f"snapshot:{failed.code}", trained)
    except Refused as refused:
        return Trial(False, f"snapshot:{refused}", trained)
    # Read back from its own text, and the snapshot loaded from that: nothing is evaluated on the object in hand.
    try:
        again = load_update(made.text())
        frozen = again.after()
    except Exception:  # noqa: BLE001
        return Trial(False, "freeze:update_not_reloaded", trained)
    end = "trial" if again.kept is True else "parent"
    kept = Trial(False, None, trained, made.text(), frozen.id, again.kept)
    if again != made or frozen != leaves[end] or frozen.id != both[end]["manifest"]["snapshots"]["candidate"]:
        return replace(kept, reason="freeze:not_the_frozen_snapshot")
    evaluation, theirs = evaluation[end], both[end]
    try:
        judged = evaluation.run(evaluation_plan, book, later, budgets[1], supervisor=evaluation_supervisor, **evaluating)
    except FlowError as failed:
        return replace(kept, reason=f"evaluation:{failed.code}")
    if not _whole(judged) or (judged.outcome.status == STOPPED and judged.outcome.code != "hand_limit"):
        return replace(kept, reason=f"evaluation:{judged.outcome.code}", evaluation=judged)
    if judged.over is not False:
        return replace(kept, reason="evaluation:over_limit", evaluation=judged)
    if judged.outcome.hands != played:
        return replace(kept, reason="evaluation:hands_short" if judged.outcome.hands < played else "evaluation:hands_over",
                       evaluation=judged)
    if _booked(book, judged) != played:
        return replace(kept, reason="evaluation:permit_not_finished", evaluation=judged)
    try:
        found, _ = evaluated(evaluation, theirs)
    except (BadEvidence, BadSource) as failed:
        return replace(kept, reason=f"evaluation:{getattr(failed, 'code', failed)}", evaluation=judged)
    try:  # the training again, now that its account has been taken over with the update's and the freeze's cost on it
        training.verified_evidence(ours)
    except BadEvidence as failed:
        return replace(kept, reason=f"training:{failed.code}_at_hand_over", evaluation=judged)
    if found.get("scored") is not True:
        return replace(kept, reason=f"report:{found.get('reason')}", evaluation=judged)
    return replace(kept, valid=True, evaluation=judged, report=found)
