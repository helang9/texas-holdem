"""CASH-03A, second part: the talk a flow keeps of each hand, and the hand rebuilt from it on the engine alone.

Two hands, deals 60 and 61, six seats (seat 0 PRESSURE, the others STATION), streams 101-106: the run reviewed in
comments 8141635027-8142605557, whose nets are (-3775, +4016, -650, 0, 0, 0) with a rake of 409."""

import copy
import json

import pytest

from agents.seat_table import VIEW_KEYS
from training.hand_evidence import (
    BUILT_KEYS,
    BadEvidence,
    entry_error,
    rebuild,
    rebuild_run,
    run_evidence,
    totals,
)

from .test_cash_flow import OPPONENTS, SEEDS, flow, permits

pytestmark = pytest.mark.usefixtures("stand_in_books")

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
    elif how == "the first hand left out of both":
        hands, talks = hands[1:], talks[1:]
    elif how == "a hand number that is a flag":
        hands[0] = {**hands[0], "hand_no": True}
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


CHANGES = ["one answer of one seat", "a hand left out", "the first hand left out of both", "a hand number that is a flag", "the talks the other way round",
           "another deal under the same talk", "a view with another seat's cards", "an answer too many", "an answer too few",
           "two seats' nets exchanged in the record", "the rake moved to a seat", "a raise more in the counts"]


@pytest.mark.parametrize("how", CHANGES)
def test_one_seat_changed_one_hand_left_out_or_another_hand_s_talk_is_refused(evidence, how):
    hands, talks = changed(evidence, how)
    with pytest.raises(BadEvidence) as raised:
        rebuild_run(hands, talks)
    assert raised.value.code in ("view_differs", "answer_refused", "record_differs", "talk_too_long", "talk_too_short",
                                 "hands_and_talks_differ", "hands_not_in_order", "bad_hand")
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


# ---------------------------------------- review 8143245395: the whole run, as planned and as settled


def expected(seeds=TWO, **change):
    from .test_cash_flow import FUNDING, LINEUP, PLAN, RULES, STREAMS

    return {"run_id": "run-1", "trial_id": "cash:a", "table": "T", "funding": FUNDING, "button": 5, "rules": RULES, "seeds": seeds,
            "lineup": LINEUP, "streams": STREAMS, "hero": 0, "plan": PLAN, **change}


def as_built(plan):
    """What a flow that made its table exactly as `plan` says would have noted."""
    from training.cash_sources import fresh_mark

    return {**{key: plan[key] for key in BUILT_KEYS[:-1]}, "funding": tuple(tuple(pair) for pair in plan["funding"]),
            "seeds": tuple(plan["seeds"]), "streams": tuple(plan["streams"]), "lineup": tuple(seat.id for seat in plan["lineup"]),
            "marks": tuple(fresh_mark(stream) for stream in plan["streams"])}


def judged(plan, hands, talks, answer, built=None):
    try:
        built = as_built(plan) if built is None else built
    except Exception:  # noqa: BLE001 - a plan too broken to copy: the judgement itself says so
        built = {}
    return run_evidence(plan, hands, talks, answer, built)


def per_hand(seeds):
    """Seat by seat, what each hand of the table's run on `seeds` nets - dealt here without a gate."""
    from database.referee_rebuy_deal import deal_rebuy_session

    from .test_cash_flow import FUNDING, LINEUP, RULES
    from .test_seat_table import table

    return [hand["report"]["net"] for hand in deal_rebuy_session("T", FUNDING, 5, RULES, seeds, table(LINEUP)).hands]


def settled(net=None, rake=409, ok=True, seeds=TWO, bankroll=500000, accounts=None, first=2, again=()):
    """The batch path's answer as it is for the run on `seeds`: seat, account, equity after every hand, net, rake."""
    from types import SimpleNamespace

    hands = per_hand(seeds)
    scores = []
    for seat in range(6):
        path, stands, at = [(0, bankroll)], bankroll, first
        for number, one in enumerate(hands, 1):
            at += (number, seat) in again  # `again`: the (hand, seat) pairs that bought in again before the hand
            stands += one[seat]
            path.append((at, stands))
            at += 1
        name = f"P{seat}" if accounts is None else accounts[seat]
        scores.append(SimpleNamespace(seat=seat, trajectory_id=name, equity_cents=tuple(path),
                                      net_cents=stands - bankroll if net is None else net[seat] if seat < len(net) else 0))
    if net is not None and len(net) != 6:
        scores = scores[:len(net)]
    return SimpleNamespace(ok=ok, scores=tuple(scores), rake_cents=rake)


