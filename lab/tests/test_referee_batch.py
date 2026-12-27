"""CASH-01 step 4: the batch path writes what the step path writes, with each check made once.

Issue #1, comments 8097726141 and 8126962273. The runs are dealt by the
stand-in table of step 3 (fixed rules, virtual cents) and written into the
list-keeping store of test_referee_resume.py, which counts reads and
submissions. Conversions are counted by wrapping `audit_record` where the
session check, the submission and the replay of the run look it up.
"""

from dataclasses import replace

import pytest

import database.referee_rebuy_ledger as replay
import database.referee_session as session
import database.referee_submit as submit
from database.referee_batch import Stored, settle_run, store_run
from database.referee_rebuy_ledger import advance_rebuy_session

from .test_referee_rebuy_ledger import FUNDING, RUN, NoStore
from .test_referee_resume import Ledger
from .test_referee_submit import Answer
from .test_seat_table import run as dealt_by_policies

MATCHED = "matched"


def run_of(hands):
    found, _, _ = dealt_by_policies(seeds=tuple(range(60, 60 + hands)))
    assert found.status == "complete" and len(found.hands) == hands
    return found


RUNS = {n: run_of(n) for n in (4, 8, 16)}


@pytest.fixture
def conversions(monkeypatch):
    """How often a hand was converted, by the stage that asked."""
    seen = {"replay": 0, "session": 0, "submit": 0}
    for name, module in (("replay", replay), ("session", session), ("submit", submit)):
        honest = module.audit_record

        def counted(*args, _name=name, _honest=honest, **kwargs):
            seen[_name] += 1
            return _honest(*args, **kwargs)

        monkeypatch.setattr(module, "audit_record", counted)
    return seen


def by_steps(dealt, store):
    """The step path to its end: one call a hand, and a last one that finds nothing missing."""
    for _ in range(len(dealt.hands) + 1):
        step = advance_rebuy_session(dealt, FUNDING, store, "S")
        if step.status != "advanced":
            return step
    raise AssertionError("did not finish")


# ------------------------------------------------------------- the same result as the step path


@pytest.mark.parametrize("hands", [4, 8, 16])
def test_the_batch_path_stores_hand_for_hand_what_the_step_path_stores(hands):
    dealt, old, new = RUNS[hands], Ledger(), Ledger()
    assert by_steps(dealt, old).status == MATCHED
    assert store_run(dealt, FUNDING, new, "S") == Stored(MATCHED, MATCHED, None, hands)
    assert new.hands == old.hands and new.sent == old.sent and len(new.sent) == hands
    assert store_run(dealt, FUNDING, new, "S") == Stored(MATCHED, MATCHED, None, 0) and len(new.sent) == hands


def test_the_six_seat_run_of_step_two_is_stored_the_same_both_ways():
    old, new = Ledger(), Ledger()
    assert by_steps(RUN, old).status == MATCHED and store_run(RUN, FUNDING, new, "S").written == 2
    assert new.hands == old.hands


# --------------------------------------------------------------------------- what it costs


@pytest.mark.parametrize("hands", [4, 8, 16])
def test_each_hand_is_converted_four_times_and_the_source_read_twice_however_long_the_run(conversions, hands):
    store = Ledger()
    assert store_run(RUNS[hands], FUNDING, store, "S").written == hands
    assert conversions == {"replay": hands, "session": 2 * hands, "submit": hands}
    assert (store.read, len(store.sent)) == (2, hands)


def test_twice_the_hands_cost_twice_the_work_on_the_batch_path_and_four_times_on_the_step_path(conversions):
    cost = {}
    for path, write in (("batch", lambda dealt, store: store_run(dealt, FUNDING, store, "S")), ("steps", by_steps)):
        for hands in (4, 8, 16):
            before, store = sum(conversions.values()), Ledger()
            assert write(RUNS[hands], store).status == MATCHED
            cost[path, hands] = (sum(conversions.values()) - before, store.read)
    assert [cost["batch", n] for n in (4, 8, 16)] == [(16, 2), (32, 2), (64, 2)]
    # the step path: every call replays the run and checks the whole session before and after its one write
    assert [cost["steps", n] for n in (4, 8, 16)] == [(n * (n + 1) + 2 * n * n + n * 2, 2 * n + 1) for n in (4, 8, 16)]
    assert cost["steps", 16][0] > 3 * cost["steps", 8][0] and cost["batch", 16][0] == 2 * cost["batch", 8][0]


