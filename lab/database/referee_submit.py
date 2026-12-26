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
# What the hand store answers with. A stored or repeated hand is said in one way only; a refusal or a
# conflict carries one of the store's own codes, or one of the replay check's, and a place made of the
# record's field names. Anything else is not an answer of the store's and is not passed on.
_SETTLED = ("accepted", "duplicate_ignored")
_CODES = {
    "conflict": frozenset({"hand_conflict"}),
    REJECTED: frozenset({
        "bad_session", "bad_table", "bad_text", "bad_type", "hand_number_gap", "out_of_range", "session_blocked",
        "source_unverifiable", "table_mismatch",
        "action_after_end", "bad_value", "deck_mismatch", "forced_mismatch", "history_mismatch", "illegal_action",
        "invalid_rules", "invalid_table", "missing_field", "not_finished", "result_mismatch", "unknown_field",
        "unsupported_engine", "unsupported_format", "wrong_actor", "wrong_street",
    }),
}
_PLACES = frozenset({*_TOP_FIELDS, *_STEP_FIELDS, *_SEAT_FIELDS, *_RULE_FIELDS, "hand", "record", "source",
                     "transaction"})
_PART = re.compile(r"([a-z_]+)(?:\[(?:0|[1-9][0-9]{0,18})\])?")


def _answer(status, code, path):
    """The store's answer if it is one the store gives and its three parts agree, else None."""
    if type(status) is not str or type(code) is not str or type(path) is not str:
        return None
    if status in _SETTLED:
        return (status, code, path) if (code, path) == (status, "") else None
    if code not in _CODES.get(status, ()):
        return None
    for part in path.split(".") if path else ():
        found = _PART.fullmatch(part)
        if not found or found.group(1) not in _PLACES:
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
    answer = _answer(status, code, path)
    if answer is None:  # contradicts itself, or holds something that is not a code or a place
        return Submission(UNCONFIRMED, "outcome_unknown", "store", True)
    return Submission(*answer, True)
