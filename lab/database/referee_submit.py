"""One hand of the referee's, converted and handed to an open hand store.

`submit_hand` checks the two names the hand is filed under, turns the
referee's report into an audit record with `referee_record.audit_record`, and
on success calls `store.submit(session_id, record)` once. What the store
answers is passed on as it is. Nothing is retried, no transaction is begun,
ended or taken over here, and the caller's inputs are not changed.

The answer holds a status, a code, a place and whether the store was called.
It never holds the record, a card, the seed, a name's own value or the text
of an error. When the store was called and did not answer, the outcome is not
known: the hand may or may not be stored, and that is all that is said. The
same is said of an answer that contradicts itself (stored, with a refusal's
code) or that holds anything other than the store's codes and places.
"""

import re
from dataclasses import dataclass

from .hand_record import _RULE_FIELDS, _SEAT_FIELDS, _STEP_FIELDS, _TOP_FIELDS
from .referee_record import audit_record

REJECTED = "rejected"
UNCONFIRMED = "unconfirmed"
# What the hand store answers with. A stored or repeated hand is said in one way only. A refusal or a
# conflict carries one of the store's own codes, or one of the replay check's, and a place of the shape
# that code can have: only a list has an index, only a row of a list has a field, and a code that always
# points at one place is taken with that place alone. A conflict or a number too large is also held
# against the record that was sent: no index past its lists, no field that is not a whole number in it.
# Anything else is not passed on.
_SETTLED = ("accepted", "duplicate_ignored")
_N = r"\[(?:0|[1-9][0-9]{0,18})\]"
_STEP = "|".join(_STEP_FIELDS)
_SEAT = "|".join(_SEAT_FIELDS)
_RULE = "|".join(_RULE_FIELDS)
_LISTS = "stacks|deck|forced|actions|board|seats"
_WHOLE = rf"(?:{'|'.join(_TOP_FIELDS)}|rules\.(?:{_RULE})|(?:{_LISTS}){_N}|(?:forced|actions){_N}\.(?:{_STEP})|seats{_N}\.(?:{_SEAT}))"
_NUMBERS = rf"(?:format|hand_no|button|rake|rules\.(?:{_RULE})|stacks{_N}|(?:forced|actions){_N}\.(?:{_STEP})|seats{_N}\.(?:{_SEAT}))"
_SHAPES = {
    "conflict": {"hand_conflict": rf"|{'|'.join(_TOP_FIELDS)}|(?:{_LISTS}){_N}"},
    REJECTED: {
        # the store's own
        "bad_session": "", "bad_text": "", "bad_table": "table", "table_mismatch": "table",
        "hand_number_gap": "hand_no", "source_unverifiable": "source|transaction", "out_of_range": _NUMBERS,
        "session_blocked": rf"|hand{_N}(?:\.(?:record|{_WHOLE}))?",
        # the replay check's
        "bad_type": f"|{_WHOLE}", "bad_value": _WHOLE, "missing_field": _WHOLE, "unknown_field": f"|{_WHOLE}",
        "unsupported_format": "format", "unsupported_engine": "engine|evaluator", "invalid_rules": "rules",
        "invalid_table": rf"|stacks|stacks{_N}|button", "deck_mismatch": f"deck{_N}",
        "forced_mismatch": rf"forced{_N}(?:\.(?:{_STEP}))?", "action_after_end": f"actions{_N}",
        "wrong_actor": rf"actions{_N}\.seat", "wrong_street": rf"actions{_N}\.street",
        "illegal_action": f"actions{_N}", "history_mismatch": rf"actions{_N}\.(?:{_STEP})",
        "not_finished": f"actions{_N}",
        "result_mismatch": rf"board{_N}|seats{_N}\.(?:{'|'.join(_SEAT_FIELDS[1:])})|rake",
    },
}
_SHAPES = {status: {code: re.compile(shape) for code, shape in codes.items()} for status, codes in _SHAPES.items()}
# Two hands that both check out have at most nine seats, 52 cards, five board cards and eleven forced
# posts, so the first place two of them differ at is no further than this; steps have no such limit.
_LAST = {"stacks": 8, "seats": 8, "deck": 51, "board": 4, "forced": 10}
_AT_THE_END = (("forced_mismatch", "forced"), ("result_mismatch", "board"))
_PLACE = re.compile(r"([a-z_]+)(?:\[([0-9]+)\])?(?:\.([a-z_]+))?")