@pytest.fixture(scope="module")
def another():
    """The same table with the deals 60 and 62: its second hand, with its own talk, is a hand that rebuilds."""
    from unittest.mock import patch

    from agents.seat_table import PolicyReferee
    from training import cash_flow

    with patch.object(cash_flow, "PolicyReferee", PolicyReferee):
        step, _ = flow(seeds=(60, 62))
        step(2, (60, 62), OPPONENTS, permits()[0])
        return step.evidence


def test_the_whole_run_as_planned_and_settled_gives_the_reviewed_figures(evidence):
    rebuilt, found = judged(expected(), *evidence, settled())
    assert found["net"] == NET and found["rake"] == 409 and [one.rake for one in rebuilt] == [312, 97]
    assert found["raises"][0] == 4 and found["raise_opportunities"][0] == 8


def test_the_last_hand_left_out_of_both_rebuilds_alone_and_is_not_the_run(evidence):
    """Review 8143245395: `rebuild_run(h[:1], t[:1])` gives seat 0 -3125 and a rake of 312 - a hand, not this run."""
    hands, talks = evidence
    alone = totals(rebuild_run(hands[:1], talks[:1]))
    assert alone["net"][0] == -3125 and alone["rake"] == 312
    for given in ((hands[:1], talks[:1]), (hands[1:], talks[1:]), (hands[:1], talks), (hands, talks[:1])):
        with pytest.raises(BadEvidence) as raised:
            judged(expected(), *given, settled())
        assert raised.value.code == "run_not_whole"
    with pytest.raises(BadEvidence):  # nor against a settlement of that one hand's figures: the plan has two
        judged(expected(), hands[:1], talks[:1], settled(rake=312, seeds=TWO[:1]))


def test_another_run_s_hand_with_its_own_talk_is_not_this_run_s(evidence, another):
    """Review 8143245395: hand and talk exchanged together rebuilt, with seat 0 at +6087 for -3775 and a rake of 912."""
    hands, talks = evidence
    swapped = ([hands[0], another[0][1]], [talks[0], another[1][1]])
    alone = totals(rebuild_run(*swapped))
    assert alone["net"][0] == 6087 and alone["rake"] == 912
    for given_settled in (settled(), settled(rake=912, seeds=(60, 62))):
        with pytest.raises(BadEvidence) as raised:
            judged(expected(), *swapped, given_settled)
        assert raised.value.code == "hand_not_the_planned_one"
    assert judged(expected((60, 62)), *another, settled(rake=totals(rebuild_run(*another))["rake"], seeds=(60, 62)))


RUN_CHANGES = {
    "the hands the other way round": lambda h, t: (h[::-1], t[::-1]),
    "the first hand twice": lambda h, t: ([h[0], h[0]], [t[0], t[0]]),
    "a hand number that is a flag": lambda h, t: ([{**h[0], "hand_no": True}, h[1]], t),
    "a seed that is a flag's number": lambda h, t: ([{**h[0], "seed": 60.0}, h[1]], t),
    "another table's name": lambda h, t: ([{**h[0], "table": "U"}, h[1]], t),
}


@pytest.mark.parametrize("how", list(RUN_CHANGES))
def test_a_run_that_is_not_the_planned_one_in_order_gives_no_evidence(evidence, how):
    hands, talks = copy.deepcopy(evidence)
    with pytest.raises(BadEvidence):
        judged(expected(), *RUN_CHANGES[how](list(hands), list(talks)), settled())


PLAN_CHANGES = {
    "another stream at the hero's seat": ({"streams": (999, 102, 103, 104, 105, 106)}, "stream_differs"),
    "another deal planned": ({"seeds": (60, 62)}, "hand_not_the_planned_one"),
    "one hand planned": ({"seeds": (60,)}, "run_not_whole"),
    "three hands planned": ({"seeds": (60, 61, 62)}, "run_not_whole"),
    "another button": ({"button": 4}, "hand_not_the_planned_one"),
    "another table": ({"table": "U"}, "hand_not_the_planned_one"),
    "no streams": ({"streams": None}, "bad_expectation"),
}


