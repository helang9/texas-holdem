"""CASH-01 step 3: two seat policies that decide from their own seat's view, a frozen snapshot and a stream of their own.

Issue #1, comment 8126962273. Offline, virtual chips. A policy is handed one
JSON text for each decision - the view the referee gives that seat:

    seat, turn, button, street, hole, board, stacks, live, paid, bets,
    history, rules, legal            (legal: call, minimum, maximum)

`turn` is the number of rows in `history`, antes and blinds included; a view
whose turn is anything else is refused.

and answers one JSON text: seat, turn, action, target. `raise_to` carries the
total for this street as its target; fold, check and call carry null. A view
with any other key - a deck, a seed, another seat's cards - is refused, so
nothing outside the view can be read by mistake. Nothing here imports the
engine, a store or a referee.

`pressure`  the candidate. Whether it raises depends on the situation in the
            view: its cards with the board, the price and the pot, how many
            opponents are still in, whether somebody has raised on this
            street and how often that seat has been seen to raise, and how
            many big blinds it has behind (a short stack raises all in).
`station`   the control, written separately: it calls by the price alone
            and raises only its strongest hands, by the minimum.

Every parameter is a whole number (basis points or big blinds) held in a
`Snapshot`, whose canonical text and SHA-256 name it; a snapshot loaded from
its text decides exactly as the one it was written from. A `SeatAgent` is one
snapshot at one seat with a random stream of its own, drawn from exactly once
a decision whatever is decided, and a memory of its own of what it has seen
other seats do. It counts the decisions in which it had the right to raise
and those in which it raised; with no such decision the rate is None, not 0.

These are fixed rules with frozen numbers. Nothing here learns, and a fixed
test role is not a trained model.
"""

import hashlib
import json
from dataclasses import dataclass
from fractions import Fraction
from random import Random

VIEW_KEYS = ("seat", "turn", "button", "street", "hole", "board", "stacks", "live", "paid", "bets", "history", "rules",
             "legal")
LEGAL_KEYS = ("call", "minimum", "maximum")
RULE_KEYS = ("sb", "bb", "ante", "rake_bps", "cap")
PARAMETERS = {
    "pressure": ("open_bps", "reraise_bps", "multiway_bps", "versus_raiser_bps", "bluff_bps", "call_margin_bps",
                 "raise_pot_bps", "short_stack_bb"),
    "station": ("call_price_bps", "call_strength_bps", "raise_bps"),
}
_LIMIT = 1_000_000
_RANKS = "23456789TJQKA"


class BadView(ValueError):
    """The text is not a view this policy may decide from; the message names no card and no amount."""


class BadSnapshot(ValueError):
    pass


# ------------------------------------------------------------------------------ snapshot


@dataclass(frozen=True)
class Snapshot:
    kind: str
    params: tuple[tuple[str, int], ...]

    def __post_init__(self):
        names = PARAMETERS.get(self.kind) if type(self.kind) is str else None
        if (names is None or type(self.params) is not tuple
                or any(type(pair) is not tuple or len(pair) != 2 for pair in self.params)
                or tuple(name for name, _ in self.params) != names
                or any(type(value) is not int or not 0 <= value <= _LIMIT for _, value in self.params)):
            raise BadSnapshot("bad_snapshot")

    def text(self) -> str:
        return json.dumps({"kind": self.kind, "params": dict(self.params)}, sort_keys=True, separators=(",", ":"))

    @property
    def id(self) -> str:
        return hashlib.sha256(self.text().encode()).hexdigest()

    def get(self, name: str) -> int:
        return dict(self.params)[name]

    def changed(self, name: str, value: int) -> "Snapshot":
        """A new snapshot that differs in this one parameter."""
        if name not in PARAMETERS[self.kind]:
            raise BadSnapshot("bad_snapshot")
        return Snapshot(self.kind, tuple((n, value if n == name else v) for n, v in self.params))


def snapshot(kind: str, **params: int) -> Snapshot:
    names = PARAMETERS.get(kind) if type(kind) is str else None
    if names is None or set(params) != set(names):
        raise BadSnapshot("bad_snapshot")
    return Snapshot(kind, tuple((name, params[name]) for name in names))


def load_snapshot(text: str) -> Snapshot:
    """The snapshot of a canonical text, and of nothing else: what is loaded is byte for byte what was written."""
    try:
        if type(text) is not str:
            raise BadSnapshot("bad_snapshot")
        raw = json.loads(text)
        if type(raw) is not dict or set(raw) != {"kind", "params"} or type(raw["params"]) is not dict:
            raise BadSnapshot("bad_snapshot")
        found = snapshot(raw["kind"], **raw["params"])
    except (ValueError, TypeError) as fault:
        raise BadSnapshot("bad_snapshot") from fault
    if found.text() != text:
        raise BadSnapshot("bad_snapshot")
    return found