def _possible(code, path, record):
    """Whether this record can be pointed at there: by the length of its lists and the type of its fields."""
    if code == "session_blocked" or not path:  # a place in the session, not in this record
        return True
    name, index, field = _PLACE.fullmatch(path).groups()
    if code not in ("hand_conflict", "out_of_range"):
        # Any other code points into the record that was sent (review 8129333948: `deck[52]` of 52 cards,
        # `seats[6]` of six seats were passed on). One past the end of a list is a place only for the three
        # things the replay check says there (review 8129850690): a hand not finished - which is said
        # nowhere else -, a forced post that is missing, a board card that is missing. A step that is not
        # in the record has no actor, no street and no field to be wrong.
        if index is None:
            return True
        row = record.get(name) if type(record) is dict else None
        if type(row) is not list:
            return False
        at, end = int(index), min(len(row), _LAST.get(name, len(row)) + 1)
        if code == "not_finished":
            return at == len(row)
        return at < end or (at == len(row) and at <= end and field is None and (code, name) in _AT_THE_END)
    if code == "hand_conflict":  # the first difference from a stored hand: not past the end of the shorter list
        return index is None or int(index) <= min(len(record[name]), _LAST.get(name, len(record[name])))
    value = record[name]  # out_of_range: a whole number that is in this record
    if index is not None:
        value = value[int(index)] if int(index) < len(value) else None
    if field is not None and value is not None:
        value = value[field]
    return type(value) is int


def _answer(status, code, path, record):
    """The store's answer if it is one the store gives and its three parts agree, else None."""
    if type(status) is not str or type(code) is not str or type(path) is not str:
        return None
    if status in _SETTLED:
        return (status, code, path) if (code, path) == (status, "") else None
    shape = _SHAPES.get(status, {}).get(code)
    if shape is None or not shape.fullmatch(path) or not _possible(code, path, record):
        return None
    return status, code, path


@dataclass(frozen=True)
class Submission:
    """`submitted` says whether the store's `submit` was called, whatever came of it."""

    status: str
    code: str
    path: str = ""
    submitted: bool = False


def _name_error(value):
    """Why a session or table name cannot be filed under, or None."""
    if type(value) is not str:
        return "bad_type"
    if not value:
        return "bad_value"
    try:
        value.encode("utf-8")  # strictly: half of a surrogate pair cannot be written to the file
    except UnicodeEncodeError:
        return "unencodable"
    return None


def submit_hand(store, session_id, table, hand_no, stacks, button, rules, seed, report) -> Submission:
    """Convert the referee's report and submit the record to `store`, at most once."""
    for name, value in (("session_id", session_id), ("table", table)):
        code = _name_error(value)
        if code:
            return Submission(REJECTED, code, name)
    converted = audit_record(table, hand_no, stacks, button, rules, seed, report)
    if not converted.ok:
        return Submission(REJECTED, converted.code, converted.path)
    try:
        answer = store.submit(session_id, converted.record)
        status, code, path = answer.status, answer.code, answer.path
    except Exception:  # noqa: BLE001 - whatever it was, its text may quote the hand and is not passed on
        return Submission(UNCONFIRMED, "outcome_unknown", "store", True)
    answer = _answer(status, code, path, converted.record)
    if answer is None:  # contradicts itself, or holds something that is not a code or a place
        return Submission(UNCONFIRMED, "outcome_unknown", "store", True)
    return Submission(*answer, True)
