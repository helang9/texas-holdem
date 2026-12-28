"""CASH-03A, first part: derived sources and the seeds really used. Fixed small values; nothing is dealt."""

import pytest

from training import cash_sources
from training.cash_sources import (
    SEED_LIMIT,
    BadSource,
    Source,
    derive,
    evaluation_sources,
    flat,
    hand_sources,
    plan_error,
    seed_of,
    verified,
)
from training.evaluation_report import source
from training.first_trial_drill import training_sources
from training.trial_guard import Allowance, Budget, Roles, _input_error

GROUPS = {"tight_weak": [0], "loose_aggressive": [0]}


def test_the_example_of_the_plan_is_too_large_as_it_is_derived_and_is_not_cut_to_its_low_bits():
    """Comment 8142605557: the deal of `training_sources(1, "hand-63")`."""
    derived = int(training_sources(1, "hand-63")["deal"])
    assert derived == 11013015225519973353 == source(1, "training", "hand-63", "deal") and derived >= SEED_LIMIT
    assert _input_error("cash:x", Budget(1800, 1000), Roles((1, derived), (4, 5), ("a",), ("b",)), Allowance(0, 0), 1) == "bad_roles"
    seed = seed_of(derived)
    assert seed == 5506507612759986676 == derived >> 1 and seed != derived % 2**32 == 2266375145
    assert _input_error("cash:x", Budget(1800, 1000), Roles((1, seed), (4, 5), ("a",), ("b",)), Allowance(0, 0), 1) is None
    made = derive(1, "training", "hand-63", "deal")
    assert made == Source(1, "training", ("hand-63", "deal"), derived, seed) and verified(made)


@pytest.mark.parametrize("derived", [0, 1, 2**63 - 1, 2**63, 2**64 - 1])
def test_every_derived_value_has_a_seed_below_the_limit(derived):
    assert 0 <= seed_of(derived) < SEED_LIMIT and seed_of(derived) == derived // 2


@pytest.mark.parametrize("derived", [-1, 2**64, True, 1.0, "1", None])
def test_what_is_no_derived_value_has_no_seed(derived):
    with pytest.raises(BadSource):
        seed_of(derived)


def test_a_source_is_replayed_from_its_name():
    made = derive(7, "training", "hand-1", "seat", 3)
    assert verified(made) and derive(7, "training", "hand-1", "seat", 3) == made
    for change in ({"seed": made.seed + 1}, {"seed": made.derived % 2**32}, {"derived": made.derived ^ 1}, {"root": 8},
                   {"path": ("hand-1", "seat", 4)}, {"purpose": "tuning"}, {"path": ["hand-1", "seat", 3]}, {"seed": True}):
        assert not verified(Source(**{**made.__dict__, **change}))
    assert not verified(None) and not verified(made.__dict__)


def test_the_sources_of_a_hand_are_its_deal_and_a_stream_for_each_seat_all_apart():
    hand = hand_sources(1, "training", "hand-63")
    assert len(hand["streams"]) == 6 and len({one.seed for one in flat([hand])}) == 7
    assert hand["deal"].path == ("hand-63", "deal") and hand["streams"][2].path == ("hand-63", "seat", 2)
    assert plan_error(flat([hand, hand_sources(1, "training", "hand-64")])) is None


def test_two_derived_values_that_give_one_seed_are_a_collision_and_not_mended(monkeypatch):
    real = cash_sources.source
    low = {("hand-a", "deal"): 1000, ("hand-b", "deal"): 1001}  # they differ in the lowest bit alone
    monkeypatch.setattr(cash_sources, "source", lambda root, purpose, *path: low.get(path, real(root, purpose, *path)))
    first, second = hand_sources(1, "training", "hand-a"), hand_sources(1, "training", "hand-b")
    assert first["deal"].derived != second["deal"].derived and first["deal"].seed == second["deal"].seed == 500
    assert plan_error(flat([first])) is None and plan_error(flat([first, second])) == "source_collision"


def test_a_deal_whose_seed_is_a_seat_s_stream_is_a_collision_too(monkeypatch):
    real = cash_sources.source
    low = {("hand-a", "deal"): 2000, ("hand-a", "seat", 4): 2001}
    monkeypatch.setattr(cash_sources, "source", lambda root, purpose, *path: low.get(path, real(root, purpose, *path)))
    assert plan_error(flat([hand_sources(1, "training", "hand-a")])) == "source_collision"


def test_the_same_hand_twice_is_a_collision():
    hand = hand_sources(1, "training", "hand-63")
    assert plan_error(flat([hand, hand])) == "source_collision"


