"""D02-02M: send a target ledger the one next step of a session, after checking, and check again.

Scope (Issue #1, comment 8025299817): offline virtual chips, one writer, one
fixed session, a target ledger kept for that session alone with its original
schema, on a plain connection of its own. `continue_one` does at most one
thing to the target per call:

1. `rebuy_events` (D02-02J) verifies the whole stored session and lists its
   steps. If it does not, the target is not looked at.
2. `check_progress` (D02-02K) says that the target's ten tables are exactly
   what the first k steps leave. A target that is marked as something else,
   inside its caller's transaction, unreadable, or different in any row is
   not sent anything, repaired or closed, and its transaction is not ended.
3. If all steps are there the answer is `complete` and nothing is sent, however
   often it is asked.
4. Otherwise step k+1 is handed once to the ledger's own public entry:
   the registration, one OPEN, one BUYIN, or one hand for the whole table.
5. Only when the ledger answers `accepted` and a second `check_progress`
   finds the ten tables at exactly k+1 is the step reported as `advanced`.

Everything else stops there. The ledger's receipt has a status and a code:
both must be exactly `accepted`. An error raised by the ledger, a receipt
with a part missing or unreadable, or one whose parts contradict each other
is `step_outcome_unknown`: the step may or may not be in the file. A receipt
neither part of which says `accepted` is `step_not_accepted`. An `accepted`
that the second check does not bear out, or that it could not be made for,
is `step_unconfirmed`. A trial ledger in memory that fails before anything
was sent is `trial_unverifiable`. None of these
carries a count, none says that anything was rolled back, and nothing is sent
a second time; the next call starts again from what the file really holds.
`sent` says whether the ledger's entry was called in this call.

Results carry codes, places built as in D02-02J and D02-02K, and counts; no
cards, seeds, stored text or driver messages.
"""

import sqlite3
from dataclasses import dataclass

from .cash_feed import FeedPlan
from .cash_rebuy_events import rebuy_events
from .cash_rebuy_progress import _is_hand, _is_table, _places, check_progress
from .hand_store import HandStore


@dataclass(frozen=True)
class StepResult:
    """`done` is given only when the target was checked to hold exactly that many steps."""

    ok: bool
    code: str  # advanced | complete | a refusal
    path: str = ""
    done: int | None = None
    total: int | None = None
    next: str | None = None  # the place of step done + 1; "" when complete
    complete: bool | None = None
    sent: bool = False  # the ledger's entry was called once in this call


def _send(ledger, step):
    """One call of the ledger's own entry for this kind of step."""
    if _is_table(step):
        return ledger.register_table(step)
    if _is_hand(step):
        return ledger.submit_hand(step)
    return ledger.submit(step)


def _receipt(receipt) -> str:
    """accepted | refused | unknown, from both parts of the ledger's answer.

    The ledger says the same thing twice, as a status and as a code. Only an answer whose two parts
    are both exactly `accepted` is one; only an answer neither part of which says so is a refusal.
    A part that is missing or not text, or two parts that contradict each other, tell nothing.
    """
    status, code = getattr(receipt, "status", None), getattr(receipt, "code", None)
    if type(status) is not str or type(code) is not str:
        return "unknown"
    said = (status == "accepted", code == "accepted")
    return "accepted" if all(said) else "unknown" if any(said) else "refused"


def continue_one(store: HandStore, ledger, plan: FeedPlan, funding, api) -> StepResult:
    """`ledger` is the open target; `api` is its module, used for in-memory ledgers only."""
    # Before anything is sent. The two checks answer for the source and the target themselves; a
    # database error that still comes out of them is from a trial ledger in memory that could not
    # be opened, used or closed. What it said is not passed on.
    try:
        events = rebuy_events(store, plan, funding, api)
        if not events.ok:
            return StepResult(False, events.code, events.path)
        before = check_progress(store, ledger, plan, funding, api)
    except sqlite3.Error:
        return StepResult(False, "trial_unverifiable", "trial")
    if not before.ok:
        return StepResult(False, before.code, before.path)
    steps, k = events.steps, before.done
    places = _places(steps, plan)
    # the two readings of the source must describe the same session
    if before.total != len(steps) or before.next != (places[k] if k < len(steps) else ""):
        return StepResult(False, "source_unverifiable", "source")
    if before.complete:
        return StepResult(True, "complete", "", k, len(steps), "", True)

    place = places[k]
    try:
        said = _receipt(_send(ledger, steps[k]))  # sending and reading the answer: one guarded place
    # whatever was raised, by the ledger or by its receipt, is not passed on; whether the step is in
    # the file is not known
    except Exception:  # noqa: BLE001
        return StepResult(False, "step_outcome_unknown", place, sent=True)
    if said == "unknown":
        return StepResult(False, "step_outcome_unknown", place, sent=True)
    if said == "refused":
        return StepResult(False, "step_not_accepted", place, sent=True)

    # After the step was sent: a check that cannot be made confirms nothing, whatever the receipt said.
    try:
        after = check_progress(store, ledger, plan, funding, api)
    except sqlite3.Error:
        return StepResult(False, "step_unconfirmed", place, sent=True)
    if not after.ok or after.done != k + 1 or after.total != len(steps):
        return StepResult(False, "step_unconfirmed", place, sent=True)
    return StepResult(True, "advanced", "", after.done, after.total, after.next, after.complete, True)