@pytest.mark.parametrize("how", list(PLAN_CHANGES))
def test_evidence_held_against_another_plan_is_refused(evidence, how):
    change, code = PLAN_CHANGES[how]
    with pytest.raises(BadEvidence) as raised:
        judged(expected(**change), *evidence, settled())
    assert raised.value.code == code


def test_the_seats_swapped_in_the_plan_are_not_the_seats_that_played(evidence):
    from .test_cash_flow import LINEUP

    lineup = (LINEUP[1], LINEUP[0], *LINEUP[2:])
    with pytest.raises(BadEvidence) as raised:
        judged(expected(lineup=lineup), *evidence, settled())
    assert raised.value.code == "stream_differs"


SETTLED_CHANGES = {
    "two seats' nets moved by 4000, the total kept": settled((225, 16, -650, 0, 0, 0)),
    "another rake": settled(rake=408),
    "not settled": settled(ok=False),
    "a seat short": settled(NET[:5]),
    "no answer": None,
}


@pytest.mark.parametrize("how", list(SETTLED_CHANGES))
def test_evidence_that_is_not_what_was_settled_seat_by_seat_is_refused(evidence, how):
    """Review 8142318106's figures: seat 0 at +225 for -3775 with the total still -409."""
    with pytest.raises(BadEvidence) as raised:
        judged(expected(), *evidence, SETTLED_CHANGES[how])
    assert raised.value.code in ("settled_differs", "bad_expectation")


def test_a_flow_gives_verified_evidence_only_when_it_is_settled():
    from .test_cash_flow import flow as made

    step, _ = made(seeds=TWO)
    assert step.built is None
    with pytest.raises(BadEvidence) as raised:
        step.verified_evidence(expected())
    assert raised.value.code == "run_not_settled"
    step(1, TWO, OPPONENTS, permits()[0])
    assert step.built == as_built(expected()) and tuple(step.built) == BUILT_KEYS
    with pytest.raises(BadEvidence):
        step.verified_evidence(expected())  # one hand of two: open


def test_the_digest_of_a_seat_s_decisions_is_the_update_s_own(evidence):
    """Review 8143245395: the same four decisions of seat 0 in the first hand, named one way on both sides."""
    from training.candidate_update import digest

    hands, talks = evidence
    mine = [[asked, answer] for asked, answer in talks[0] if json.loads(asked)["seat"] == 0]
    first = rebuild(hands[0], talks[0])
    assert len(mine) == 4 and first.decisions[0] == digest(mine) and first.decisions[0].startswith("9b9d8e6e7587")
    other = copy.deepcopy(mine)
    other[0][1] = other[0][1].replace("}", " }")
    assert digest(other) != first.decisions[0]


def test_the_talk_alone_does_not_show_which_stream_a_seat_was_on(evidence):
    """Every answer draws a number, and an action does not give the stream back (review 8143441762): a station does
    not use what it draws, and the hero on the stream 8 draws 794 where 101 gives 717 - both under 800, both a raise.
    So under a plan that names another stream the same hands stand; what ties a run to its streams is what the
    flow noted when it made its table, held against the plan."""
    assert judged(expected(streams=(101, 102, 103, 104, 105, 999)), *evidence, settled())[1]["net"] == NET


# ------------------------------- review 8143441762: whose run it was; a record read again; how the entry ended

OTHER_PARENT = None


def other_runs():
    """Runs that play the same two hands with the same talk and nets, and are not the planned run."""
    from types import SimpleNamespace

    from agents.seat_policy import PRESSURE

    from .test_cash_flow import FUNDING, LINEUP, PLAN

    return {
        "the hero's bankroll 20000 for 500000": {"funding": ((20000, 20000), *FUNDING[1:])},
        "the accounts of two players exchanged in the plan settled under": {"plan": SimpleNamespace(
            session_id=PLAN.session_id, seats=((0, "P1"), (1, "P0"), *PLAN.seats[2:]), first_hand_seq=2)},
        "the hero on the stream 8": {"streams": (8, 102, 103, 104, 105, 106)},
        "the hero another version: open_bps 5000 for 5200": {"lineup": (PRESSURE.changed("open_bps", 5000), *LINEUP[1:])},
        "another run": {"run_id": "run-2"},
        "another trial": {"trial_id": "cash:b"},
        "another seat the hero's": {"hero": 1},
    }


