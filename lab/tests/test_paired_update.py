"""CASH-03B: an update judged on two arms that really played - the plan's first try, `open_bps` 5200 to 5000.

Issue #1, plan 8142605557. Fixed small fixtures: two scenarios, each played
by the parent and by the trial at tables of their own - four hands, four
permits, one registration. The settling is the stand-in of
test_cash_scenarios.py; the entry and its book are real.
"""

import copy
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agents.seat_policy import PRESSURE, STATION
from training.candidate_update import Refused, digest, load_update, update
from training.hand_evidence import BadEvidence
from training.paired_update import paired_update
from training.trial_guard import Budget, Roles

from .test_cash_scenarios import EVAL, ROOT, expected, ran, scenario, scenario_sources
from .test_seat_table import LINEUP

pytestmark = pytest.mark.usefixtures("stand_in_books")

TRIAL = PRESSURE.changed("open_bps", 5000)
TIE, BETTER, WORSE = ("hand-63", "hand-64"), ("hand-7", "hand-63"), ("hand-104", "hand-63")


def paired(labels, parent=PRESSURE, trial=TRIAL):
    found = []
    for label in labels:
        for arm, hero in (("parent", parent), ("trial", trial)):
            accounts = SimpleNamespace(session_id=f"S-{label}-{arm}", seats=tuple((seat, f"{label}-{arm}-P{seat}") for seat in range(6)),
                                       first_hand_seq=2)
            found.append(replace(scenario(label), table=f"T-{label}-{arm}", lineup=(hero, *LINEUP[1:]), plan=accounts, arm=arm))
    return found


def roles_of(scenarios):
    seeds = tuple(dict.fromkeys(scenario_sources(ROOT, one)["deal"].seed for one in scenarios))
    return Roles(seeds, EVAL, (STATION.id,), ("station-b",))


def played(tmp_path, labels=TIE, name="t0.db", **more):
    scenarios = more.pop("scenarios", None) or paired(labels)
    record, made, inside, path = ran(tmp_path, scenarios, roles=roles_of(scenarios), budget=Budget(60, len(scenarios)), name=name, **more)
    return record, made, inside, path, scenarios


def judged(tmp_path, labels=TIE, **more):
    record, made, _, path, scenarios = played(tmp_path, labels, **more)
    return paired_update(made, expected(scenarios, path=path), PRESSURE, "open_bps", 5000), made, record


@pytest.mark.parametrize("chunk", [1, 4])
def test_two_scenarios_by_two_arms_are_four_hands_for_four_permits_in_one_registration(tmp_path, chunk):
    record, made, inside, _, scenarios = played(tmp_path, chunk=chunk)
    assert record.outcome.hands == 4 and made.permits == (1, 2, 3, 4) and made.done == 4 and sum(inside.calls) == 4
    assert len(roles_of(scenarios).train_seeds) == 2  # two scenarios: the arms share their deal and their streams
    for at in (0, 2):
        parent, trial = made.flows[at], made.flows[at + 1]
        assert parent.built["seeds"] == trial.built["seeds"] and parent.built["streams"] == trial.built["streams"]
        assert parent.built["marks"] == trial.built["marks"]  # each arm on new agents: the same streams from their start
        assert (parent.built["lineup"][0], trial.built["lineup"][0]) == (PRESSURE.id, TRIAL.id)
        assert parent.built["lineup"][1:] == trial.built["lineup"][1:] and parent.built["table"] != trial.built["table"]
        assert parent.evidence[0][0]["stacks"] == trial.evidence[0][0]["stacks"] == [20000] * 6


def test_arms_that_play_alike_tie_and_the_parent_stays(tmp_path):
    """A/A of the nets: on these two scenarios 5000 answers as 5200 does. Equal sums keep the parent."""
    (found, schedule, checked, records), made, _ = judged(tmp_path)
    assert found.kept is False and found.parent_net == found.trial_net and found.after() == PRESSURE and found.schedules == 2
    assert (found.parameter, found.before, found.tried) == ("open_bps", 5200, 5000) and load_update(found.text()) == found
    assert [row["schedule"] for row in schedule] == list(TIE) and len(checked) == len(records) == 4
    (one,), talk = made.flows[0].evidence
    (other,), same = made.flows[1].evidence
    assert talk == same and one == dict(other, table="T-hand-63-parent")  # the same hand and talk but for the table's name


