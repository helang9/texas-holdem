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
Before any of that every container and number of the run must be of its own
exact type: a seat given as False or an amount as 20000.0 compares equal to
the right figure and is refused as `bad_type` all the same (review 8127794620).
The funding may be lists or tuples, as `deal_rebuy_session` takes it; once
checked it is handed on as tuples, which is what the chain takes.

`advance_rebuy_session`   writes the first hand the source lacks through
                          `advance_session` (D02-04E): at most one write.
`resume_rebuy_checked`    one step of the books, as `resume_checked`, after
                          1. the run is complete and of the plan's length,
                          2. `check_session` finds exactly its hands stored,
                          3. `check_rebuys` of the cash-game chain, reading the
                             source alone, finds the same rebuys and balances,
                          and then `resume_one` once. Its figures are given
                          only when each seat's net is what the run says.
`settle_rebuy_session`    first holds the plan against the run - its form, the
                          table, the rules, the seats and the funding, as the
                          chain will ask - so that nothing is written under a
                          plan that cannot be booked; then
                          calls the two above, one step at a time, until the
                          last call only reads and gives the figures, or
                          until the first answer that is not progress. After
                          an interruption the same call goes on from the files.

A refusal before `resume_one` touches no ledger. No figure is given by a call
that sent anything. No card, seed, record or error text is returned or printed.
"""

from dataclasses import astuple, dataclass

from engine.game_engine import Rules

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


_RULES = ("sb", "bb", "ante", "rake_bps", "cap")


def _chain():
    try:
        from .cash_feed import FeedPlan
        from .cash_rebuy import _input_error, check_rebuys
        from .cash_rebuy_resume import resume_one
    except ImportError:
        return None
    return check_rebuys, resume_one, _input_error, FeedPlan


def _ints(value, kind):
    return type(value) is kind and all(type(x) is int for x in value)


def _as_tuples(funding):
    """The funding as the cash-game chain takes it - tuples only - once it is known to be a funding; else as given."""
    return tuple(tuple(pair) for pair in funding) if _funding_error(funding) is None else funding


def _shape_error(dealt):
    """Where the run is not made of what a run is made of - exact types, no bool or float for a number: hand number or 0."""
    if (type(dealt) is not RebuyDealt or type(dealt.hands) is not tuple or type(dealt.rebuys) is not tuple
            or type(dealt.status) is not str or type(dealt.code) is not str):
        return 0
    if dealt.status != COMPLETE or dealt.code != COMPLETE:
        return None  # a refusal carries nothing that is read
    if (not _ints(dealt.bank_cents, tuple) or not _ints(dealt.table_cents, tuple) or type(dealt.rake_cents) is not int
            or any(type(rebuy) is not Rebuy or not _ints(astuple(rebuy), tuple) for rebuy in dealt.rebuys)):
        return 0
    for number, hand in enumerate(dealt.hands, 1):
        if (type(hand) is not dict or any(type(key) is not str for key in hand) or set(hand) != _KEYS
                or type(hand["table"]) is not str or type(hand["hand_no"]) is not int or not _ints(hand["stacks"], list)
                or type(hand["button"]) is not int or type(hand["rules"]) is not Rules):
            return number
    return None


def _run_error(dealt, funding):
    """Why this run is not the one these seats' money gives: (code, hand number), or None."""
    shape = _shape_error(dealt)
    if shape is not None:
        return "bad_type", shape or None
    if dealt.status != COMPLETE or dealt.code != COMPLETE:
        return "batch_rejected", dealt.hand_no if type(dealt.hand_no) is int else None
    if not dealt.hands:
        return "batch_empty", None
    if _funding_error(funding) is not None:
        return "bad_funding", None
    first = dealt.hands[0]
    if len(funding) != len(first["stacks"]):
        return "bad_funding", None
    buyin, bank = [pair[1] for pair in funding], [pair[0] - pair[1] for pair in funding]
    table, rules, button = first["table"], first["rules"], first["button"]
    stacks, rake, rebuys = list(buyin), 0, []
    for number, hand in enumerate(dealt.hands, 1):
        for seat, chips in enumerate(stacks):
            if chips == 0:
                if bank[seat] < buyin[seat]:
                    return "run_differs", number
                rebuys.append(Rebuy(number, seat, buyin[seat], bank[seat], bank[seat] - buyin[seat]))
                bank[seat], stacks[seat] = bank[seat] - buyin[seat], buyin[seat]
        if (hand["table"], hand["hand_no"], hand["stacks"], hand["button"], hand["rules"]) != (table, number, stacks, button, rules):
            return "run_differs", number
        found = audit_record(**hand)
        if not found.ok:
            return found.code, number
        stacks = [row["stack_after"] for row in found.record["seats"]]
        rake += found.record["rake"]
        button = (button + 1) % len(stacks)
    if (dealt.rebuys, dealt.bank_cents, dealt.table_cents, dealt.rake_cents) != (tuple(rebuys), tuple(bank), tuple(stacks), rake):
        return "run_differs", None  # every figure on either side is a whole number of its own type by now
    return None


def advance_rebuy_session(dealt, funding, store, session_id) -> Step:
    """Write the first hand of the run that the source lacks - one, and only of a run that plays again as given."""
    if found := _run_error(dealt, funding):
        return Step("rejected", *found)
    return advance_session(store, session_id, list(dealt.hands))


def _plan_error(dealt, plan, funding, chain):
    """Why this plan is not the plan of this run - asked before anything is written: a fixed code, or None."""
    _, _, input_error, plan_type = chain
    if type(plan) is not plan_type:
        return "bad_plan"
    if found := input_error(plan, funding):
        return found[0]
    if plan.first_hand_seq != 2:  # the rebuy chain books a session from its second sequence only (review 8128229048)
        return "bad_plan"
    first = dealt.hands[0]
    if plan.table_id != first["table"]:
        return "table_mismatch"
    if plan.rules != tuple((name, getattr(first["rules"], name)) for name in _RULES):
        return "rules_mismatch"
    return None if plan.planned_hands == len(dealt.hands) else "hands_not_planned"


def resume_rebuy_checked(dealt, plan, funding, store, ledger, api) -> Booked:
    """One call of `resume_one`, made only when the source holds this run and the chain reads the same rebuys from it."""
    chain = _chain()
    if chain is None:
        return Booked(False, "checks_unavailable")
    check_rebuys, resume_one = chain[:2]
    funding = _as_tuples(funding)
    if found := _run_error(dealt, funding):
        return Booked(False, found[0], "batch", found[1])
    if code := _plan_error(dealt, plan, funding, chain):
        return Booked(False, code, "batch")
    read = check_session(store, plan.session_id, list(dealt.hands))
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
    chain = _chain()
    if chain is None:
        return Settled(False, "checks_unavailable")
    funding = _as_tuples(funding)
    if found := _run_error(dealt, funding):
        return Settled(False, found[0], "batch", found[1])
    if code := _plan_error(dealt, plan, funding, chain):  # before the first write: a hand stored under a wrong plan stays
        return Settled(False, code, "batch")
    stored = booked = 0
    for _ in range(len(dealt.hands) + 1):
        step = advance_rebuy_session(dealt, funding, store, plan.session_id)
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
