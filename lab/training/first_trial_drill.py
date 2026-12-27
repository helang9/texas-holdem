"""CASH-02D: a rehearsal of the first small trial - train within the guard, freeze, evaluate apart, report.

Issue #1, comment 8132134110. NOT RELEASED and not training: the tests drive it
with a made-up clock, a simulated supervisor, a small fixed fixture and a
training callback that trains nothing. It only wires together what the three
steps before it built, so that one run can be followed from end to end:

  1 training    `run_t0` with the first small trial's plan (cash, started
                once): every hand asks for a permit first, and the trial
                stops at 1800 processor-seconds of one core or 1000 training
                hands, whichever comes first. Booked to cash.
  2 snapshot    `update` on the training partition: the fixed schedule, the
                rows checked independently of the seat's own records - they
                are handed in by the caller from the referee's side and are
                never derived here from the records under test - and the
                training records.
  3 freeze      the manifest of the evaluation must name the snapshot the
                update left as its candidate and the update's parent as its
                incumbent. Nothing after this can change either.
  4 evaluation  a run of its own (`run_t0`, cash, another run id), so that
                its cost is booked apart from the training's. It must end
                by itself: one stopped at a limit is cut short, and scores
                nothing.
  5 report      `report` on the manifest and the evaluation's run records.

Each stage is entered only when the one before it is whole. A stage that is
refused, fails, is cut short, leaves its run uncleared or lacks a record
stops the rehearsal there: `Drill.valid` is False, `reason` says where and
why, what was gathered up to then is kept as evidence, and there is no
report - a score is never given out for a run that cannot be followed.

Starting again is the guard's to refuse, not this module's: the first
trial's mark, the run ids and the uncleared runs are all in the book, so a
second call after a failure, an interruption, under another name or after
reopening starts no group.
"""

from dataclasses import dataclass, replace

from agents.seat_policy import Snapshot

from .candidate_update import Refused, update
from .evaluation_report import report
from .t0_entry import Plan, Record, run_t0
from .trial_guard import COMPLETED, STOPPED, Budget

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


def _whole(record, ends=(COMPLETED, STOPPED)):
    """A run that ended as a run should and that the book has cleared."""
    return type(record) is Record and record.halted is False and record.outcome.status in ends


def drill(plan, book, name, roles, *, parent, parameter, value, schedule, checked, partitions, manifest, evaluation_plan,
          evaluation_budget, evaluation_runs, training_supervisor=None, evaluation_supervisor=None, training=None,
          evaluating=None, step=empty_training, evaluation_step=empty_training) -> Drill:
    """One rehearsal. `training` and `evaluating` are the guard's keywords for each run (meter, clock, cores)."""
    if type(plan) is not Plan or plan.first is not True or plan.kind != "cash":
        return Drill(False, "training:not_first_cash")
    if type(evaluation_plan) is not Plan or evaluation_plan.first is not False or evaluation_plan.kind != "cash" \
            or evaluation_plan.run_id == plan.run_id or evaluation_plan.book_path != plan.book_path:
        return Drill(False, "evaluation:bad_plan")  # its cost is cash too, in the same book, and a run of its own
    if type(parent) is not Snapshot or type(manifest) is not dict or type(manifest.get("snapshots")) is not dict:
        return Drill(False, "freeze:bad_manifest")
    trained = run_t0(plan, book, name, FIRST_BUDGET, roles, step, supervisor=training_supervisor, **(training or {}))
    if not _whole(trained):
        return Drill(False, f"training:{trained.outcome.code}", trained)
    try:
        made = update(parent, parameter, value, schedule, checked, partitions)
    except Refused as refused:
        return Drill(False, f"snapshot:{refused}", trained)
    frozen = made.after()
    kept = replace(Drill(False, None, trained, made.text(), frozen.id))
    if manifest["snapshots"].get("candidate") != frozen.id or manifest["snapshots"].get("incumbent") != parent.id:
        return replace(kept, reason="freeze:not_the_frozen_snapshot")
    judged = run_t0(evaluation_plan, book, name + "-evaluation", evaluation_budget, roles, evaluation_step,
                    supervisor=evaluation_supervisor, **(evaluating or {}))
    if not _whole(judged, (COMPLETED,)):  # training stops at its limits by design; an evaluation stopped at one is cut short
        return replace(kept, reason=f"evaluation:{judged.outcome.code}", evaluation=judged)
    found = report(manifest, evaluation_runs)
    if found.get("scored") is not True:
        return replace(kept, reason=f"report:{found.get('reason')}", evaluation=judged)
    return replace(kept, valid=True, evaluation=judged, report=found)
