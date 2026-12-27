"""CASH-02B: one update of the candidate on made-up paired training records. The nets are invented, not results.

Issue #1, comment 8132134110.
"""

import copy
import json

import pytest

from agents.seat_policy import PRESSURE, STATION, SeatAgent, load_snapshot
from agents.seat_table import PolicyReferee
from training.candidate_update import Refused, load_update, update

from .test_referee_record import RULES

TRIAL = PRESSURE.changed("open_bps", 5000)
SEEDS = (60, 61, 62, 63)


def played(frozen, seat, deal_seed, stream):
    """What `seat` was shown and answered in one hand of the fixture against five fixed controls."""
    agents = [SeatAgent(STATION, 900 + n) for n in range(6)]
    agents[seat] = SeatAgent(frozen, stream)
    referee = PolicyReferee(agents)
    referee(deal_seed, [20000] * 6, 5, rules=RULES, deal_seed=deal_seed)
    return [[asked, answer] for asked, answer in referee.talk if json.loads(asked)["seat"] == seat]


def record(arm, deal_seed, net, seat=2, partition="training"):
    frozen = PRESSURE if arm == "parent" else TRIAL
    return {"partition": partition, "schedule": f"hand-{deal_seed}", "arm": arm, "snapshot": frozen.id, "seat": seat,
            "stream_seed": 7000 + deal_seed, "decisions": played(frozen, seat, deal_seed, 7000 + deal_seed), "net": net,
            "checked": True}


def training(parent_nets, trial_nets):
    return [record(arm, seed, net) for arm, nets in (("parent", parent_nets), ("trial", trial_nets))
            for seed, net in zip(SEEDS, nets, strict=True)]


BASE = (-200, 300, -100, 0)


@pytest.fixture(scope="module")
def better():
    return training(BASE, (-200, 300, -100, 1))


def test_the_fixture_has_decisions_for_both_arms():
    rows = training(BASE, BASE)
    assert len(rows) == 8 and all(row["decisions"] for row in rows)


def test_a_trial_that_is_strictly_better_is_kept_with_both_snapshots_the_parent_the_difference_and_the_grounds(better):
    found = update(PRESSURE, "open_bps", 5000, {"training": better})
    assert found.kept is True and (found.parent, found.parameter, found.before, found.tried) == (PRESSURE.id, "open_bps", 5200, 5000)
    assert (found.before_text, found.tried_text, found.after_text) == (PRESSURE.text(), TRIAL.text(), TRIAL.text())
    assert (found.schedules, found.parent_net, found.trial_net) == (4, 0, 1) and len(found.evidence) == 64
    assert found.after() == TRIAL and PRESSURE.get("open_bps") == 5200  # the frozen parent is as it was


@pytest.mark.parametrize("trial_nets, total", [(BASE, 0), ((-200, 300, -100, -1), -1), ((-900, 300, 400, 200), 0)],
                         ids=["equal", "worse", "equal by another road"])
def test_a_trial_that_is_equal_or_worse_is_dropped_and_the_parent_stays(trial_nets, total):
    found = update(PRESSURE, "open_bps", 5000, {"training": training(BASE, trial_nets)})
    assert found.kept is False and found.after_text == PRESSURE.text() and found.after() == PRESSURE
    assert (found.parent_net, found.trial_net) == (0, total) and found.tried_text == TRIAL.text()  # what was tried is still on record


def test_the_written_update_reloads_to_itself_and_the_snapshot_after_decides_as_before(better):
    found = update(PRESSURE, "open_bps", 5000, {"training": better})
    again = load_update(found.text())
    assert again == found and again.text() == found.text()
    frozen = load_snapshot(again.after_text)
    for row in better:
        if row["arm"] == "trial":  # the same views, the same stream: the same answers, one for one
            agent = SeatAgent(frozen, row["stream_seed"])
            assert [agent.act(asked) for asked, _ in row["decisions"]] == [answer for _, answer in row["decisions"]]
    for change in (lambda raw: raw.update(kept=False), lambda raw: raw.update(trial_net=0), lambda raw: raw.update(tried=5100),
                   lambda raw: raw.update(after_text=raw["before_text"]), lambda raw: raw.update(parent="0" * 64),
                   lambda raw: raw.pop("evidence"), lambda raw: raw.update(extra=1)):
        raw = json.loads(found.text())
        change(raw)
        with pytest.raises(Refused, match="bad_update"):
            load_update(json.dumps(raw, sort_keys=True, separators=(",", ":")))
    with pytest.raises(Refused):
        load_update(found.text() + " ")


