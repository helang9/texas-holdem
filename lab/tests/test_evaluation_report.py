"""CASH-02C: the evaluation report on made-up run records. Every number here is invented; none is a result.

Issue #1, comments 8132134110 and 8132733824.
"""

import copy
from fractions import Fraction as F

import pytest

from agents.seat_policy import PRESSURE
from training.evaluation_report import (
    ARMS,
    LINEUPS,
    PURPOSES,
    _p95,
    drawdown,
    report,
    source,
    sources,
)

ROOT = 20261227
IDS = {"initial": PRESSURE.changed("open_bps", 5600).id, "incumbent": PRESSURE.id, "candidate": PRESSURE.changed("open_bps", 5000).id}
PLAN = 100


STAKE, BUY_IN = 500000, 20000


def manifest(groups=1, planned=PLAN, ids=IDS, **more):
    return {"root": ROOT, "bb": 200, "buy_in": BUY_IN, "principal": STAKE, "planned_hands": planned, "snapshots": dict(ids),
            "groups": {lineup: list(range(groups)) for lineup in LINEUPS}, **more}


def H(nets, buy_in=BUY_IN):
    """The hands of these nets as a seat lawfully plays them: a buy-in whenever the table is empty, nothing otherwise."""
    table, hands = 0, []
    for net in nets:
        rebuy = 0 if table else buy_in
        hands.append([rebuy, net])
        table += rebuy + net
    return hands


def run(arm, lineup, group, seat, nets=None, planned=PLAN, ids=IDS, principal=STAKE, buy_in=BUY_IN, **more):
    return {"partition": "evaluation", "lineup": lineup, "group": group, "start_seat": seat, "arm": arm, "snapshot": ids[arm],
            "opponents": [frozen.id for frozen in LINEUPS[lineup]], **sources(ROOT, "evaluation", lineup, group, seat),
            "memory_reset": True, "status": "complete", "principal": principal,
            "hands": H(nets if nets is not None else [0] * planned, buy_in), "raises": 0, "raise_opportunities": 0, **more}


def runs(nets, groups=1, planned=PLAN, ids=IDS, **more):
    """`nets[arm](lineup, group, seat)` gives the hand nets of a run, or None for a level one."""
    return [run(arm, lineup, group, seat, nets[arm](lineup, group, seat), planned, ids, **more)
            for arm in ARMS for lineup in LINEUPS for group in range(groups) for seat in range(6)]


ONE_BUY_IN = {"principal": 500000, "buy_in": 500000}  # the whole stake on the table, so that one hand can lose much of it
SMALL_STAKE = {"principal": 20000, "buy_in": 20000}


def first_hand(**totals):
    """Each run of the arm loses or wins its whole net in its first hand."""
    return {arm: (lambda lineup, group, seat, net=net: [net] + [0] * (PLAN - 1)) for arm, net in totals.items()}


LEVEL = {arm: (lambda lineup, group, seat: None) for arm in ARMS}


# ------------------------------------------------------------------------------- sources


def test_the_four_purposes_never_share_a_random_source_and_a_source_is_its_whole_path():
    seen = {source(ROOT, purpose, lineup, group, role) for purpose in PURPOSES for lineup in LINEUPS for group in range(3)
            for role in ("deal", "tested", "opponent-0", "opponent-1")}
    assert len(seen) == 4 * 5 * 3 * 4
    assert source(ROOT, "evaluation", "a", 1) == source(ROOT, "evaluation", "a", 1) != source(ROOT + 1, "evaluation", "a", 1)
    assert source(ROOT, "evaluation", "a", 1) != source(ROOT, "evaluation", "a", "1") != source(ROOT, "evaluation", "a1")
    with pytest.raises(ValueError):
        source(ROOT, "testing")


def test_no_path_reads_like_another():
    assert source(ROOT, "evaluation", "p", "q") != source(ROOT, "evaluation", "p\x1fstr:q")  # review 8132733824
    paths = [("p", "q"), ("p\x1fstr:q",), ("p,q",), ('p","q',), ("p", "q", ""), ("pq",), ("p", 1), ("p", "1"), ("p1",), (),
             ("",), ("", ""), ("[", "]"), ("\\", '"'), ('\\"',), (1, 2), (12,), ("1,2",), ("é",), ("\\u00e9",)]
    assert len({source(ROOT, "evaluation", *path) for path in paths}) == len(paths)