def test_a_run_half_stored_is_finished_without_writing_or_converting_the_stored_half_again(conversions):
    dealt, store = RUNS[8], Ledger()
    for _ in range(3):
        assert advance_rebuy_session(dealt, FUNDING, store, "S").status == "advanced"
    before = dict(conversions)
    sent, reads = len(store.sent), store.read
    assert store_run(dealt, FUNDING, store, "S") == Stored(MATCHED, MATCHED, None, 5)
    assert len(store.sent) - sent == 5 and store.read - reads == 2
    assert conversions["submit"] - before["submit"] == 5
    fresh = Ledger()
    store_run(dealt, FUNDING, fresh, "S")
    assert store.hands == fresh.hands


# ------------------------------------------------------------------------------- refusals


def test_a_run_that_does_not_play_again_as_given_reaches_no_store():
    for dealt, code in ((replace(RUN, rake_cents=1199), "run_differs"), (replace(RUN, rebuys=RUN.rebuys[1:]), "run_differs"),
                        (replace(RUN, hands=()), "batch_empty"), (None, "bad_type")):
        found = store_run(dealt, FUNDING, NoStore(), "S")
        assert (found.status, found.code, found.written) == ("rejected", code, 0)
        settled = settle_run(dealt, NoStore(), FUNDING, NoStore(), NoStore(), NoStore())
        assert not settled.ok and settled.scores == () and settled.code in (code, "checks_unavailable")


def test_a_source_that_holds_another_first_hand_or_a_hand_too_many_is_not_written_to():
    other = RUNS[4]
    store = Ledger()
    store_run(other, FUNDING, store, "S")
    sent = len(store.sent)
    assert store_run(RUNS[8], FUNDING, store, "S") == Stored(MATCHED, MATCHED, None, 4)  # the same first four: a prefix
    assert store_run(other, FUNDING, store, "S") == Stored("extra", "hand_extra", 5, 0) and len(store.sent) == sent + 4
    assert store_run(RUN, FUNDING, store, "S") == Stored("conflict", "hand_conflict", 1, 0) and len(store.sent) == sent + 4


def test_a_submission_that_is_not_accepted_stops_the_call_at_that_hand():
    for answer, status, code in ((Answer("conflict", "hand_conflict", "seed"), "conflict", "hand_conflict"),
                                 (RuntimeError("MARK-7 987654"), "unconfirmed", "outcome_unknown")):
        store = Ledger(answer=answer)
        found = store_run(RUNS[4], FUNDING, store, "S")
        assert (found.status, found.code, found.hand_no, found.written) == (status, code, 1, 0)
        assert len(store.sent) == 1 and "MARK" not in repr(found)


def test_a_store_that_says_stored_and_keeps_nothing_is_not_believed():
    store = Ledger(keep=False)
    found = store_run(RUNS[4], FUNDING, store, "S")
    assert found == Stored("unconfirmed", "outcome_unknown", None, 4) and store.read == 2


def test_a_source_that_cannot_be_read_is_not_written_to():
    store = Ledger(reads={1: RuntimeError("MARK-7 987654")})
    found = store_run(RUNS[4], FUNDING, store, "S")
    assert found == Stored("unconfirmed", "outcome_unknown") and store.sent == []


# ----------------------------------- review 8129000724: what a store with a batch entry may answer


class Many(Ledger):
    """The list-keeping store with an entry for a run: it stores all or nothing and answers what it was told to."""

    def __init__(self, said=None, keep=True):
        super().__init__(keep=keep)
        self.said, self.batches = said, []

    def submit_many(self, session_id, records):
        self.batches.append(len(records))
        if isinstance(self.said, BaseException):
            raise self.said
        if self.said is None or self.said == ("accepted", "accepted", ""):
            if self.keep:
                self.hands.extend(records)
            return Answer("accepted", "accepted")
        return self.said if not isinstance(self.said, tuple) else Answer(*self.said)


def _first_hand():
    store = Many()
    store_run(RUN, FUNDING, store, "S")
    return store.hands[0]


STEPS, POSTS = len(_first_hand()["actions"]), len(_first_hand()["forced"])  # ten steps in the six-seat run's first hand


def test_a_store_with_an_entry_for_a_run_is_handed_the_missing_hands_once():
    store = Many()
    assert store_run(RUNS[4], FUNDING, store, "S") == Stored(MATCHED, MATCHED, None, 4)
    assert store.batches == [4] and store.sent == [] and store.read == 2
    assert store_run(RUNS[8], FUNDING, store, "S") == Stored(MATCHED, MATCHED, None, 4) and store.batches == [4, 4]
    fresh = Ledger()
    store_run(RUNS[8], FUNDING, fresh, "S")
    assert store.hands == fresh.hands


