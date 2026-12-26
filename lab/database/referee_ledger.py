"""D02-04H: the books advanced by one step only after the source is the referee's own hands.

Issue #1, comment 8093186404. `resume_one` of the cash-game chain decides the
next booking from the source store and the ledger alone. It was agreed for a
source that is fixed, and it is never told which hands were dealt: a store
holding the same table, session and results under another deal seed advances
an empty ledger and still gives scores for one already settled. Here every
call first compares the store, hand by hand, with the run the referee dealt.

`resume_checked` takes the `Dealt` of `deal_session` (D02-04G) as it was
returned, the plan and funding of `resume_one`, the open source store, the
open ledger kept for this session alone, and the ledger's module. Offline,
virtual chips, fixed seats, nothing moved between hands; the input and the
source do not change during the call.

1. `resume_one` must be there to be called (`checks_unavailable` otherwise).
2. The run must be complete, not empty, and of exactly the plan's
   `planned_hands`, a whole number of at least one. A refused run, a run that
   stopped at a boundary, an empty one or one of another length is refused,
   even when every hand it holds is already stored: a plan is never cut down
   to a prefix.
3. `check_session` (D02-04D) compares the store's hands of the plan's session
   with the run. Only `matched` goes on; anything else keeps its fixed code
   and hand number.
4. `resume_one` is called once and its answer returned field by field.

Steps 1 to 3 are taken on every call, the last one that only reads included.
A refusal before step 4 touches no ledger and gives no score and no rake.
Nothing is dealt, nothing is written to the source, no transaction is begun
and nothing is tried twice; the ledger is sent one thing at most in a call.
No card, seed, record or error text is returned or printed.
"""

from dataclasses import dataclass

from .referee_deal import COMPLETE, Dealt
from .referee_session import MATCHED, check_session


@dataclass(frozen=True)
class Booked:
    """The fields of the chain's `Resumed`, and `hand_no` where a refusal here is about one hand.

    `scores` and `rake_cents` are given only with `complete`, from a call that
    sent nothing. `path` is `batch` or `source` for a refusal made here.
    """

    ok: bool
    code: str
    path: str = ""
    hand_no: int | None = None
    stage: str | None = None
    next: str | None = None
    sent: bool = False
    scores: tuple = ()
    rake_cents: int | None = None


def _resume():
    try:
        from .cash_rebuy_resume import resume_one
    except ImportError:
        return None
    return resume_one


def _batch_error(dealt, plan):
    """Why this run may not be booked under this plan: (code, hand number), or None."""
    if type(dealt) is not Dealt or type(dealt.hands) is not tuple:
        return "bad_type", None
    if dealt.status != COMPLETE or dealt.code != COMPLETE:
        number = dealt.hand_no if type(dealt.hand_no) is int else None
        return ("segment_boundary" if dealt.status == "segment_boundary" else "batch_rejected"), number
    if not dealt.hands:
        return "batch_empty", None
    planned = getattr(plan, "planned_hands", None)
    if type(planned) is not int or planned < 1:
        return "bad_plan", None
    if planned != len(dealt.hands):
        return "hands_not_planned", None
    return None


def resume_checked(dealt, plan, funding, store, ledger, api) -> Booked:
    """One call of `resume_one`, made only when the store holds exactly the hands the referee dealt."""
    resume_one = _resume()
    if resume_one is None:
        return Booked(False, "checks_unavailable")
    if found := _batch_error(dealt, plan):
        return Booked(False, found[0], "batch", found[1])
    read = check_session(store, getattr(plan, "session_id", None), dealt.hands)
    if read.status != MATCHED:
        return Booked(False, read.code, "source", read.hand_no)
    did = resume_one(store, ledger, plan, funding, api)
    return Booked(did.ok, did.code, did.path, None, did.stage, did.next, did.sent, did.scores, did.rake_cents)
