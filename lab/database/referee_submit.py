"""One hand of the referee's, converted and handed to an open hand store.

`submit_hand` checks the two names the hand is filed under, turns the
referee's report into an audit record with `referee_record.audit_record`, and
on success calls `store.submit(session_id, record)` once. What the store
answers is passed on as it is. Nothing is retried, no transaction is begun,
ended or taken over here, and the caller's inputs are not changed.

The answer holds a status, a code, a place and whether the store was called.
It never holds the record, a card, the seed, a name's own value or the text
of an error. When the store was called and did not answer, the outcome is not
known: the hand may or may not be stored, and that is all that is said.
"""

from dataclasses import dataclass

from .referee_record import audit_record

REJECTED = "rejected"
UNCONFIRMED = "unconfirmed"
_ANSWERS = ("accepted", "duplicate_ignored", REJECTED, "conflict")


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
    if status not in _ANSWERS or type(code) is not str or type(path) is not str:
        return Submission(UNCONFIRMED, "outcome_unknown", "store", True)
    return Submission(status, code, path, True)
