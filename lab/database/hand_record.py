"""Audit record of one hand: JSON round trip and read-only replay check.

A record holds everything needed to deal and play one hand again on the
engine it was made with: versions, table and hand number, starting stacks,
button, full rules, deal seed and the original deck order, the forced bets the
engine posted, every voluntary action, the board that was dealt and each
seat's result. `verify` rebuilds the hand from the opening inputs, replays the
actions one by one and reports the first place where the record and the engine
disagree. It never changes the record, never tries another seed and never
fills in a result.

Records are for the offline referee only. They contain the seed and every
hidden card, so they must not reach a strategy, and the verdict of a check
names the place of a difference without quoting any value.
"""

import hashlib
import json
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path

from engine.game_engine import Hand, Rules
from engine.hand_evaluator import DECK

FORMAT = 1
_ENGINE_FILES = ("betting_engine.py", "game_engine.py", "hand_evaluator.py", "side_pot.py")
_RULE_FIELDS = ("sb", "bb", "ante", "rake_bps", "cap")
_STEP_FIELDS = ("street", "seat", "action", "target", "amount", "street_total", "pot")
_SEAT_FIELDS = ("seat", "contributed", "refunded", "won", "stack_after")
_TOP_FIELDS = (
    "format", "engine", "evaluator", "table", "hand_no", "stacks", "button", "rules",
    "seed", "deck", "forced", "actions", "board", "seats", "rake",
)
_FORCED = ("ante", "sb", "bb")
_VOLUNTARY = ("fold", "check", "call", "raise_to")


