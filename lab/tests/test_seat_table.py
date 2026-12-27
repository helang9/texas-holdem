"""CASH-01 step 3: the policies seated at the stand-in table (Issue #1, comment 8126962273).

Six seats, bankroll 500000 and buy-in 20000 virtual cents each, blinds
100/200, no ante, rake 500 basis points capped at 600. The hands are dealt by
`deal_rebuy_session`, so every report is checked against the engine. These are
fixed rules playing each other: the figures say nothing about a learnt model.
"""

import copy
import json

import pytest

from agents.seat_policy import PRESSURE, STATION, BadView, SeatAgent, load_snapshot
from agents.seat_table import PolicyReferee, read_reply, view_of
from database.referee_deal import deal_session
from database.referee_rebuy_deal import deal_rebuy_session
from database.referee_rebuy_ledger import _run_error
from engine.game_engine import Hand, Rules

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
        one, two = (json.dumps(view_of(h, seat), separators=(",", ":")) for h in (hand, other))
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
    assert view_of(Guarded(hand, seat), seat) == view_of(hand, seat)
    text = json.dumps(view_of(hand, seat))
    for i, cards in enumerate(hand.holes):
        if i != seat:
            assert not any(card in text for card in cards)
    with pytest.raises(ValueError):
        view_of(hand, (seat + 1) % 6)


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


# ------------------------------------------------ review 8127794620: turns and replies as D01 reads them


def test_the_first_turn_is_the_number_of_antes_and_blinds_posted():
    plain = Hand([20000] * 6, 5, 60, RULES)
    assert plain.actor == 2 and view_of(plain, 2)["turn"] == 2
    ante = Hand([20000] * 6, 5, 60, Rules(100, 200, 10, 500, 600))
    assert ante.actor == 2 and view_of(ante, 2)["turn"] == 8


@pytest.mark.parametrize("rules, first", [(RULES, 2), (Rules(100, 200, 10, 500, 600), 8)], ids=["no ante", "ante 10"])
def test_every_turn_handed_over_is_the_length_of_the_history_and_every_answer_repeats_it(rules, first):
    referee = table()
    found = deal_rebuy_session("T", FUNDING, 5, rules, (60,), referee)
    assert found.status == "complete"
    turns = []
    for asked, answer in referee.talk:
        view, reply = json.loads(asked), json.loads(answer)
        assert view["turn"] == len(view["history"]) == reply["turn"] and type(reply["turn"]) is int
        turns.append(view["turn"])
    assert turns[0] == first and turns == list(range(first, first + len(turns)))  # each decision adds one row


class Rewriter:
    """An honest control whose first answer is rewritten as text."""

    def __init__(self, rewrite):
        self.inner, self.rewrite, self.done = SeatAgent(STATION, 1), rewrite, False

    def act(self, text):
        answer = self.inner.act(text)
        if self.done:
            return answer
        self.done = True
        return self.rewrite(answer, json.loads(answer))


def _with(reply, **changes):
    return json.dumps({**reply, **changes}, separators=(",", ":"))


BAD_TEXTS = pytest.mark.parametrize("rewrite", [
    lambda text, reply: text.replace(f'"seat":{reply["seat"]}', f'"seat":{reply["seat"]}.0'),
    lambda text, reply: text.replace(f'"turn":{reply["turn"]}', f'"turn":{reply["turn"]}.0'),
    lambda text, reply: text.replace("{", f'{{"turn":{reply["turn"]},', 1),
    lambda text, reply: text.replace("{", '{"turn":0,', 1),
    lambda text, reply: text + " " * 513,
    lambda text, reply: text + " " * (513 - len(text)),
    lambda text, reply: text.replace('"seat":2', '"seat":true'),
    lambda text, reply: _with(reply, turn=str(reply["turn"])),
    lambda text, reply: _with(reply, action="raise_to", target=400.0),
    lambda text, reply: _with(reply, action="raise_to", target=True),
    lambda text, reply: _with(reply, action=None),
    lambda text, reply: text.encode(),
    lambda text, reply: None,
    lambda text, reply: "",
], ids=["seat 2.0", "turn 2.0", "turn twice", "turn twice, first another", "513 spaces more", "513 bytes", "seat true",
        "turn as text", "target a float", "target True", "no action", "bytes", "nothing", "empty"])


@BAD_TEXTS
def test_an_answer_the_referee_of_d01_refuses_stops_the_run_here_too(rewrite):
    agents = [SeatAgent(STATION, 0), SeatAgent(STATION, 1), Rewriter(rewrite), *[SeatAgent(STATION, n) for n in (3, 4, 5)]]
    found = deal_session("T", [20000] * 6, 5, RULES, (60, 61), PolicyReferee(agents))
    assert (found.status, found.code, found.hand_no, found.hands) == ("rejected", "deal_failed", 1, ())
    assert agents[2].done and agents[3].raise_opportunities == 0  # stopped at the first answer: nobody after it was asked


def test_an_answer_of_exactly_512_bytes_is_read_and_one_byte_more_is_not():
    text = '{"seat":2,"turn":2,"action":"fold","target":null}'
    assert read_reply(text + " " * (512 - len(text)), 2, 2) == ("fold", None)
    with pytest.raises(ValueError):
        read_reply(text + " " * (513 - len(text)), 2, 2)
    wide = text.replace("}", "}" + "\u00a0" * 232)  # 232 two-byte spaces: 513 bytes in 281 characters
    assert len(wide) < 512 < len(wide.encode())
    with pytest.raises(ValueError):
        read_reply(wide, 2, 2)
    agents = [SeatAgent(STATION, n) for n in range(6)]
    agents[2] = Rewriter(lambda t, reply: t + " " * (512 - len(t)))
    assert deal_session("T", [20000] * 6, 5, RULES, (60,), PolicyReferee(agents)).status == "complete"


