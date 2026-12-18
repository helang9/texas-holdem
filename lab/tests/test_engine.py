from random import Random

import pytest

from engine.game_engine import Hand, Rules
from engine.hand_evaluator import rank
from engine.side_pot import settle


def play(h, *actions):
    for a in actions:
        if isinstance(a, int):
            h.act(h.actor, "raise_to", a)
        else:
            h.act(h.actor, a)


def test_heads_up():
    h = Hand([1000] * 2, 0, 42)
    assert h.actor == 0 and h.bets == [100, 200]
    play(h, "call", "check")
    for n in (3, 4, 5):
        assert len(h.board) == n and h.actor == 1
        play(h, "check", "check")
    assert h.actor is None and len(set(sum(h.holes, ()) + h.board)) == 9


def test_unmatched():
    h = Hand([1000] * 3, 0, 1, Rules(rake_bps=500, cap=100))
    play(h, 1000, "fold", "fold")
    assert h.refunds == [800, 0, 0] and h.stacks == [1300, 900, 800] and not h.rake


def test_illegal_atomic():
    h = Hand([2000] * 6, 0, 3)
    assert h.actor == 3
    for args in [
        (3, "check"),
        (2, "call"),
        (3, "raise_to", 399),
        (3, "raise_to", 2001),
        (3, "raise_to", 400.0),
        (3, "fold", 1),
    ]:
        with pytest.raises(ValueError):
            h.act(*args)
        assert h.actor == 3 and sum(h.paid) == 300 and len(h.history) == 2
    play(h, 550)
    assert h.legal().minimum == 900


def test_short_raise():
    h = Hand([2000, 700, 2000], 0, 9)
    play(h, 600, 700, "call")
    assert h.legal().minimum is None and h.legal().call == 100
    with pytest.raises(ValueError):
        play(h, 1100)


def test_reopen():
    h = Hand([700, 1000, 2000, 2000], 0, 9)
    play(h, 600, 700, 1000, "call")
    assert h.actor == 3 and h.legal().minimum == 1400


def test_short_blind():
    h = Hand([500, 50], 0, 5)
    assert h.actor is None and h.refunds == [50, 0]
    h = Hand([500, 500, 50], 0, 5)
    assert h.legal().call == 200
    play(h, "fold")
    assert h.refunds == [0, 50, 0]


def test_ante():
    h = Hand([10, 1000, 1500], 0, 2, Rules(ante=20))
    assert h.paid == [10, 120, 220]
    play(h, 980, "call")
    assert [p.gross for p in h.pots] == [30, 1980]


def test_side_pots():
    awards, refunds, pots = settle([100, 250, 400, 300], {0: 8, 1: 6, 2: 1}, 0, 500, 25)
    assert awards == [380, 445, 100, 0] and refunds == [0, 0, 100, 0]
    assert [p.rake for p in pots] == [20, 5, 0]


def test_tie():
    assert settle([5] * 3, {0: 9, 2: 9}, 0, 0, 0)[0] == [7, 0, 8]


def test_rake():
    h = Hand([1000] * 2, 0, 42, Rules(rake_bps=500, cap=60))
    play(h, "call", "check", 800, "fold")
    assert h.rake == 20 and h.refunds == [0, 800] and h.stacks == [800, 1180]


def test_rank():
    def score(cards):
        return rank(tuple(cards.split()[:2]), tuple(cards.split()[2:]))

    cases = [
        "As Kc 8d 7s 6d 3h 2s",
        "As Ac 8d 7s 6d 3h 2s",
        "As Ac 8d 8s 6d 3h 2s",
        "As Ac Ad 7s 6d 3h 2s",
        "As 2d 3d 4h 5s 9c Ks",
        "2c 3d 4d 5h 6s 9c Ks",
        "As Ks 8s 7s 6s 3h 2s",
        "As Ac Ad 7s 7d 3h 2s",
        "As Ac Ad Ah 7d 3h 2s",
        "As Ks Qs Js Ts 3h 2s",
    ]
    scores = list(map(score, cases))
    assert scores == sorted(set(scores))
    assert scores[-1] == score("2d 9d Qs Js Ts As Ks")
    with pytest.raises(ValueError):
        score("2d 2d Qs Js Ts As Ks")


@pytest.mark.parametrize("n", range(2, 10))
def test_random(n):
    for seed in range(150):
        rng = Random(seed)
        h = Hand(
            [rng.randint(1, 1500) for _ in range(n)],
            seed % n,
            seed,
            Rules(ante=25, rake_bps=450, cap=50),
        )
        actions = []
        while h.actor is not None:
            assert sum(h.stacks) + sum(h.paid) == sum(h.start)
            menu = h.legal()
            choices = ["call", "fold"] if menu.call else ["check"]
            if menu.minimum:
                choices.extend([menu.minimum, menu.maximum])
            a = rng.choice(choices)
            actions.append(a)
            play(h, a)
            assert len(actions) < 200
        assert min(h.stacks) >= 0 and sum(h.stacks) + h.rake == sum(h.start)
        copy = Hand(list(h.start), h.button, h.seed, h.rules)
        play(copy, *actions)
        assert (copy.history, copy.board, copy.holes, copy.stacks) == (
            h.history,
            h.board,
            h.holes,
            h.stacks,
        )
