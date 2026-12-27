"""CASH-01 step 4: book a whole stored session with rebuys in one call, reading each file a fixed number of times.

Scope (Issue #1, comments 8126962273 and 8128229048): offline virtual chips,
one writer, one fixed session with fixed seats, a target ledger kept for that
session alone with its original schema, on a plain connection of its own.

`resume_one` (D02-02P) sends the target one thing per call and verifies the
whole source and the whole target before and after it. For a session of N
hands that is some 2N things sent and so some N * N hands read again. It
stays as it is and remains the way to go on after an interruption, one step
at a time.

`book_all` is for the writer that has the whole session in hand. In one call:

1. `rebuy_events` (D02-02J) verifies the whole stored session, once, and
   lists its steps. If it does not, the target is not looked at.
2. The target's ten tables are read once and must be exactly what a run of
   the first k steps leaves, or all steps and the departures of some seats,
   as `reconcile_left` (D02-02O) judges it: replayed on a ledger in memory
   and compared row by row. A target that is anything else is sent nothing.
3. Everything still missing goes to the ledger's own public entries, in
   order, one at a time: the steps from k on, then one CLOSE for each seat
   that has not left, lowest seat first. Both parts of every receipt must be
   exactly `accepted`; the first that is not stops the call
   (`step_not_accepted`, `step_outcome_unknown`) with the place of that
   entry, and nothing after it is sent.
4. `reconcile_left` then reads both files again, sending nothing, and alone
   gives the figures. If it does not bear the bookings out the answer is
   `batch_unconfirmed` with its place, and no figure.

The source is thus verified twice and the target read twice however many
hands there are, and the hands replayed in memory a fixed number of times;
what was N * N becomes a multiple of N. What is given up against
`resume_one` is the check of all ten tables after every single entry: here
an entry is confirmed by its receipt when it is made and by the comparison
of the whole table at the end, before any figure is given. An interruption
leaves the target at some entry between; `book_all` and `resume_one` both go
on from there.

Results carry codes, places built as in D02-02J/K/N and counts; no cards,
seeds, stored text or driver messages.
"""

import sqlite3
from dataclasses import dataclass

from .cash_feed import FeedPlan
from .cash_rebuy_events import rebuy_events
from .cash_rebuy_leave import _closes, _left
from .cash_rebuy_progress import (
    _candidate,
    _first_difference,
    _places,
    _read_target,
    _replayed,
)
from .cash_rebuy_reconcile import reconcile_left
from .cash_rebuy_step import _receipt, _send
from .cash_reconcile import SeatScore
from .hand_store import HandStore


@dataclass(frozen=True)
class BatchBooked:
    """`scores` and `rake_cents` come from the last, read-only check alone; without `ok` there are none."""

    ok: bool
    code: str  # complete | a refusal
    path: str = ""
    sent: int = 0  # entries of the target called in this call
    scores: tuple[SeatScore, ...] = ()
    rake_cents: int | None = None


def book_all(store: HandStore, ledger, plan: FeedPlan, funding, api) -> BatchBooked:
    """`ledger` is the open target; `api` is its module, used for in-memory ledgers only."""
    # Before anything is sent. A database error that comes out here is from a trial ledger in
    # memory; what it said is not passed on.
    try:
        events = rebuy_events(store, plan, funding, api)
        if not events.ok:
            return BatchBooked(False, events.code, events.path)
        known = {plan.table_id, "SEED", "BANK", "TABLE", "OTHERS"} | {owner for _, owner in plan.seats}
        have = _read_target(ledger)
        if have is None:
            return BatchBooked(False, "target_unverifiable", "target")
        steps = list(events.steps)
        closes = _closes(steps, plan, events, api)
        left = _left(have, plan)
        k = len(steps) if left else _candidate(steps, have)
        want = _replayed(steps[:k] + [closes[seat] for seat in left], api)
    except sqlite3.Error:
        return BatchBooked(False, "trial_unverifiable", "trial")
    if want is None:
        return BatchBooked(False, "trial_unverifiable", "trial")
    if found := _first_difference(want, have, known):
        return BatchBooked(False, *found)

    places = _places(steps, plan)
    todo = [(places[i], steps[i], _send) for i in range(k, len(steps))]
    todo += [(f"seats[{seat}].close", closes[seat], lambda target, close: target.submit(close))
             for seat in range(len(plan.seats)) if seat not in left]
    sent = 0
    for place, entry, send in todo:
        sent += 1
        try:
            said = _receipt(send(ledger, entry))  # sending and reading the answer: one guarded place
        # whatever was raised, by the ledger or by its receipt, is not passed on; whether the entry
        # is in the file is not known
        except Exception:  # noqa: BLE001
            return BatchBooked(False, "step_outcome_unknown", place, sent)
        if said != "accepted":
            return BatchBooked(False, "step_outcome_unknown" if said == "unknown" else "step_not_accepted", place, sent)

    # The figures are those of a reading that sends nothing, made after the last entry.
    read = reconcile_left(store, ledger, plan, funding, api)
    if not read.ok:
        return BatchBooked(False, "batch_unconfirmed" if sent else read.code, read.path, sent)
    return BatchBooked(True, "complete", "", sent, read.scores, read.rake_cents)
