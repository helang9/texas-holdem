"""D02-04H: no booking unless the source holds exactly the hands the referee dealt.

Cases from Issue #1, comment 8093186404. `resume_one` of the cash-game chain
(#20) is not part of this branch: here a stand-in is put in its place, which
counts its calls and answers as told, and the source is the read-only shelf
of test_referee_lookup.py. The whole chain on SQLite is in
test_referee_ledger_store.py.
"""

import sys
import types
from dataclasses import dataclass

import pytest

from database.referee_deal import Dealt
from database.referee_ledger import Booked, resume_checked

from .test_referee_deal import SHORT, SIX, run
from .test_referee_submit import record_of

FUNDING = ((500000, 20000),) * 6


@dataclass(frozen=True)
class Plan:
    session_id: str = "S"
    table_id: str = "T"
    planned_hands: int = 2


@dataclass(frozen=True)
class Answer:
    """What the chain's `resume_one` returns."""

    ok: bool = True
    code: str = "advanced"
    path: str = ""
    stage: str | None = "steps"
    next: str | None = "hand[2]"
    sent: bool = True
    scores: tuple = ()
    rake_cents: int | None = None


class Source:
    """A store that only reads; `fault` is raised or returned in place of the hands."""

    def __init__(self, hands=(), fault=None):
        self.hands, self.fault, self.reads = [record_of(hand) for hand in hands], fault, []

    def records(self, session_id):
        self.reads.append(session_id)
        if isinstance(self.fault, Exception):
            raise self.fault
        return self.fault if self.fault is not None else list(self.hands)


class Ledger:
    """Never to be touched by the entry itself: any use of it is a failure."""

    def __getattr__(self, name):
        raise AssertionError(f"the ledger was used: {name}")


@pytest.fixture
def chain(monkeypatch):
    """The chain's module replaced by one whose `resume_one` records its calls."""
    module = types.ModuleType("database.cash_rebuy_resume")
    module.calls, module.answer = [], Answer()

    def resume_one(store, ledger, plan, funding, api):
        module.calls.append((store, ledger, plan, funding, api))
        if isinstance(module.answer, Exception):
            raise module.answer
        return module.answer

    module.resume_one = resume_one
    monkeypatch.setitem(sys.modules, "database.cash_rebuy_resume", module)
    return module


SIX_RUN, OTHER_SEED = run(*SIX)[0], run(SIX[0], SIX[1], (1, 4), SIX[3])[0]
THREE_SEEDS = run(SIX[0], SIX[1], (1, 3, 5), {**SIX[3], 3: [(s, "fold") for s in (4, 5, 0, 1, 2)]})[0]
SHORT_RUN, BOUNDARY = run(*SHORT)[0], run(SHORT[0], SHORT[1], (9, 11, 13), {})[0]


def call(dealt, source, plan=None, funding=FUNDING):
    ledger, api = Ledger(), object()
    plan = plan or Plan()
    return resume_checked(dealt, plan, funding, source, ledger, api), (source, ledger, plan, funding, api)


def refused(code, path, hand_no=None):
    return Booked(False, code, path, hand_no)


# ----------------------------------------------------------------- matched: one call


def test_a_matching_source_is_handed_on_once_and_the_answer_returned_field_by_field(chain):
    source = Source(SIX_RUN.hands)
    found, given = call(SIX_RUN, source)
    assert found == Booked(True, "advanced", "", None, "steps", "hand[2]", True, (), None)
    assert chain.calls == [given] and source.reads == ["S"]  # the same objects, one read, one call


def test_the_last_call_that_only_reads_is_checked_like_any_other(chain):
    chain.answer = Answer(True, "complete", "", "complete", "", False, ("scores",), 14)
    source = Source(SIX_RUN.hands)
    found, _ = call(SIX_RUN, source)
    assert (found.code, found.scores, found.rake_cents, found.sent) == ("complete", ("scores",), 14, False)
    assert source.reads == ["S"] and len(chain.calls) == 1
    other = Source(OTHER_SEED.hands)  # the same answer would be given for this source: it is not asked
    assert call(SIX_RUN, other)[0] == refused("hand_conflict", "source", 2) and len(chain.calls) == 1


@pytest.mark.parametrize("answer", [Answer(False, "ledger_differs", "events[3]", None, None, False),
                                    Answer(False, "outcome_unknown", "hand[2]", "steps", None, True),
                                    Answer(False, "stage_disagreement", "seats[1]", "seats", None, False)],
                         ids=["differs", "unknown", "disagreement"])
def test_a_refusal_of_the_chain_keeps_its_code_place_stage_and_sent(chain, answer):
    chain.answer = answer
    found, _ = call(SIX_RUN, Source(SIX_RUN.hands))
    assert found == Booked(False, answer.code, answer.path, None, answer.stage, None, answer.sent)
    assert len(chain.calls) == 1  # nothing tried again


# ------------------------------------------------- the source is not the run dealt


def test_the_same_results_under_another_seed_are_stopped_at_the_second_hand(chain):
    assert [h["report"] for h in SIX_RUN.hands] == [h["report"] for h in OTHER_SEED.hands]  # nothing to tell apart
    first, second = record_of(SIX_RUN.hands[1]), record_of(OTHER_SEED.hands[1])
    assert {name for name in first if first[name] != second[name]} == {"seed", "deck"}
    found, _ = call(SIX_RUN, Source(OTHER_SEED.hands))
    assert found == refused("hand_conflict", "source", 2) and chain.calls == []
    assert found.scores == () and found.rake_cents is None and not found.sent