@pytest.mark.parametrize("how", ["the hero's bankroll 20000 for 500000", "the accounts of two players exchanged in the plan settled under",
                                 "the hero on the stream 8", "the hero another version: open_bps 5000 for 5200", "another run",
                                 "another trial", "another seat the hero's"])
def test_the_same_hands_and_nets_of_a_run_made_otherwise_are_not_the_planned_run_s_evidence(evidence, how):
    """Review 8143441762: each of these played the two hands to the same talk and the same nets - and each for
    itself is a run; handed in for the planned one it is refused, by what the flow noted when it made its table."""
    theirs = expected(**other_runs()[how])
    if theirs["funding"][0][0] == 500000:  # by its own plan and its own settlement it stands: the talk and the nets are the same
        assert judged(theirs, *evidence, settled(accounts=[name for _, name in theirs["plan"].seats]))[1]["net"] == NET
    with pytest.raises(BadEvidence) as raised:
        run_evidence(expected(), *evidence, settled(), as_built(theirs))
    assert raised.value.code == "run_differs"
    with pytest.raises(BadEvidence):
        run_evidence(theirs, *evidence, settled(), as_built(expected()))  # nor the planned run's under theirs


def test_the_stream_8_and_the_version_5000_do_play_these_two_hands_like_the_planned_run(evidence):
    """The reason the talk alone cannot tell them apart - measured here, not assumed."""
    from agents.seat_policy import PRESSURE

    from .test_cash_flow import LINEUP

    for change in ({"streams": (8, 102, 103, 104, 105, 106)}, {"lineup": (PRESSURE.changed("open_bps", 5000), *LINEUP[1:])}):
        step = played(**change)
        assert step.evidence == evidence and step.built != as_built(expected())
        assert step.built == as_built(expected(**change))
    assert played(streams=(999, 102, 103, 104, 105, 106)).evidence != evidence


@pytest.mark.parametrize("built", [None, {}, [], "built", {"run_id": "run-1"}])
def test_without_what_the_flow_noted_there_is_no_evidence(evidence, built):
    with pytest.raises(BadEvidence) as raised:
        run_evidence(expected(), *evidence, settled(), built)
    assert raised.value.code == "run_differs"
    extra = {**as_built(expected()), "more": 1}
    with pytest.raises(BadEvidence):
        run_evidence(expected(), *evidence, settled(), extra)


@pytest.mark.parametrize("field", ["board", "awards", "refunds", "history", "rake", "net", "stacks", "raises", "raise_opportunities"])
def test_a_record_read_again_with_a_field_gone_is_no_record(evidence, field):
    """Review 8143441762: without `board`, `awards` or `refunds` the audit says missing_field, and the rebuild passed."""
    hands, talks = copy.deepcopy(evidence)
    hands = list(hands)
    hands[0]["report"] = {key: value for key, value in hands[0]["report"].items() if key != field}
    for check in (lambda: rebuild(hands[0], talks[0]), lambda: rebuild_run(hands, talks), lambda: judged(expected(), hands, talks, settled())):
        with pytest.raises(BadEvidence) as raised:
            check()
        assert raised.value.code == "record_differs"


def ended(status="completed", code="completed", hands=2, cpu_ms=500, over=False, halted=False, run_id="run-1", trial_id="cash:a"):
    from types import SimpleNamespace

    return SimpleNamespace(plan=SimpleNamespace(run_id=run_id), trial_id=trial_id, over=over, halted=halted,
                           outcome=SimpleNamespace(status=status, code=code, hands=hands, cpu_ms=cpu_ms))


