"""CASH-03A, second part: what each seat was shown and answered, and the hand rebuilt from it.

Issue #1, comment 8142605557. NOT RELEASED: fixed small fixtures, offline.

A full flow keeps, for every hand it deals, the talk of that hand: each view
a seat was handed and the answer it gave, in order. `rebuild` takes a hand
that was checked (`referee_deal._one_hand`) and its talk and plays the hand
again on the engine alone - no agent, no stream, no referee of the flow:

  * the deck comes from the hand's own seed, stacks, button and rules;
  * at every turn the view the engine gives the seat to act must be, to the
    byte, the view that was recorded - so a view with another seat's cards,
    a seed, or anything else the seat may not see is not a view of this hand;
  * the answer recorded is read as the referee reads one, and played;
  * the hand must end with the talk, and its history, stacks, rake and net
    must be the checked record's.

What comes out is seat by seat: the net after rake, the raises and the
chances to raise, and a digest of the seat's own decisions. A talk with one
answer changed, one hand left out, or another hand's talk is refused - also
when the totals still add up.
"""

import hashlib
import json
from dataclasses import dataclass

from agents.seat_table import VIEW_KEYS, read_reply, view_of
from engine.game_engine import Hand


class BadEvidence(Exception):
    """The talk is not this hand's; `code` says why."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Rebuilt:
    hand_no: int
    net: tuple[int, ...]  # after rake, seat by seat: closing stack less opening stack
    rake: int
    raises: tuple[int, ...]
    raise_opportunities: tuple[int, ...]
    decisions: tuple[str, ...]  # seat by seat: a digest of every view it was handed and every answer it gave, in order


def rebuild(hand, talk) -> Rebuilt:
    try:
        stacks, report = list(hand["stacks"]), hand["report"]
        engine = Hand(list(stacks), hand["button"], hand["seed"], hand["rules"])
        seats = range(len(stacks))
    except Exception:  # noqa: BLE001 - a hand that cannot be set up is no hand
        raise BadEvidence("bad_hand") from None
    if type(talk) not in (tuple, list) or any(type(row) not in (tuple, list) or len(row) != 2 for row in talk):
        raise BadEvidence("bad_talk")
    could, did, said = [0 for _ in seats], [0 for _ in seats], [hashlib.sha256() for _ in seats]
    for asked, answer in talk:
        seat = engine.actor
        if seat is None:
            raise BadEvidence("talk_too_long")
        view = view_of(engine, seat)
        if tuple(view) != VIEW_KEYS or type(asked) is not str or asked != json.dumps(view, separators=(",", ":")):
            raise BadEvidence("view_differs")
        try:
            action, target = read_reply(answer, seat, len(engine.history))
            could[seat] += engine.legal().minimum is not None
            if action == "raise_to":
                engine.act(seat, "raise_to", target)
                did[seat] += 1
            else:
                engine.act(seat, action)
        except Exception:  # noqa: BLE001 - whatever the reading or the engine raised, its text is not passed on
            raise BadEvidence("answer_refused") from None
        said[seat].update(json.dumps([asked, answer]).encode())
    if engine.actor is not None:
        raise BadEvidence("talk_too_short")
    net = tuple(after - before for after, before in zip(engine.stacks, stacks, strict=True))
    try:
        same = (tuple(engine.history) == tuple(report["history"]) and tuple(engine.stacks) == tuple(report["stacks"])
                and engine.rake == report["rake"] and net == tuple(report["net"]) and tuple(did) == tuple(report["raises"])
                and tuple(could) == tuple(report["raise_opportunities"]))
    except Exception:  # noqa: BLE001
        same = False
    if not same:
        raise BadEvidence("record_differs")
    return Rebuilt(hand["hand_no"], net, engine.rake, tuple(did), tuple(could), tuple(one.hexdigest() for one in said))


def rebuild_run(hands, talks) -> tuple:
    """Every hand of a run rebuilt, in order: one talk a hand, numbered 1, 2, 3 ... - or BadEvidence."""
    if type(hands) not in (tuple, list) or type(talks) not in (tuple, list) or len(hands) != len(talks) or not hands:
        raise BadEvidence("hands_and_talks_differ")
    found = tuple(rebuild(hand, talk) for hand, talk in zip(hands, talks, strict=True))
    if [one.hand_no for one in found] != list(range(1, len(found) + 1)):
        raise BadEvidence("hands_not_in_order")
    return found


def totals(rebuilt) -> dict:
    """Seat by seat over the run: net after rake, raises, chances; and the rake."""
    seats = range(len(rebuilt[0].net))
    return {"net": tuple(sum(one.net[seat] for one in rebuilt) for seat in seats),
            "raises": tuple(sum(one.raises[seat] for one in rebuilt) for seat in seats),
            "raise_opportunities": tuple(sum(one.raise_opportunities[seat] for one in rebuilt) for seat in seats),
            "rake": sum(one.rake for one in rebuilt)}
