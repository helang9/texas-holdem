"""CASH-02D: a rehearsal of the first small trial - train within the guard, freeze, evaluate apart, report.

Issue #1, comments 8132134110 and 8133506119. NOT RELEASED and not training:
the tests drive it with a made-up clock, simulated supervisors, small fixed
fixtures and callbacks that do nothing. It only wires together what the three
steps before it built, so that one run can be followed from end to end.

Everything it is given is fixed first: the schedule, the checked rows, the
training records, the manifest and the evaluation's evidence are copied when
the rehearsal is entered, and only the copies are used - for the freeze as
for the report. What a caller changes afterwards changes nothing. Nothing
that was handed in is called before the copies are made: the rehearsal is
timed and charged from its entry by this process's own meter and clock, and
a phase's own readers are first asked after the copying, their reading set
back by what the process's own show was spent since the entry (review
8141363693). The two steps are the empty callback and nothing else: what
deals and settles hands is not connected to the update yet.

  0 sources     every scheduled training hand's deal and stream must be the
                ones `training_sources` derives from the first training
                seed; none of them, and no seed of either stage, may be a
                source that the manifest's root gives any partition.
  1 training    `run_t0` with the first small trial's plan (cash, started
                once), 1800 processor-seconds of one core and - at most
                1000 - as many hands as the schedule has: the guard gives no
                permit beyond the frozen schedule. A hand is one arm's play
                of one scheduled hand, so a schedule of n hands is 2n hands,
                in the order parent, trial for each. The run must have
                completed exactly those 2n - the hands done, not the hands
                booked - and the book must show no permit beyond them.
  2 snapshot    `update` on the fixed schedule, the rows checked
                independently of the seat's own records - handed in from the
                referee's side, never derived here from the records under
                test - and the training records, which must come in the
                order the permits were given.
  3 freeze      the manifest must name the snapshot the update left as its
                candidate and the update's parent as its incumbent, and its
                root must be one of the evaluation's seeds and none of the
                training's.
  4 evaluation  the five opponents of every run in the evidence are made
                (`opponents`) and must be new: no object twice, no memory,
                no seat, the lineup's snapshots on the run's own streams.
                Then a run of its own (`run_t0`, cash, another run id, the same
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
import time
from dataclasses import dataclass, replace

from agents.seat_policy import SeatAgent, Snapshot

from .candidate_update import Refused, update
from .evaluation_report import LINEUPS, PURPOSES, opponents, report, source, sources
from .t0_entry import Plan, Record, precheck, run_t0, taken
from .trial_guard import (
    COMPLETED,
    STOPPED,
    Allowance,
    Budget,
    Roles,
    _input_error,
    _reading,
    _tick,
    process_meter,
)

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


def _booked(book, record):
    """The hands the book has charged the run's trial: the permits it was given. None when the row is not there."""
    rows = [row for row in book.trials() if row[0] == record.trial_id]
    return rows[0][5] if len(rows) == 1 else None


def _in_order(schedule, records):
    """Whether the records are one for each permit, in the order the permits were given."""
    try:
        wanted = [(row["schedule"], arm) for row in schedule for arm in ARMS]
        return [(record["schedule"], record["arm"]) for record in records] == wanted
    except (TypeError, KeyError):
        return False


def training_sources(root: int, label: str) -> dict:
    """The deal and the tested seat's stream of one scheduled training hand, from the training's own root."""
    return {"deal": str(source(root, "training", label, "deal")), "stream_seed": source(root, "training", label, "tested")}


