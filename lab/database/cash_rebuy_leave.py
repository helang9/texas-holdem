"""D02-02N: after a session with rebuys is fully booked, one seat leaves the table per call.

Scope (Issue #1, comment 8030026743): offline virtual chips, one writer, one
fixed session, a target ledger kept for that session alone with its original
schema, on a plain connection of its own. `leave_one` does at most one thing
to the target per call:

1. `rebuy_events` (D02-02J) verifies the whole stored session and lists its
   steps. If it does not, the target is not looked at.
2. The target's ten tables are read as in D02-02K. Which seats have already
   left is guessed from them (the seats with a CLOSE row) and then tested:
   all steps and those seats' expected CLOSE events are replayed on a ledger
   in memory, and every row must be equal by key, value and kind. A target
   that is marked as something else, inside its caller's transaction,
   unreadable, short of a step or different in any row is sent nothing; it
   is not repaired, and its transaction is not ended. A target that holds
   exactly a shorter run of the steps and no CLOSE is `steps_incomplete`
   with the place of the missing step.
3. If every seat has left, the answer is `complete` and nothing is sent.
4. Otherwise one CLOSE goes to the ledger's public entry, for the lowest
   seat that has not left. With H planned hands its sequence number is
   2 + H + that seat's rebuys and its unit is H + 1. It carries off what
   the seat has on the table after the last hand; the bank becomes what it
   kept off the table plus that; the table goes to zero. A seat with
   nothing on the table is closed all the same, without a posting. No
   equity sample is added and no rake is taken again.
5. Only when both parts of the receipt are exactly `accepted` and a second
   reading finds the ten tables with exactly that seat's CLOSE added is the
   step reported as `advanced`.

Everything else stops as in D02-02M: `step_outcome_unknown`,
`step_not_accepted`, `step_unconfirmed`, with `sent` true and no count; a
trial ledger that fails before anything is sent is `trial_unverifiable`.
Nothing is sent twice and nothing is said to have been rolled back; the next
call starts from what the file holds. Results carry codes, places built from
fixed names, seat numbers and the session's own key texts, and seat numbers;
no cards, seeds, stored text or driver messages.

The older `leave_session` (D02-02G) is not changed and still refuses a
session with a rebuy.
"""

import sqlite3
from dataclasses import dataclass

from .cash_feed import FeedPlan
from .cash_rebuy_events import rebuy_events
from .cash_rebuy_progress import (
    _candidate,
    _first_difference,
    _is_hand,
    _is_table,
    _places,
    _read_target,
    _replayed,
)
from .cash_rebuy_step import _receipt
from .hand_store import HandStore


@dataclass(frozen=True)
class LeaveResult:
    """`left` is given only when the target was checked to hold exactly those seats' departures."""

    ok: bool
    code: str  # advanced | complete | a refusal
    path: str = ""
    left: tuple[int, ...] | None = None  # the seats that have left, in seat order
    seats: int | None = None
    next: str | None = None  # the place of the next departure; "" when all have left
    complete: bool | None = None
    sent: bool = False  # the ledger's entry was called once in this call


def _closes(steps, plan, events, api):
    """The CLOSE event of each seat, in seat order, from the verified steps and figures."""
    used = {}  # sequence numbers used so far, per owner
    for step in steps:
        if _is_table(step):
            continue
        if _is_hand(step):
            for row in step.seats:
                used[row.trajectory_id] = row.seq + 1
        else:
            used[step.trajectory_id] = step.seq + 1
    out = []
    for seat, (_, owner) in enumerate(plan.seats):
        on_table = events.table_cents[seat]
        out.append(api.close_event(owner, used[owner], plan.planned_hands + 1, on_table,
                                   events.bank_cents[seat] + on_table, on_table))
    return out


def _left(have, plan):
    """The seats whose owner has a CLOSE row in the target: a guess, tested afterwards."""
    owners = {row[0] for row in have["events"] if row[3] == "CLOSE"}
    return tuple(seat for seat, (_, owner) in enumerate(plan.seats) if owner in owners)


def leave_one(store: HandStore, ledger, plan: FeedPlan, funding, api) -> LeaveResult:
    """`ledger` is the open target; `api` is its module, used for in-memory ledgers only."""
    # Before anything is sent. A database error that comes out here is from a trial ledger in
    # memory; what it said is not passed on.
    try:
        events = rebuy_events(store, plan, funding, api)
        if not events.ok:
            return LeaveResult(False, events.code, events.path)
        # only now is the plan known to be well formed: its table and seats can be taken apart
        known = {plan.table_id, "SEED", "BANK", "TABLE", "OTHERS"} | {owner for _, owner in plan.seats}
        have = _read_target(ledger)
        if have is None:
            return LeaveResult(False, "target_unverifiable", "target")
        steps = list(events.steps)
        closes = _closes(steps, plan, events, api)
        left = _left(have, plan)
        if not left and (k := _candidate(steps, have)) < len(steps):
            # no departure yet and fewer rows than the whole session: is it a sound shorter run?
            want = _replayed(steps[:k], api)
            if want is None:
                return LeaveResult(False, "trial_unverifiable", "trial")
            if found := _first_difference(want, have, known):
                return LeaveResult(False, *found)
            return LeaveResult(False, "steps_incomplete", _places(steps, plan)[k])
        want = _replayed(steps + [closes[seat] for seat in left], api)
    except sqlite3.Error:
        return LeaveResult(False, "trial_unverifiable", "trial")
    if want is None:
        return LeaveResult(False, "trial_unverifiable", "trial")
    if found := _first_difference(want, have, known):
        return LeaveResult(False, *found)
    total = len(plan.seats)
    if len(left) == total:
        return LeaveResult(True, "complete", "", left, total, "", True)

    seat = min(set(range(total)) - set(left))
    place = f"seats[{seat}].close"
    try:
        said = _receipt(ledger.submit(closes[seat]))  # sending and reading the answer: one guarded place
    # whatever was raised, by the ledger or by its receipt, is not passed on; whether the departure
    # is in the file is not known
    except Exception:  # noqa: BLE001
        return LeaveResult(False, "step_outcome_unknown", place, sent=True)
    if said == "unknown":
        return LeaveResult(False, "step_outcome_unknown", place, sent=True)
    if said == "refused":
        return LeaveResult(False, "step_not_accepted", place, sent=True)

    # After it was sent: a check that cannot be made confirms nothing, whatever the receipt said.
    now = tuple(sorted((*left, seat)))
    try:
        after = _read_target(ledger)
        want = None if after is None else _replayed(steps + [closes[s] for s in now], api)
    except sqlite3.Error:
        return LeaveResult(False, "step_unconfirmed", place, sent=True)
    if want is None or _first_difference(want, after, known):
        return LeaveResult(False, "step_unconfirmed", place, sent=True)
    rest = sorted(set(range(total)) - set(now))
    return LeaveResult(True, "advanced", "", now, total, f"seats[{rest[0]}].close" if rest else "", not rest, True)