def test_every_partition_has_opponents_tested_streams_and_deals_of_its_own_for_every_run():
    """What separates the partitions, as numbers that can be checked: no stream of one is a stream of another."""
    seen = {}
    for purpose in PURPOSES:
        for lineup in LINEUPS:
            for group in range(2):
                for seat in range(6):
                    found = sources(ROOT, purpose, lineup, group, seat)
                    assert len(found["opponent_streams"]) == 5  # an instance of its own for each of the five opponents
                    for value in (found["deal_source"], found["tested_stream"], *found["opponent_streams"]):
                        seen.setdefault(value, set()).add(purpose)
    assert all(len(purposes) == 1 for purposes in seen.values())
    one = sources(ROOT, "evaluation", "tight_weak", 0, 0)
    assert one["deal_source"] == sources(ROOT, "evaluation", "tight_weak", 0, 5)["deal_source"]  # a group shares its deals
    assert one["tested_stream"] != sources(ROOT, "evaluation", "tight_weak", 0, 5)["tested_stream"]
    assert len({*one["opponent_streams"], *sources(ROOT, "evaluation", "tight_weak", 0, 5)["opponent_streams"]}) == 10


@pytest.mark.parametrize("purpose", ["training", "screening", "sealed"])
@pytest.mark.parametrize("key", ["deal_source", "tested_stream", "opponent_streams"])
def test_a_run_with_any_source_of_another_partition_gives_no_score(purpose, key):
    rows = runs(LEVEL)
    rows[0][key] = sources(ROOT, purpose, "tight_weak", 0, 0)[key]
    assert report(manifest(), rows)["reason"] == "source_not_evaluation"


def test_there_are_five_lineups_of_five_frozen_opponents_and_no_two_are_the_same_table():
    assert len(LINEUPS) == 5 and all(len(table) == 5 for table in LINEUPS.values())
    assert len({tuple(frozen.id for frozen in table) for table in LINEUPS.values()}) == 5


# ------------------------------------------------------------------------------- figures


def test_big_blind_200_a_hundred_hands_minus_800_and_minus_200_are_minus_4_and_minus_1_and_the_gain_is_3():
    found = report(manifest(), runs(first_hand(initial=-800, incumbent=-800, candidate=-200)))
    assert found["scored"] and found["samples"] == 5  # one group a lineup: five samples, not thirty
    assert found["arms"]["incumbent"]["bb100_planned"] == -4 and found["arms"]["candidate"]["bb100_planned"] == -1
    assert found["versus"]["incumbent"]["bb100_planned"] == 3 and found["versus"]["initial"]["bb100_planned"] == 3
    assert found["calibrated"] is False and found["verdict"] == "insufficient_evidence"  # observed, and no more is said


def test_the_same_snapshot_in_two_arms_differs_in_nothing():
    same = {**IDS, "candidate": IDS["incumbent"]}
    rows = runs(first_hand(initial=100, incumbent=-300, candidate=-300), groups=3, ids=same, raises=2, raise_opportunities=7)
    found = report(manifest(groups=3, ids=same), rows)
    assert found["scored"] and set(found["versus"]["incumbent"].values()) == {0}
    assert found["arms"]["candidate"] == found["arms"]["incumbent"]


@pytest.mark.parametrize("change", [lambda row: row["hands"][-1].__setitem__(1, 1000), lambda row: row.update(raises=1),
                                    lambda row: row.update(hands=H([0] * 98 + [5, -5]))])
def test_the_same_snapshot_on_the_same_stream_with_another_record_gives_no_score(change):
    same = {**IDS, "candidate": IDS["incumbent"]}
    rows = runs(first_hand(initial=0, incumbent=0, candidate=0), ids=same, raise_opportunities=3)
    change(rows[-1])  # the candidate's last row only: it would have read as a gain
    found = report(manifest(ids=same), rows)
    assert found["scored"] is False and found["reason"] == "aa_mismatch"