ROW = ("cash:a", "completed", "completed", 60, 2, 2, 500)
ENDS = {
    "completed": (ended(), [ROW], None),
    "stopped at its limit of hands": (ended("stopped", "hand_limit"), [("cash:a", "stopped", "hand_limit", 60, 2, 2, 500)], None),
    "over its budget of processor time": (ended("failed", "cpu_overrun", cpu_ms=61000), [("cash:a", "failed", "cpu_overrun", 60, 2, 2, 61000)],
                                          "run_not_whole"),
    "stopped by the clock": (ended("stopped", "wall_limit"), [("cash:a", "stopped", "wall_limit", 60, 2, 2, 500)], "run_not_whole"),
    "whole, and the run over its share": (ended(over=True), [ROW], "run_over_or_halted"),
    "whole, and nothing known of over": (ended(over=None), [ROW], "run_over_or_halted"),
    "the book halted": (ended(halted=True), [ROW], "run_over_or_halted"),
    "a hand short": (ended(hands=1), [("cash:a", "completed", "completed", 60, 2, 1, 500)], "hands_differ"),
    "another run's record": (ended(run_id="run-2"), [ROW], "another_run"),
    "another trial's record": (ended(trial_id="cash:b"), [ROW], "another_run"),
    "the book says otherwise": (ended(), [("cash:a", "failed", "step_failed", 60, 2, 2, 500)], "book_differs"),
    "the book has more time": (ended(), [("cash:a", "completed", "completed", 60, 2, 2, 501)], "book_differs"),
    "the book has no such trial": (ended(), [], "book_differs"),
    "no record": (None, [ROW], "bad_record"),
}


@pytest.mark.parametrize("how", list(ENDS))
def test_only_a_run_the_entry_and_the_book_show_whole_and_within_its_budget_gives_evidence(how):
    """Review 8143441762: a flow that settled and whose run then went over - failed/cpu_overrun, 61000 ms booked -
    still gave the evidence of a normal run."""
    record, rows, code = ENDS[how]
    assert entry_error(record, rows, "run-1", "cash:a", 2) == code


def test_the_stream_a_seated_agent_is_really_on_is_read_from_the_agent(evidence, monkeypatch):
    """What the flow notes of the streams is read from the agents it seated, before their first draw: a flow that
    says 101 and seats its hero on 8 plays the same two hands, and its note does not bear the plan out."""
    from agents.seat_policy import SeatAgent
    from training import cash_flow
    from training.cash_sources import fresh_mark

    assert played().built["marks"] == tuple(fresh_mark(stream) for stream in range(101, 107))

    def seated(frozen, stream):
        return SeatAgent(frozen, 8 if stream == 101 else stream)

    monkeypatch.setattr(cash_flow, "SeatAgent", seated)
    step = played()
    assert step.evidence == evidence and step.built["streams"] == tuple(range(101, 107))  # it says 101, and plays alike
    assert step.built["marks"][0] == fresh_mark(8) and step.built["marks"][1:] == tuple(fresh_mark(n) for n in range(102, 107))
    with pytest.raises(BadEvidence) as raised:
        run_evidence(expected(), *step.evidence, settled(), step.built)
    assert raised.value.code == "run_differs"


# --------------------------------------- review 8143915667: whose settlement it is

def test_the_stand_in_settlement_is_the_one_these_hands_give(evidence):
    answer = settled()
    assert tuple(score.net_cents for score in answer.scores) == NET
    assert answer.scores[0].equity_cents == ((0, 500000), (2, 496875), (3, 496225))


ANSWERS = {
    "the accounts of seats 0 and 1 exchanged": lambda: settled(accounts=["P1", "P0", "P2", "P3", "P4", "P5"]),
    "every bankroll 20000": lambda: settled(bankroll=20000),
    "the sequence begun elsewhere": lambda: settled(first=3),
    "another account at one seat": lambda: settled(accounts=["P0", "P1", "P2", "P3", "P4", "Q5"]),
}


@pytest.mark.parametrize("how", list(ANSWERS))
def test_another_run_s_settlement_with_the_same_nets_is_not_this_run_s(evidence, how):
    """Review 8143915667: plan, built, hands and talk the planned run's, and only the settlement another book's -
    seat 0 is at -3775 in both, a drawdown of 0.755% on 500000 and of 18.875% on 20000."""
    other = ANSWERS[how]()
    assert tuple(score.net_cents for score in other.scores) == NET and other.rake_cents == 409
    with pytest.raises(BadEvidence) as raised:
        judged(expected(), *evidence, other)
    assert raised.value.code == "settled_differs"


