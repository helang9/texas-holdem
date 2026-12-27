"""CASH-01 step 3: the policies seated at the stand-in table (Issue #1, comment 8126962273).

Six seats, bankroll 500000 and buy-in 20000 virtual cents each, blinds
100/200, no ante, rake 500 basis points capped at 600. The hands are dealt by
`deal_rebuy_session`, so every report is checked against the engine. These are
fixed rules playing each other: the figures say nothing about a learnt model.
"""

import copy
import json

import pytest

from agents.seat_policy import PRESSURE, STATION, SeatAgent, load_snapshot
from agents.seat_table import PolicyReferee, view_of
from database.referee_deal import deal_session
from database.referee_rebuy_deal import deal_rebuy_session
from database.referee_rebuy_ledger import _run_error
from engine.game_engine import Hand

from .test_referee_record import RULES

FUNDING = ((500000, 20000),) * 6
SEEDS = tuple(range(60, 84))
LINEUP = (PRESSURE, STATION, STATION, STATION, STATION, STATION)


def table(lineup=LINEUP, streams=(101, 102, 103, 104, 105, 106)):
    return PolicyReferee([SeatAgent(frozen, stream) for frozen, stream in zip(lineup, streams, strict=True)])


def run(lineup=LINEUP, seeds=SEEDS, **more):
    referee = table(lineup, **more)
    talk = []

    def keeping(*args, **kwargs):
        report = referee(*args, **kwargs)
        talk.extend(referee.talk)
        return report
    return deal_rebuy_session("T", FUNDING, 5, RULES, seeds, keeping), referee, talk


BASE, BASE_REFEREE, BASE_TALK = run()


def test_twenty_four_hands_are_dealt_checked_and_add_up():
    assert BASE.status == "complete" and len(BASE.hands) == 24 and _run_error(BASE, FUNDING) is None
    assert sum(BASE.bank_cents) + sum(BASE.table_cents) + BASE.rake_cents == 3000000
    assert len(BASE_TALK) > 24 * 6


def test_two_tables_of_the_same_snapshots_and_streams_play_the_same_to_the_last_answer():
    other, referee, talk = run()
    assert other == BASE and other.hands == BASE.hands and other.rebuys == BASE.rebuys and talk == BASE_TALK
    for a, b in zip(BASE.hands, other.hands, strict=True):
        assert [x - y for x, y in zip(a["report"]["net"], b["report"]["net"], strict=True)] == [0] * 6
    assert [(a.raises, a.raise_opportunities) for a in referee.agents] == \
        [(a.raises, a.raise_opportunities) for a in BASE_REFEREE.agents]


def test_snapshots_loaded_from_their_texts_play_the_same_run():
    loaded = tuple(load_snapshot(frozen.text()) for frozen in LINEUP)
    assert all(a is not b for a, b in zip(loaded, LINEUP, strict=True))
    other, _, talk = run(loaded)
    assert other.hands == BASE.hands and talk == BASE_TALK


def test_another_stream_for_the_candidate_alone_changes_the_run_and_another_for_a_control_does_not():
    assert run(streams=(999, 102, 103, 104, 105, 106))[0].hands != BASE.hands
    assert run(streams=(101, 999, 103, 104, 105, 106))[0].hands == BASE.hands  # the control draws and does not use it


def test_one_parameter_of_the_candidate_changed_gives_another_run_from_the_same_cards():
    changed = (PRESSURE.changed("open_bps", 9000), *LINEUP[1:])
    other, referee, _ = run(changed)
    assert other.status == "complete" and other.hands != BASE.hands
    assert [h["seed"] for h in other.hands] == [h["seed"] for h in BASE.hands]
    assert referee.agents[0].raises < BASE_REFEREE.agents[0].raises


def test_the_counts_of_each_agent_are_the_counts_of_the_checked_reports():
    for seat, agent in enumerate(BASE_REFEREE.agents):
        could = sum(hand["report"]["raise_opportunities"][seat] for hand in BASE.hands)
        did = sum(hand["report"]["raises"][seat] for hand in BASE.hands)
        assert (agent.raise_opportunities, agent.raises) == (could, did) and could > 0
        assert agent.raise_rate() == pytest.approx(did / could)
    assert BASE_REFEREE.agents[0].raises > 0


def test_every_view_handed_over_has_the_thirteen_keys_and_every_answer_the_four():
    for asked, answer in BASE_TALK:
        view, reply = json.loads(asked), json.loads(answer)
        assert len(view) == 13 and set(view["legal"]) == {"call", "minimum", "maximum"} and len(view["hole"]) == 2
        assert set(reply) == {"seat", "turn", "action", "target"} and reply["seat"] == view["seat"]
        if view["legal"]["minimum"] is None:
            assert reply["action"] != "raise_to"
        if reply["action"] == "raise_to":
            assert view["legal"]["minimum"] <= reply["target"] <= view["legal"]["maximum"]


