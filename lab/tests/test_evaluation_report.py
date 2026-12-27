"""CASH-02C: the evaluation report on made-up run records. Every number here is invented; none is a result.

Issue #1, comment 8132134110.
"""

import copy
from fractions import Fraction as F

import pytest

from agents.seat_policy import PRESSURE
from training.evaluation_report import ARMS, LINEUPS, PURPOSES, _p95, report, source

ROOT = 20261227
IDS = {"initial": PRESSURE.changed("open_bps", 5600).id, "incumbent": PRESSURE.id, "candidate": PRESSURE.changed("open_bps", 5000).id}
PLAN = (20, 20, 15, 15, 15, 15)  # a hundred hands a group


def run(arm, lineup, group, seat, net=0, **more):
    return {"partition": "evaluation", "lineup": lineup, "group": group, "start_seat": seat, "arm": arm, "snapshot": IDS[arm],
            "opponents": [frozen.id for frozen in LINEUPS[lineup]], "deal_source": source(ROOT, "evaluation", lineup, group),
            "memory_reset": True, "bb": 200, "planned_hands": PLAN[seat], "played_hands": PLAN[seat], "status": "complete",
            "net": net, "drawdown": 0, "raises": 0, "raise_opportunities": 0, **more}


def runs(nets, groups=1, **more):
    """`nets[arm]` is the net of each group, put on seat 0; the other five seats are level."""
    return [run(arm, lineup, group, seat, nets[arm](lineup, group) if seat == 0 else 0, **more)
            for arm in ARMS for lineup in LINEUPS for group in range(groups) for seat in range(6)]


def flat(**nets):
    return {arm: (lambda lineup, group, net=net: net) for arm, net in nets.items()}


def test_the_four_purposes_never_share_a_random_source_and_a_source_is_its_whole_path():
    seen = {source(ROOT, purpose, lineup, group, role) for purpose in PURPOSES for lineup in LINEUPS for group in range(3)
            for role in ("deal", "tested", "opponent-0", "opponent-1")}
    assert len(seen) == 4 * 5 * 3 * 4
    assert source(ROOT, "evaluation", "a", 1) == source(ROOT, "evaluation", "a", 1) != source(ROOT + 1, "evaluation", "a", 1)
    assert source(ROOT, "evaluation", "a", 1) != source(ROOT, "evaluation", "a", "1") != source(ROOT, "evaluation", "a1")
    with pytest.raises(ValueError):
        source(ROOT, "testing")


def test_there_are_five_lineups_of_five_frozen_opponents_and_no_two_are_the_same_table():
    assert len(LINEUPS) == 5 and all(len(table) == 5 for table in LINEUPS.values())
    assert len({tuple(frozen.id for frozen in table) for table in LINEUPS.values()}) == 5


def test_big_blind_200_a_hundred_hands_minus_800_and_minus_200_are_minus_4_and_minus_1_and_the_gain_is_3():
    found = report(ROOT, IDS, runs(flat(initial=-800, incumbent=-800, candidate=-200)))
    assert found["scored"] and found["samples"] == 5  # one group a lineup: five samples, not thirty
    assert found["arms"]["incumbent"]["bb100_planned"] == -4 and found["arms"]["candidate"]["bb100_planned"] == -1
    assert found["versus"]["incumbent"]["bb100_planned"] == 3 and found["versus"]["initial"]["bb100_planned"] == 3
    assert found["calibrated"] is False and found["verdict"] == "insufficient_evidence"  # observed, and no more is said


def test_the_same_snapshot_in_two_arms_differs_in_nothing():
    same = {**IDS, "candidate": IDS["incumbent"]}
    rows = runs(flat(initial=100, incumbent=-300, candidate=-300), groups=3, drawdown=900, raises=2, raise_opportunities=7)
    for row in rows:
        row["snapshot"] = same[row["arm"]]
    found = report(ROOT, same, rows)
    assert found["scored"] and set(found["versus"]["incumbent"].values()) == {0}
    assert found["arms"]["candidate"] == found["arms"]["incumbent"]


def test_forty_forty_four_and_forty_eight_per_cent_are_eight_and_four_points():
    wins = {"initial": 10, "incumbent": 11, "candidate": 12}  # of 25 groups in every lineup
    rows = runs({arm: (lambda lineup, group, n=n: 200 if group < n else -200) for arm, n in wins.items()}, groups=25)
    found = report(ROOT, IDS, rows)
    assert [found["arms"][arm]["win_planned"] for arm in ARMS] == [F(40, 100), F(44, 100), F(48, 100)]
    assert found["versus"]["initial"]["win_planned"] == F(8, 100) and found["versus"]["incumbent"]["win_planned"] == F(4, 100)
    assert found["samples"] == 125


def test_the_lineups_weigh_the_same_however_many_groups_each_has():
    rows = runs(flat(initial=0, incumbent=0, candidate=0))
    for arm in ARMS:  # nine more groups against one lineup, all won by 20 bb
        rows += [run(arm, "tight_weak", group, seat, 4000 if seat == 0 else 0) for group in range(1, 10) for seat in range(6)]
    found = report(ROOT, IDS, rows)["arms"]["candidate"]
    assert found["bb100_planned"] == F(18, 5) and found["win_planned"] == F(9, 50)  # (18 + 0 x 4) / 5 and (9/10) / 5


