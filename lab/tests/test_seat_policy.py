"""CASH-01 step 3: the two seat policies on synthetic views (Issue #1, comment 8126962273).

Every view here is made up by hand or taken from the stand-in table; chips are
virtual. What is checked is how a fixed rule answers a view - not that it wins.
"""

import copy
import json
from fractions import Fraction
from random import Random

import pytest

from agents.seat_policy import (
    PARAMETERS,
    PRESSURE,
    STATION,
    VIEW_KEYS,
    BadSnapshot,
    BadView,
    SeatAgent,
    Snapshot,
    load_snapshot,
    parse_view,
    snapshot,
    strength_bps,
)

RULES = {"sb": 100, "bb": 200, "ante": 0, "rake_bps": 500, "cap": 600}
BLINDS = [[0, 1, "sb", 100, 100, 100], [0, 2, "bb", 200, 200, 300]]


def view(seat=0, hole=("As", "Ad"), board=(), stacks=(20000,) * 6, bets=(0, 100, 200, 0, 0, 0), live=None, history=BLINDS,
         call=200, minimum=400, maximum=None, street=0, paid=None, **more):
    """Six seats, button 0, blinds posted, seat to act; nothing in it but what a seat is shown.

    `turn` is the length of the history, as the referee counts it.
    """
    stacks, bets = list(stacks), list(bets)
    paid = list(paid) if paid else list(bets)
    full = bets[seat] + stacks[seat]
    made = {"seat": seat, "turn": len(history), "button": 0, "street": street, "hole": list(hole), "board": list(board),
            "stacks": stacks, "live": list(live) if live else list(range(len(stacks))), "paid": paid, "bets": bets,
            "history": copy.deepcopy(history), "rules": dict(RULES),
            "legal": {"call": call, "minimum": minimum, "maximum": (maximum or full) if minimum else None}, **more}
    return json.dumps(made)


def answer(agent, text):
    reply = json.loads(agent.act(text))
    assert set(reply) == {"seat", "turn", "action", "target"}
    assert (reply["seat"], reply["turn"]) == (json.loads(text)["seat"], json.loads(text)["turn"])
    assert (reply["target"] is not None) == (reply["action"] == "raise_to")
    return reply["action"], reply["target"]


def quiet(seed=0):
    """A stream seed whose first draw is no bluff under the default snapshot."""
    return next(s for s in range(seed, seed + 1000) if Random(s).randrange(10000) >= PRESSURE.get("bluff_bps"))


def bluffing():
    return next(s for s in range(1000) if Random(s).randrange(10000) < PRESSURE.get("bluff_bps"))


BOTH = pytest.mark.parametrize("frozen", [PRESSURE, STATION], ids=["pressure", "station"])
RAISED = [*BLINDS, [0, 3, "raise_to", 600, 600, 900]]
RAISED_TWICE = [*BLINDS, [0, 4, "call", 200, 200, 500], [0, 5, "fold", 0, 0, 500], [0, 0, "fold", 0, 0, 500]]


# ------------------------------------------------------------------- the view and the answer


@BOTH
def test_the_answer_names_the_seat_the_turn_an_action_and_a_target_only_for_a_raise(frozen):
    agent = SeatAgent(frozen, quiet())
    action, target = answer(agent, view(seat=3, history=RAISED_TWICE))
    assert action == "raise_to" and 400 <= target <= 20000 and json.loads(view(history=RAISED_TWICE))["turn"] == 5  # aces
    assert answer(agent, view(seat=3, hole=("7c", "2d"), call=0, minimum=None))[0] == "check"


@pytest.mark.parametrize("key, value", [("seed", 60), ("deck", ["As"]), ("holes", [["As", "Ad"]] * 6), ("deal_seed", 1),
                                        ("runout", []), ("hand_no", 1), ("memory", {})])
@BOTH
def test_a_view_that_carries_anything_more_is_refused_and_nothing_is_drawn_or_remembered(frozen, key, value):
    agent, twin = SeatAgent(frozen, 5), SeatAgent(frozen, 5)
    with pytest.raises(BadView) as fault:
        agent.act(view(history=RAISED, **{key: value}))
    assert str(fault.value) == "bad_view" and agent.memory() == {} and agent.raise_opportunities == 0
    assert agent.act(view()) == twin.act(view())  # the stream was not moved on


