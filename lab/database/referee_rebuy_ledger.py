"""D02-04J: a run dealt through rebuys, written to the source and booked, with every rebuy checked on the way.

Issue #1, comment 8126962273, step 2. `resume_checked` (D02-04H) takes the
`Dealt` of a run in which nobody is emptied and answers `bad_type` to a
`RebuyDealt`; it is left as it is. The entries here take the `RebuyDealt` of
`deal_rebuy_session` (D02-04I) with the funding it was dealt from. Offline,
virtual cents, one writer, fixed seats; the input does not change during a call.

Every entry first plays the run again from the funding alone (`_run_error`):
the hands must be numbered from one at one table under one set of rules, the
button moving one seat on, each a hand the engine plays (`audit_record`), each
opened with the stacks carried from the hand before, a seat left with nothing
having bought in again for its full buy-in out of what it had away from the
table. The rebuys, the money away from the table, the stacks and the rake
that follow must be the ones the run carries, to the cent. A run that is
refused, empty, cut short, a rebuy short or a cent off goes no further.

`advance_rebuy_session`   writes the first hand the source lacks through
                          `advance_session` (D02-04E): at most one write.
`resume_rebuy_checked`    one step of the books, as `resume_checked`, after
                          1. the run is complete and of the plan's length,
                          2. `check_session` finds exactly its hands stored,
                          3. `check_rebuys` of the cash-game chain, reading the
                             source alone, finds the same rebuys and balances,
                          and then `resume_one` once. Its figures are given
                          only when each seat's net is what the run says.
`settle_rebuy_session`    calls the two above, one step at a time, until the
                          last call only reads and gives the figures, or
                          until the first answer that is not progress. After
                          an interruption the same call goes on from the files.

A refusal before `resume_one` touches no ledger. No figure is given by a call
that sent anything. No card, seed, record or error text is returned or printed.
"""

from dataclasses import astuple, dataclass

from .referee_deal import COMPLETE
from .referee_ledger import Booked
from .referee_rebuy_deal import Rebuy, RebuyDealt, _funding_error
from .referee_record import audit_record
from .referee_resume import ADVANCED, MATCHED, Step, advance_session
from .referee_session import check_session

_KEYS = {"table", "hand_no", "stacks", "button", "rules", "seed", "report"}


@dataclass(frozen=True)
class Settled:
    """The last answer of the books, and how many calls wrote a hand or sent the ledger something.

    `scores` and `rake_cents` are given only with `complete`.
    """

    ok: bool
    code: str
    path: str = ""
    hand_no: int | None = None
    stored: int = 0
    booked: int = 0
    scores: tuple = ()
    rake_cents: int | None = None


def _chain():
    try:
        from .cash_rebuy import check_rebuys
        from .cash_rebuy_resume import resume_one
    except ImportError:
        return None
    return check_rebuys, resume_one


def _run_error(dealt, funding):
    """Why this run is not the one these seats' money gives: (code, hand number), or None."""
    if type(dealt) is not RebuyDealt or type(dealt.hands) is not tuple or type(dealt.rebuys) is not tuple:
        return "bad_type", None
    if dealt.status != COMPLETE or dealt.code != COMPLETE:
        return "batch_rejected", dealt.hand_no if type(dealt.hand_no) is int else None
    if not dealt.hands:
        return "batch_empty", None
    if _funding_error(funding) is not None:
        return "bad_funding", None
    first = dealt.hands[0]
    if type(first) is not dict or set(first) != _KEYS or len(funding) != len(first["stacks"]):
        return "bad_type", 1
    buyin, bank = [pair[1] for pair in funding], [pair[0] - pair[1] for pair in funding]
    table, rules, button = first["table"], first["rules"], first["button"]
    stacks, rake, rebuys = list(buyin), 0, []
    for number, hand in enumerate(dealt.hands, 1):
        if type(hand) is not dict or set(hand) != _KEYS:
            return "bad_type", number
        for seat, chips in enumerate(stacks):
            if chips == 0:
                if bank[seat] < buyin[seat]:
                    return "run_differs", number
                rebuys.append(Rebuy(number, seat, buyin[seat], bank[seat], bank[seat] - buyin[seat]))
                bank[seat], stacks[seat] = bank[seat] - buyin[seat], buyin[seat]
        opening = (hand["table"], hand["hand_no"], hand["stacks"], hand["button"], hand["rules"])
        if type(hand["hand_no"]) is not int or type(hand["stacks"]) is not list or opening != (table, number, stacks, button, rules):
            return "run_differs", number
        found = audit_record(**hand)
        if not found.ok:
            return found.code, number
        stacks = [row["stack_after"] for row in found.record["seats"]]
        rake += found.record["rake"]
        button = (button + 1) % len(stacks)
    if (dealt.rebuys, dealt.bank_cents, dealt.table_cents, dealt.rake_cents) != (tuple(rebuys), tuple(bank), tuple(stacks), rake):
        return "run_differs", None
    return None