def test_a_hand_is_won_when_its_net_change_is_above_zero_whatever_the_run_comes_to():
    nets = [1] * 9 + [-100]  # nine hands of +1 and one of -100: -91 in all, and nine hands in ten were won
    arms = {arm: (lambda lineup, group, seat: nets) for arm in ARMS}
    found = report(manifest(planned=10), runs(arms, planned=10))["arms"]["candidate"]
    assert found["win_planned"] == found["win_played"] == F(9, 10) and found["bb100_planned"] == F(-91 * 100, 200 * 10)


def test_a_hand_that_is_level_or_given_back_is_not_won():
    nets = [0, 0, 5, -5, 0, 1, 0, 0, 0, 0]  # a chopped pot and a bet given back are hands of 0
    arms = {arm: (lambda lineup, group, seat: nets) for arm in ARMS}
    found = report(manifest(planned=10), runs(arms, planned=10))["arms"]["candidate"]
    assert found["win_planned"] == found["win_played"] == F(2, 10)


def test_a_run_that_ran_out_early_keeps_its_frozen_net_and_the_planned_hands_as_the_denominator():
    rows = runs(LEVEL, planned=10, **SMALL_STAKE)
    for row in rows:
        if row["arm"] == "candidate" and row["start_seat"] == 0:
            row.update(status="busted", hands=H([300, 200, -20500]))  # two won, then nothing on the table and nothing off it
    found = report(manifest(planned=10, **SMALL_STAKE), rows)["arms"]["candidate"]
    assert found["win_planned"] == F(2, 60) and found["win_played"] == F(2, 53)  # 60 planned in a lineup, 53 played
    assert found["bb100_planned"] == F(-20000 * 100, 200 * 60) and found["bb100_played"] == F(-20000 * 100, 200 * 53)
    assert found["completion"] == F(5, 6) and found["bust"] == F(1, 6)


def test_ten_planned_five_played_two_won_are_twenty_and_forty_per_cent():
    rows = runs(LEVEL, planned=10, **SMALL_STAKE)
    for row in rows:
        row.update(status="busted", hands=H([100, 0, 50, 0, -20150]))
    found = report(manifest(planned=10, **SMALL_STAKE), rows)["arms"]["candidate"]
    assert found["win_planned"] == F(20, 100) and found["win_played"] == F(40, 100) and found["bust"] == 1


def test_a_last_hand_that_leaves_nothing_is_still_a_complete_run():
    rows = runs(LEVEL, planned=3, **SMALL_STAKE)
    for row in rows:
        row.update(hands=H([0, 0, -20000]))
    found = report(manifest(planned=3, **SMALL_STAKE), rows)
    assert found["scored"] and found["arms"]["candidate"]["completion"] == 1 and found["arms"]["candidate"]["bust"] == 0


def test_thirty_seven_chips_on_the_table_play_on_and_a_seat_off_which_a_buy_in_is_left_buys_in_again():
    rows = runs(LEVEL, planned=3, principal=40000)
    for row in rows:
        row.update(hands=[[20000, -19963], [0, -37], [20000, 5]])  # 37 left: plays on; then empty with 20000 off: buys in
    found = report(manifest(planned=3, principal=40000), rows)
    assert found["scored"] and found["arms"]["candidate"]["bust"] == 0 and found["arms"]["candidate"]["win_planned"] == F(1, 3)