def test_a_settlement_whose_equity_goes_another_way_to_the_same_net_is_refused(evidence):
    from types import SimpleNamespace

    answer = settled()
    first = answer.scores[0]
    moved = SimpleNamespace(seat=0, trajectory_id="P0", net_cents=first.net_cents,
                            equity_cents=((0, 500000), (2, 499000), (3, 496225)))
    flag = SimpleNamespace(seat=True, trajectory_id="P0", net_cents=first.net_cents, equity_cents=first.equity_cents)
    for scores in ((moved, *answer.scores[1:]), (answer.scores[1], flag, *answer.scores[2:])):
        with pytest.raises(BadEvidence) as raised:
            judged(expected(), *evidence, SimpleNamespace(ok=True, scores=scores, rake_cents=409))
        assert raised.value.code == "settled_differs"
    with pytest.raises(BadEvidence):
        judged(expected(plan=SimpleNamespace(session_id="S")), *evidence, answer)  # a plan that names no accounts


def run_on(seeds):
    from unittest.mock import patch

    from agents.seat_table import PolicyReferee
    from training import cash_flow

    with patch.object(cash_flow, "PolicyReferee", PolicyReferee):
        step, _ = flow(seeds=seeds)
        assert step(len(seeds), seeds, OPPONENTS, permits()[0]) == len(seeds)
        return step.evidence


@pytest.mark.parametrize("seeds, again", [((28, 60), {(2, 0)}), ((57, 60), {(2, 0), (2, 1), (2, 5)})], ids=["one seat", "three seats"])
def test_a_seat_that_bought_in_again_has_its_hands_at_the_numbers_its_own_events_give_them(seeds, again):
    """Review 8144974326: a seat that lost its 20000 and bought in again has its second hand at sequence 4 - the
    buy-in is 3 - and its neighbour, who did not, at 3. The real ledger says so; hand numbers in a row do not."""
    hands, talks = run_on(seeds)
    lost = {seat for seat in range(6) if hands[0]["report"]["net"][seat] == -20000}
    assert lost == {seat for _, seat in again} and all(hands[1]["stacks"][seat] == 20000 for seat in lost)
    rake = sum(hand["report"]["rake"] for hand in hands)
    real = settled(rake=rake, seeds=seeds, again=again)
    for seat, score in enumerate(real.scores):
        assert [at for at, _ in score.equity_cents] == ([0, 2, 4] if seat in lost else [0, 2, 3])
        assert score.equity_cents[1][1] == 500000 + hands[0]["report"]["net"][seat]
    rebuilt, found = judged(expected(seeds), hands, talks, real)
    assert len(rebuilt) == 2 and found["rake"] == rake
    forged = (settled(rake=rake, seeds=seeds),  # the hands numbered in a row, as if nobody had bought in
              settled(rake=rake, seeds=seeds, again={(2, seat) for seat in range(6)}),  # as if everybody had
              settled(rake=rake, seeds=seeds, again={(2, (min(lost) + 2) % 6)} | (again - {(2, min(lost))})))  # another seat's
    for answer in forged:
        with pytest.raises(BadEvidence) as raised:
            judged(expected(seeds), hands, talks, answer)
        assert raised.value.code == "settled_differs"


def test_a_hand_dealt_on_a_buy_in_the_bank_could_not_pay_is_not_a_planned_hand():
    """The seat lost its 20000 and had 19999 off the table: a second hand that shows it with 20000 was not dealt
    on this funding."""
    from .test_cash_flow import FUNDING

    hands, talks = run_on((28, 60))
    short = ((39999, 20000), *FUNDING[1:])
    with pytest.raises(BadEvidence) as raised:
        judged(expected((28, 60), funding=short), hands, talks, settled(seeds=(28, 60), again={(2, 0)}))
    assert raised.value.code in ("hand_not_the_planned_one", "run_differs")
    with pytest.raises(BadEvidence) as raised:  # and with a record built to say the same: the chips do not allow it
        judged(expected((28, 60), funding=short), hands, talks, settled(seeds=(28, 60), again={(2, 0)}),
               as_built(expected((28, 60), funding=short)))
    assert raised.value.code == "hand_not_the_planned_one"