def advance_rebuy_session(dealt, funding, store, session_id) -> Step:
    """Write the first hand of the run that the source lacks - one, and only of a run that plays again as given."""
    if found := _run_error(dealt, funding):
        return Step("rejected", *found)
    return advance_session(store, session_id, list(dealt.hands))


def _plan_error(dealt, plan):
    planned = getattr(plan, "planned_hands", None)
    if type(planned) is not int or planned < 1:
        return "bad_plan"
    return None if planned == len(dealt.hands) else "hands_not_planned"


def resume_rebuy_checked(dealt, plan, funding, store, ledger, api) -> Booked:
    """One call of `resume_one`, made only when the source holds this run and the chain reads the same rebuys from it."""
    chain = _chain()
    if chain is None:
        return Booked(False, "checks_unavailable")
    check_rebuys, resume_one = chain
    if found := _run_error(dealt, funding):
        return Booked(False, found[0], "batch", found[1])
    if code := _plan_error(dealt, plan):
        return Booked(False, code, "batch")
    read = check_session(store, getattr(plan, "session_id", None), list(dealt.hands))
    if read.status != MATCHED:
        return Booked(False, read.code, "source", read.hand_no)
    seen = check_rebuys(store, plan, funding)
    if not seen.ok:
        return Booked(False, seen.code, seen.path or "source")
    if ((seen.hands, tuple(map(astuple, seen.rebuys)), seen.bank_cents, seen.table_cents, seen.rake_cents)
            != (len(dealt.hands), tuple(map(astuple, dealt.rebuys)), dealt.bank_cents, dealt.table_cents, dealt.rake_cents)):
        return Booked(False, "rebuys_differ", "source")
    did = resume_one(store, ledger, plan, funding, api)
    if did.ok and did.code == COMPLETE:
        net = tuple(away + table - pair[0] for away, table, pair in zip(dealt.bank_cents, dealt.table_cents, funding, strict=True))
        if tuple(score.net_cents for score in did.scores) != net or did.rake_cents != dealt.rake_cents:
            return Booked(False, "scores_differ", "target")
    return Booked(did.ok, did.code, did.path, None, did.stage, did.next, did.sent, did.scores, did.rake_cents)


def settle_rebuy_session(dealt, plan, funding, store, ledger, api) -> Settled:
    """Store what is missing, then book what is missing, a step at a call; figures only from a last call that reads."""
    if _chain() is None:
        return Settled(False, "checks_unavailable")
    if found := _run_error(dealt, funding):
        return Settled(False, found[0], "batch", found[1])
    if code := _plan_error(dealt, plan):
        return Settled(False, code, "batch")
    stored = booked = 0
    for _ in range(len(dealt.hands) + 1):
        step = advance_rebuy_session(dealt, funding, store, getattr(plan, "session_id", None))
        if step.status != ADVANCED:
            break
        stored += 1
    if step.status != MATCHED:
        return Settled(False, step.code, "source", step.hand_no, stored)
    for _ in range(8 + 4 * (len(funding) + len(dealt.hands) + len(dealt.rebuys))):  # more calls than the books can need
        did = resume_rebuy_checked(dealt, plan, funding, store, ledger, api)
        if not did.ok:
            return Settled(False, did.code, did.path, did.hand_no, stored, booked + did.sent)
        if did.code == COMPLETE:
            return Settled(True, COMPLETE, "", None, stored, booked, did.scores, did.rake_cents)
        booked += 1
    return Settled(False, "not_settled", "target", None, stored, booked)