STOPS = {  # one buy-in is 20000; two hands are planned
    "busted with chips on the table": (20000, "busted", [[20000, -19963]], "record_contradictory"),
    "complete on money that was not there": (20000, "complete", [[20000, -20000], [20000, 20200]], "record_contradictory"),
    "complete on nothing brought": (20000, "complete", [[20000, -20000], [0, 0]], "record_contradictory"),
    "busted with exactly a buy-in off the table": (40000, "busted", [[20000, -20000]], "record_contradictory"),
    "busted with every planned hand played": (20000, "busted", [[20000, 0], [0, -20000]], "record_contradictory"),
    "busted before a hand": (20000, "busted", [], "record_contradictory"),
    "topped up with chips on the table": (40000, "complete", [[20000, -100], [20000, 0]], "record_contradictory"),
    "a short buy-in": (40000, "complete", [[10000, 0], [0, 0]], "record_contradictory"),
    "more lost than was on the table": (40000, "complete", [[20000, -20001], [20000, 0]], "record_contradictory"),
    "one hand short and called complete": (20000, "complete", [[20000, 0]], "record_incomplete"),
    "one hand too many": (20000, "complete", [[20000, 0], [0, 0], [0, 0]], "record_incomplete"),
    "a lawful early stop": (20000, "busted", [[20000, -20000]], None),
    "a lawful early stop with something off the table": (30000, "busted", [[20000, -20000]], None),
    "a lawful second buy-in": (40000, "complete", [[20000, -20000], [20000, 0]], None),
    "a last hand that leaves nothing": (20000, "complete", [[20000, 0], [0, -20000]], None),
}


@pytest.mark.parametrize("how", list(STOPS))
def test_where_a_run_stopped_is_checked_on_the_table_and_off_it_hand_by_hand(how):
    stake, status, hands, reason = STOPS[how]
    rows = runs(LEVEL, planned=2, principal=stake)
    for row in rows:
        if row["arm"] == "candidate":
            row.update(status=status, hands=copy.deepcopy(hands))
    found = report(manifest(planned=2, principal=stake), rows)
    assert found["scored"] is (reason is None) and found["reason"] == reason


def test_a_stake_that_is_not_the_one_fixed_beforehand_gives_no_score():
    """Review 8132980594: the same hands on twice the stake read as half the fall."""
    wanted = manifest(planned=2, principal=20000)
    rows = runs({arm: (lambda lineup, group, seat: [-10000, 0]) for arm in ARMS}, planned=2, principal=20000)
    found = report(wanted, rows)
    assert [found["arms"][arm]["drawdown_p95"] for arm in ARMS] == [F(1, 2)] * 3
    one = copy.deepcopy(rows)
    one[-1]["principal"] = 40000  # one row
    arm = [dict(row, principal=40000) if row["arm"] == "candidate" else row for row in copy.deepcopy(rows)]  # the whole arm
    for spoiled in (one, arm):
        assert report(wanted, spoiled) == {"scored": False, "reason": "principal_not_fixed", "calibrated": False,
                                           "verdict": "insufficient_evidence"}
    assert report(manifest(planned=2, principal=10000), rows)["reason"] == "manifest_incomplete"  # less than a buy-in to start on


@pytest.mark.parametrize("status", ["refused", "truncated"])
def test_one_refused_or_cut_short_run_and_there_is_no_score(status):
    rows = runs(first_hand(initial=0, incumbent=0, candidate=10**6))
    rows[-1].update(status=status, hands=H([0, 0, 0]))
    found = report(manifest(), rows)
    assert found == {"scored": False, "reason": "run_" + status, "calibrated": False, "verdict": "insufficient_evidence"}


def test_the_lineups_weigh_the_same_however_many_groups_each_has():
    rows = runs(LEVEL)
    wanted = manifest()
    wanted["groups"]["tight_weak"] = list(range(10))
    for arm in ARMS:  # nine more groups against one lineup, each run of them 20 bb up in its first hand
        rows += [run(arm, "tight_weak", group, seat, [4000] + [0] * 99) for group in range(1, 10) for seat in range(6)]
    found = report(wanted, rows)
    assert found["samples"] == 14 and found["arms"]["candidate"]["bb100_planned"] == F(18, 5)  # (20 x 9/10 + 0 x 4) / 5
    assert found["arms"]["candidate"]["win_planned"] == F(9, 5000)  # (9/10 of one hand in a hundred) / 5


# ------------------------------------------------------------------------------ drawdown


def test_the_fall_is_measured_from_the_highest_total_reached_principal_included():
    assert drawdown(500000, [-200000]) == F(40, 100) and drawdown(500000, []) == 0 and drawdown(500000, [1, 2, 3]) == 0
    assert drawdown(100000, [100000, -50000]) == F(1, 4)  # the peak of 200000 is above the principal: 50000 of it, not of 100000
    assert drawdown(100000, [-10000, 110000, -50000, 10000, -60000]) == F(1, 2)  # 200000 down to 100000, not hand by hand
    assert drawdown(100000, [-30000, 130000, -20000]) == F(3, 10)  # the earlier, deeper fall counts though the later peak is higher
    assert drawdown(100000, [-100000]) == 1