SOURCES = [
    (lambda: Source(SIX_RUN.hands[:1]), "hand_missing", 2), (lambda: Source(), "hand_missing", 1),
    (lambda: Source(THREE_SEEDS.hands), "hand_extra", 3),
    (lambda: Source(SIX_RUN.hands, OSError("MARK-7 987654")), "outcome_unknown", None),
    (lambda: Source(SIX_RUN.hands, "MARK-7"), "outcome_unknown", None),
    (lambda: Source(SIX_RUN.hands[1:]), "outcome_unknown", None),
]


@pytest.mark.parametrize("make, code, n", SOURCES, ids=["one-short", "empty", "one-more", "raises", "not-a-list", "misnumbered"])
def test_a_source_short_long_or_unreadable_reaches_no_ledger(chain, make, code, n):
    source = make()
    found, _ = call(SIX_RUN, source)
    assert found == refused(code, "source", n) and chain.calls == [] and len(source.reads) == 1
    assert "MARK" not in repr(found) and "987654" not in repr(found)


@pytest.mark.parametrize("session_id, code", [("", "bad_value"), (7, "bad_type"), (chr(0xD800), "unencodable")],
                         ids=["empty", "int", "surrogate"])
def test_a_session_name_that_cannot_be_read_under_is_refused_without_a_read(chain, session_id, code):
    source = Source(SIX_RUN.hands)
    found, _ = call(SIX_RUN, source, Plan(session_id=session_id))
    assert found == refused(code, "source") and chain.calls == [] and source.reads == []


# ------------------------------------------------------ the run is not one to book


def test_a_run_that_stopped_at_a_boundary_is_not_booked_though_all_its_hands_are_stored(chain):
    assert (BOUNDARY.status, len(BOUNDARY.hands)) == ("segment_boundary", 2)
    for planned in (2, 3):
        source = Source(BOUNDARY.hands)
        found, _ = call(BOUNDARY, source, Plan(planned_hands=planned), ((1000, 500), (1000, 50)))
        assert found == refused("segment_boundary", "batch", 3) and source.reads == [] and chain.calls == []
    source = Source(SHORT_RUN.hands)  # the same two hands dealt as a whole run are booked
    assert call(SHORT_RUN, source, funding=((1000, 500), (1000, 50)))[0].ok and len(chain.calls) == 1


BATCHES = [
    (Dealt("rejected", "deal_failed", 2), "batch_rejected", 2), (Dealt("rejected", "bad_type"), "batch_rejected", None),
    (Dealt("complete", "complete"), "batch_empty", None), (None, "bad_type", None),
    (SIX_RUN.hands, "bad_type", None), ({"status": "complete", "hands": SIX_RUN.hands}, "bad_type", None),
    (Dealt("complete", "complete", None, list(SIX_RUN.hands)), "bad_type", None),
    (Dealt("complete", "segment_boundary", None, SIX_RUN.hands), "batch_rejected", None),
]


@pytest.mark.parametrize("dealt, code, n", BATCHES,
                         ids=["failed", "refused", "empty", "none", "bare-hands", "dict", "list", "mixed"])
def test_what_is_not_a_complete_run_reaches_neither_source_nor_ledger(chain, dealt, code, n):
    source = Source(SIX_RUN.hands)
    assert call(dealt, source)[0] == refused(code, "batch", n) and source.reads == [] and chain.calls == []


@pytest.mark.parametrize("planned, code", [(1, "hands_not_planned"), (3, "hands_not_planned"), (0, "bad_plan"),
                                           (True, "bad_plan"), (2.0, "bad_plan"), (None, "bad_plan"), (-2, "bad_plan")],
                         ids=["one", "three", "zero", "bool", "float", "none", "negative"])
def test_a_plan_of_another_number_of_hands_is_never_cut_to_the_run_or_the_run_to_it(chain, planned, code):
    for stored in (SIX_RUN.hands, SIX_RUN.hands[:1], THREE_SEEDS.hands):  # whatever the source holds
        source = Source(stored)
        found, _ = call(SIX_RUN, source, Plan(planned_hands=planned))
        assert found == refused(code, "batch") and source.reads == [] and chain.calls == []


def test_a_plan_without_the_number_of_hands_is_refused(chain):
    assert call(SIX_RUN, Source(SIX_RUN.hands), object())[0] == refused("bad_plan", "batch") and chain.calls == []


# ------------------------------------------------------------ without the chain


def test_without_the_chain_nothing_is_read_or_booked(monkeypatch):
    monkeypatch.setitem(sys.modules, "database.cash_rebuy_resume", None)  # importing it now fails
    for dealt in (SIX_RUN, BOUNDARY, None):
        source = Source(SIX_RUN.hands)
        assert call(dealt, source)[0] == Booked(False, "checks_unavailable") and source.reads == []


def test_nothing_given_is_changed_and_no_refusal_shows_a_seed_or_a_stack(chain):
    import copy

    kept = copy.deepcopy(SIX_RUN.hands)
    found, _ = call(SIX_RUN, Source(OTHER_SEED.hands))
    assert SIX_RUN.hands == kept
    assert not any(word in repr(found) + str(found) for word in ("20000", "19900", "deck", "seed", "history"))