def _sources_error(roles, schedule, manifest):
    """Why the random sources are not each stage's own, or None.

    The training's come from the first training seed and from nothing else; no seed of one stage is a source
    the other derives, in any partition of the manifest's root.
    """
    try:
        root = roles.train_seeds[0]
        mine = set()
        for row in schedule:
            wanted = training_sources(root, row["schedule"])
            if any(type(row[key]) is not type(value) or row[key] != value for key, value in wanted.items()):
                return "source_not_training"
            mine |= {int(wanted["deal"]), wanted["stream_seed"]}
        theirs = set()
        for purpose in PURPOSES:
            for lineup in LINEUPS:
                for group in manifest["groups"][lineup]:
                    for seat in range(6):
                        made = sources(manifest["root"], purpose, lineup, group, seat)
                        theirs |= {made["deal_source"], made["tested_stream"], *made["opponent_streams"]}
    except (TypeError, KeyError, IndexError, ValueError):
        return "bad_sources"
    if mine & theirs or mine & set(roles.eval_seeds) or theirs & set(roles.train_seeds):
        return "source_shared"
    return None


_FIXED = (int, float, str, bytes, bool, tuple, type(None), Snapshot)  # what cannot change, and so may be shared


def _state(part):
    return part.getstate() if hasattr(part, "getstate") else part


def _opponents_error(manifest, runs, make):
    """Why the opponents made for the evaluation's runs are not new for each, or None. They are made here, not declared."""
    seen, held = set(), []  # held to the end, so that no two runs can be handed the same object again
    try:
        for run in runs:
            five = make(manifest["root"], "evaluation", run["lineup"], run["group"], run["start_seat"])
            if type(five) is not list or len(five) != 5 or [agent.snapshot for agent in five] != list(LINEUPS[run["lineup"]]):
                return "opponents_not_the_lineup"
            held.append(five)
            for agent, stream in zip(five, run["opponent_streams"], strict=True):
                new = SeatAgent(agent.snapshot, stream)
                if type(agent) is not SeatAgent or set(vars(agent)) != set(vars(new)):
                    return "opponents_not_new"
                # In every part as one made this moment: nothing seen of an earlier hand, no count begun, no draw taken.
                if any(_state(part) != _state(getattr(new, name)) for name, part in vars(agent).items()):
                    return "opponents_not_new"
                # The agent and every part of it that can change - what it remembers, the stream it draws from -
                # must be its own: two agents that are two objects and share either are one agent to the game.
                parts = [agent, *(part for part in vars(agent).values() if not isinstance(part, _FIXED))]
                if any(id(part) in seen for part in parts) or agent.memory() != {} or agent.seat is not None \
                        or agent._stream.getstate() != new._stream.getstate():
                    return "opponents_not_new"
                seen.update(id(part) for part in parts)
    except Exception:  # noqa: BLE001 - an allocation that fails gives no opponents
        return "opponents_not_made"
    return None


def _played(evaluation):
    """The hands the evidence shows as played, over all its runs; None when it cannot be counted."""
    try:
        return sum(len(run["hands"]) for run in evaluation["runs"]) if all(type(run["hands"]) is list for run in evaluation["runs"]) \
            else None
    except (TypeError, KeyError):
        return None


_MEASURES = ("meter", "outer_meter", "clock", "outer_clock", "cores", "chunk")  # the guard's keywords a rehearsal may set


wall_clock = time.monotonic  # this process's own clock, as `process_meter` is its own meter


def _first(read):
    """What `read` gives, or None when it raises: the entry judges it."""
    try:
        return read()
    except Exception:  # noqa: BLE001 - a reader that fails has read nothing
        return None


def _handed(training, received):
    """The training's outer start, and what was seen: ((meter, clock) as at the entry, (meter, clock) as read now).

    What a reader of the training's shows is judged as the guard judges a reading before anything is reckoned with
    it - a list, a flag, a number that is none makes no start (review 8141967673). The start is that reading set
    back by what this process's own show was spent since the entry; the reading itself goes to the entry too, as
    it was read, to be held against the first readings under the lock: a meter or a clock that has gone back
    since is not hidden by the reckoning. A part that cannot be told is None, and the entry starts nothing."""
    meter, wall = seen_meter, seen_wall = received
    if "outer_meter" in training:
        seen_meter = _first(training["outer_meter"])
        shown, now, was = _reading(lambda: seen_meter), _reading(process_meter), _reading(lambda: received[0])
        meter = None if None in (shown, now, was) else (shown[0] - (now[0] - was[0]), shown[1] - (now[1] - was[1]))
    reader = training.get("outer_clock", training.get("clock"))
    if reader is not None:
        seen_wall = _first(reader)
        shown, now, was = _tick(lambda: seen_wall), _tick(wall_clock), _tick(lambda: received[1])
        wall = None if None in (shown, now, was) else shown - (now - was)
    return (meter, wall), (seen_meter, seen_wall)