def test_falls_of_forty_forty_four_and_forty_eight_per_cent_of_a_peak_of_500000_are_eight_and_four_points():
    falls = {"initial": 200000, "incumbent": 220000, "candidate": 240000}
    arms = {arm: (lambda lineup, group, seat, fall=fall: [-fall] + [0] * 99) for arm, fall in falls.items()}
    found = report(manifest(**ONE_BUY_IN), runs(arms, **ONE_BUY_IN))
    assert [found["arms"][arm]["drawdown_p95"] for arm in ARMS] == [F(40, 100), F(44, 100), F(48, 100)]  # shares, not 1000 bb
    assert found["versus"]["initial"]["drawdown_p95"] == F(8, 100) and found["versus"]["incumbent"]["drawdown_p95"] == F(4, 100)


def test_p95_is_the_value_at_which_the_running_weight_first_reaches_95_per_cent():
    assert _p95([(n, F(1)) for n in range(1, 101)]) == 95 and _p95([(n, F(1)) for n in range(1, 21)]) == 19
    assert _p95([(1, F(94)), (2, F(1)), (3, F(5))]) == 2 and _p95([(1, F(95)), (9, F(5))]) == 1
    assert _p95([(1, F(949, 10)), (9, F(51, 10))]) == 9 and _p95([(7, F(1))]) == 7 and _p95([]) is None
    arms = dict(LEVEL)  # 24 runs a lineup, each 1/120 of the weight, falling 1%..24% in every lineup
    arms["candidate"] = lambda lineup, group, seat: [-5000 * (1 + group * 6 + seat)] + [0] * 99
    found = report(manifest(groups=4, **ONE_BUY_IN), runs(arms, groups=4, **ONE_BUY_IN))
    assert found["arms"]["candidate"]["drawdown_p95"] == F(23, 100)  # 5 x 23 = 115 of 120 is the first to reach 114
    assert found["arms"]["incumbent"]["drawdown_p95"] == 0


def test_a_lineup_with_more_runs_does_not_outweigh_the_others_in_the_p95():
    rows, wanted = runs(LEVEL, **ONE_BUY_IN), manifest(**ONE_BUY_IN)
    wanted["groups"]["tight_weak"] = list(range(30))  # 180 runs that fall by a half against 24 that do not fall
    for arm in ARMS:
        rows += [run(arm, "tight_weak", group, seat, **ONE_BUY_IN) for group in range(1, 30) for seat in range(6)]
    for row in rows:
        if row["lineup"] == "tight_weak":
            row["hands"] = H([-250000] + [0] * 99, 500000)
    assert report(wanted, rows)["arms"]["candidate"]["drawdown_p95"] == F(1, 2)  # a fifth of the weight, and it is the top fifth
    for row in rows:
        row["hands"] = H([0] * 100, 500000)
    for row in rows[:1]:
        row["hands"] = H([-250000] + [0] * 99, 500000)  # one run in 180 of one lineup: 1/900 of the weight
    assert report(wanted, rows)["arms"]["initial"]["drawdown_p95"] == 0


# -------------------------------------------------------------------------------- raises


def test_raises_are_kept_as_counted_and_the_pooled_rate_is_not_the_rate_of_the_lineups():
    rows = runs(LEVEL)
    for row in rows:
        row.update(raises=9, raise_opportunities=9) if row["lineup"] == "tight_weak" else row.update(raise_opportunities=1)
    found = report(manifest(), rows)["arms"]["candidate"]
    assert found["raise_rate_pooled"] == F(9, 13) and found["raise_rate_lineups"] == F(1, 5)
    assert (found["raises"], found["raise_opportunities"]) == (54, 78)
    assert found["raise_counts"] == {"tight_weak": (54, 54), **{lineup: (0, 6) for lineup in LINEUPS if lineup != "tight_weak"}}


