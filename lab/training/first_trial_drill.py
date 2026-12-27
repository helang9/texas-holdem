"""CASH-02D: a rehearsal of the first small trial - train within the guard, freeze, evaluate apart, report.

Issue #1, comments 8132134110 and 8133506119. NOT RELEASED and not training:
the tests drive it with a made-up clock, simulated supervisors, small fixed
fixtures and callbacks that do nothing. It only wires together what the three
steps before it built, so that one run can be followed from end to end.

Everything it is given is fixed first: the schedule, the checked rows, the
training records, the manifest and the evaluation's evidence are copied when
the rehearsal is entered, and only the copies are used - for the freeze as
for the report. What a caller changes afterwards changes nothing.

  1 training    `run_t0` with the first small trial's plan (cash, started
                once), 1800 processor-seconds of one core or 1000 hands,
                whichever comes first; every hand asks for a permit first. A
                hand is one arm's play of one scheduled hand, so a schedule
                of n hands is 2n hands, in the order parent, trial for each.
                The run must have completed exactly those 2n - the hands
                done, not the hands booked: none, fewer or more, and nothing
                is updated and nothing is evaluated.
  2 snapshot    `update` on the fixed schedule, the rows checked
                independently of the seat's own records - handed in from the
                referee's side, never derived here from the records under
                test - and the training records, which must come in the
                order the permits were given.
  3 freeze      the manifest must name the snapshot the update left as its
                candidate and the update's parent as its incumbent, and its
                root must be one of the evaluation's seeds and none of the
                training's.
  4 evaluation  a run of its own (`run_t0`, cash, another run id, the same
                task, version and dependencies as the training), so that its
                cost is booked apart. It is given the evaluation's seeds and
                opponents and none of the training's. It must end by itself
                and must have completed exactly the hands its evidence shows
                as played - played, not planned: a run that ran out early
                played fewer. The evidence must name this run.
  5 report      `report` on the fixed manifest and the evidence.

A stage that is refused, fails, is cut short, leaves its run uncleared, did
another number of hands than its records show or lacks a record stops the
rehearsal there: `Drill.valid` is False, `reason` says where and why, what
was gathered up to then is kept, and there is no report.

Starting again is the guard's to refuse, not this module's: the first
trial's mark, the run ids and the uncleared runs are all in the book.
"""

import copy
from dataclasses import dataclass, replace

from agents.seat_policy import Snapshot

from .candidate_update import Refused, update
from .evaluation_report import report
from .t0_entry import Plan, Record, run_t0
from .trial_guard import COMPLETED, STOPPED, Budget, Roles

FIRST_BUDGET = Budget(1800, 1000)  # one core: 1800 processor-seconds or 1000 training hands, whichever comes first


def empty_training(request, train_seeds, train_opponents, permit):
    """The callback of the rehearsal: it asks for each hand's permit as a trainer must, and trains nothing."""
    trained = 0
    while trained < request and permit():
        trained += 1
    return trained


@dataclass(frozen=True)
class Drill:
    valid: bool
    reason: str | None  # "<stage>:<code>" of the stage that stopped it
    training: Record | None = None
    update_text: str | None = None  # the canonical text of the update: parent, parameter, both snapshots, grounds
    candidate: str | None = None  # the id of the frozen snapshot that was evaluated
    evaluation: Record | None = None
    report: dict | None = None


ARMS = ("parent", "trial")  # the order in which a scheduled hand is played, and so the order of the permits


def _whole(record, ends=(COMPLETED, STOPPED)):
    """A run that ended as a run should and that the book has cleared."""
    return type(record) is Record and record.halted is False and record.outcome.status in ends


def _fixed(schedule, checked, partitions, manifest, evaluation):
    """Copies of all that was handed in, or None. Only the training partition is taken: the update reads no other."""
    try:
        records = partitions["training"] if type(partitions) is dict else None
        return copy.deepcopy((list(schedule), list(checked), {"training": records}, manifest, evaluation))
    except Exception:  # noqa: BLE001 - what cannot be copied cannot be fixed
        return None


def _in_order(schedule, records):
    """Whether the records are one for each permit, in the order the permits were given."""
    try:
        wanted = [(row["schedule"], arm) for row in schedule for arm in ARMS]
        return [(record["schedule"], record["arm"]) for record in records] == wanted
    except (TypeError, KeyError):
        return False