@pytest.mark.parametrize("said, hand_no", [
    (("rejected", "hand_number_gap", "hands[1].hand_no"), 2), (("rejected", "hand_number_gap", "hands[0].hand_no"), 1),
    (("rejected", "table_mismatch", "hands[1].table"), 2), (("rejected", "result_mismatch", "hands[0].seats[2].won"), 1),
    (("rejected", "bad_type", "hands[1]"), 2), (("rejected", "result_mismatch", "hands[0].seats[5].won"), 1),
    (("rejected", "deck_mismatch", "hands[1].deck[51]"), 2), (("rejected", "not_finished", f"hands[0].actions[{STEPS}]"), 1),
    (("rejected", "wrong_actor", f"hands[0].actions[{STEPS - 1}].seat"), 1),
    (("rejected", "forced_mismatch", f"hands[0].forced[{POSTS}]"), 1), (("rejected", "session_blocked", "hand[1].actions[0]"), None),
    (("rejected", "source_unverifiable", "source"), None), (("rejected", "source_unverifiable", "transaction"), None),
])
def test_a_refusal_the_store_can_give_is_passed_on_with_the_hand_it_names(said, hand_no):
    store = Many(said)
    assert store_run(RUN, FUNDING, store, "S") == Stored("rejected", said[1], hand_no, 0) and store.hands == []


@pytest.mark.parametrize("said", [
    ("rejected", "as_kd", "hands[0].deck[0]"), ("rejected", "accepted", ""), ("rejected", "accepted", "hands[0]"),
    ("rejected", "hand_number_gap", "hands[2].hand_no"), ("rejected", "hand_number_gap", "hands[1].hand_no.x"),
    ("rejected", "hand_number_gap", "hands[1].hand_no\n"), ("rejected", "hand_number_gap", "hands[01].hand_no"),
    ("rejected", "hand_number_gap", "hands[-1].hand_no"), ("rejected", "hand_number_gap", "hands[1].table"),
    ("rejected", "hand_number_gap", ""), ("rejected", "hand_number_gap", "hand_no"), ("rejected", "deck_mismatch", "hands[0].deck[52]x"),
    ("rejected", "session_blocked", "hands[0]"), ("rejected", "source_unverifiable", "hands[0].source"),
    ("rejected", "bad_session", ""), ("rejected", "bad_batch", ""), ("rejected", "As Kd", "hands[0]"),
    ("rejected", "out_of_range", "hands[0].seats[9].won"), ("rejected", "deck_mismatch", "hands[0].deck[52]"),
    ("rejected", "result_mismatch", "hands[0].seats[6].won"), ("rejected", "not_finished", "hands[1].actions[9999]"),
    ("rejected", "wrong_actor", f"hands[0].actions[{STEPS}].seat"), ("rejected", "wrong_street", f"hands[0].actions[{STEPS}].street"),
    ("rejected", "illegal_action", f"hands[0].actions[{STEPS}]"), ("rejected", "action_after_end", f"hands[0].actions[{STEPS}]"),
    ("rejected", "history_mismatch", f"hands[0].actions[{STEPS}].pot"), ("rejected", "not_finished", f"hands[0].actions[{STEPS - 1}]"),
    ("rejected", "forced_mismatch", f"hands[0].forced[{POSTS}].seat"), ("rejected", "out_of_range", "hands[0].table"),
    ("accepted", "accepted", "hands[0]"), ("accepted", "hand_number_gap", ""), ("duplicate_ignored", "duplicate_ignored", ""),
    ("conflict", "hand_conflict", "hands[0].seed"), ("rejected", 7, ""), ("rejected", "hand_number_gap", None), (None, None, None),
    RuntimeError("MARK-7 As Kd"),
], ids=range(37))
def test_an_answer_the_store_cannot_give_tells_nothing_and_none_of_it_is_passed_on(said):
    store = Many(said)
    found = store_run(RUN, FUNDING, store, "S")
    assert found == Stored("unconfirmed", "outcome_unknown") and store.batches == [2]
    assert "as_kd" not in repr(found) and "MARK" not in repr(found)


def test_an_accepted_batch_that_was_not_kept_is_not_believed():
    store = Many(keep=False)
    assert store_run(RUN, FUNDING, store, "S") == Stored("unconfirmed", "outcome_unknown", None, 2)