@pytest.mark.parametrize("key", VIEW_KEYS)
def test_a_view_with_a_key_missing_is_refused(key):
    made = json.loads(view())
    del made[key]
    with pytest.raises(BadView):
        parse_view(json.dumps(made))


@pytest.mark.parametrize("change", [
    {"seat": 6}, {"seat": True}, {"turn": -1}, {"turn": 0}, {"turn": 3}, {"turn": 2.0}, {"street": 4}, {"hole": ["As"]}, {"hole": ["As", "As"]}, {"hole": ["As", "1d"]},
    {"board": ["2c"]}, {"board": ["As", "2c", "3c"]}, {"stacks": [20000] * 5}, {"stacks": [20000.0] * 6}, {"live": [1, 2]},
    {"live": [0, 0, 1]}, {"rules": {**RULES, "bb": 0}}, {"rules": {**RULES, "seed": 1}}, {"legal": {"call": 200}},
    {"legal": {"call": 200, "minimum": 400, "maximum": None}}, {"legal": {"call": 200, "minimum": 400, "maximum": 300}},
    {"legal": {"call": 200, "minimum": 400, "maximum": 800, "deck": 1}}, {"history": [[0, 1, "sb", 100, 100]]},
    {"history": [[0, 9, "sb", 100, 100, 100]]}, {"history": "none"},
], ids=lambda c: f"{next(iter(c))}")
def test_a_view_that_is_not_one_seat_s_view_is_refused(change):
    with pytest.raises(BadView):
        parse_view(json.dumps({**json.loads(view()), **change}))
    for text in ("", "[]", "null", "{", None, 7):
        with pytest.raises(BadView):
            parse_view(text)


def test_the_order_of_the_keys_does_not_matter():
    made = json.loads(view())
    turned = json.dumps(dict(reversed(made.items())))
    assert SeatAgent(PRESSURE, 3).act(turned) == SeatAgent(PRESSURE, 3).act(view())


# ----------------------------------------------------------------------- no right to raise


@BOTH
@pytest.mark.parametrize("seed", range(40))
def test_without_the_right_to_raise_no_raise_is_ever_answered(frozen, seed):
    deck = [r + s for r in "23456789TJQKA" for s in "cdhs"]
    Random(seed).shuffle(deck)
    street = seed % 4
    board = deck[2:2 + (0, 3, 4, 5)[street]]
    call = (0, 200, 5000, 19800)[seed % 4]
    agent = SeatAgent(frozen, seed)
    action, target = answer(agent, view(hole=deck[:2], board=board, street=street, call=call, minimum=None, history=RAISED))
    assert action in (("check",) if call == 0 else ("call", "fold")) and target is None
    assert (agent.raise_opportunities, agent.raises, agent.raise_rate()) == (0, 0, None)


@BOTH
def test_what_costs_nothing_is_never_folded(frozen):
    for seed in range(30):
        assert answer(SeatAgent(frozen, seed), view(hole=("7c", "2d"), call=0, minimum=None))[0] == "check"


# --------------------------------------------------- the candidate's raise depends on the view


def pressure(text, seed=None):
    return answer(SeatAgent(PRESSURE, quiet() if seed is None else seed), text)


def test_the_same_cards_raise_unraised_and_only_call_once_somebody_has_raised():
    cards, three = ("Ks", "Qs"), (0, 2, 3)  # 6410: over the bar to open against two, under the bar to raise back
    assert pressure(view(hole=cards, live=three))[0] == "raise_to"
    assert pressure(view(hole=cards, live=three, history=RAISED, bets=(0, 100, 200, 600, 0, 0), call=600, minimum=1000))[0] == "call"
    assert pressure(view(hole=("As", "Ad"), history=RAISED, bets=(0, 100, 200, 600, 0, 0), call=600, minimum=1000))[0] == "raise_to"


def test_the_same_cards_raise_against_one_opponent_and_not_against_five():
    cards = ("Kc", "Tc")
    assert strength_bps(cards, ()) == 5900
    assert pressure(view(hole=cards))[0] == "call"  # five opponents: the bar is 5200 + 4 * 400
    assert pressure(view(hole=cards, live=(0, 2)))[0] == "raise_to"  # one opponent: 5200


