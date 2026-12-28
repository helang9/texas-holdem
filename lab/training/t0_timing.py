"""CASH-04D: the one fixed case a T0 timing of the whole flow would run. NOT RELEASED, and closed by default.

Issue #1, plan 8153211340. Nothing here has timed anything: the tests drive it with a supervisor that calls the
step in this process and a meter and a clock that are numbers. It only fixes, ahead of any timing, what would be
run and how its cost would be read, so that the case cannot be chosen after the readings are seen.

The case (`CASE`) is CASH-01's six-seat run: table T, a bankroll of 500000 and a buy-in of 20000 virtual cents a
seat, blinds 100/200, no ante, rake 500 basis points capped at 600, button 5, the deals of seeds 60 and 61. Seat 0
holds `SHOVE`, which raises all in whenever it may; the five others hold `CALLER`, which calls whatever it costs
and never raises. Dealt by the seats' own decisions that is, hand for hand, the scripted run of that step: five
seats buy in again for the second hand, the rake is 1200, the nets are `CASE.nets`.

It is run twice, as arms "a" and "b" of one and the same lineup - an A/A: every seat's two nets must be the same,
and each must be the fixed one. Each arm is a run of its own through `FullFlow.run`, and so through `t0_entry.run_t0`
with everything that entry holds a run to: a permit a hand, every hand checked as it is dealt, the batch path's
storing, settling and reading back, the run cleared. Then the arm's evidence is rebuilt and held to the plan
(`FullFlow.verified_evidence`). The runs are of the kind "speed" and are not first runs: a timing does not take
the first small trial's one start, and its cost is the speed share's.

What is read of the cost is what the book says of each run: the trial's processor time, the hands, and what the
kind's share shows used before and after. A hand's cost is the trial's time over its hands, exact. With made-up
readings these figures only show that the reading adds up - they say nothing of any machine (`MISSING`).

Closed: `timing(...)` does nothing - no book opened, no run registered - unless it is called with `enabled=True`,
and the entry it then goes through still asks for a plan that is enabled and for the records beside the book
(`ledger_audit.ON_RECORD` unless others are bound). By those records the speed share's balance is not known, so a
timing bound to them is refused `balance_unknown` until that is settled.
"""

from dataclasses import dataclass
from fractions import Fraction

from agents.seat_policy import snapshot
from engine.game_engine import Rules

from .cash_flow import FlowError, FullFlow
from .hand_evidence import BadEvidence
from .ledger_audit import ON_RECORD, audit
from .t0_entry import Plan, run_in_progress
from .trial_guard import Budget, Roles

SHOVE = snapshot("pressure", open_bps=0, reraise_bps=0, multiway_bps=0, versus_raiser_bps=0, bluff_bps=0, call_margin_bps=0,
                 raise_pot_bps=7500, short_stack_bb=100)
CALLER = snapshot("station", call_price_bps=10000, call_strength_bps=0, raise_bps=10001)


@dataclass(frozen=True)
class Case:
    name: str
    task: str
    table: str
    funding: tuple
    button: int
    rules: Rules
    seeds: tuple
    apart: tuple  # seeds this case keeps clear of: the other partition of its roles
    hero: int
    lineup: tuple  # the snapshot ids, seat by seat
    streams: tuple
    budget: Budget  # of one arm
    hands: int
    again: tuple  # the seats that buy in again for the second hand
    rake: int
    nets: tuple


CASE = Case("t0-timing/1", "CASH-04D T0 timing", "T", ((500000, 20000),) * 6, 5, Rules(sb=100, bb=200, ante=0, rake_bps=500, cap=600),
            (60, 61), (4, 5), 0, (SHOVE.id,) + (CALLER.id,) * 5, (101, 102, 103, 104, 105, 106), Budget(60, 2), 2,
            (0, 2, 3, 4, 5), 1200, (-40000, 79400, -40000, -40000, 79400, -40000))
ARMS = ("a", "b")
_LINEUP = (SHOVE,) + (CALLER,) * 5

# What a timing on a machine would still have to show, and nothing here does (plan 8153211340):
MISSING = (
    "one core: that the worker and everything it starts are held to a single processor, read from the system",
    "offline: that the worker has no network, shown by the system and not by the absence of a failure",
    "no credentials: that the worker's surroundings hold no token, key or account of any kind",
    "the whole group's meter: processor time of the worker and every process it starts, read from the group itself",
    "recovery: that a group which is stopped or fails is gone, its time booked, and the same run not started again",
    "the speed share's balance: the record of 2026-12-27 is not complete (ledger_audit.ON_RECORD)",
)