def test_an_evaluation_record_among_the_training_records_refuses_the_update_before_anything_is_compared(better):
    for where in (0, 3, 7):
        rows = copy.deepcopy(better)
        rows[where]["partition"] = "evaluation"
        with pytest.raises(Refused, match="not_training"):
            update(PRESSURE, "open_bps", 5000, {"training": rows})
    rows = [*copy.deepcopy(better), record("trial", 64, 10**9, partition="evaluation")]  # however good it looks
    with pytest.raises(Refused, match="not_training"):
        update(PRESSURE, "open_bps", 5000, {"training": rows})


def test_replacing_the_evaluation_data_does_not_change_the_result(better):
    one = update(PRESSURE, "open_bps", 5000, {"training": better, "evaluation": [record("trial", 64, -10**6, partition="evaluation")]})
    two = update(PRESSURE, "open_bps", 5000, {"training": better, "evaluation": [{"anything": 1}], "sealed": "x"})
    assert one == two == update(PRESSURE, "open_bps", 5000, {"training": better}) and one.text() == two.text()


def _drop(key):
    return lambda rows: rows[5].pop(key)


def _set(key, value, row=5):
    return lambda rows: rows[row].update({key: value})


INCOMPLETE = {
    "a schedule with one arm": lambda rows: rows.pop(1),
    "a schedule twice in one arm": lambda rows: rows.append(copy.deepcopy(rows[0])),
    **{f"no {key}": _drop(key) for key in ("net", "decisions", "checked", "stream_seed", "schedule")},
    "not checked": _set("checked", False), "checked is 1": _set("checked", 1), "net is 1.0": _set("net", 1.0),
    "net is True": _set("net", True), "no decisions": _set("decisions", []), "another key": _set("deck", "x"),
    "another snapshot": _set("snapshot", STATION.id), "the parent's id on the trial": _set("snapshot", PRESSURE.id),
    "an arm of no name": _set("arm", "third"), "another seat": _set("seat", 3),
    "another seat in both arms": lambda rows: [rows[n].update(seat=3) for n in (1, 5)],
    "the arms at different streams": _set("stream_seed", 1, row=1),
    "a view that is not one": lambda rows: rows[5]["decisions"].__setitem__(0, ["{}", rows[5]["decisions"][0][1]]),
    "a view with a deck": lambda rows: rows[5]["decisions"][0].__setitem__(
        0, json.dumps({**json.loads(rows[5]["decisions"][0][0]), "deck": []})),
    "a reply that is not legal": lambda rows: rows[5]["decisions"][0].__setitem__(
        1, json.dumps({**json.loads(rows[5]["decisions"][0][1]), "action": "raise_to", "target": 1})),
    "not a list": lambda rows: rows.__setitem__(5, None),
}


@pytest.mark.parametrize("how", list(INCOMPLETE))
def test_records_that_are_not_whole_refuse_the_update(better, how):
    rows = copy.deepcopy(better)
    INCOMPLETE[how](rows)
    with pytest.raises(Refused, match="record_incomplete|not_reproduced"):
        update(PRESSURE, "open_bps", 5000, {"training": rows})


def test_a_decision_the_snapshot_would_not_have_made_refuses_the_update(better):
    rows = copy.deepcopy(better)
    asked, answer = rows[5]["decisions"][0]
    view, reply = json.loads(asked), json.loads(answer)
    other = "fold" if reply["action"] != "fold" else ("call" if view["legal"]["call"] else "check")
    rows[5]["decisions"][0][1] = json.dumps({**reply, "action": other, "target": None}, separators=(",", ":"))
    with pytest.raises(Refused, match="not_reproduced"):
        update(PRESSURE, "open_bps", 5000, {"training": rows})


@pytest.mark.parametrize("partitions", [{}, {"training": []}, {"evaluation": [1]}, None, {"training": "x"}])
def test_no_training_records_no_update(partitions):
    with pytest.raises(Refused, match="record_incomplete"):
        update(PRESSURE, "open_bps", 5000, partitions)


@pytest.mark.parametrize("name, value", [("open_bps", 5200), ("no_such", 1), ("open_bps", -1), ("open_bps", 5000.0)])
def test_a_trial_that_is_no_single_change_is_refused(better, name, value):
    with pytest.raises(Refused, match="bad_trial"):
        update(PRESSURE, name, value, {"training": better})