@pytest.mark.parametrize("text, wanted", [
    ('{"seat":2,"turn":2,"action":"call","target":null}', ("call", None)),
    ('{"target":400,"action":"raise_to","turn":2,"seat":2}', ("raise_to", 400)),
    ('{"seat":2,"turn":2,"action":"check","target":null}', ("check", None)),
])
def test_a_plain_answer_is_read(text, wanted):
    assert read_reply(text, 2, 2) == wanted


# ------------------------------------------- review 8127794620: one agent object is one seat


def test_one_agent_object_at_six_seats_is_refused_before_it_is_shown_anything():
    shared = SeatAgent(PRESSURE, 101)
    with pytest.raises(ValueError, match="shared_agent"):
        PolicyReferee([shared] * 6)
    with pytest.raises(ValueError, match="shared_agent"):
        PolicyReferee([shared, SeatAgent(STATION, 1), shared, *[SeatAgent(STATION, n) for n in (3, 4, 5)]])
    assert (shared.memory(), shared.raise_opportunities, shared.raises) == ({}, 0, 0)
    assert shared.act(json.dumps(view_of(Hand([20000] * 6, 5, 60, RULES), 2))) == \
        SeatAgent(PRESSURE, 101).act(json.dumps(view_of(Hand([20000] * 6, 5, 60, RULES), 2)))  # its stream was not moved


def test_a_seat_given_another_seat_s_agent_after_the_table_was_made_fails_the_hand_before_any_view():
    referee = table()
    referee.agents[1] = referee.agents[0]
    found = deal_session("T", [20000] * 6, 5, RULES, (60, 61), referee)
    assert (found.status, found.code, found.hand_no) == ("rejected", "deal_failed", 1)
    assert referee.talk == [] and referee.calls == []
    for agent in referee.agents:
        assert (agent.memory(), agent.raise_opportunities, agent.raises) == ({}, 0, 0)


def test_six_agents_of_one_snapshot_each_an_object_of_its_own_play_on():
    referee = PolicyReferee([SeatAgent(PRESSURE, 101 + n) for n in range(6)])
    found = deal_rebuy_session("T", FUNDING, 5, RULES, SEEDS[:6], referee)
    assert found.status == "complete" and len({id(agent) for agent in referee.agents}) == 6
    assert len({agent.snapshot.id for agent in referee.agents}) == 1
    for seat, agent in enumerate(referee.agents):
        assert seat not in agent.memory() and agent.memory()


# ------------------------------------------- review 8128229048: an agent stays at the seat it has played


def _state(agent):
    return agent.seat, agent.memory(), agent.raise_opportunities, agent.raises, agent._stream.getstate(), agent._seen


def test_agents_that_change_seats_between_hands_are_refused_before_any_view():
    referee = table()
    assert deal_session("T", [20000] * 6, 5, RULES, (60,), referee).status == "complete"
    assert [agent.seat for agent in referee.agents] == list(range(6))
    referee.agents[0], referee.agents[1] = referee.agents[1], referee.agents[0]
    before, calls = [_state(agent) for agent in referee.agents], len(referee.calls)
    found = deal_session("T", [20000] * 6, 5, RULES, (61,), referee)
    assert (found.status, found.code, found.hand_no, found.hands) == ("rejected", "deal_failed", 1, ())
    assert [_state(agent) for agent in referee.agents] == before and len(referee.calls) == calls
    with pytest.raises(ValueError, match="moved_agent"):
        PolicyReferee(referee.agents)  # nor at a table made anew


def test_an_agent_shown_another_seat_s_view_refuses_it_and_keeps_its_state():
    agent = SeatAgent(PRESSURE, 101)
    hand = Hand([20000] * 6, 5, 60, RULES)
    agent.act(json.dumps(view_of(hand, 2)))
    hand.act(2, "fold")
    before = _state(agent)
    with pytest.raises(BadView, match="seat_changed"):
        agent.act(json.dumps(view_of(hand, 3)))
    assert _state(agent) == before and agent.seat == 2


def test_the_same_seats_over_a_session_keep_what_they_have_learnt():
    _, referee, _ = run(seeds=SEEDS[:6])
    for seat, agent in enumerate(referee.agents):
        assert agent.seat == seat and agent.memory() and seat not in agent.memory()


def test_changed_seats_built_anew_play_as_a_table_that_never_sat_otherwise():
    swapped = (LINEUP[1], LINEUP[0], *LINEUP[2:])
    streams = (102, 101, 103, 104, 105, 106)
    first = table()
    assert deal_session("T", [20000] * 6, 5, RULES, (60,), first).status == "complete"
    rebuilt = PolicyReferee([SeatAgent(agent.snapshot, stream) for agent, stream in zip(
        (first.agents[1], first.agents[0], *first.agents[2:]), streams, strict=True)])
    control = table(swapped, streams)
    one = deal_session("T", [20000] * 6, 5, RULES, (61,), rebuilt)
    two = deal_session("T", [20000] * 6, 5, RULES, (61,), control)
    assert one.status == "complete" and one == two and rebuilt.talk == control.talk