def test_an_evaluation_source_among_the_training_s_is_seen():
    mine = flat([hand_sources(1, "training", "hand-63")])
    theirs = evaluation_sources(4, GROUPS)
    assert len(theirs) == len({one.seed for one in theirs}) and plan_error(mine, theirs) is None
    assert plan_error([*mine, theirs[5]], theirs) == "source_shared"
    assert plan_error(mine, theirs, taken=(mine[3].seed,)) == "source_shared"  # a seed the roles hold besides
    assert plan_error(mine, theirs, taken=(4, 5)) is None


def test_the_order_of_the_sources_changes_nothing_of_the_judgement():
    mine = flat([hand_sources(1, "training", "hand-63"), hand_sources(1, "training", "hand-64")])
    assert plan_error(list(reversed(mine))) is None and plan_error([*mine, mine[0]]) == "source_collision"


@pytest.mark.parametrize("bad", ["seed", "derived", "none"])
def test_a_source_that_is_not_what_its_name_derives_makes_no_plan(bad):
    mine = flat([hand_sources(1, "training", "hand-63")])
    wrong = {"seed": Source(**{**mine[0].__dict__, "seed": mine[0].derived % 2**32}),
             "derived": Source(**{**mine[0].__dict__, "derived": mine[0].derived ^ 1}), "none": 5}[bad]
    assert plan_error([wrong, *mine[1:]]) == "source_not_derived" and plan_error(mine, [wrong]) == "source_not_derived"
    assert plan_error([]) == "source_not_derived" and plan_error(mine, taken=(True,)) == "bad_taken"
    assert plan_error(mine, taken=(-1,)) == "bad_taken" and plan_error(mine, taken=(2**63,)) == "bad_taken"


def test_the_evaluation_s_sources_are_those_its_report_derives():
    from training.evaluation_report import PURPOSES, sources

    theirs = {one.derived for one in evaluation_sources(4, GROUPS)}
    for purpose in PURPOSES:
        if purpose == "training":
            continue
        for lineup in GROUPS:
            for seat in range(6):
                made = sources(4, purpose, lineup, 0, seat)
                assert {made["deal_source"], made["tested_stream"], *made["opponent_streams"]} <= theirs
    with pytest.raises(BadSource):
        evaluation_sources(4, {"no such lineup": [0]})


def test_what_can_be_read_once_only_is_not_taken_for_a_list():
    """Review 8143245395: the type check used the iterator up, and the seed in it was never held against the plan."""
    mine = flat([hand_sources(1, "training", "hand-63")])
    taken = (mine[0].seed,)
    assert plan_error(mine, taken=taken) == "source_shared" and plan_error(mine, taken=list(taken)) == "source_shared"
    assert plan_error(mine, taken=iter(taken)) == "bad_container" and plan_error(iter(mine)) == "bad_container"
    assert plan_error(mine, iter([mine[0]])) == "bad_container" and plan_error(mine, (one for one in mine)) == "bad_container"
    assert plan_error(mine, {mine[0]}) == "bad_container" and plan_error(mine, taken=set(taken)) == "bad_container"


def test_the_groups_of_the_other_partitions_are_lists_and_all_three_are_derived(monkeypatch):
    """Review 8143245395: with `iter([0])` only the screening's 37 sources came out, and a sealed one was missed."""
    theirs = evaluation_sources(4, {"tight_weak": [0]})
    assert len(theirs) == 111 and [sum(one.purpose == purpose for one in theirs) for purpose in ("screening", "evaluation", "sealed")] == [37] * 3
    assert evaluation_sources(4, {"tight_weak": (0,)}) == theirs
    for bad in (iter([0]), (n for n in [0]), {0}, 0):
        with pytest.raises(BadSource):
            evaluation_sources(4, {"tight_weak": bad})
    real = cash_sources.source
    low = {("training", ("hand-a", "deal")): 2, ("sealed", ("tight_weak", 0, "opponent", 2, 3)): 3}  # both give the seed 1
    monkeypatch.setattr(cash_sources, "source", lambda root, purpose, *path: low.get((purpose, path), real(root, purpose, *path)))
    mine = flat([hand_sources(4, "training", "hand-a")])
    assert mine[0].seed == 1 and plan_error(mine, evaluation_sources(4, {"tight_weak": [0]})) == "source_shared"
    assert plan_error(flat([hand_sources(4, "training", "hand-b")]), evaluation_sources(4, {"tight_weak": [0]})) is None
