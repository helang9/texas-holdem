from dataclasses import dataclass
from random import Random

from .betting_engine import Options, options
from .hand_evaluator import DECK, rank
from .side_pot import settle


@dataclass(frozen=True)
class Rules:
    sb: int = 100
    bb: int = 200
    ante: int = 0
    rake_bps: int = 0
    cap: int = 0

    def __post_init__(self):
        if (
            any(type(x) != int or x < 0 for x in vars(self).values())
            or not 0 < self.sb <= self.bb
            or self.rake_bps > 10000
            or (self.rake_bps and not self.cap)
        ):
            raise ValueError("invalid stakes or rake")


class Hand:
    def __init__(
        self, stacks: list[int], button: int, seed: int, rules: Rules = Rules()
    ):
        self.n = len(stacks)
        if (
            not 2 <= self.n <= 9
            or type(button) != int
            or not 0 <= button < self.n
            or type(seed) != int
            or any(type(x) != int or x <= 0 for x in stacks)
        ):
            raise ValueError("invalid table")
        self.start = tuple(stacks)
        self.rules = rules
        self.button = button
        self.seed = seed
        self.stacks = list(stacks)
        self.live = set(range(self.n))
        self.paid = [0] * self.n
        self.bets = self.paid.copy()
        self.street = 0
        self.history = []
        self.board = ()
        deck = list(DECK)
        Random(seed).shuffle(deck)
        self.deck = tuple(deck)
        sb = (button + (self.n > 2)) % self.n
        bb = (sb + 1) % self.n
        self.holes = [
            tuple(deck[(i - sb) % self.n :: self.n][:2]) for i in range(self.n)
        ]
        k = 2 * self.n
        self.runout = (*deck[k + 1 : k + 4], deck[k + 5], deck[k + 7])
        for i in range(self.n):
            if rules.ante:
                self._post(i, "ante", rules.ante)
        self._post(sb, "sb", rules.sb)
        self._post(bb, "bb", rules.bb)
        self._round(rules.bb)
        self._advance(bb)

    def _post(self, i, action, amount):
        amount = min(self.stacks[i], amount)
        self.stacks[i] -= amount
        self.paid[i] += amount
        if action != "ante":
            self.bets[i] += amount
        self.history.append(
            (self.street, i, action, amount, self.bets[i], sum(self.paid))
        )

    def _round(self, price):
        self.price = price
        self.increment = self.rules.bb
        self.acted = {}
        self.pending = {i for i in self.live if self.stacks[i]}

    def _advance(self, last):
        while len(self.live) > 1:
            active = {i for i in self.live if self.stacks[i]}
            if len(active) == 1 and self.bets[next(iter(active))] >= max(
                self.bets[i] for i in self.live
            ):
                self.pending.clear()
            if self.pending:
                self.actor = min(self.pending, key=lambda i: (i - last - 1) % self.n)
                return
            if self.street == 3:
                break
            self.street += 1
            self.board = self.runout[: self.street + 2]
            self.bets = [0] * self.n
            self._round(0)
            last = self.button
        self.actor = None
        scores = {
            i: rank(self.holes[i], self.board) if len(self.live) > 1 else 0
            for i in self.live
        }
        r = self.rules
        self.awards, self.refunds, self.pots = settle(
            self.paid, scores, self.button, r.rake_bps if self.board else 0, r.cap
        )
        self.stacks = [
            s + a + b for s, a, b in zip(self.stacks, self.awards, self.refunds)
        ]
        self.rake = sum(p.rake for p in self.pots)
        if sum(self.start) != sum(self.stacks) + self.rake:
            raise RuntimeError("chip imbalance")

    def legal(self) -> Options:
        if self.actor is None:
            raise ValueError("hand finished")
        return options(
            self.actor,
            self.bets,
            self.stacks,
            self.live,
            self.price,
            self.increment,
            self.acted,
        )

    def act(self, seat: int, action: str, target: int | None = None):
        if type(seat) != int or seat != self.actor:
            raise ValueError("out of turn")
        menu = self.legal()
        menu.validate(action, target)
        self.pending.remove(seat)
        amount = 0
        if action == "fold":
            self.live.remove(seat)
        elif action == "call":
            amount = menu.call
        elif action == "raise_to":
            amount = target - self.bets[seat]
            self.increment = max(self.increment, target - self.price)
            self.price = target
            self.pending = {i for i in self.live - {seat} if self.stacks[i]}
        self._post(seat, action, amount)
        self.acted[seat] = self.bets[seat]
        self._advance(seat)
