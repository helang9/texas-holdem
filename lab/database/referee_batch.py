"""CASH-01 step 4: a whole run written and booked in one call, each check made once for the batch.

Issue #1, comments 8097726141 and 8126962273. The step entries
(`advance_rebuy_session`, `resume_rebuy_checked`) repeat every check at every
call, as they must when a call may be the first after an interruption: a run
of N hands written through them has each hand converted about 2N times over.
That stays the way to go on after a fault. This is the path for a call that
goes through, with the same refusals and, hand for hand and row for row, the
same result:

`store_run`    1. the run is played again from the funding, once (`_run_error`);
               2. `check_session` reads the source once: nothing may differ,
                  and what is stored already is not written again;
               3. every missing hand is converted once and all of them are
                  handed to the store's `submit_many` (CASH-01e), which
                  reads the session once and writes them in one
                  transaction, all or none; a store without that entry
                  gets them one by one through `submit_hand`;
               4. `check_session` reads once more and must find every hand.
               A submission that is not accepted stops the call there.

`settle_run`   the plan held against the run before anything is written, as in
               `settle_rebuy_session`; `store_run`; then, once, the rebuy check of the cash-game chain
               on the source, compared with the run; then `book_all`
               (CASH-01e), which verifies the source and reads the target
               once, sends every missing entry and has `reconcile_left`
               give the figures from a last reading that sends nothing -
               or, in a checkout without it, `resume_one` call after call
               until one sends nothing; then the source and its
               rebuys are read and compared once more before a figure is
               handed on. A step that fails stops the call; calling again,
               or the step entries, go on from the files.

One writer, input unchanged during the call, virtual cents. No card, seed,
record or error text is returned or printed.
"""

import re
from dataclasses import astuple, dataclass

from .referee_deal import COMPLETE
from .referee_rebuy_ledger import Settled, _as_tuples, _chain, _plan_error, _run_error
from .referee_record import audit_record
from .referee_session import (
    MATCHED,
    MISSING,
    REJECTED,
    UNCONFIRMED,
    check_session,
)
from .referee_submit import _SHAPES, _answer, submit_hand

_PLACE = re.compile(r"hands\[(0|[1-9][0-9]{0,8})\](?:\.(.+))?", re.DOTALL)
_OF_SESSION = ("session_blocked", "source_unverifiable")  # what `submit_many` says of the session as a whole
_OF_HAND = frozenset(_SHAPES[REJECTED]) - {"bad_session", "session_blocked", "source_unverifiable"}


@dataclass(frozen=True)
class Stored:
    """`written` hands were newly stored by this call; `hand_no` is the hand a refusal is about."""

    status: str  # matched | rejected | conflict | extra | unconfirmed | a submission's own status
    code: str
    hand_no: int | None = None
    written: int = 0


def _booking():
    """The cash-game chain's entry for a whole session, where the checkout has it."""
    try:
        from .cash_rebuy_batch import book_all
    except ImportError:
        return None
    return book_all


def _write_all(store, session_id, hands, first):
    """Hand the store every missing hand at once, where it has an entry for that: a `Stored`, or None if it has none.

    Each hand is converted once. The store writes all of them in one transaction or none, so `written` is
    all or 0. An answer that is not one of the store's, or none at all, leaves the outcome unknown.
    """
    many = getattr(type(store), "submit_many", None)  # asked of the kind of store, not of the store
    if not callable(many):
        return None
    records = []
    for hand in hands:
        converted = audit_record(**hand)
        if not converted.ok:
            return Stored(REJECTED, converted.code, hand["hand_no"])
        records.append(converted.record)
    try:
        answer = many(store, session_id, records)
        status, code, path = answer.status, answer.code, answer.path
    except Exception:  # noqa: BLE001 - its text may quote a hand and is not passed on
        return Stored(UNCONFIRMED, "outcome_unknown")
    if (status, code, path) == ("accepted", "accepted", ""):
        return Stored(MATCHED, MATCHED, None, len(records))
    # A refusal is held to what the store can say, as the one-hand entry holds it: a code of the store's
    # or of the replay check's, at a place that code can have, inside the hand it names. Anything else -
    # a code of no kind, `accepted` as a refusal, a hand past the batch, a place with a tail - says nothing.
    if status != REJECTED or type(code) is not str or type(path) is not str:
        return Stored(UNCONFIRMED, "outcome_unknown")
    place = _PLACE.fullmatch(path)
    if place is None:  # about the session, not about a hand of the batch
        if code not in _OF_SESSION or _answer(status, code, path, records[0]) is None:
            return Stored(UNCONFIRMED, "outcome_unknown")
        return Stored(REJECTED, code)
    at, inside = int(place.group(1)), place.group(2) or ""
    if at >= len(records) or code not in _OF_HAND or _answer(status, code, inside, records[at]) is None:
        return Stored(UNCONFIRMED, "outcome_unknown")
    return Stored(REJECTED, code, first + at)