PRESSURE = snapshot("pressure", open_bps=5200, reraise_bps=8200, multiway_bps=400, versus_raiser_bps=2000,
                    bluff_bps=800, call_margin_bps=500, raise_pot_bps=7500, short_stack_bb=12)
STATION = snapshot("station", call_price_bps=3400, call_strength_bps=6000, raise_bps=9300)


# ---------------------------------------------------------------------------------- view


def _whole(value, low=0):
    return type(value) is int and value >= low


def _cards(value, counts):
    return (type(value) is list and len(value) in counts
            and all(type(c) is str and len(c) == 2 and c[0] in _RANKS and c[1] in "cdhs" for c in value))


def parse_view(text: str) -> dict:
    """The view as a dict, if it is exactly one seat's view and it is that seat's turn to act."""
    try:
        view = json.loads(text) if type(text) is str else None
    except ValueError:
        view = None
    if type(view) is not dict or set(view) != set(VIEW_KEYS):
        raise BadView("bad_view")
    n = len(view["stacks"]) if type(view["stacks"]) is list else 0
    rules, legal = view["rules"], view["legal"]
    per_seat = all(type(view[k]) is list and len(view[k]) == n and all(_whole(x) for x in view[k])
                   for k in ("stacks", "paid", "bets"))
    if not (2 <= n <= 9 and per_seat and _whole(view["seat"]) and view["seat"] < n and _whole(view["turn"])
            and _whole(view["button"]) and view["button"] < n and view["street"] in (0, 1, 2, 3)
            and type(view["street"]) is int and _cards(view["hole"], (2,)) and _cards(view["board"], (0, 3, 4, 5))
            and len(set(view["hole"] + view["board"])) == 2 + len(view["board"])
            and type(view["live"]) is list and all(_whole(s) and s < n for s in view["live"])
            and view["live"] == sorted(set(view["live"])) and view["seat"] in view["live"]
            and type(rules) is dict and set(rules) == set(RULE_KEYS) and all(_whole(v) for v in rules.values())
            and rules["bb"] > 0
            and type(legal) is dict and set(legal) == set(LEGAL_KEYS) and _whole(legal["call"])
            and type(view["history"]) is list and view["turn"] == len(view["history"])):
        raise BadView("bad_view")
    low, high = legal["minimum"], legal["maximum"]
    if (low is None) != (high is None) or (low is not None and not (_whole(low, 1) and _whole(high, low))):
        raise BadView("bad_view")
    for row in view["history"]:
        if not (type(row) is list and len(row) == 6 and type(row[2]) is str
                and all(_whole(x) for x in (*row[:2], *row[3:])) and row[1] < n):
            raise BadView("bad_view")
    return view


def strength_bps(hole, board) -> int:
    """How good this seat's own cards are with the board, 0 to 10000, from the cards in the view alone."""
    ranks = sorted((_RANKS.index(c[0]) for c in hole), reverse=True)
    high, low = ranks
    if not board:
        if high == low:
            return min(10000, 6200 + 300 * high)
        score = 1500 + 260 * high + 120 * low
        score += 500 * (hole[0][1] == hole[1][1])
        score += {1: 350, 2: 200, 3: 80}.get(high - low, 0)
        return min(score, 9000)
    cards = [*hole, *board]
    count = {}
    for c in cards:
        count[c[0]] = count.get(c[0], 0) + 1
    mine = {c[0] for c in hole}
    suits = {}
    for c in cards:
        suits[c[1]] = suits.get(c[1], 0) + 1
    values = {_RANKS.index(c[0]) for c in cards} | ({-1} if any(c[0] == "A" for c in cards) else set())
    run = max(sum(1 for k in range(5) if start + k in values) for start in range(-1, 9))
    flush, flush_draw = max(suits.values()) >= 5, max(suits.values()) == 4 and len(board) < 5
    straight, straight_draw = run == 5, run == 4 and len(board) < 5
    groups = sorted(count.values(), reverse=True)
    own = max((count[r] for r in mine), default=1)  # the best group one of this seat's cards belongs to
    board_ranks = [_RANKS.index(c[0]) for c in board]
    if groups[0] == 4 and own == 4 or (groups[0] == 3 and groups[1] >= 2 and own >= 2):
        score = 9800
    elif flush and any(suits[c[1]] >= 5 for c in hole):
        score = 9400
    elif straight:
        score = 9000
    elif own == 3:
        score = 8600
    elif own == 2 and sum(1 for r in mine if count[r] == 2) == 2 and hole[0][0] != hole[1][0]:
        score = 8000
    elif own == 2:
        pair = max(_RANKS.index(r) for r in mine if count[r] == 2)
        score = 5200 + 150 * pair + (900 if pair >= max(board_ranks) else 0)
    else:
        score = 1200 + 120 * high + 40 * low
    score += 900 * flush_draw + 700 * straight_draw
    return min(score, 10000)