def test_a_trial_that_nets_more_is_kept_and_one_that_nets_less_is_not(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (better, _, checked, _), _, _ = judged(tmp_path / "a", BETTER)
    nets = {(row["schedule"], row["arm"]): row["net"] for row in checked}
    assert (nets["hand-7", "parent"], nets["hand-7", "trial"]) == (560, 37800) and nets["hand-63", "parent"] == nets["hand-63", "trial"]
    assert better.kept is True and better.trial_net - better.parent_net == 37240 and better.after() == TRIAL
    (worse, _, checked, _), _, _ = judged(tmp_path / "b", WORSE)
    nets = {(row["schedule"], row["arm"]): row["net"] for row in checked}
    assert (nets["hand-104", "parent"], nets["hand-104", "trial"]) == (-700, -1450)
    assert worse.kept is False and worse.trial_net - worse.parent_net == -750 and worse.after() == PRESSURE


def test_what_is_judged_is_the_run_s_own_and_agrees_row_for_row(tmp_path):
    (found, schedule, checked, records), made, _ = judged(tmp_path, BETTER)
    assert update(PRESSURE, "open_bps", 5000, schedule, checked, {"training": records}) == found
    for number, (row, record, flow) in enumerate(zip(checked, records, made.flows, strict=True)):
        (hand,), (talk,) = flow.evidence
        mine = [[asked, answer] for asked, answer in talk if '"seat":0,' in asked or asked.startswith('{"seat":0')]
        assert record["decisions"] and (row["decisions"], row["digest"]) == (len(record["decisions"]), digest(record["decisions"]))
        assert row["net"] == record["net"] == hand["report"]["net"][0] and row["arm"] == record["arm"] == ("parent", "trial")[number % 2]
        assert record["snapshot"] == (PRESSURE.id, TRIAL.id)[number % 2] and record["stream_seed"] == flow.built["streams"][0]
        assert str(hand["seed"]) in record["deal"] and (not mine or mine == record["decisions"])
    # A net put in from outside, or a decision changed, is not what the check rows say:
    for change in ({"net": records[1]["net"] + 1}, {"decisions": records[1]["decisions"][:-1]}):
        other = copy.deepcopy(records)
        other[1].update(change)
        with pytest.raises(Refused):
            update(PRESSURE, "open_bps", 5000, schedule, checked, {"training": other})


PAIRINGS = {
    "the arms the other way round": lambda s: [s[1], s[0], s[2], s[3]],
    "the trial seated as the parent": lambda s: [s[0], replace(s[1], lineup=s[0].lineup), s[2], s[3]],
    "the parent seated as the trial": lambda s: [replace(s[0], lineup=s[1].lineup), s[1], s[2], s[3]],
    "another parameter changed too": lambda s: [s[0], replace(s[1], lineup=(TRIAL.changed("bluff_bps", 900), *LINEUP[1:])), s[2], s[3]],
    "an arm with another name": lambda s: [s[0], replace(s[1], arm="other"), s[2], s[3]],
}


@pytest.mark.parametrize("how", list(PAIRINGS))
def test_a_run_that_is_not_a_pairing_of_the_parent_and_the_one_change_gives_no_update(tmp_path, how):
    scenarios = PAIRINGS[how](paired(TIE))
    _, made, _, path, _ = played(tmp_path, scenarios=scenarios)
    assert made.state == "settled"
    with pytest.raises((Refused, BadEvidence)) as raised:
        paired_update(made, expected(scenarios, path=path), PRESSURE, "open_bps", 5000)
    assert raised.type is Refused and str(raised.value) == "bad_pairing"


TABLES = {
    "another opponent beside one arm": lambda s: [s[0], replace(s[1], lineup=(TRIAL, PRESSURE, *LINEUP[2:])), s[2], s[3]],
    "another button for one arm": lambda s: [s[0], replace(s[1], button=4), s[2], s[3]],
    "another bankroll for one arm": lambda s: [s[0], replace(s[1], funding=((20000, 20000), *s[1].funding[1:])), s[2], s[3]],
    "another seat the hero's in one arm": lambda s: [s[0], replace(s[1], hero=1), s[2], s[3]],
    "the arms of a scenario apart": lambda s: [s[0], s[2], s[1], s[3]],
    "one arm twice": lambda s: [s[0], s[0], s[2], s[3]],
    "both arms in one session": lambda s: [s[0], replace(s[1], plan=s[0].plan), s[2], s[3]],
}


@pytest.mark.parametrize("how", list(TABLES))
def test_arms_that_differ_in_more_than_the_hero_s_snapshot_start_nothing(tmp_path, how):
    scenarios = TABLES[how](paired(TIE))
    record, made, inside, _, _ = played(tmp_path, scenarios=scenarios)
    assert inside.calls == ["bad_scenarios"] and made.permits == () and record.outcome.hands == 0


def test_a_run_planned_otherwise_gives_no_update_under_this_plan(tmp_path):
    _, made, _, path, scenarios = played(tmp_path, BETTER)
    for plan in (expected(paired(TIE), path=path), expected(scenarios[:2], path=path), expected(scenarios, path=path, root=2),
                 expected(paired(BETTER, trial=PRESSURE.changed("open_bps", 5100)), path=path)):
        with pytest.raises((BadEvidence, Refused)):
            paired_update(made, plan, PRESSURE, "open_bps", 5000)
    with pytest.raises(Refused):
        paired_update(made, expected(scenarios, path=path), PRESSURE, "open_bps", 5100)  # the trial that sat is not 5100
    with pytest.raises(Refused):
        paired_update(made, expected(scenarios, path=path), PRESSURE, "open_bps", 5200)  # no change is no trial
    with pytest.raises(Refused):
        paired_update(object(), expected(scenarios, path=path), PRESSURE, "open_bps", 5000)


def test_a_run_stopped_short_or_gone_over_gives_no_update(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    scenarios = paired(BETTER)
    record, made, _, path = ran(tmp_path / "a", scenarios, roles=roles_of(scenarios), budget=Budget(60, 3))
    assert made.permits == (1, 2, 3) and record.outcome.hands == 3
    with pytest.raises(BadEvidence):
        paired_update(made, expected(scenarios, path=path), PRESSURE, "open_bps", 5000)
    record, made, _, path = ran(tmp_path / "b", scenarios, roles=roles_of(scenarios), budget=Budget(60, 4), chunk=4, cost=61.0)
    assert made.state == "settled" and record.outcome.code == "cpu_overrun"
    with pytest.raises(BadEvidence) as raised:
        paired_update(made, expected(scenarios, path=path), PRESSURE, "open_bps", 5000)
    assert raised.value.code == "run_not_whole"


def test_a_talk_changed_after_the_run_gives_no_update(tmp_path):
    _, made, _, path, scenarios = played(tmp_path, BETTER)
    made.flows[1]._talks[0] = made.flows[0]._talks[0]  # the trial said to have answered as the parent did
    with pytest.raises(BadEvidence):
        paired_update(made, expected(scenarios, path=path), PRESSURE, "open_bps", 5000)


def misnamed(labels=BETTER):
    """Every pair with its arms named the other way round - snapshots, sessions, accounts and order as they are."""
    return [replace(one, arm={"parent": "trial", "trial": "parent"}[one.arm]) for one in paired(labels)]


def test_a_run_made_with_its_arms_misnamed_is_not_made_a_pairing_by_what_is_expected_of_it(tmp_path):
    """Review 8144437254: four permits; judged under its own names bad_pairing - and under an `expected` with the
    names put right it gave +37240 and kept the trial."""
    made_with = misnamed()
    _, made, _, path, _ = played(tmp_path, scenarios=made_with)
    assert made.permits == (1, 2, 3, 4) and made.state == "settled"
    with pytest.raises(Refused) as raised:
        paired_update(made, expected(made_with, path=path), PRESSURE, "open_bps", 5000)
    assert str(raised.value) == "bad_pairing"
    with pytest.raises(BadEvidence) as raised:
        paired_update(made, expected(paired(BETTER), path=path), PRESSURE, "open_bps", 5000)
    assert raised.value.code == "plan_differs"


@pytest.mark.parametrize("arms", [("", ""), ("parent", ""), ("", "trial")])
def test_arms_without_a_name_give_no_update_whatever_is_expected(tmp_path, arms):
    made_with = [replace(one, arm=arms[number % 2]) for number, one in enumerate(paired(BETTER))]
    _, made, inside, path, _ = played(tmp_path, scenarios=made_with)
    if made.state != "settled":  # two arms of one scenario with one name: not a plan at all
        assert inside.calls == ["bad_scenarios"] and made.permits == ()
        return
    for plan in (made_with, paired(BETTER)):
        with pytest.raises((Refused, BadEvidence)):
            paired_update(made, expected(plan, path=path), PRESSURE, "open_bps", 5000)


def test_the_rightly_named_run_is_kept_as_before_and_a_plan_that_differs_only_in_an_arm_s_name_is_not_its_plan(tmp_path):
    (found, _, _, _), made, _ = judged(tmp_path, BETTER)
    assert found.kept is True and found.trial_net - found.parent_net == 37240
    with pytest.raises(BadEvidence) as raised:
        made.verified_evidence(expected(misnamed(), path=str(tmp_path / "t0.db")))
    assert raised.value.code == "plan_differs"
    assert made.scenarios == tuple(paired(BETTER)) and made.scenarios is not made.scenarios


def test_a_hero_with_no_decision_in_a_scenario_refuses_the_whole_update_and_keeps_the_permits(tmp_path, monkeypatch):
    """Ruling 8144437254: under the update's contract a scenario without a decision of the hero's refuses the batch -
    the plan and the permits used stay; no hand is dropped and none is drawn again."""
    from training import paired_update as module

    _, made, _, path, scenarios = played(tmp_path, BETTER)
    real = module.update

    def none_decided(parent, name, value, schedule, checked, partitions):
        checked[0]["decisions"], partitions["training"][0]["decisions"] = 0, []
        return real(parent, name, value, schedule, checked, partitions)

    monkeypatch.setattr(module, "update", none_decided)
    with pytest.raises(Refused):
        paired_update(made, expected(scenarios, path=path), PRESSURE, "open_bps", 5000)
    assert made.permits == (1, 2, 3, 4) and made.done == 4 and len(made.scenarios) == 4


def test_a_table_s_permits_changed_after_the_settling_give_no_update(tmp_path):
    """Review 8145483454: the first table's permits emptied, renumbered or made a flag - the same update as before."""
    _, made, _, path, scenarios = played(tmp_path, BETTER)
    wanted = expected(scenarios, path=path)
    found = paired_update(made, wanted, PRESSURE, "open_bps", 5000)[0]
    assert found.kept is True
    for forged in ([], [99], [True]):
        kept, made.flows[0]._permits = made.flows[0]._permits, forged
        with pytest.raises(BadEvidence) as raised:
            paired_update(made, wanted, PRESSURE, "open_bps", 5000)
        assert raised.value.code == "permits_differ"
        made.flows[0]._permits = kept
    for forged in ([True, 2, 3, 4], [1, 2, 4, 3], [1, 2, 3]):
        kept, made._permits = made._permits, forged
        with pytest.raises((BadEvidence, Refused)):
            paired_update(made, wanted, PRESSURE, "open_bps", 5000)
        made._permits = kept
    assert paired_update(made, wanted, PRESSURE, "open_bps", 5000)[0] == found
