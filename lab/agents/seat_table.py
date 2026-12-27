"""CASH-01 step 3: a stand-in referee that seats one `SeatAgent` at each seat and plays a hand on the engine.

For tests and offline runs with virtual chips only. `view_of` is the one place
that reads the engine's hand for a seat, and it reads what that seat may see:
its own two cards, the board, the chips, the actions so far and what it may do.
The view is handed over as JSON text and the answer comes back as JSON text, so
no object of the engine reaches a policy. `PolicyReferee` has the call
signature of the referee of D02-04G and returns the nine-item report.

`turn` is the length of the hand's history when the seat is asked - antes and
blinds are rows of it - as the referee of D01 counts it (review 8127794620).
An answer is read as that referee reads it: at most 512 bytes, each key once,
seat and turn whole numbers equal to those asked. An answer for another seat
or turn, an unknown action or an illegal one raises, and so does a table at
which one agent object would sit at two seats or at a seat other than the one
it has already played (review 8128229048: to change seats, build new agents
from the snapshots, each with a stream of its own); a caller such as
`deal_session` turns that into its fixed refusal.
"""

import json
from dataclasses import asdict

from engine.game_engine import Hand

from .seat_policy import VIEW_KEYS

REPLY_KEYS = ("seat", "turn", "action", "target")
REPLY_LIMIT = 512  # bytes of UTF-8, as the referee of D01 allows


def view_of(hand: Hand, seat: int) -> dict:
    """What `seat` may see of `hand` when it is to act. `turn` is the length of the history, antes and blinds included."""
    if hand.actor != seat:
        raise ValueError("out of turn")
    menu = hand.legal()
    view = {
        "seat": seat, "turn": len(hand.history), "button": hand.button, "street": hand.street,
        "hole": list(hand.holes[seat]), "board": list(hand.board),
        "stacks": list(hand.stacks), "live": sorted(hand.live), "paid": list(hand.paid), "bets": list(hand.bets),
        "history": [list(row) for row in hand.history], "rules": asdict(hand.rules),
        "legal": {"call": menu.call, "minimum": menu.minimum, "maximum": menu.maximum},
    }
    assert tuple(view) == VIEW_KEYS
    return view


def _unique(pairs):
    made = dict(pairs)
    if len(made) != len(pairs):
        raise ValueError("bad_reply")
    return made


def read_reply(answer, seat: int, turn: int):
    """(action, target) of an answer that is exactly one reply for this seat and turn; anything else raises.

    At most 512 bytes of UTF-8, one JSON object, the four keys once each, seat
    and turn whole numbers (1.0 and True are not) equal to those asked, a known
    action, and a whole-number target for `raise_to` and none otherwise.
    """
    try:
        if type(answer) is not str or len(answer.encode("utf-8")) > REPLY_LIMIT:
            raise ValueError
        reply = json.loads(answer, object_pairs_hook=_unique)
        if type(reply) is not dict or set(reply) != set(REPLY_KEYS):
            raise ValueError
        if type(reply["seat"]) is not int or type(reply["turn"]) is not int or (reply["seat"], reply["turn"]) != (seat, turn):
            raise ValueError
        action, target = reply["action"], reply["target"]
        if type(action) is not str or action not in ("fold", "check", "call", "raise_to"):
            raise ValueError
        if (type(target) is not int) if action == "raise_to" else (target is not None):
            raise ValueError
    except (ValueError, RecursionError):
        raise ValueError("bad_reply") from None
    return action, target


def _own(agents):
    """The agents, if every seat has an agent of its own: one object at two seats would be shown both seats' cards."""
    agents = list(agents)
    if len({id(agent) for agent in agents}) != len(agents):
        raise ValueError("shared_agent")
    for seat, agent in enumerate(agents):  # an agent that has sat elsewhere brings that seat's memory and stream
        if getattr(agent, "seat", None) not in (None, seat):
            raise ValueError("moved_agent")
    return agents


class PolicyReferee:
    """`agents[i]` plays seat i in every hand. The views and answers of the last hand are kept for tests."""

    def __init__(self, agents):
        self.agents, self.calls, self.talk = _own(agents), [], []

    def __call__(self, hand_no, stacks, button, *, rules, deal_seed):
        agents = _own(self.agents)  # asked again at every hand, before any view is handed out
        if len(stacks) != len(agents):
            raise ValueError("seats")
        self.calls.append((hand_no, tuple(stacks), button, rules, deal_seed))
        self.talk = []
        hand = Hand(list(stacks), button, deal_seed, rules)
        could, did = [0] * hand.n, [0] * hand.n
        while hand.actor is not None:
            seat, turn = hand.actor, len(hand.history)
            asked = json.dumps(view_of(hand, seat), separators=(",", ":"))
            answer = agents[seat].act(asked)
            self.talk.append((asked, answer))
            action, target = read_reply(answer, seat, turn)
            could[seat] += hand.legal().minimum is not None
            if action == "raise_to":
                hand.act(seat, "raise_to", target)
                did[seat] += 1
            else:
                hand.act(seat, action)
        return {"history": tuple(hand.history), "board": hand.board, "rake": hand.rake,
                "stacks": tuple(hand.stacks), "awards": tuple(hand.awards), "refunds": tuple(hand.refunds),
                "net": tuple(a - b for a, b in zip(hand.stacks, hand.start, strict=True)),
                "raise_opportunities": tuple(could), "raises": tuple(did)}