# ------------------------------------------------------- what a seat is not shown changes nothing


def test_other_cards_behind_the_same_view_get_the_same_answer_from_the_same_stream():
    for seed in range(60, 72):
        hand = Hand([20000] * 6, 5, seed, RULES)
        seat = hand.actor
        other = copy.deepcopy(hand)
        hidden = [card for i, cards in enumerate(hand.holes) if i != seat for card in cards] + list(hand.runout)
        swapped = iter(hidden[::-1])  # every other seat's cards and the cards to come, the other way round
        other.holes = [cards if i == seat else (next(swapped), next(swapped)) for i, cards in enumerate(hand.holes)]
        other.runout = tuple(swapped)
        other.deck = tuple(reversed(hand.deck))
        other.seed = seed + 1000
        assert other.holes != hand.holes and other.runout != hand.runout
        one, two = (json.dumps(view_of(h, seat, 0), separators=(",", ":")) for h in (hand, other))
        assert one == two
        for frozen in (PRESSURE, STATION):
            assert SeatAgent(frozen, 7).act(one) == SeatAgent(frozen, 7).act(two)


class Guarded:
    """A hand that lets `view_of` read one seat's cards and nothing that seat is not shown."""

    def __init__(self, hand, seat):
        object.__setattr__(self, "_hand", hand)
        object.__setattr__(self, "_seat", seat)

    def __getattr__(self, name):
        if name in ("deck", "runout", "seed", "pots", "awards", "refunds"):
            raise AssertionError(f"read: {name}")
        if name == "holes":
            return {self._seat: self._hand.holes[self._seat]}
        return getattr(self._hand, name)


def test_the_view_is_made_without_reading_the_deck_the_seed_or_another_seat_s_cards():
    hand = Hand([20000] * 6, 5, 60, RULES)
    seat = hand.actor
    assert view_of(Guarded(hand, seat), seat, 0) == view_of(hand, seat, 0)
    text = json.dumps(view_of(hand, seat, 0))
    for i, cards in enumerate(hand.holes):
        if i != seat:
            assert not any(card in text for card in cards)
    with pytest.raises(ValueError):
        view_of(hand, (seat + 1) % 6, 0)


# --------------------------------------------------------------------- seats and memories


def test_the_snapshots_seated_the_other_way_round_keep_agents_and_memories_of_their_own():
    turned, referee, _ = run(tuple(reversed(LINEUP)))
    assert turned.status == "complete" and turned.hands != BASE.hands
    candidate = referee.agents[5]
    assert candidate.snapshot == PRESSURE and 5 not in candidate.memory() and set(candidate.memory()) <= {0, 1, 2, 3, 4}
    assert 0 not in BASE_REFEREE.agents[0].memory()
    for seat, agent in enumerate(referee.agents):
        assert seat not in agent.memory()  # nobody remembers itself as an opponent
    assert len({id(agent._acts) for agent in referee.agents}) == 6 and len({id(agent._stream) for agent in referee.agents}) == 6


def test_an_agent_fresh_at_a_seat_knows_nothing_of_what_the_agent_before_it_saw():
    seen = BASE_REFEREE.agents[0].memory()
    assert seen and SeatAgent(PRESSURE, 101).memory() == {}
    _, referee, _ = run(seeds=SEEDS[:1])
    assert sum(done for done, _ in referee.agents[0].memory().values()) < sum(done for done, _ in seen.values())


# ------------------------------------------------------------------------- answers refused


class Parrot:
    def __init__(self, change):
        self.inner, self.change = SeatAgent(STATION, 1), change

    def act(self, text):
        return json.dumps(self.change(json.loads(self.inner.act(text)), json.loads(text)))


@pytest.mark.parametrize("change", [
    lambda reply, view: {**reply, "seat": (reply["seat"] + 1) % 6},
    lambda reply, view: {**reply, "turn": reply["turn"] + 1},
    lambda reply, view: {**reply, "action": "raise_to", "target": 10**9},
    lambda reply, view: {**reply, "action": "raise_to", "target": None},
    lambda reply, view: {**reply, "action": "bet"},
    lambda reply, view: {**reply, "target": 400},
    lambda reply, view: {**reply, "note": "x"},
    lambda reply, view: [reply],
], ids=["seat", "turn", "too much", "no target", "unknown", "target on a call", "a key more", "a list"])
def test_an_answer_for_another_seat_or_turn_or_an_illegal_one_stops_the_run(change):
    agents = [Parrot(change), *[SeatAgent(STATION, n) for n in range(5)]]
    found = deal_session("T", [20000] * 6, 5, RULES, (60, 61), PolicyReferee(agents))
    assert (found.status, found.code, found.hands) == ("rejected", "deal_failed", ())