def test_a_zero_denominator_is_left_empty():
    rows = runs(LEVEL)
    found = report(manifest(), rows)
    assert found["arms"]["candidate"]["raise_rate_pooled"] is None and found["arms"]["candidate"]["raise_rate_lineups"] is None
    assert found["versus"]["incumbent"]["raise_rate_pooled"] is None
    for row in rows:
        if row["arm"] == "candidate" and row["lineup"] != "strong_baseline":
            row.update(raises=1, raise_opportunities=4)
    found = report(manifest(), rows)["arms"]["candidate"]
    assert found["raise_rate_pooled"] == F(1, 4) and found["raise_rate_lineups"] is None  # one lineup had no chance to raise
    busted = runs(LEVEL, planned=2, **SMALL_STAKE)
    for row in busted:
        row.update(status="busted", hands=H([-20000])) if row["arm"] == "candidate" else None
    found = report(manifest(planned=2, **SMALL_STAKE), busted)["arms"]["candidate"]
    assert found["win_played"] == 0 and found["bb100_played"] == F(-20000 * 100, 200)  # played hands there were; none is empty here


# ------------------------------------------------------------------------------ manifest


def test_a_group_left_out_of_all_three_arms_alike_is_still_missing():
    arms = {"initial": lambda *a: None, "incumbent": lambda *a: None,
            "candidate": lambda lineup, group, seat: [200 if group == 0 else -400] + [0] * 99}
    rows = runs(arms, groups=2)
    found = report(manifest(groups=2), rows)
    assert found["versus"]["incumbent"]["bb100_planned"] == F(-1, 2)
    fewer = [row for row in rows if row["group"] == 0]  # would read +1
    assert report(manifest(groups=2), fewer)["reason"] == "manifest_not_met"
    assert report(manifest(groups=1), rows)["reason"] == "not_in_manifest"  # nor a group played that was not fixed
    assert report(manifest(groups=1), fewer)["versus"]["incumbent"]["bb100_planned"] == 1  # only when one group was what was fixed


@pytest.mark.parametrize("change", [
    lambda m: m["snapshots"].update(candidate=""), lambda m: m["snapshots"].update(candidate="?" * 64),
    lambda m: m["snapshots"].pop("initial"), lambda m: m["groups"].pop("strong_baseline"),
    lambda m: m["groups"].update(tight_weak=[]), lambda m: m["groups"].update(tight_weak=[0, 0]),
    lambda m: m.update(bb=0), lambda m: m.update(planned_hands=0), lambda m: m.update(buy_in=None), lambda m: m.pop("root"),
    lambda m: m["groups"].update(tight_weak=[[]]), lambda m: m["groups"].update(tight_weak=[{}]),
    lambda m: m["groups"].update(tight_weak=[0, "0"]), lambda m: m["groups"].update(tight_weak=[True]),
    lambda m: m.update(principal=BUY_IN - 1), lambda m: m.pop("principal"), lambda m: m.update(principal=500000.0),
    lambda m: m.update(extra=1), lambda m: m.update(root=1.0),
])
def test_a_manifest_that_is_not_whole_gives_no_score(change):
    wanted = manifest()
    change(wanted)
    rows = runs(LEVEL)
    for row in rows:
        row["snapshot"] = wanted.get("snapshots", {}).get(row["arm"], "")
    assert report(wanted, rows)["reason"] == "manifest_incomplete" and report(None, rows)["reason"] == "manifest_incomplete"


