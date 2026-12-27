"""CASH-01 step 3: a stand-in referee that seats one `SeatAgent` at each seat and plays a hand on the engine.

For tests and offline runs with virtual chips only. `view_of` is the one place
that reads the engine's hand for a seat, and it reads what that seat may see:
its own two cards, the board, the chips, the actions so far and what it may do.
The view is handed over as JSON text and the answer comes back as JSON text, so
no object of the engine reaches a policy. `PolicyReferee` has the call
signature of the referee of D02-04G and returns the nine-item report.

An answer for another seat or turn, an unknown action or an illegal one raises;
a caller such as `deal_session` turns that into its fixed refusal.
"""

import json
from dataclasses import asdict

from engine.game_engine import Hand

from .seat_policy import VIEW_KEYS


def view_of(hand: Hand, seat: int, turn: int) -> dict:
    """What `seat` may see of `hand` when it is to act; `turn` counts the decisions of the hand from 0."""
    if hand.actor != seat:
        raise ValueError("out of turn")
    menu = hand.legal()
    view = {
        "seat": seat, "turn": turn, "button": hand.button, "street": hand.street,
        "hole": list(hand.holes[seat]), "board": list(hand.board),
        "stacks": list(hand.stacks), "live": sorted(hand.live), "paid": list(hand.paid), "bets": list(hand.bets),
        "history": [list(row) for row in hand.history], "rules": asdict(hand.rules),
        "legal": {"call": menu.call, "minimum": menu.minimum, "maximum": menu.maximum},
    }
    assert tuple(view) == VIEW_KEYS
    return view


class PolicyReferee:
    """`agents[i]` plays seat i in every hand. The views and answers of the last hand are kept for tests."""

    def __init__(self, agents):
        self.agents, self.calls, self.talk = list(agents), [], []

    def __call__(self, hand_no, stacks, button, *, rules, deal_seed):
        if len(stacks) != len(self.agents):
            raise ValueError("seats")
        self.calls.append((hand_no, tuple(stacks), button, rules, deal_seed))
        self.talk = []
        hand = Hand(list(stacks), button, deal_seed, rules)
        could, did, turn = [0] * hand.n, [0] * hand.n, 0
        while hand.actor is not None:
            seat = hand.actor
            asked = json.dumps(view_of(hand, seat, turn), separators=(",", ":"))
            answer = self.agents[seat].act(asked)
            self.talk.append((asked, answer))
            reply = json.loads(answer)
            if type(reply) is not dict or set(reply) != {"seat", "turn", "action", "target"} \
                    or (reply["seat"], reply["turn"]) != (seat, turn):
                raise ValueError("bad_reply")
            could[seat] += hand.legal().minimum is not None
            if reply["action"] == "raise_to":
                hand.act(seat, "raise_to", reply["target"])
                did[seat] += 1
            elif reply["target"] is None and reply["action"] in ("fold", "check", "call"):
                hand.act(seat, reply["action"])
            else:
                raise ValueError("bad_reply")
            turn += 1
        return {"history": tuple(hand.history), "board": hand.board, "rake": hand.rake,
                "stacks": tuple(hand.stacks), "awards": tuple(hand.awards), "refunds": tuple(hand.refunds),
                "net": tuple(a - b for a, b in zip(hand.stacks, hand.start, strict=True)),
                "raise_opportunities": tuple(could), "raises": tuple(did)}