def test_a_short_stack_raises_all_in_and_a_deep_one_by_the_pot():
    deep = pressure(view())
    assert deep == ("raise_to", 575)  # 0 + call 200 + three quarters of (300 + 200)
    short = [2400, *[20000] * 5]
    assert pressure(view(stacks=short)) == ("raise_to", 2400)  # twelve big blinds behind: all of it
    assert pressure(view(stacks=[2401, *[20000] * 5])) == ("raise_to", 575)
    assert pressure(view(minimum=700)) == ("raise_to", 700)  # never under the minimum
    assert pressure(view(maximum=500)) == ("raise_to", 500)  # never over the maximum


def test_a_call_is_made_by_the_price_and_the_cards():
    weak = ("7c", "2d")
    assert pressure(view(hole=weak, call=200))[0] == "fold"
    assert pressure(view(hole=("9c", "8c"), call=200, live=(0, 1, 2, 3, 4, 5)))[0] == "call"
    big = view(hole=("9c", "8c"), history=RAISED, bets=(0, 100, 200, 19000, 0, 0), paid=(0, 100, 200, 19000, 0, 0),
               call=19000, minimum=None)
    assert pressure(big)[0] == "fold"


def test_a_bluff_is_a_raise_the_cards_do_not_ask_for_and_only_when_nobody_has_raised():
    weak = ("7c", "2d")
    assert pressure(view(hole=weak), bluffing())[0] == "raise_to"
    assert pressure(view(hole=weak), quiet())[0] == "fold"
    assert pressure(view(hole=weak, history=RAISED, bets=(0, 100, 200, 600, 0, 0), call=600, minimum=1000), bluffing())[0] == "fold"


def test_a_raiser_seen_to_raise_often_is_raised_back_and_one_seen_to_raise_rarely_is_not():
    cards = ("9s", "9d")  # 8300 before the flop: the bar against a raise is 8200, moved by what was seen
    assert strength_bps(cards, ()) == 8300
    facing = view(hole=cards, history=RAISED, bets=(0, 100, 200, 600, 0, 0), call=600, minimum=1000)

    def after(actions):
        agent = SeatAgent(PRESSURE, quiet())
        for action in actions:  # earlier hands in which seat 3 was seen to act
            seen = [*BLINDS, [0, 3, action, 600 if action == "raise_to" else 0, 600, 900]]
            agent.act(view(hole=("7c", "2d"), history=seen, call=0, minimum=None))
        return agent, answer(agent, facing)

    assert after([])[1][0] == "raise_to"  # nothing seen: the bar as frozen
    loose, did = after(["raise_to"] * 6)
    assert did[0] == "raise_to" and loose.memory()[3] == (7, 7)
    tight, did = after(["fold"] * 6)
    assert did[0] == "call" and tight.memory()[3] == (7, 1)


# ------------------------------------------------------------------- the control is another rule


def test_the_control_calls_by_the_price_and_raises_only_its_best_hands_by_the_minimum():
    station = SeatAgent(STATION, 0)
    assert answer(station, view(hole=("7c", "2d"), call=200)) == ("fold", None)  # 200 into 300: 4000 of 10000
    assert answer(station, view(hole=("7c", "2d"), call=100)) == ("call", None)
    assert answer(station, view(hole=("Ks", "Qs"))) == ("call", None)  # the candidate raises these
    assert answer(station, view(hole=("As", "Ad"))) == ("raise_to", 400)
    assert (station.raise_opportunities, station.raises, station.raise_rate()) == (4, 1, Fraction(1, 4))


def test_the_control_uses_no_draw_and_no_memory_and_the_two_rules_share_no_parameter():
    views = [view(hole=h, history=RAISED, call=c) for h in (("Ks", "Qs"), ("7c", "2d"), ("As", "Ad")) for c in (100, 200, 900)]
    assert [SeatAgent(STATION, 1).act(v) for v in views] == [SeatAgent(STATION, 99).act(v) for v in views]
    assert not set(PARAMETERS["pressure"]) & set(PARAMETERS["station"])
    differ = [v for v in views if json.loads(SeatAgent(STATION, 1).act(v))["action"] != json.loads(SeatAgent(PRESSURE, quiet()).act(v))["action"]]
    assert differ


# -------------------------------------------------------------------------- stream and memory


