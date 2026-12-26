"""A referee's report of one hand turned into an audit record that has been checked.

The referee plays a hand and reports what every seat could see of it: the
history line by line, the board, and each seat's result and raise counts.
That report holds no seed and no deck. `audit_record` takes it together with
the opening the referee dealt from (table, hand number, starting stacks,
button, rules and the deal seed), plays the hand again on the engine from
that opening, line by line, and returns an audit record only when every line
and all nine items of the report are what the engine gives and the record
passes `hand_record.verify` and its text reads back as the same record.
The report is read in the order the hand happened, so the first place that
differs is the earliest one.

It works in memory only. It shows that the report agrees with the opening it
was given, and nothing more: a hand that never reaches the flop reads the
same under any seed, so the seed is never guessed or searched for. A refusal
carries a code and the first place that differs, never a value, and no part
of a record. Only a record that passed holds the seed and the deck; it is for
the offline audit and must not reach a strategy, an error text or a log.
"""

import json
from dataclasses import dataclass, field

from engine.game_engine import Hand, Rules

from .hand_record import (
    _FORCED,
    _RULE_FIELDS,
    _VOLUNTARY,
    dumps,
    loads,
    record_hand,
    verify,
)

_REPORT_FIELDS = (
    "history", "board", "rake", "stacks", "awards", "refunds", "net", "raise_opportunities", "raises",
)
_LINE_FIELDS = ("street", "seat", "action", "amount", "street_total", "pot")
_PER_SEAT = ("stacks", "awards", "refunds", "net", "raise_opportunities", "raises")


@dataclass(frozen=True)
class Conversion:
    """`record` is the audit record when `ok`, else None. `path` is the first place that differs."""

    ok: bool
    code: str = "ok"
    path: str = ""
    record: dict | None = field(default=None, repr=False)  # holds the seed and the deck: never printed


class _Stop(Exception):
    def __init__(self, code, path):
        super().__init__(code)
        self.found = Conversion(False, code, path)


def _whole(value, path, low=None):
    if type(value) is not int:  # a bool is not a number here
        raise _Stop("bad_type", path)
    if low is not None and value < low:
        raise _Stop("bad_value", path)


def _writable(value, path):
    """The value must come back from the record's text as it went in.

    A whole number too long for the text, or a name whose characters the text
    would join into others, makes a record that cannot be written or that
    reads back as another hand's.
    """
    try:
        if json.loads(json.dumps(value)) == value:
            return
    except ValueError:
        pass
    raise _Stop("unwritable", path)


def _row(value, path):
    if type(value) not in (tuple, list):
        raise _Stop("bad_type", path)
    return value


def _opening(table, hand_no, stacks, button, rules, seed):
    if type(table) is not str:
        raise _Stop("bad_type", "table")
    _writable(table, "table")
    _whole(hand_no, "hand_no", 0)
    _writable(hand_no, "hand_no")
    for i, chips in enumerate(_row(stacks, "stacks")):
        _whole(chips, f"stacks[{i}]")
        _writable(chips, f"stacks[{i}]")
    _whole(button, "button", 0)
    if type(rules) is not Rules:
        raise _Stop("bad_type", "rules")
    _whole(seed, "seed", 0)  # the seed the referee dealt from: required, never guessed
    _writable(seed, "seed")
    try:
        rules = Rules(**{name: getattr(rules, name) for name in _RULE_FIELDS})
    except ValueError:
        raise _Stop("invalid_rules", "rules") from None
    for name in _RULE_FIELDS:
        _writable(getattr(rules, name), f"rules.{name}")
    if not 2 <= len(stacks) <= 9:
        raise _Stop("invalid_table", "stacks")
    for i, chips in enumerate(stacks):
        if chips <= 0:
            raise _Stop("invalid_table", f"stacks[{i}]")
    if button >= len(stacks):
        raise _Stop("invalid_table", "button")
    try:
        return Hand(list(stacks), button, seed, rules)
    except ValueError:
        raise _Stop("invalid_table", "") from None


def _shape(report):
    """The nine items and nothing else. Lines and results are checked as they are reached."""
    if type(report) is not dict:
        raise _Stop("bad_type", "report")
    for name in _REPORT_FIELDS:
        if name not in report:
            raise _Stop("missing_field", f"report.{name}")
    if len(report) != len(_REPORT_FIELDS):
        raise _Stop("unknown_field", "report")  # the name itself is not quoted
    _row(report["history"], "report.history")