# --------------------------------------------------------------------------------- agent


class SeatAgent:
    """One snapshot at one seat: its own stream, its own memory, its own counts. Nothing is shared between agents."""

    def __init__(self, frozen: Snapshot, stream_seed: int):
        if type(frozen) is not Snapshot or type(stream_seed) is not int:
            raise BadSnapshot("bad_snapshot")
        self.snapshot = frozen
        self._stream = Random(stream_seed)
        self.seat = None  # the seat of the first view; an agent is one seat's for as long as it lives
        self._seen = ()  # the history of the hand in progress, as far as this agent has been shown it
        self._acts = {}  # seat -> [voluntary actions seen, raises seen], other seats only
        self.raise_opportunities = 0
        self.raises = 0

    def raise_rate(self):
        """Raises over the decisions in which a raise was allowed; None when there was no such decision."""
        return Fraction(self.raises, self.raise_opportunities) if self.raise_opportunities else None

    def memory(self):
        return {seat: tuple(pair) for seat, pair in sorted(self._acts.items())}

    def _remember(self, view):
        history = tuple(tuple(row) for row in view["history"])
        same_hand = len(history) > len(self._seen) and history[:len(self._seen)] == self._seen
        fresh = history[len(self._seen):] if same_hand else history  # a history that does not go on is a new hand
        for _, seat, action, *_ in fresh:
            if seat != view["seat"] and action in ("fold", "check", "call", "raise_to"):
                pair = self._acts.setdefault(seat, [0, 0])
                pair[0] += 1
                pair[1] += action == "raise_to"
        self._seen = history

    def act(self, text: str) -> str:
        view = parse_view(text)
        if self.seat not in (None, view["seat"]):  # what it remembers of the others would include its new self
            raise BadView("seat_changed")
        self.seat = view["seat"]
        self._remember(view)
        draw = self._stream.randrange(10000)  # one draw a decision, whatever is decided
        decide = _pressure if self.snapshot.kind == "pressure" else _station
        action, target = decide(view, dict(self.snapshot.params), draw, self._acts)
        legal = view["legal"]
        if legal["minimum"] is not None:
            self.raise_opportunities += 1
            self.raises += action == "raise_to"
        elif action == "raise_to":  # never: both policies ask the view first
            raise AssertionError("raise without the right to raise")
        return json.dumps({"seat": view["seat"], "turn": view["turn"], "action": action, "target": target},
                          separators=(",", ":"))


def _passive(view, wanted):
    """Call or check if `wanted`, else fold - but never fold what costs nothing."""
    if view["legal"]["call"] == 0:
        return "check", None
    return ("call", None) if wanted else ("fold", None)


def _pressure(view, p, draw, acts):
    seat, legal, bb = view["seat"], view["legal"], view["rules"]["bb"]
    strength = strength_bps(view["hole"], view["board"])
    pot, call = sum(view["paid"]), legal["call"]
    opponents = len(view["live"]) - 1
    raisers = [row[1] for row in view["history"] if row[0] == view["street"] and row[2] == "raise_to" and row[1] != seat]
    if legal["minimum"] is not None:
        if raisers:
            done, raised = acts.get(raisers[-1], (0, 0))
            rate = raised * 10000 // done if done else 5000  # nothing seen of that seat: neither tight nor loose
            bar = p["reraise_bps"] + p["versus_raiser_bps"] * (5000 - rate) // 10000
            bluff = 0
        else:
            bar, bluff = p["open_bps"] + p["multiway_bps"] * max(opponents - 1, 0), p["bluff_bps"]
        if strength >= bar or draw < bluff:
            behind = view["bets"][seat] + view["stacks"][seat]
            if behind <= p["short_stack_bb"] * bb:
                return "raise_to", legal["maximum"]
            target = view["bets"][seat] + call + (pot + call) * p["raise_pot_bps"] // 10000
            return "raise_to", max(legal["minimum"], min(legal["maximum"], target))
    price = call * 10000 // (pot + call) if call else 0
    return _passive(view, strength >= price + p["call_margin_bps"])


def _station(view, p, draw, acts):
    legal = view["legal"]
    strength = strength_bps(view["hole"], view["board"])
    if legal["minimum"] is not None and strength >= p["raise_bps"]:
        return "raise_to", legal["minimum"]
    pot, call = sum(view["paid"]), legal["call"]
    price = call * 10000 // (pot + call) if call else 0
    return _passive(view, price <= p["call_price_bps"] or strength >= p["call_strength_bps"])