def test_the_same_snapshot_the_same_stream_and_the_same_views_give_the_same_answers():
    views = [view(hole=h) for h in [("7c", "2d"), ("Ks", "Qs"), ("9c", "8c"), ("As", "Ad")] * 10]
    a, b, other = SeatAgent(PRESSURE, 11), SeatAgent(PRESSURE, 11), SeatAgent(PRESSURE, 12)
    said = [a.act(v) for v in views]
    assert said == [b.act(v) for v in views] and said != [other.act(v) for v in views]


def test_one_draw_is_taken_at_every_decision_whatever_is_decided():
    views = [view(hole=("As", "Ad")), view(hole=("7c", "2d"), call=0, minimum=None), view(hole=("7c", "2d"), call=5000, minimum=None)]
    for frozen in (PRESSURE, STATION):
        agent, stream = SeatAgent(frozen, 21), Random(21)
        for text in views:
            agent.act(text)
            stream.randrange(10000)
        assert agent._stream.getstate() == stream.getstate()


def test_two_agents_of_one_snapshot_keep_memories_of_their_own():
    a, b = SeatAgent(PRESSURE, quiet()), SeatAgent(PRESSURE, quiet())
    a.act(view(seat=0, history=RAISED, call=0, minimum=None, hole=("7c", "2d")))
    assert a.memory() == {3: (1, 1)} and b.memory() == {}
    b.act(view(seat=3, history=RAISED, call=0, minimum=None, hole=("7c", "2d")))
    assert b.memory() == {} and a.memory() == {3: (1, 1)}  # its own raise is not remembered as an opponent's


def test_a_hand_shown_in_pieces_is_counted_once_and_a_new_hand_is_counted_anew():
    agent = SeatAgent(PRESSURE, quiet())
    more = [*RAISED, [0, 4, "call", 600, 600, 1500], [0, 5, "fold", 0, 0, 1500]]
    agent.act(view(history=RAISED, call=0, minimum=None, hole=("7c", "2d")))
    agent.act(view(history=more, call=0, minimum=None, hole=("7c", "2d")))
    assert agent.memory() == {3: (1, 1), 4: (1, 0), 5: (1, 0)}  # blinds are not voluntary and are not counted
    agent.act(view(history=RAISED, call=0, minimum=None, hole=("7c", "2d")))
    assert agent.memory() == {3: (2, 2), 4: (1, 0), 5: (1, 0)}


# ------------------------------------------------------------------------------- snapshots


@BOTH
def test_a_snapshot_written_and_loaded_is_the_same_and_decides_the_same(frozen):
    loaded = load_snapshot(frozen.text())
    assert loaded == frozen and loaded.id == frozen.id and len(frozen.id) == 64 and loaded is not frozen
    views = [view(hole=h, call=c) for h in (("7c", "2d"), ("Ks", "Qs"), ("9c", "8c"), ("As", "Ad"), ("Jd", "8d"))
             for c in (100, 200, 2000)]
    assert [SeatAgent(frozen, 4).act(v) for v in views] == [SeatAgent(loaded, 4).act(v) for v in views]


def test_the_two_snapshots_have_names_of_their_own_and_cannot_be_changed_in_place():
    assert PRESSURE.id != STATION.id
    with pytest.raises(AttributeError):
        PRESSURE.kind = "station"
    assert type(PRESSURE.params) is tuple and all(type(pair) is tuple for pair in PRESSURE.params)


@pytest.mark.parametrize("text", [
    "", "{}", "null", PRESSURE.text() + " ", PRESSURE.text().replace(",", ", ", 1),
    json.dumps({"params": dict(PRESSURE.params), "kind": "pressure"}),
    json.dumps({"kind": "pressure", "params": {**dict(PRESSURE.params), "extra": 1}}, sort_keys=True, separators=(",", ":")),
    PRESSURE.text().replace("5200", "5200.0"), PRESSURE.text().replace("5200", "true"), PRESSURE.text().replace("5200", "-1"),
    PRESSURE.text().replace("pressure", "other"), STATION.text().replace("station", "pressure"),
    PRESSURE.text().replace('"open_bps":5200,', ""), None, 5,
], ids=range(15))
def test_a_text_that_is_not_the_canonical_text_of_a_snapshot_is_not_loaded(text):
    with pytest.raises(BadSnapshot):
        load_snapshot(text)