@dataclass(frozen=True)
class Timing:
    valid: bool
    reason: str | None  # "<arm>:<code>" of what stopped it
    records: tuple = ()  # the entry's record of each arm that was begun
    nets: tuple = ()  # each arm's nets, seat by seat
    difference: tuple = ()  # seat by seat, arm b less arm a
    hands: tuple = ()
    cost_ms: tuple = ()  # each arm's trial, as booked
    per_hand_ms: tuple = ()  # exact
    used_ms: int | None = None  # what the speed share shows used more than before, tails included; None when not known
    missing: tuple = MISSING


def expected(plan, feed_plan, arm):
    """What an arm's evidence is held to: fixed here, not taken from the flow."""
    return {"entry": plan, "run_id": plan.run_id, "trial_id": f"speed:t0-{arm}", "table": CASE.table, "funding": CASE.funding,
            "button": CASE.button, "rules": CASE.rules, "seeds": CASE.seeds, "lineup": _LINEUP, "streams": CASE.streams,
            "hero": CASE.hero, "plan": feed_plan}


def timing(book, version, run_ids, feed_plans, books, api, supervisors, measures, *, enabled=False, history=ON_RECORD) -> Timing:
    """Run the case's two arms in `book` and read their cost off it. See the module.

    `run_ids`, `feed_plans`, `books` ((store, ledger) of each arm), `supervisors` and `measures` are pairs, arm a
    then arm b; nothing is shared between the arms but the book. An arm that is refused, fails, is cut short,
    does not settle, or whose evidence is not the case, stops the timing there: not valid, no cost."""
    if enabled is not True:
        return Timing(False, "closed")
    pairs = (run_ids, feed_plans, books, supervisors, measures)
    if any(type(pair) not in (tuple, list) or len(pair) != 2 for pair in pairs) or run_ids[0] == run_ids[1] \
            or any(type(pair) not in (tuple, list) or len(pair) != 2 for pair in books) \
            or any(not isinstance(given, dict) or "history" in given for given in measures):
        return Timing(False, "bad_arms")
    if any(one is not None and one is other for one in books[0] for other in books[1]):
        return Timing(False, "books_shared")
    try:
        history = tuple(history)
        before = audit(book, history).used_ms["speed"]
    except Exception:  # noqa: BLE001 - records that cannot be read through, a book that cannot be read
        return Timing(False, "bad_history")
    path = getattr(book, "_path", None)
    records, flows, wanted = [], [], []
    roles = Roles(CASE.seeds, CASE.apart, (CALLER.id,), ("t0-timing-apart",))
    for number, arm in enumerate(ARMS):
        plan = Plan("speed", CASE.task, version, run_ids[number], path, enabled=True)
        try:
            flow = FullFlow(CASE.table, CASE.funding, CASE.button, CASE.rules, roles, _LINEUP, CASE.streams, CASE.hero,
                            feed_plans[number], *books[number], api, run_id=plan.run_id, trial_id=f"speed:t0-{arm}",
                            live=lambda run_id, trial_id: run_in_progress(path, run_id, trial_id))
            record = flow.run(plan, book, f"t0-{arm}", CASE.budget, supervisor=supervisors[number], history=history,
                              **measures[number])
        except FlowError as failed:
            return Timing(False, f"{arm}:{failed.code}", tuple(records))
        records.append(record)
        outcome = record.outcome
        # Whole: ended by itself, or stopped at its limit of hands and at nothing else - the budget is the case's hands.
        whole = outcome.status == "completed" or (outcome.status, outcome.code) == ("stopped", "hand_limit")
        if not whole or outcome.hands != CASE.hands or flow.state != "settled":
            return Timing(False, f"{arm}:{'not_settled' if whole else outcome.code}", tuple(records))
        if record.halted or record.over:
            return Timing(False, f"{arm}:{'halted' if record.halted else 'over'}", tuple(records))
        try:
            _, totals = flow.verified_evidence(expected(plan, feed_plans[number], arm))
        except BadEvidence as failed:
            return Timing(False, f"{arm}:{failed.code}", tuple(records))
        hands, _ = flow.evidence
        again = tuple(seat for seat, chips in enumerate(hands[0]["report"]["stacks"]) if chips == 0)
        if (tuple(totals["net"]), totals["rake"], again) != (CASE.nets, CASE.rake, CASE.again):
            return Timing(False, f"{arm}:not_the_case", tuple(records))
        flows.append(flow)
        wanted.append(tuple(totals["net"]))
    difference = tuple(b - a for a, b in zip(*wanted, strict=True))
    if any(difference):
        return Timing(False, "b:arms_differ", tuple(records), tuple(wanted), difference)
    try:
        after = audit(book, history)
        used = None if before is None or after.stops or after.used_ms["speed"] is None else after.used_ms["speed"] - before
    except Exception:  # noqa: BLE001
        used = None
    cost = tuple(record.outcome.cpu_ms for record in records)
    done = tuple(record.outcome.hands for record in records)
    return Timing(True, None, tuple(records), tuple(wanted), difference, done, cost,
                  tuple(Fraction(ms, hands) for ms, hands in zip(cost, done, strict=True)), used)