def _line(line, path):
    if len(_row(line, path)) != len(_LINE_FIELDS):
        raise _Stop("bad_value", path)
    for name, value in zip(_LINE_FIELDS, line):
        if name == "action":
            if type(value) is not str:
                raise _Stop("bad_type", f"{path}.action")
            if value not in _FORCED and value not in _VOLUNTARY:
                raise _Stop("bad_value", f"{path}.action")
        else:
            _whole(value, f"{path}.{name}")


def _differs(line, played, code, path):
    for name, reported, engine in zip(_LINE_FIELDS, line, played):
        if reported != engine:
            raise _Stop(code, f"{path}.{name}")
    for name, value in zip(_LINE_FIELDS, played):
        _writable(value, f"{path}.{name}")


def _play(hand, history):
    """Play the reported lines on the rebuilt hand; the raise counts as the engine saw them."""
    could, did = [0] * hand.n, [0] * hand.n
    posted = list(hand.history)  # antes and blinds: the engine's own, compared once and in its order
    for i, played in enumerate(posted):
        if i >= len(history):
            raise _Stop("forced_mismatch", f"report.history[{i}]")
        _line(history[i], f"report.history[{i}]")
        _differs(history[i], played, "forced_mismatch", f"report.history[{i}]")
    for i in range(len(posted), len(history)):
        line, path = history[i], f"report.history[{i}]"
        if hand.actor is None:
            raise _Stop("action_after_end", path)
        _line(line, path)
        street, seat, action = line[0], line[1], line[2]
        if action in _FORCED:
            raise _Stop("forced_after_prefix", f"{path}.action")
        if seat != hand.actor:
            raise _Stop("wrong_actor", f"{path}.seat")
        if street != hand.street:
            raise _Stop("wrong_street", f"{path}.street")
        could[seat] += hand.legal().minimum is not None
        try:
            hand.act(seat, action, line[4] if action == "raise_to" else None)
        except ValueError:
            raise _Stop("illegal_action", path) from None
        _differs(line, hand.history[-1], "history_mismatch", path)
        did[seat] += action == "raise_to"
    if hand.actor is not None:
        raise _Stop("not_finished", f"report.history[{len(history)}]")
    return could, did


def _result(hand, report, could, did):
    board = hand.board
    reported = _row(report["board"], "report.board")
    for i in range(max(len(board), len(reported))):
        if i < len(reported) and type(reported[i]) is not str:
            raise _Stop("bad_type", f"report.board[{i}]")
        if i >= len(board) or i >= len(reported) or board[i] != reported[i]:
            raise _Stop("result_mismatch", f"report.board[{i}]")
    engine = {
        "stacks": hand.stacks, "awards": hand.awards, "refunds": hand.refunds,
        "net": [after - before for after, before in zip(hand.stacks, hand.start)],
        "raise_opportunities": could, "raises": did,
    }
    for name in _PER_SEAT:
        path = f"report.{name}"
        if len(_row(report[name], path)) != hand.n:
            raise _Stop("bad_value", path)
        for i, value in enumerate(engine[name]):
            _whole(report[name][i], f"{path}[{i}]")
            if report[name][i] != value:
                raise _Stop("result_mismatch", f"{path}[{i}]")
            _writable(value, f"{path}[{i}]")
    _whole(report["rake"], "report.rake")
    if report["rake"] != hand.rake:
        raise _Stop("result_mismatch", "report.rake")
    _writable(hand.rake, "report.rake")


def _written(record):
    """The record's own text must be there to be written and must read back as this record."""
    try:
        return loads(dumps(record)) == record
    except ValueError:
        return False


def audit_record(table, hand_no, stacks, button, rules, seed, report) -> Conversion:
    """The audit record of the hand the referee reported, or the first place where it is not that hand.

    `report` is `dataclasses.asdict` of the referee's hand report: exactly the
    nine items of `_REPORT_FIELDS`. Nothing given is changed.
    """
    try:
        hand = _opening(table, hand_no, stacks, button, rules, seed)
        _shape(report)
        could, did = _play(hand, report["history"])
        _result(hand, report, could, did)
        record = record_hand(hand, table, hand_no)
        checked = verify(record)
        if not checked.ok:
            raise _Stop("record_unverified", checked.path)
        if not _written(record):
            raise _Stop("unwritable", "record")  # every value was tried by itself before: kept as a last line
    except _Stop as stop:
        return stop.found
    return Conversion(True, record=record)