def test_a_legal_bust_keeps_its_frozen_net_and_the_planned_hands_as_the_denominator():
    rows = runs(flat(initial=0, incumbent=0, candidate=0))
    for row in rows:
        if row["arm"] == "candidate" and row["start_seat"] == 0:
            row.update(status="busted", played_hands=5, net=-20000)
    found = report(ROOT, IDS, rows)["arms"]["candidate"]
    assert found["bb100_planned"] == -100 and found["bb100_played"] == F(-20000 * 100, 200 * 85)  # 100 planned, 85 played
    assert found["completion"] == F(5, 6) and found["bust"] == F(1, 6) and found["win_planned"] == 0


@pytest.mark.parametrize("status", ["refused", "truncated"])
def test_one_refused_or_cut_short_run_and_there_is_no_score(status):
    rows = runs(flat(initial=0, incumbent=0, candidate=10**6))
    rows[-1].update(status=status, played_hands=3)
    found = report(ROOT, IDS, rows)
    assert found == {"scored": False, "reason": "run_" + status, "calibrated": False, "verdict": "insufficient_evidence"}


def test_p95_is_the_value_at_which_the_running_weight_first_reaches_95_per_cent():
    assert _p95([(n, F(1)) for n in range(1, 101)]) == 95 and _p95([(n, F(1)) for n in range(1, 21)]) == 19
    assert _p95([(1, F(94)), (2, F(1)), (3, F(5))]) == 2 and _p95([(1, F(95)), (9, F(5))]) == 1
    assert _p95([(7, F(1))]) == 7 and _p95([]) is None
    rows = runs(flat(initial=0, incumbent=0, candidate=0), groups=4)  # 24 runs a lineup, each 1/120 of the weight
    for row in rows:
        if row["arm"] == "candidate":
            row["drawdown"] = 200 * (1 + row["group"] * 6 + row["start_seat"])  # 1..24 bb in every lineup
    assert report(ROOT, IDS, rows)["arms"]["candidate"]["drawdown_p95"] == 23  # 5 x 23 = 115 of 120 > 114


def test_a_zero_denominator_is_left_empty_and_raises_are_counted():
    rows = runs(flat(initial=0, incumbent=0, candidate=0))
    found = report(ROOT, IDS, rows)
    assert found["arms"]["candidate"]["raise_rate"] is None and found["versus"]["incumbent"]["raise_rate"] is None
    for row in rows:
        if row["arm"] == "candidate":
            row.update(raises=1, raise_opportunities=4)
    found = report(ROOT, IDS, rows)
    assert (found["arms"]["candidate"]["raises"], found["arms"]["candidate"]["raise_opportunities"]) == (30, 120)
    assert found["arms"]["candidate"]["raise_rate"] == F(1, 4) and found["versus"]["incumbent"]["raise_rate"] is None


BROKEN = {
    "a training record": (lambda rows: rows[0].update(partition="training"), "not_evaluation"),
    "a sealed record": (lambda rows: rows[7].update(partition="sealed"), "not_evaluation"),
    "deals from the training source": (lambda rows: rows[0].update(deal_source=source(ROOT, "training", "tight_weak", 0)),
                                       "source_not_evaluation"),
    "deals of another group": (lambda rows: rows[0].update(deal_source=source(ROOT, "evaluation", "tight_weak", 1)),
                               "source_not_evaluation"),
    "another snapshot in the tested seat": (lambda rows: rows[0].update(snapshot=IDS["candidate"]), "not_frozen"),
    "an opponent changed": (lambda rows: rows[0]["opponents"].__setitem__(2, PRESSURE.changed("open_bps", 1).id), "not_frozen"),
    "memory not reset": (lambda rows: rows[0].update(memory_reset=False), "record_incomplete"),
    "a seat missing": (lambda rows: rows.pop(3), "record_incomplete"),
    "a seat twice": (lambda rows: rows.append(copy.deepcopy(rows[3])), "record_incomplete"),
    "a lineup missing": (lambda rows: rows.__setitem__(slice(None), [r for r in rows if r["lineup"] != "strong_baseline"]),
                         "record_incomplete"),
    "an arm missing": (lambda rows: rows.__setitem__(slice(None), [r for r in rows if r["arm"] != "initial"]), "record_incomplete"),
    "a group only one arm played": (lambda rows: rows.extend(run("candidate", "tight_weak", 1, seat) for seat in range(6)),
                                    "record_incomplete"),
    "another schedule for one arm": (lambda rows: rows[-1].update(planned_hands=16, played_hands=16), "record_incomplete"),
    "more played than planned": (lambda rows: rows[0].update(played_hands=21), "record_incomplete"),
    "complete and short": (lambda rows: rows[0].update(played_hands=19), "record_incomplete"),
    "a key missing": (lambda rows: rows[0].pop("drawdown"), "record_incomplete"),
    "a key too many": (lambda rows: rows[0].update(hole="AsAh"), "record_incomplete"),
    "net is 1.5": (lambda rows: rows[0].update(net=1.5), "record_incomplete"),
    "more raises than chances": (lambda rows: rows[0].update(raises=1), "record_incomplete"),
    "another big blind": (lambda rows: rows[0].update(bb=100), "record_incomplete"),
}


@pytest.mark.parametrize("how", list(BROKEN))
def test_records_that_are_not_what_they_must_be_give_no_score(how):
    change, reason = BROKEN[how]
    rows = runs(flat(initial=0, incumbent=0, candidate=10**6))
    change(rows)
    found = report(ROOT, IDS, rows)
    assert found["scored"] is False and found["reason"] == reason and "arms" not in found


def test_the_six_seats_of_a_group_are_one_sample():
    assert report(ROOT, IDS, runs(flat(initial=0, incumbent=0, candidate=0), groups=2))["samples"] == 10
