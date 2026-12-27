"""D02-04G: a fixed-seat cash game dealt hand after hand by the referee, in memory.

Issue #1, comment 8090963445. The referee plays one hand at a call, and
`advance_cash_session` (D02-04F) needs every hand's opening and report before
it writes the first. `deal_session` makes that list: from the opening of the
first hand and a finite list of deal seeds it calls the referee once for each
hand, checks the report with `audit_record` before the next hand is opened,
carries each seat's checked closing stack into the next hand and moves the
button one seat on, wrapping round.

The referee is a trusted callable `deal(hand_no, stacks, button, *, rules,
deal_seed)` that returns the nine-item report as a plain dict. It is given
that hand's values only: no later seed, no earlier report, no store. Who sits
where and each seat's own random numbers are kept by whatever wraps the
referee, not here.

The opening and every seed are checked before the referee is called at all: the
table's name must be one the session entries take (text, not empty, encodable), a
seed is a whole number, not a bool and not negative, and none is made up for
one left out. The seeds are taken once, before that check, and the list given is
not read again: a list changed while a hand is played changes no later hand
(review 8095545472). No seeds gives an empty list and no call. A hand that leaves a
seat without chips is kept; if seeds are still to be used the answer is
`segment_boundary` with the number of the first hand not opened - nothing is
topped up or bought back, and whose chips come next is not judged. A call that
fails, or a report that is not the hand the engine plays, stops everything at
once: no retry, no later call, and no hands returned, with a fixed code and
the hand number.

Nothing here reads or writes a store, and nothing given is changed. Every
hand returned is held in containers of its own. The hands hold the seeds and
are for the referee's side only; printing a result shows none of them.
"""

import copy
from dataclasses import dataclass, field

from .referee_record import _opening, _Stop, _whole, _writable, audit_record
from .referee_submit import _name_error

COMPLETE, BOUNDARY, REJECTED = "complete", "segment_boundary", "rejected"


@dataclass(frozen=True)
class Dealt:
    """`hands` is the list for `advance_cash_session`: all of them when complete, those before a boundary, or none.

    `hand_no` is the first hand not opened at a boundary, and in a refusal the
    hand whose seed, call or report was at fault (None for the opening).
    """

    status: str
    code: str
    hand_no: int | None = None
    hands: tuple = field(default=(), repr=False)  # they hold the seeds: never printed


def _refused(code, hand_no=None):
    return Dealt(REJECTED, code, hand_no)


def _plan_error(table, stacks, button, rules, seeds, deal):
    """Why nothing may be dealt from this opening and these seeds: (code, hand number), or None."""
    if type(seeds) not in (list, tuple) or not callable(deal):
        return "bad_type", None
    if code := _name_error(table):  # the table's name as the session entries take it, or the run could not be used
        return code, None
    try:
        _opening(table, 1, stacks, button, rules, 0)
        _writable(len(seeds), "hand_no")
    except _Stop as stop:
        return stop.found.code, None
    for number, seed in enumerate(seeds, 1):
        try:
            _whole(seed, "seed", 0)
            _writable(seed, "seed")
        except _Stop as stop:
            return stop.found.code, number
    return None


def _fixed(seeds):
    """The seeds as they are now, held apart: what is checked is what is dealt, whatever becomes of the list given."""
    return tuple(seeds) if type(seeds) in (list, tuple) else seeds


def _one_hand(table, number, stacks, button, rules, seed, deal):
    """One call of the referee, checked: (the hand, closing stacks, rake), or the fixed code of what went wrong."""
    try:
        report = copy.deepcopy(deal(number, list(stacks), button, rules=rules, deal_seed=seed))
    except Exception:  # noqa: BLE001 - whatever the referee raised, its text is not passed on
        return "deal_failed"
    found = audit_record(table, number, list(stacks), button, rules, seed, report)
    if not found.ok:
        return found.code
    hand = {"table": table, "hand_no": number, "stacks": list(stacks), "button": button,
            "rules": rules, "seed": seed, "report": report}
    return hand, [row["stack_after"] for row in found.record["seats"]], found.record["rake"]


def deal_session(table, stacks, button, rules, seeds, deal) -> Dealt:
    """Deal one hand for each seed, each checked before the next; all of them or none, but for a boundary."""
    seeds = _fixed(seeds)
    if found := _plan_error(table, stacks, button, rules, seeds, deal):
        return _refused(*found)
    stacks, hands = list(stacks), []
    for number, seed in enumerate(seeds, 1):
        if 0 in stacks:
            return Dealt(BOUNDARY, BOUNDARY, number, tuple(hands))
        dealt = _one_hand(table, number, stacks, button, rules, seed, deal)
        if type(dealt) is str:
            return _refused(dealt, number)
        hand, stacks, _ = dealt
        hands.append(hand)
        button = (button + 1) % len(stacks)
    return Dealt(COMPLETE, COMPLETE, None, tuple(hands))
