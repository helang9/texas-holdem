"""D02-02P: one entry that decides the next thing to do from the books alone, and does at most that.

Scope (Issue #1, comment 8034707397): offline virtual chips, one writer, one
fixed session with fixed seats, a target ledger kept for that session alone
with its original schema, on a plain connection of its own. No stage is
remembered between calls and no progress table is kept: a process that has
just been started knows what comes next from the two files.

Each call of `resume_one`:

1. asks `reconcile_left` (D02-02O), which only reads;
2. if it answers `steps_incomplete`, calls `continue_one` (D02-02M) once;
3. if it answers `seats_not_left`, calls `leave_one` (D02-02N) once;
4. if it answers with figures, returns them: the session is `complete`;
5. otherwise returns its code and place unchanged, and nothing is sent.

So one call sends the target at most one thing. A step or a departure that
went through is reported as `advanced` with its stage and `sent`, never with
figures, even when it was the last seat to leave: the next call has
`reconcile_left` verify the whole table before any figure is given. A
refusal, a lost receipt or a failed check in the stage called keeps that
stage's code, place and `sent`; nothing is tried again in the same call and
no other stage is entered. If the stage called says there was nothing for it
to do although the reading had said there was, the answer is
`stage_disagreement` and nothing was sent.

The three entries do their own checking; none of it is repeated here.
"""

from dataclasses import dataclass

from .cash_feed import FeedPlan
from .cash_rebuy_leave import leave_one
from .cash_rebuy_reconcile import reconcile_left
from .cash_rebuy_step import continue_one
from .cash_reconcile import SeatScore
from .hand_store import HandStore


@dataclass(frozen=True)
class Resumed:
    """`scores` and `rake_cents` are given only with `complete`, from a call that sent nothing."""

    ok: bool
    code: str  # advanced | complete | a refusal
    path: str = ""
    stage: str | None = None  # steps | seats: the stage called in this call; complete; None when none was reached
    next: str | None = None  # after an advance: the place of what comes next, "" if that stage has nothing left
    sent: bool = False  # an entry of the target was called once in this call
    scores: tuple[SeatScore, ...] = ()
    rake_cents: int | None = None


def resume_one(store: HandStore, ledger, plan: FeedPlan, funding, api) -> Resumed:
    """`ledger` is the open target; `api` is its module, used for in-memory ledgers only."""
    read = reconcile_left(store, ledger, plan, funding, api)
    if read.ok:
        return Resumed(True, "complete", "", "complete", "", False, read.scores, read.rake_cents)
    if read.code == "steps_incomplete":
        stage, did = "steps", continue_one(store, ledger, plan, funding, api)
    elif read.code == "seats_not_left":
        stage, did = "seats", leave_one(store, ledger, plan, funding, api)
    else:
        return Resumed(False, read.code, read.path)
    if not did.ok:
        return Resumed(False, did.code, did.path, stage, None, did.sent)
    if did.code != "advanced":  # it found nothing to do where the reading had found something
        return Resumed(False, "stage_disagreement", read.path, stage, None, did.sent)
    return Resumed(True, "advanced", "", stage, did.next, did.sent)
