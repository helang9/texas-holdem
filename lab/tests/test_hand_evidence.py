"""CASH-03A, second part: the talk a flow keeps of each hand, and the hand rebuilt from it on the engine alone.

Two hands, deals 60 and 61, six seats (seat 0 PRESSURE, the others STATION), streams 101-106: the run reviewed in
comments 8141635027-8142605557, whose nets are (-3775, +4016, -650, 0, 0, 0) with a rake of 409."""

import copy
import json

import pytest

from agents.seat_table import VIEW_KEYS
from training.hand_evidence import BadEvidence, rebuild, rebuild_run, totals

from .test_cash_flow import OPPONENTS, SEEDS, flow, permits

TWO = SEEDS[:2]
NET = (-3775, 4016, -650, 0, 0, 0)


def played(chunk=2, **more):
    step, _ = flow(seeds=TWO, **more)
    while step.state == "open":
        step(chunk, TWO, OPPONENTS, permits()[0])
    return step


@pytest.fixture(scope="module")
def evidence():
    from unittest.mock import patch

    from agents.seat_table import PolicyReferee
    from training import cash_flow

    with patch.object(cash_flow, "PolicyReferee", PolicyReferee):
        return played().evidence


def test_the_two_hands_rebuilt_give_the_reviewed_nets_seat_by_seat_and_the_rake(evidence):
    hands, talks = evidence
    rebuilt = rebuild_run(hands, talks)
    found = totals(rebuilt)
    assert found["net"] == NET and found["rake"] == 409 and sum(NET) == -409
    assert [one.hand_no for one in rebuilt] == [1, 2] and all(sum(one.net) == -one.rake for one in rebuilt)
    assert found["raises"] == tuple(sum(hand["report"]["raises"][seat] for hand in hands) for seat in range(6))
    assert all(len(seat) == 64 for one in rebuilt for seat in one.decisions)


@pytest.mark.parametrize("chunk", [1, 2])
def test_the_same_run_twice_is_the_same_evidence_to_the_last_answer(evidence, chunk):
    again = played(chunk).evidence
    assert again == evidence
    first, second = rebuild_run(*evidence), rebuild_run(*again)
    assert first == second and all(a - b == 0 for a, b in zip(totals(first)["net"], totals(second)["net"], strict=True))


def test_what_a_flow_gives_out_of_its_evidence_is_a_copy(evidence):
    step = played()
    hands, _ = step.evidence
    hands[0]["report"]["net"] = (0,) * 6
    assert step.evidence == evidence


def test_every_view_is_the_seat_s_own_and_carries_no_seed_and_no_other_seat_s_cards(evidence):
    from engine.game_engine import Hand

    hands, talks = evidence
    for hand, talk in zip(hands, talks, strict=True):
        dealt = Hand(list(hand["stacks"]), hand["button"], hand["seed"], hand["rules"])
        holes = [set(cards) for cards in dealt.holes]
        for asked, _ in talk:
            view = json.loads(asked)
            others = set().union(*(cards for seat, cards in enumerate(holes) if seat != view["seat"]))
            assert set(view["hole"]) == holes[view["seat"]] and "seed" not in view and "deck" not in view and "holes" not in view
            assert not others & set(view["hole"]) and tuple(view) == VIEW_KEYS  # the thirteen keys, and none for a seed


def changed(evidence, how):
    hands, talks = copy.deepcopy(evidence)
    hands, talks = list(hands), [list(talk) for talk in talks]
    if how == "one answer of one seat":
        asked, answer = talks[0][0]
        reply = json.loads(answer)
        reply["action"] = "fold" if reply["action"] != "fold" else "call"
        reply.pop("target", None)
        talks[0][0] = (asked, json.dumps({**reply, "target": None}, separators=(",", ":")))
    elif how == "a hand left out":
        hands, talks = hands[:1], talks[:2]
    elif how == "the last hand left out of both":
        hands, talks = hands[1:], talks[1:]
    elif how == "the talks the other way round":
        talks.reverse()
    elif how == "another deal under the same talk":
        hands[0] = {**hands[0], "seed": 62}
    elif how == "a view with another seat's cards":
        asked, answer = talks[0][0]
        view = json.loads(asked)
        view["hole"] = json.loads(talks[0][1][0])["hole"]
        talks[0][0] = (json.dumps(view, separators=(",", ":")), answer)
    elif how == "an answer too many":
        talks[1].append(talks[1][-1])
    elif how == "an answer too few":
        talks[1].pop()
    elif how == "two seats' nets exchanged in the record":
        net = list(hands[0]["report"]["net"])
        net[0], net[1] = net[1], net[0]
        hands[0]["report"] = {**hands[0]["report"], "net": tuple(net)}  # the total is as it was
    elif how == "the rake moved to a seat":
        report = hands[0]["report"]
        hands[0]["report"] = {**report, "rake": 0, "net": (report["net"][0] - report["rake"], *report["net"][1:])}
    elif how == "a raise more in the counts":
        report = hands[0]["report"]
        hands[0]["report"] = {**report, "raises": (report["raises"][0] + 1, *report["raises"][1:])}
    return hands, talks


CHANGES = ["one answer of one seat", "a hand left out", "the last hand left out of both", "the talks the other way round",
           "another deal under the same talk", "a view with another seat's cards", "an answer too many", "an answer too few",
           "two seats' nets exchanged in the record", "the rake moved to a seat", "a raise more in the counts"]


@pytest.mark.parametrize("how", CHANGES)
def test_one_seat_changed_one_hand_left_out_or_another_hand_s_talk_is_refused(evidence, how):
    hands, talks = changed(evidence, how)
    with pytest.raises(BadEvidence) as raised:
        rebuild_run(hands, talks)
    assert raised.value.code in ("view_differs", "answer_refused", "record_differs", "talk_too_long", "talk_too_short",
                                 "hands_and_talks_differ", "hands_not_in_order")
    assert rebuild_run(*evidence)  # and the evidence itself still stands


@pytest.mark.parametrize("talk", [None, "talk", [("only one",)], [(1, 2)]])
def test_what_is_no_talk_is_refused(evidence, talk):
    with pytest.raises(BadEvidence):
        rebuild(evidence[0][0], talk)
    with pytest.raises(BadEvidence):
        rebuild({"stacks": None}, evidence[1][0])


def test_the_rebuilding_asks_no_agent_and_no_referee(evidence, monkeypatch):
    from agents import seat_policy, seat_table

    def never(*args, **more):
        raise AssertionError("asked")

    monkeypatch.setattr(seat_policy.SeatAgent, "act", never)
    monkeypatch.setattr(seat_table.PolicyReferee, "__call__", never)
    assert totals(rebuild_run(*evidence))["net"] == NET