def test_a_snapshot_cannot_be_made_with_a_parameter_missing_unknown_or_not_a_whole_number():
    for bad in ({}, {**dict(STATION.params), "more": 1}, {**dict(STATION.params), "raise_bps": 0.5},
                {**dict(STATION.params), "raise_bps": True}, {**dict(STATION.params), "raise_bps": -1}):
        with pytest.raises(BadSnapshot):
            snapshot("station", **bad)
    with pytest.raises(BadSnapshot):
        Snapshot("station", tuple(reversed(STATION.params)))
    with pytest.raises(BadSnapshot):
        SeatAgent(STATION.text(), 1)


@pytest.mark.parametrize("name, value, text, before, after", [
    ("open_bps", 9000, view(hole=("Ks", "Qs"), live=(0, 2, 3)), "raise_to", "call"),
    ("multiway_bps", 0, view(hole=("Kc", "Tc")), "call", "raise_to"),
    ("short_stack_bb", 0, view(stacks=[2400, *[20000] * 5]), ("raise_to", 2400), ("raise_to", 575)),
    ("raise_pot_bps", 10000, view(), ("raise_to", 575), ("raise_to", 700)),
    ("call_margin_bps", 6000, view(hole=("9c", "8c"), call=200, minimum=None), "call", "fold"),
    ("reraise_bps", 20000, view(history=RAISED, bets=(0, 100, 200, 600, 0, 0), call=600, minimum=1000), "raise_to", "call"),
], ids=lambda x: x if type(x) is str and x.endswith(("bps", "bb")) else None)
def test_one_parameter_changed_changes_the_answer_it_governs_and_nothing_else_about_the_agent(name, value, text, before, after):
    other = PRESSURE.changed(name, value)
    assert other.id != PRESSURE.id and sum(a != b for a, b in zip(other.params, PRESSURE.params, strict=True)) == 1
    old, new = SeatAgent(PRESSURE, quiet()), SeatAgent(other, quiet())
    was, now = answer(old, text), answer(new, text)
    assert (was[0] if type(before) is str else was) == before and (now[0] if type(after) is str else now) == after
    assert old._stream.getstate() == new._stream.getstate() and old.memory() == new.memory()
    assert old.raise_opportunities == new.raise_opportunities


def test_the_bluff_and_the_reading_of_a_raiser_are_parameters_too():
    weak = view(hole=("7c", "2d"))
    assert answer(SeatAgent(PRESSURE, bluffing()), weak)[0] == "raise_to"
    assert answer(SeatAgent(PRESSURE.changed("bluff_bps", 0), bluffing()), weak)[0] == "fold"
    facing = view(hole=("9s", "9d"), history=RAISED, bets=(0, 100, 200, 600, 0, 0), call=600, minimum=1000)
    seen = view(hole=("7c", "2d"), history=[*BLINDS, [0, 3, "fold", 0, 0, 300]], call=0, minimum=None)
    for frozen, wanted in ((PRESSURE, "call"), (PRESSURE.changed("versus_raiser_bps", 0), "raise_to")):
        agent = SeatAgent(frozen, quiet())
        for _ in range(6):
            agent.act(seen)  # each a hand of its own: the history does not go on
        assert answer(agent, facing)[0] == wanted


# -------------------------------------------------------------------------------- the cards


def test_the_strength_of_a_seat_s_cards_is_between_nothing_and_everything_and_orders_plain_cases():
    deck = [r + s for r in "23456789TJQKA" for s in "cdhs"]
    for seed in range(300):
        Random(seed).shuffle(deck)
        for cards in (0, 3, 4, 5):
            assert 0 <= strength_bps(deck[:2], deck[2:2 + cards]) <= 10000
    assert strength_bps(("As", "Ad"), ()) > strength_bps(("Ks", "Kd"), ()) > strength_bps(("As", "Ks"), ()) \
        > strength_bps(("As", "Kd"), ()) > strength_bps(("7c", "2d"), ())
    flop = ("Kc", "7d", "2s")
    assert strength_bps(("Ks", "Kd"), flop) > strength_bps(("Ks", "7s"), flop) > strength_bps(("Ks", "Qd"), flop) \
        > strength_bps(("7s", "6s"), flop) > strength_bps(("Qs", "Jd"), flop)
    assert strength_bps(("Ah", "5h"), ("Kh", "9h", "2h")) == 9400 and strength_bps(("9s", "8d"), ("7c", "6d", "5s")) == 9000
    assert strength_bps(("Qs", "Jd"), ("Kc", "Kd", "2s")) < 5200  # a pair on the board is not this seat's pair