def drill(plan, book, name, roles, *, parent, parameter, value, schedule, checked, partitions, manifest, evaluation_plan,
          evaluation_budget, evaluation, training_supervisor=None, evaluation_supervisor=None, training=None,
          evaluating=None, step=empty_training, evaluation_step=empty_training, make_opponents=opponents) -> Drill:
    """One rehearsal. `evaluation` is {"run_id": the evaluation run's, "runs": its run records}; `training` and
    `evaluating` are the guard's keywords for each run (meter, clock, cores)."""
    received = _first(process_meter), _first(wall_clock)  # this process's own, before anything handed in is touched
    # How each run is measured and called is settled before anything else (reviews 8139405389, 8139980842,
    # 8140394573, 8141363693): only the guard's keywords that a rehearsal may set, each of them what it must be. A
    # phase either leaves meter and outer meter to the entry's own - this process's - or brings both, of one
    # source. A meter without its outer one, a reader that is none, a chunk that is no count, a keyword that is not
    # one, a step that is not the empty callback itself - a flow, a method of one, anything wrapped round one: the
    # rehearsal does not begin - no run is registered, and the first start is not taken.
    measures = []
    for phase, given, call in (("training", training, step), ("evaluation", evaluating, evaluation_step)):
        given = {} if given is None else given
        if not isinstance(given, dict) or any(type(key) is not str or key not in _MEASURES for key in given):
            return Drill(False, f"{phase}:bad_measure")
        if any(key in given and not callable(given[key]) for key in ("meter", "clock", "cores", "outer_clock")):
            return Drill(False, f"{phase}:bad_measure")
        if "chunk" in given and (type(given["chunk"]) is not int or given["chunk"] < 1):
            return Drill(False, f"{phase}:bad_chunk")
        if ("meter" in given) != ("outer_meter" in given) or (
                "outer_meter" in given and not callable(given["outer_meter"])):
            return Drill(False, f"{phase}:outer_start_missing")
        if call is not empty_training:  # left out, or the empty callback named: a None handed in is not it
            # The update reads the paired records it was handed, not what a step deals: until the two are connected
            # a step that plays could be permitted here and a report made that rests on none of its hands.
            return Drill(False, f"{phase}:step_not_empty")
        measures.append(dict(given))
    training, evaluating = measures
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
    if code := _input_error("cash:x", FIRST_BUDGET, roles, Allowance(0, 0), 1):  # every field of the roles, before any is used
        return Drill(False, f"freeze:{code}")
    # Everything handed in is held now in copies or cannot change. Only here are the training's own readers first
    # asked; the entry is given the start they would have shown when the rehearsal was entered.
    training["outer_start"], training["outer_seen"] = _handed(training, received)
    if type(evaluation_budget) is not Budget or evaluation_budget.cores != 1 \
            or any(type(x) is not int or x < 1 for x in (evaluation_budget.cpu_seconds, evaluation_budget.hands, evaluation_budget.cores)):
        return Drill(False, "evaluation:bad_budget")  # as it was given: nothing of it is mended here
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
    played = _played(evaluation)
    if played is None or not 0 < played:
        return Drill(False, "evaluation:evidence_unreadable")
    if evaluation_budget.hands < played:  # known before anything is started, and before the first start is taken
        return Drill(False, "evaluation:budget_short")
    # Both runs are put to the entry's own static checks now - plans, names, the book, the supervisors' labels and
    # the budgets as asked and after the reserve - so that the first start is not taken for a rehearsal whose
    # second half is known not to run.
    budgets = Budget(FIRST_BUDGET.cpu_seconds, wanted), Budget(evaluation_budget.cpu_seconds, played)
    if code := precheck(plan, book, name, budgets[0], training_supervisor):
        return Drill(False, f"training:{code}")
    for budget in (evaluation_budget, budgets[1]):  # as it was asked, by the entry's own rules; then as it is drawn in
        if code := precheck(evaluation_plan, book, name + "-evaluation", budget, evaluation_supervisor):
            return Drill(False, f"evaluation:{code}")
    # And the book is asked whether either run's id or either trial's name is taken already. The entry asks again,
    # under its lock, when each run starts; this look is what keeps the first start from being spent on a
    # rehearsal whose evaluation the book is known to refuse.
    if code := taken(book, plan, name):
        return Drill(False, f"training:{code}")
    if code := taken(book, evaluation_plan, name + "-evaluation"):
        return Drill(False, f"evaluation:{code}")
    if code := _sources_error(roles, schedule, manifest):
        return Drill(False, f"freeze:{code}")
    # Permits end with the frozen schedule: the guard gives out as many as the schedule has hands and no more.
    # The evaluation's run id and trial name are looked at once more by the entry, in the very transaction that
    # registers the training: whoever took one of them since the look above is seen there, before anything starts.
    later = ((evaluation_plan.run_id, f"{evaluation_plan.kind}:{name}-evaluation"),)
    trained = run_t0(plan, book, name, budgets[0], roles, empty_training, supervisor=training_supervisor, with_free=later,
                     **training)
    if trained.outcome.code in ("later_run_started_before", "later_trial_exists"):
        return Drill(False, "evaluation:" + trained.outcome.code[len("later_"):])  # nothing was started: no record to keep
    if not _whole(trained):
        return Drill(False, f"training:{trained.outcome.code}", trained)
    if trained.over is not False:  # charged in full, and nothing is built on it
        return Drill(False, "training:over_limit", trained)
    if trained.outcome.hands != wanted:  # the hands done, not the hands booked: none, fewer or more is not this schedule
        return Drill(False, "training:hands_short" if trained.outcome.hands < wanted else "training:hands_over", trained)
    if _booked(book, trained) != wanted:  # a permit given beyond the hands that were done: something was begun and not ended
        return Drill(False, "training:permit_not_finished", trained)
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
    if code := _opponents_error(manifest, evaluation["runs"], make_opponents):
        return replace(kept, reason=f"evaluation:{code}")
    # The guard hands a step the first seeds and opponents of its roles: for the evaluation those are the evaluation's.
    apart = Roles(roles.eval_seeds, roles.train_seeds, roles.eval_opponents, roles.train_opponents)
    # The budget as given, with its hands drawn in to the evidence's: never more than was given (checked above).
    judged = run_t0(evaluation_plan, book, name + "-evaluation", budgets[1], apart, empty_training,
                    supervisor=evaluation_supervisor, **evaluating)
    # Its permits end with the hands the evidence shows, so it may end at that count - and at no other limit: an
    # evaluation stopped by the processor or the clock was cut short.
    if not _whole(judged) or (judged.outcome.status == STOPPED and judged.outcome.code != "hand_limit"):
        return replace(kept, reason=f"evaluation:{judged.outcome.code}", evaluation=judged)
    if judged.over is not False:
        return replace(kept, reason="evaluation:over_limit", evaluation=judged)
    if judged.outcome.hands != played:
        return replace(kept, reason="evaluation:hands_short" if judged.outcome.hands < played else "evaluation:hands_over",
                       evaluation=judged)
    if _booked(book, judged) != played:
        return replace(kept, reason="evaluation:permit_not_finished", evaluation=judged)
    found = report(manifest, evaluation["runs"])
    if found.get("scored") is not True:
        return replace(kept, reason=f"report:{found.get('reason')}", evaluation=judged)
    return replace(kept, valid=True, evaluation=judged, report=found)