def _engine_version() -> str:
    """Fingerprint of the engine sources, with line endings normalised."""
    digest = hashlib.sha256()
    folder = Path(__file__).resolve().parent.parent / "engine"
    for name in _ENGINE_FILES:
        digest.update(name.encode() + b"\0")
        digest.update((folder / name).read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return "sha256:" + digest.hexdigest()


ENGINE = _engine_version()
EVALUATOR = "pokerkit " + metadata.version("pokerkit")


@dataclass(frozen=True)
class Verdict:
    """Outcome of a check. `path` is the first place that differs; no values are quoted."""

    ok: bool
    code: str = "ok"
    path: str = ""


class RecordError(ValueError):
    """A finished hand that cannot be recorded. Carries a code and a place, no values."""

    def __init__(self, code: str, path: str):
        super().__init__(f"{code} at {path}")
        self.code = code
        self.path = path


class _Reject(Exception):
    def __init__(self, code: str, path: str = ""):
        super().__init__(code)
        self.verdict = Verdict(False, code, path)


def _step(entry: tuple, target: int | None) -> dict:
    street, seat, action, amount, street_total, pot = entry
    return {
        "street": street, "seat": seat, "action": action, "target": target,
        "amount": amount, "street_total": street_total, "pot": pot,
    }


def record_hand(hand: Hand, table: str, hand_no: int) -> dict:
    """Record a finished hand played on the current engine."""
    if hand.actor is not None:
        raise ValueError("hand not finished")
    # The history must open with exactly the forced bets the engine posts for
    # these inputs, in the engine's order, and hold only voluntary actions
    # after them. Checked on the original indices, before the two lists are
    # split, so a misplaced entry cannot be sorted back into place.
    posted = Hand(list(hand.start), hand.button, hand.seed, hand.rules).history
    for i, entry in enumerate(hand.history):
        if i < len(posted):
            if tuple(entry) != posted[i]:
                raise RecordError("forced_prefix_mismatch", f"history[{i}]")
        elif len(entry) != 6 or entry[2] not in _VOLUNTARY:
            raise RecordError("forced_after_prefix", f"history[{i}]")
    if len(hand.history) < len(posted):
        raise RecordError("forced_prefix_mismatch", f"history[{len(hand.history)}]")
    steps = [
        _step(e, e[4] if e[2] == "raise_to" else None) for e in hand.history
    ]
    return {
        "format": FORMAT,
        "engine": ENGINE,
        "evaluator": EVALUATOR,
        "table": table,
        "hand_no": hand_no,
        "stacks": list(hand.start),
        "button": hand.button,
        "rules": {k: getattr(hand.rules, k) for k in _RULE_FIELDS},
        "seed": hand.seed,
        "deck": list(hand.deck),
        "forced": [s for s in steps if s["action"] in _FORCED],
        "actions": [s for s in steps if s["action"] not in _FORCED],
        "board": list(hand.board),
        "seats": [
            {
                "seat": i, "contributed": hand.paid[i], "refunded": hand.refunds[i],
                "won": hand.awards[i], "stack_after": hand.stacks[i],
            }
            for i in range(hand.n)
        ],
        "rake": hand.rake,
    }


def dumps(record: dict) -> str:
    """One canonical text per record: sorted keys, no spaces, ASCII."""
    return json.dumps(record, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _no_duplicates(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate key")
        out[key] = value
    return out


def _no_constant(_):
    raise ValueError("not a number")


def loads(text: str) -> dict:
    """Parse a record. Duplicate keys, NaN and Infinity are refused."""
    try:
        record = json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_no_constant)
    except ValueError:
        raise ValueError("not a valid record text") from None
    if type(record) is not dict:
        raise ValueError("not a valid record text")
    return record


def _keys(obj, fields, path):
    if type(obj) is not dict:
        raise _Reject("bad_type", path)
    prefix = path + "." if path else ""
    for name in fields:
        if name not in obj:
            raise _Reject("missing_field", prefix + name)
    for name in obj:
        if name not in fields:
            raise _Reject("unknown_field", path)  # the name itself is not quoted


def _int(value, path, low=0):
    if type(value) is not int:
        raise _Reject("bad_type", path)
    if value < low:
        raise _Reject("bad_value", path)


def _list(value, path):
    if type(value) is not list:
        raise _Reject("bad_type", path)


def _cards(value, path):
    _list(value, path)
    for i, card in enumerate(value):
        if type(card) is not str:
            raise _Reject("bad_type", f"{path}[{i}]")
        if card not in DECK:
            raise _Reject("bad_value", f"{path}[{i}]")


def _step_shape(step, names, path):
    _keys(step, _STEP_FIELDS, path)
    for name in ("street", "seat", "amount", "street_total", "pot"):
        _int(step[name], f"{path}.{name}")
    if type(step["action"]) is not str:
        raise _Reject("bad_type", path + ".action")
    if step["action"] not in names:
        raise _Reject("bad_value", path + ".action")
    if step["target"] is not None:
        _int(step["target"], path + ".target")


def _shape(r: dict):
    """Top level and opening inputs. Steps and results are checked as they are reached."""
    _keys(r, _TOP_FIELDS, "")
    _int(r["format"], "format")
    for name in ("engine", "evaluator", "table"):
        if type(r[name]) is not str:
            raise _Reject("bad_type", name)
    _int(r["hand_no"], "hand_no")
    _list(r["stacks"], "stacks")
    for i, x in enumerate(r["stacks"]):
        _int(x, f"stacks[{i}]")
    _int(r["button"], "button")
    _keys(r["rules"], _RULE_FIELDS, "rules")
    for name in _RULE_FIELDS:
        _int(r["rules"][name], "rules." + name)
    if type(r["seed"]) is not int:
        raise _Reject("bad_type", "seed")
    _cards(r["deck"], "deck")
    if len(r["deck"]) != len(DECK) or len(set(r["deck"])) != len(DECK):
        raise _Reject("bad_value", "deck")
    for name in ("forced", "actions", "board", "seats"):
        _list(r[name], name)


def _result_shape(r: dict):
    _cards(r["board"], "board")
    if len(r["seats"]) != len(r["stacks"]):
        raise _Reject("bad_value", "seats")
    for i, row in enumerate(r["seats"]):
        _keys(row, _SEAT_FIELDS, f"seats[{i}]")
        for name in _SEAT_FIELDS:
            _int(row[name], f"seats[{i}].{name}")
        if row["seat"] != i:
            raise _Reject("bad_value", f"seats[{i}].seat")
    _int(r["rake"], "rake")


def _same(recorded: dict, entry: tuple, target, code: str, path: str):
    expected = _step(entry, target)
    for name in _STEP_FIELDS:
        if recorded[name] != expected[name]:
            raise _Reject(code, f"{path}.{name}")


def _replay(r: dict):
    _shape(r)
    if r["format"] != FORMAT:
        raise _Reject("unsupported_format", "format")
    if r["engine"] != ENGINE:
        raise _Reject("unsupported_engine", "engine")
    if r["evaluator"] != EVALUATOR:
        raise _Reject("unsupported_engine", "evaluator")
    try:
        rules = Rules(**r["rules"])
    except ValueError:
        raise _Reject("invalid_rules", "rules") from None
    if not 2 <= len(r["stacks"]) <= 9:
        raise _Reject("invalid_table", "stacks")
    for i, x in enumerate(r["stacks"]):
        if x <= 0:
            raise _Reject("invalid_table", f"stacks[{i}]")
    if r["button"] >= len(r["stacks"]):
        raise _Reject("invalid_table", "button")
    try:
        hand = Hand(list(r["stacks"]), r["button"], r["seed"], rules)
    except ValueError:
        raise _Reject("invalid_table", "") from None

    for i, card in enumerate(hand.deck):
        if r["deck"][i] != card:
            raise _Reject("deck_mismatch", f"deck[{i}]")

    # Blinds and antes come from the engine and are compared once.
    posted = list(hand.history)
    for i, entry in enumerate(posted):
        if i >= len(r["forced"]):
            raise _Reject("forced_mismatch", f"forced[{i}]")
        _step_shape(r["forced"][i], _FORCED, f"forced[{i}]")
        _same(r["forced"][i], entry, None, "forced_mismatch", f"forced[{i}]")
    if len(r["forced"]) > len(posted):
        raise _Reject("forced_mismatch", f"forced[{len(posted)}]")

    for i, step in enumerate(r["actions"]):
        path = f"actions[{i}]"
        if hand.actor is None:
            raise _Reject("action_after_end", path)
        _step_shape(step, _VOLUNTARY, path)
        if step["seat"] != hand.actor:
            raise _Reject("wrong_actor", path + ".seat")
        if step["street"] != hand.street:
            raise _Reject("wrong_street", path + ".street")
        try:
            hand.act(step["seat"], step["action"], step["target"])
        except ValueError:
            raise _Reject("illegal_action", path) from None
        _same(step, hand.history[-1], step["target"], "history_mismatch", path)
    if hand.actor is not None:
        raise _Reject("not_finished", f"actions[{len(r['actions'])}]")

    _result_shape(r)
    board = list(hand.board)
    for i in range(max(len(board), len(r["board"]))):
        if i >= len(board) or i >= len(r["board"]) or board[i] != r["board"][i]:
            raise _Reject("result_mismatch", f"board[{i}]")
    engine_rows = zip(hand.paid, hand.refunds, hand.awards, hand.stacks)
    for i, values in enumerate(engine_rows):
        for name, value in zip(_SEAT_FIELDS[1:], values):
            if r["seats"][i][name] != value:
                raise _Reject("result_mismatch", f"seats[{i}].{name}")
    if r["rake"] != hand.rake:
        raise _Reject("result_mismatch", "rake")


def verify(record: dict) -> Verdict:
    """Replay a record on the engine. The record is only read."""
    try:
        _replay(record)
    except _Reject as stop:
        return stop.verdict
    return Verdict(True)


def verify_text(text: str) -> Verdict:
    try:
        record = loads(text)
    except ValueError:
        return Verdict(False, "bad_text")
    return verify(record)