BROKEN = {
    "a training record": (lambda rows: rows[0].update(partition="training"), "not_evaluation"),
    "a sealed record": (lambda rows: rows[7].update(partition="sealed"), "not_evaluation"),
    "deals of another group": (lambda rows: rows[0].update(deal_source=source(ROOT, "evaluation", "tight_weak", 1, "deal")),
                               "source_not_evaluation"),
    "another seat's stream": (lambda rows: rows[0].update(tested_stream=rows[1]["tested_stream"]), "source_not_evaluation"),
    "opponents sharing a stream": (lambda rows: rows[0]["opponent_streams"].__setitem__(1, rows[0]["opponent_streams"][0]),
                                   "source_not_evaluation"),
    "another snapshot in the tested seat": (lambda rows: rows[0].update(snapshot=IDS["candidate"]), "not_frozen"),
    "an opponent changed": (lambda rows: rows[0]["opponents"].__setitem__(2, PRESSURE.changed("open_bps", 1).id), "not_frozen"),
    "memory not reset": (lambda rows: rows[0].update(memory_reset=False), "record_incomplete"),
    "a seat missing": (lambda rows: rows.pop(3), "manifest_not_met"),
    "a seat twice": (lambda rows: rows.append(copy.deepcopy(rows[3])), "record_incomplete"),
    "a lineup missing": (lambda rows: rows.__setitem__(slice(None), [r for r in rows if r["lineup"] != "strong_baseline"]),
                         "manifest_not_met"),
    "an arm missing": (lambda rows: rows.__setitem__(slice(None), [r for r in rows if r["arm"] != "initial"]), "manifest_not_met"),
    "a group only one arm played": (lambda rows: rows.extend(run("candidate", "tight_weak", 1, seat) for seat in range(6)),
                                    "not_in_manifest"),
    "a seventh seat": (lambda rows: rows[0].update(start_seat=6), "record_incomplete"),
    "a key missing": (lambda rows: rows[0].pop("principal"), "record_incomplete"),
    "a key too many": (lambda rows: rows[0].update(hole="AsAh"), "record_incomplete"),
    "a net of 1.5": (lambda rows: rows[0]["hands"][0].__setitem__(1, 1.5), "record_incomplete"),
    "a hand that is a number": (lambda rows: rows[0]["hands"].__setitem__(0, 0), "record_incomplete"),
    "a hand of three": (lambda rows: rows[0]["hands"][0].append(0), "record_incomplete"),
    "another stake": (lambda rows: rows[0].update(principal=STAKE + 1), "principal_not_fixed"),
    "a net of True": (lambda rows: rows[0]["hands"][0].__setitem__(1, True), "record_incomplete"),
    "more raises than chances": (lambda rows: rows[0].update(raises=1), "record_incomplete"),
    "no principal": (lambda rows: rows[0].update(principal=0), "record_incomplete"),
    "a status of its own": (lambda rows: rows[0].update(status="done"), "record_incomplete"),
    "not a record": (lambda rows: rows.__setitem__(0, None), "record_incomplete"),
}


@pytest.mark.parametrize("how", list(BROKEN))
def test_records_that_are_not_what_they_must_be_give_no_score(how):
    change, reason = BROKEN[how]
    rows = runs(first_hand(initial=0, incumbent=0, candidate=10**6))
    change(rows)
    found = report(manifest(), rows)
    assert found["scored"] is False and found["reason"] == reason and "arms" not in found


def test_the_six_seats_of_a_group_are_one_sample():
    assert report(manifest(groups=2), runs(LEVEL, groups=2))["samples"] == 10


# ------------------------------------------------------------------------ review 8133289675


def the_run(rows, arm="candidate", lineup="calling_too_much", group=0, seat=4):
    return next(row for row in rows if (row["arm"], row["lineup"], row["group"], row["start_seat"]) == (arm, lineup, group, seat))


@pytest.mark.parametrize("place", range(5))
@pytest.mark.parametrize("as_what", [float, str, lambda n: [n], lambda n: n + 1, lambda n: bool(n)],
                         ids=["float", "text", "list", "another number", "bool"])
def test_every_opponent_stream_is_the_whole_number_it_must_be(place, as_what):
    rows = runs(LEVEL)
    assert report(manifest(), rows)["scored"] is True  # as whole numbers they score
    streams = the_run(rows)["opponent_streams"]
    streams[place] = as_what(streams[place])
    found = report(manifest(), rows)
    assert found["scored"] is False and found["reason"] == "source_not_evaluation"


def test_the_float_of_the_first_opponent_stream_is_refused_though_it_compares_equal():
    rows = runs(LEVEL)
    streams = the_run(rows)["opponent_streams"]
    assert streams[0] == 2133190312308522240 == float(streams[0])  # root 20261227: the case of the review
    streams[0] = float(streams[0])
    assert report(manifest(), rows)["reason"] == "source_not_evaluation"


