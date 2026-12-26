"""D02-04F: a fixed-seat cash game's records resumed only after the whole run of hands checks out.

Issue #1, comment 8089888043. One table, fixed seats, nothing moved between
hands. `advance_session` (D02-04E) compares each report with the hand stored
under its number, and the continuity check of the cash-game chain looks at how
hands follow on each other only once they are stored. A second hand whose
starting stacks are not the first hand's closing stacks, or whose rules hold a
number the store cannot keep, is found here before the first hand is written.

`advance_cash_session` takes the input of `advance_session`, for one writer.
It runs the whole-list check of D02-04D, then goes through the converted
records by hand number: first the store's own range check on the hand, then
the continuity check's own rule for a hand after another. Both are imported
from the cash-game chain (`hand_store._out_of_range`, `cash_continuity._break`),
not written again. If either file is not there, nothing is checked and so
nothing is written: the answer is `rejected / checks_unavailable`.

The first failure is answered with `rejected`, the fixed code and the hand
number, and the store is neither read nor written. Only a list that passes
whole is handed to `advance_session`, once, and its answer is returned as it
is - an empty list too. No record, name, card, seed or error text is returned.
"""

from .hand_record import loads
from .referee_resume import Step, advance_session
from .referee_session import REJECTED, _texts


def _checks():
    """The range check of the hand store and the adjacency rule of the continuity check, or None."""
    try:
        from .cash_continuity import _break
        from .hand_store import _out_of_range
    except ImportError:
        return None
    return _out_of_range, _break


def advance_cash_session(store, session_id, hands) -> Step:
    """Check the whole run of hands as one cash game, then advance the session by at most one hand."""
    checks = _checks()
    if checks is None:
        return Step(REJECTED, "checks_unavailable")
    out_of_range, follows_badly = checks
    texts, code = _texts(session_id, hands)
    if code:
        return Step(REJECTED, code)
    previous = None
    for number, text in enumerate(texts, 1):
        record = loads(text)
        if out_of_range(record):
            return Step(REJECTED, "out_of_range", number)
        found = follows_badly(previous, record) if previous is not None else None
        if found:
            return Step(REJECTED, found[0], number)
        previous = record
    return advance_session(store, session_id, hands)