def store_run(dealt, funding, store, session_id) -> Stored:
    """Write every hand of the run the source lacks; two reads of the source, one conversion a hand at each stage."""
    if found := _run_error(dealt, funding):
        return Stored(REJECTED, *found)
    hands = list(dealt.hands)
    first = check_session(store, session_id, hands)
    if first.status == MATCHED:
        return Stored(MATCHED, MATCHED)
    if first.status != MISSING:
        return Stored(first.status, first.code, first.hand_no)
    missing = hands[first.hand_no - 1:]
    done = _write_all(store, session_id, missing, first.hand_no)
    if done is None:  # a store without an entry for a run: hand by hand
        for written, hand in enumerate(missing):
            sent = submit_hand(store, session_id, **hand)
            if sent.status != "accepted":
                return Stored(sent.status, sent.code, hand["hand_no"], written)
        written = len(missing)
    elif done.status != MATCHED:
        return done
    else:
        written = done.written
    if check_session(store, session_id, hands).status != MATCHED:  # said to be stored, and not all found so
        return Stored(UNCONFIRMED, "outcome_unknown", None, written)
    return Stored(MATCHED, MATCHED, None, written)


def _source_error(dealt, plan, funding, store, check_rebuys):
    """Why the source is not this run with these rebuys: (code, path, hand number), or None. Read only."""
    read = check_session(store, plan.session_id, list(dealt.hands))
    if read.status != MATCHED:
        return read.code, "source", read.hand_no
    seen = check_rebuys(store, plan, funding)
    if not seen.ok:
        return seen.code, seen.path or "source", None
    if ((seen.hands, tuple(map(astuple, seen.rebuys)), seen.bank_cents, seen.table_cents, seen.rake_cents)
            != (len(dealt.hands), tuple(map(astuple, dealt.rebuys)), dealt.bank_cents, dealt.table_cents, dealt.rake_cents)):
        return "rebuys_differ", "source", None
    return None


def settle_run(dealt, plan, funding, store, ledger, api) -> Settled:
    """Store the run, book it and give its figures, checking the batch once before the books and once after."""
    chain = _chain()
    if chain is None:
        return Settled(False, "checks_unavailable")
    check_rebuys, resume_one = chain[:2]
    funding = _as_tuples(funding)
    if found := _run_error(dealt, funding):
        return Settled(False, found[0], "batch", found[1])
    if code := _plan_error(dealt, plan, funding, chain):  # before the first write, as in the step entry
        return Settled(False, code, "batch")
    kept = store_run(dealt, funding, store, plan.session_id)
    if kept.status != MATCHED:
        return Settled(False, kept.code, "source", kept.hand_no, kept.written)
    if found := _source_error(dealt, plan, funding, store, check_rebuys):
        return Settled(False, found[0], found[1], found[2], kept.written)
    booked, book_all = 0, _booking()
    if book_all is not None:  # one call: the source verified and the target read twice, whatever the hands
        did = book_all(store, ledger, plan, funding, api)
        booked = did.sent
        if not did.ok:
            return Settled(False, did.code, did.path, None, kept.written, booked)
    else:
        for _ in range(8 + 4 * (len(funding) + len(dealt.hands) + len(dealt.rebuys))):  # more calls than the books can need
            did = resume_one(store, ledger, plan, funding, api)
            if not did.ok:
                return Settled(False, did.code, did.path, None, kept.written, booked + did.sent)
            if did.code == COMPLETE:
                break
            booked += 1
        else:
            return Settled(False, "not_settled", "target", None, kept.written, booked)
    if found := _source_error(dealt, plan, funding, store, check_rebuys):  # the source as it is now, not as it was
        return Settled(False, found[0], found[1], found[2], kept.written, booked)
    net = tuple(away + table - pair[0] for away, table, pair in zip(dealt.bank_cents, dealt.table_cents, funding, strict=True))
    if tuple(score.net_cents for score in did.scores) != net or did.rake_cents != dealt.rake_cents:
        return Settled(False, "scores_differ", "target", None, kept.written, booked)
    return Settled(True, COMPLETE, "", None, kept.written, booked, did.scores, did.rake_cents)