def _played(evaluation):
    """The hands the evidence shows as played, over all its runs; None when it cannot be counted."""
    try:
        return sum(len(run["hands"]) for run in evaluation["runs"]) if all(type(run["hands"]) is list for run in evaluation["runs"]) \
            else None
    except (TypeError, KeyError):
        return None


def drill(plan, book, name, roles, *, parent, parameter, value, schedule, checked, partitions, manifest, evaluation_plan,
          evaluation_budget, evaluation, training_supervisor=None, evaluation_supervisor=None, training=None,
          evaluating=None, step=empty_training, evaluation_step=empty_training) -> Drill:
    """One rehearsal. `evaluation` is {"run_id": the evaluation run's, "runs": its run records}; `training` and
    `evaluating` are the guard's keywords for each run (meter, clock, cores)."""
    if type(plan) is not Plan or plan.first is not True or plan.kind != "cash":
        return Drill(False, "training:not_first_cash")
    if type(evaluation_plan) is not Plan or evaluation_plan.first is not False or evaluation_plan.kind != "cash" \
            or evaluation_plan.run_id == plan.run_id or evaluation_plan.book_path != plan.book_path:
        return Drill(False, "evaluation:bad_plan")  # its cost is cash too, in the same book, and a run of its own
    if (evaluation_plan.task, evaluation_plan.version, evaluation_plan.depends_on) != (plan.task, plan.version, plan.depends_on):
        return Drill(False, "evaluation:another_version")  # one task, one commit, one set of dependencies for both runs
    fixed = _fixed(schedule, checked, partitions, manifest, evaluation)
    if fixed is None or type(roles) is not Roles:
        return Drill(False, "freeze:bad_input")
    schedule, checked, partitions, manifest, evaluation = fixed
    if type(parent) is not Snapshot or type(manifest) is not dict or type(manifest.get("snapshots")) is not dict:
        return Drill(False, "freeze:bad_manifest")
    if type(evaluation) is not dict or set(evaluation) != {"run_id", "runs"} or evaluation["run_id"] != evaluation_plan.run_id:
        return Drill(False, "evaluation:evidence_of_another_run")
    if manifest.get("root") not in roles.eval_seeds or manifest.get("root") in roles.train_seeds:
        return Drill(False, "freeze:root_not_an_evaluation_seed")
    wanted = len(ARMS) * len(schedule)
    if not 0 < wanted <= FIRST_BUDGET.hands:
        return Drill(False, "training:bad_schedule")
    trained = run_t0(plan, book, name, FIRST_BUDGET, roles, step, supervisor=training_supervisor, **(training or {}))
    if not _whole(trained):
        return Drill(False, f"training:{trained.outcome.code}", trained)
    if trained.outcome.hands != wanted:  # the hands done, not the hands booked: none, fewer or more is not this schedule
        return Drill(False, "training:hands_short" if trained.outcome.hands < wanted else "training:hands_over", trained)
    if not _in_order(schedule, partitions["training"] or []):
        return Drill(False, "snapshot:records_not_in_permit_order", trained)
    try:
        made = update(parent, parameter, value, schedule, checked, partitions)
    except Refused as refused:
        return Drill(False, f"snapshot:{refused}", trained)
    frozen = made.after()
    kept = Drill(False, None, trained, made.text(), frozen.id)
    if manifest["snapshots"].get("candidate") != frozen.id or manifest["snapshots"].get("incumbent") != parent.id:
        return replace(kept, reason="freeze:not_the_frozen_snapshot")
    played = _played(evaluation)
    if played is None or not 0 < played:
        return replace(kept, reason="evaluation:evidence_unreadable")
    # The guard hands a step the first seeds and opponents of its roles: for the evaluation those are the evaluation's.
    apart = Roles(roles.eval_seeds, roles.train_seeds, roles.eval_opponents, roles.train_opponents)
    judged = run_t0(evaluation_plan, book, name + "-evaluation", evaluation_budget, apart, evaluation_step,
                    supervisor=evaluation_supervisor, **(evaluating or {}))
    if not _whole(judged, (COMPLETED,)):  # training stops at its limits by design; an evaluation stopped at one is cut short
        return replace(kept, reason=f"evaluation:{judged.outcome.code}", evaluation=judged)
    if judged.outcome.hands != played:
        return replace(kept, reason="evaluation:hands_short" if judged.outcome.hands < played else "evaluation:hands_over",
                       evaluation=judged)
    found = report(manifest, evaluation["runs"])
    if found.get("scored") is not True:
        return replace(kept, reason=f"report:{found.get('reason')}", evaluation=judged)
    return replace(kept, valid=True, evaluation=judged, report=found)