@pytest.mark.parametrize("key", ["deal_source", "tested_stream"])
def test_the_other_sources_are_whole_numbers_too(key):
    rows = runs(LEVEL)
    the_run(rows)[key] = float(the_run(rows)[key])
    assert report(manifest(), rows)["reason"] == "source_not_evaluation"


@pytest.mark.parametrize("purpose", ["training", "screening", "sealed"])
@pytest.mark.parametrize("place", range(5))
def test_one_opponent_stream_of_another_partition_gives_no_score(purpose, place):
    rows = runs(LEVEL)
    the_run(rows)["opponent_streams"][place] = sources(ROOT, purpose, "calling_too_much", 0, 4)["opponent_streams"][place]
    assert report(manifest(), rows)["reason"] == "source_not_evaluation"


@pytest.mark.parametrize("change", [lambda streams: streams.pop(), lambda streams: streams.append(streams[0]),
                                    lambda streams: streams.reverse()])
def test_five_streams_in_their_places(change):
    rows = runs(LEVEL)
    change(the_run(rows)["opponent_streams"])
    assert report(manifest(), rows)["reason"] == "source_not_evaluation"
    rows = runs(LEVEL)
    the_run(rows)["opponent_streams"] = tuple(the_run(rows)["opponent_streams"])
    assert report(manifest(), rows)["reason"] == "source_not_evaluation"


# -------------------------------------------- the opponents a run is given: made, not declared


def a_view(seat):
    """What seat `seat` of the fixture hand is shown first, with one raise by another seat already in its history."""
    import json

    from agents.seat_table import view_of
    from engine.game_engine import Hand

    from .test_referee_record import RULES

    hand = Hand([20000] * 6, 5, 60, RULES)
    while hand.actor != seat:
        legal = hand.legal()
        hand.act(hand.actor, "raise_to", legal.minimum) if legal.minimum is not None else hand.act(hand.actor, "call")
    return json.dumps(view_of(hand, seat), separators=(",", ":"))


def test_every_run_of_every_partition_is_given_opponents_no_other_run_has_and_one_s_memory_reaches_no_other():
    from training.evaluation_report import opponents

    made = {(purpose, lineup, group, seat): opponents(ROOT, purpose, lineup, group, seat)
            for purpose in PURPOSES for lineup in LINEUPS for group in range(2) for seat in range(6)}
    agents = [agent for five in made.values() for agent in five]
    assert len(agents) == 4 * 5 * 2 * 6 * 5 == len({id(agent) for agent in agents})  # 1200 instances, none handed out twice
    assert all(agent.memory() == {} and agent.seat is None for agent in agents)
    for key, five in made.items():  # the frozen snapshots of the lineup, in their places
        assert [agent.snapshot for agent in five] == list(LINEUPS[key[1]])
    one = made["evaluation", "strong_baseline", 0, 3][0]
    one.act(a_view(4))  # one of them is shown a table
    assert one.memory() != {} and one.seat == 4
    assert all(agent.memory() == {} and agent.seat is None for agent in agents if agent is not one)  # and no other knows of it
    again = opponents(ROOT, "evaluation", "strong_baseline", 0, 3)[0]
    assert again is not one and again.memory() == {}  # asked again, a run is given new ones: nothing was kept


def test_the_opponents_made_for_a_run_draw_from_the_streams_the_run_s_record_must_carry():
    from agents.seat_policy import SeatAgent
    from training.evaluation_report import opponents

    for purpose in PURPOSES:
        five = opponents(ROOT, purpose, "loose_aggressive", 1, 2)
        streams = sources(ROOT, purpose, "loose_aggressive", 1, 2)["opponent_streams"]
        view = a_view(3)
        for agent, stream in zip(five, streams, strict=True):
            assert agent.act(view) == SeatAgent(agent.snapshot, stream).act(view)  # the same stream: the same answer
    given = [opponents(ROOT, purpose, "loose_aggressive", 1, 2)[0]._stream.random() for purpose in PURPOSES]
    assert len(set(given)) == 4  # and each partition's first opponent draws something else
    with pytest.raises((ValueError, KeyError)):
        opponents(ROOT, "testing", "loose_aggressive", 1, 2)
