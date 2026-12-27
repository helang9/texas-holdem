"""CASH-02B: one update of the candidate on made-up paired training records. The nets are invented, not results.

Issue #1, comments 8132134110 and 8132733824.
"""

import copy
import json

import pytest

from agents.seat_policy import PRESSURE, STATION, SeatAgent, load_snapshot
from agents.seat_table import PolicyReferee
from training.candidate_update import (
    HANDS_LIMIT,
    NET_LIMIT,
    Refused,
    digest,
    load_update,
    update,
)

from .test_referee_record import RULES

TRIAL = PRESSURE.changed("open_bps", 5000)
SEEDS = (60, 61, 62, 63)
SEAT = 2
SCHEDULE = [{"schedule": f"hand-{seed}", "partition": "training", "deal": f"deal-{seed}", "seat": SEAT, "stream_seed": 7000 + seed}
            for seed in SEEDS]


def played(frozen, seat, deal_seed, stream):
    """What `seat` was shown and answered in one hand of the fixture against five fixed controls."""
    agents = [SeatAgent(STATION, 900 + n) for n in range(6)]
    agents[seat] = SeatAgent(frozen, stream)
    referee = PolicyReferee(agents)
    referee(deal_seed, [20000] * 6, 5, rules=RULES, deal_seed=deal_seed)
    return [[asked, answer] for asked, answer in referee.talk if json.loads(asked)["seat"] == seat]


def record(arm, deal_seed, net, partition="training"):
    frozen = PRESSURE if arm == "parent" else TRIAL
    return {"partition": partition, "schedule": f"hand-{deal_seed}", "arm": arm, "snapshot": frozen.id, "deal": f"deal-{deal_seed}",
            "seat": SEAT, "stream_seed": 7000 + deal_seed, "decisions": played(frozen, SEAT, deal_seed, 7000 + deal_seed),
            "net": net, "checked": True}


def training(parent_nets, trial_nets):
    return [record(arm, seed, net) for arm, nets in (("parent", parent_nets), ("trial", trial_nets))
            for seed, net in zip(SEEDS, nets, strict=True)]


def checked_of(rows):
    """The referee's side of the same hands, written from the rows before a test spoils them."""
    return [{"schedule": row["schedule"], "arm": row["arm"], "deal": row["deal"], "seat": row["seat"],
             "stream_seed": row["stream_seed"], "decisions": len(row["decisions"]), "digest": digest(row["decisions"]),
             "net": row["net"]} for row in rows]


def tried(rows, schedule=SCHEDULE, checked=None, **more):
    return update(PRESSURE, "open_bps", 5000, schedule, checked_of(rows) if checked is None else checked, {"training": rows, **more})


BASE = (-200, 300, -100, 0)


@pytest.fixture(scope="module")
def better():
    return training(BASE, (-200, 300, -100, 1))


def at(rows, arm, seed):
    return next(n for n, row in enumerate(rows) if (row["arm"], row["schedule"]) == (arm, f"hand-{seed}"))


def test_the_fixture_has_several_decisions_a_hand_for_both_arms(better):
    assert len(better) == 8 and all(row["decisions"] for row in better)
    assert len(better[at(better, "trial", 63)]["decisions"]) >= 4


def test_a_trial_that_is_strictly_better_is_kept_with_both_snapshots_the_parent_the_difference_and_the_grounds(better):
    found = tried(better)
    assert found.kept is True and (found.parent, found.parameter, found.before, found.tried) == (PRESSURE.id, "open_bps", 5200, 5000)
    assert (found.before_text, found.tried_text, found.after_text) == (PRESSURE.text(), TRIAL.text(), TRIAL.text())
    assert (found.schedules, found.parent_net, found.trial_net) == (4, 0, 1) and len(found.evidence) == 64
    assert found.after() == TRIAL and PRESSURE.get("open_bps") == 5200  # the frozen parent is as it was


@pytest.mark.parametrize("trial_nets, total", [(BASE, 0), ((-202, 300, -100, 1), -1), ((-900, 300, 400, 200), 0)],
                         ids=["equal", "worse", "equal by another road"])
def test_a_trial_that_is_equal_or_worse_is_dropped_and_the_parent_stays(trial_nets, total):
    found = tried(training(BASE, trial_nets))
    assert found.kept is False and found.after_text == PRESSURE.text() and found.after() == PRESSURE
    assert (found.parent_net, found.trial_net) == (0, total) and found.tried_text == TRIAL.text()  # what was tried is still on record


def test_the_written_update_reloads_to_itself_and_the_snapshot_after_decides_as_before(better):
    found = tried(better)
    again = load_update(found.text())
    assert again == found and again.text() == found.text()
    frozen = load_snapshot(again.after_text)
    for row in better:
        if row["arm"] == "trial":  # the same views, the same stream: the same answers, one for one
            agent = SeatAgent(frozen, row["stream_seed"])
            assert [agent.act(asked) for asked, _ in row["decisions"]] == [answer for _, answer in row["decisions"]]


CHANGED = {
    "kept turned": lambda raw: raw.update(kept=False), "the sum changed": lambda raw: raw.update(trial_net=0),
    "another value tried": lambda raw: raw.update(tried=5100), "the parent after all": lambda raw: raw.update(after_text=raw["before_text"]),
    "another parent": lambda raw: raw.update(parent="0" * 64), "no evidence": lambda raw: raw.pop("evidence"),
    "a key too many": lambda raw: raw.update(extra=1), "evidence of question marks": lambda raw: raw.update(evidence="?" * 64),
    "evidence in capitals": lambda raw: raw.update(evidence="A" * 64), "evidence too short": lambda raw: raw.update(evidence="a" * 63),
    "before is 5200.0": lambda raw: raw.update(before=5200.0), "tried is 5000.0": lambda raw: raw.update(tried=5000.0),
    "kept is 1": lambda raw: raw.update(kept=1), "no hands": lambda raw: raw.update(schedules=0),
    "hands is 4.0": lambda raw: raw.update(schedules=4.0), "too many hands": lambda raw: raw.update(schedules=HANDS_LIMIT + 1),
    "a sum past what the hands allow": lambda raw: raw.update(trial_net=4 * NET_LIMIT + 1),
    "a sum of 1.0": lambda raw: raw.update(trial_net=1.0), "a parameter that is a number": lambda raw: raw.update(parameter=7),
}


@pytest.mark.parametrize("how", list(CHANGED))
def test_a_text_that_is_not_what_an_update_writes_is_not_loaded(better, how):
    raw = json.loads(tried(better).text())
    CHANGED[how](raw)
    with pytest.raises(Refused, match="bad_update"):
        load_update(json.dumps(raw, sort_keys=True, separators=(",", ":")))
    with pytest.raises(Refused):
        load_update(tried(better).text() + " ")


@pytest.mark.parametrize("last_two", [(1, NET_LIMIT), (NET_LIMIT, NET_LIMIT), (-NET_LIMIT, -NET_LIMIT)],
                         ids=["one at the limit", "two at the limit", "two at the lower limit"])
def test_every_update_given_out_reloads_at_the_limits_too(last_two):
    rows = training(BASE, (-200, 300, *last_two))
    found = tried(rows)
    assert found.trial_net == 100 + sum(last_two) and load_update(found.text()) == found


@pytest.mark.parametrize("net", [NET_LIMIT + 1, -NET_LIMIT - 1, 10**15])
def test_a_net_past_the_limit_is_refused_when_written_as_it_would_be_when_read(net):
    rows = training(BASE, (-200, 300, -100, net))
    with pytest.raises(Refused, match="checked_incomplete|record_incomplete"):
        tried(rows)


def test_an_evaluation_record_among_the_training_records_refuses_the_update_before_anything_is_compared(better):
    for where in (0, 3, 7):
        rows = copy.deepcopy(better)
        rows[where]["partition"] = "evaluation"
        with pytest.raises(Refused, match="not_training"):
            tried(rows, checked=checked_of(better))
    rows = [*copy.deepcopy(better), {**record("trial", 63, 10**9, partition="evaluation"), "schedule": "hand-64"}]  # however good
    with pytest.raises(Refused, match="not_training"):
        tried(rows, checked=checked_of(better))
    schedule = copy.deepcopy(SCHEDULE)
    schedule[1]["partition"] = "evaluation"  # nor a hand scheduled for the evaluation
    with pytest.raises(Refused, match="not_training"):
        tried(better, schedule=schedule)


def test_replacing_the_evaluation_data_does_not_change_the_result(better):
    one = tried(better, evaluation=[record("trial", 63, -10**6, partition="evaluation")])
    two = tried(better, evaluation=[{"anything": 1}], sealed="x")
    assert one == two == tried(better) and one.text() == two.text()


# ------------------------------------------------------------------- review 8132733824


def test_a_decision_taken_out_of_a_hand_refuses_the_update(better):
    rows = copy.deepcopy(better)
    del rows[at(rows, "trial", 63)]["decisions"][3]  # the trial's fourth decision of hand 63
    with pytest.raises(Refused, match="checked_mismatch"):
        tried(rows, checked=checked_of(better))
    # Were the referee's row cut to match, a last decision that is missing could not be told from here:
    # the count of a hand's decisions is the referee's to give, which is why its rows are asked.


def test_the_decisions_of_two_hands_changed_round_refuse_the_update(better):
    rows = copy.deepcopy(better)
    one, two = at(rows, "trial", 61), at(rows, "trial", 62)
    rows[one]["decisions"], rows[two]["decisions"] = rows[two]["decisions"], rows[one]["decisions"]
    with pytest.raises(Refused, match="checked_mismatch"):
        tried(rows, checked=checked_of(better))
    with pytest.raises(Refused, match="not_reproduced|schedule_mismatch"):  # and with checked rows changed round as well:
        tried(rows)                                                         # the arms no longer hold the same cards


def test_a_hand_dropped_from_both_arms_does_not_turn_a_worse_trial_into_a_better_one():
    rows = training(BASE, (-202, 300, -100, 1))  # 0 against -1: dropped
    assert tried(rows).kept is False
    fewer = [row for row in rows if row["schedule"] != "hand-60"]  # 200 against 201 if it were let through
    with pytest.raises(Refused, match="checked_incomplete|record_incomplete"):
        tried(fewer)
    with pytest.raises(Refused, match="record_incomplete"):
        tried(fewer, checked=checked_of(rows))
    assert tried(fewer, schedule=SCHEDULE[1:]).kept is True  # only a schedule fixed without that hand compares the other three


def test_a_net_that_is_not_the_checked_net_refuses_the_update(better):
    rows = copy.deepcopy(better)
    rows[at(rows, "trial", 60)]["net"] = 10**6
    with pytest.raises(Refused, match="checked_mismatch"):
        tried(rows, checked=checked_of(better))


def _set(key, value, arm="trial", seed=61):
    return lambda rows: rows[at(rows, arm, seed)].update({key: value})


MISMATCHED = {
    "another deal": _set("deal", "deal-62"), "another seat": _set("seat", 3), "another stream": _set("stream_seed", 1),
    "the stream as 7061.0": _set("stream_seed", 7061.0), "a hand that is not scheduled": _set("schedule", "hand-99"),
    "the other arm's name": _set("arm", "parent"),
}


@pytest.mark.parametrize("how", list(MISMATCHED))
def test_a_record_that_is_not_its_scheduled_hand_refuses_the_update(better, how):
    rows = copy.deepcopy(better)
    MISMATCHED[how](rows)
    with pytest.raises(Refused, match="schedule_mismatch|record_incomplete|checked_mismatch"):
        tried(rows, checked=checked_of(better))


@pytest.mark.parametrize("change", [
    lambda s, c: s.pop(), lambda s, c: s.append(copy.deepcopy(s[0])), lambda s, c: s[0].pop("deal"),
    lambda s, c: s[0].update(deal=s[1]["deal"]), lambda s, c: s[0].update(seat=True), lambda s, c: s.clear(),
    lambda s, c: c.pop(), lambda s, c: c.append(copy.deepcopy(c[0])), lambda s, c: c[0].update(digest="?" * 64),
    lambda s, c: c[0].update(decisions=0), lambda s, c: c[0].pop("net"), lambda s, c: c[0].update(net=1.0),
    lambda s, c: c[0].update(arm="third"), lambda s, c: c[0].update(seat=3), lambda s, c: c[0].update(deal="deal-61"),
])
def test_a_schedule_or_checked_rows_that_are_not_whole_refuse_the_update(better, change):
    schedule, checked = copy.deepcopy(SCHEDULE), checked_of(better)
    change(schedule, checked)
    with pytest.raises(Refused, match="schedule_incomplete|checked_incomplete|schedule_mismatch|record_incomplete"):
        tried(better, schedule=schedule, checked=checked)
    with pytest.raises(Refused):
        update(PRESSURE, "open_bps", 5000, None, None, {"training": better})


def test_the_arms_may_see_different_things_after_their_first_decision():
    """Only the first view must be the same. The fixture's arms are free to part ways; a made-up arm that folds at once is too."""
    rows = training(BASE, BASE)
    assert tried(rows).kept is False
    first = {row["schedule"]: row["decisions"][0][0] for row in rows if row["arm"] == "parent"}
    assert all(row["decisions"][0][0] == first[row["schedule"]] for row in rows)


def _drop(key):
    return lambda rows: rows[5].pop(key)


def _at5(key, value):
    return lambda rows: rows[5].update({key: value})


INCOMPLETE = {
    "a schedule with one arm": lambda rows: rows.pop(1),
    "a schedule twice in one arm": lambda rows: rows.append(copy.deepcopy(rows[0])),
    **{f"no {key}": _drop(key) for key in ("net", "decisions", "checked", "stream_seed", "schedule", "deal")},
    "not checked": _at5("checked", False), "checked is 1": _at5("checked", 1), "net is 1.0": _at5("net", 1.0),
    "net is True": _at5("net", True), "no decisions": _at5("decisions", []), "another key": _at5("deck", "x"),
    "another snapshot": _at5("snapshot", STATION.id), "the parent's id on the trial": _at5("snapshot", PRESSURE.id),
    "an arm of no name": _at5("arm", "third"),
    "a view that is not one": lambda rows: rows[5]["decisions"].__setitem__(0, ["{}", rows[5]["decisions"][0][1]]),
    "a view with a deck": lambda rows: rows[5]["decisions"][0].__setitem__(
        0, json.dumps({**json.loads(rows[5]["decisions"][0][0]), "deck": []})),
    "a reply that is not legal": lambda rows: rows[5]["decisions"][0].__setitem__(
        1, json.dumps({**json.loads(rows[5]["decisions"][0][1]), "action": "raise_to", "target": 1})),
    "not a list": lambda rows: rows.__setitem__(5, None),
}


@pytest.mark.parametrize("how", list(INCOMPLETE))
@pytest.mark.parametrize("referee", ["as it was", "spoiled alike"])
def test_records_that_are_not_whole_refuse_the_update(better, how, referee):
    rows = copy.deepcopy(better)
    INCOMPLETE[how](rows)
    try:
        checked = checked_of(better) if referee == "as it was" else checked_of(rows)
    except (KeyError, TypeError):
        checked = checked_of(better)
    with pytest.raises(Refused):
        tried(rows, checked=checked)


def test_a_decision_the_snapshot_would_not_have_made_refuses_the_update_even_when_the_referee_saw_it(better):
    rows = copy.deepcopy(better)
    asked, answer = rows[5]["decisions"][0]
    view, reply = json.loads(asked), json.loads(answer)
    other = "fold" if reply["action"] != "fold" else ("call" if view["legal"]["call"] else "check")
    rows[5]["decisions"][0][1] = json.dumps({**reply, "action": other, "target": None}, separators=(",", ":"))
    with pytest.raises(Refused, match="not_reproduced"):
        tried(rows)


@pytest.mark.parametrize("partitions", [{}, {"training": []}, {"evaluation": [1]}, None, {"training": "x"}])
def test_no_training_records_no_update(better, partitions):
    with pytest.raises(Refused, match="record_incomplete"):
        update(PRESSURE, "open_bps", 5000, SCHEDULE, checked_of(better), partitions)


@pytest.mark.parametrize("name, value", [("open_bps", 5200), ("no_such", 1), ("open_bps", -1), ("open_bps", 5000.0)])
def test_a_trial_that_is_no_single_change_is_refused(better, name, value):
    with pytest.raises(Refused, match="bad_trial"):
        update(PRESSURE, name, value, SCHEDULE, checked_of(better), {"training": better})


# ------------------------------------------------------------------- review 8132980594


@pytest.mark.parametrize("key, value", [("seat", 2.0), ("stream_seed", 7061.0), ("seat", True), ("deal", 61), ("stream_seed", "7061")])
def test_a_checked_row_of_another_type_refuses_the_update_as_a_training_row_of_that_type_does(better, key, value):
    checked = checked_of(better)
    row = next(row for row in checked if (row["arm"], row["schedule"]) == ("trial", "hand-61"))
    row[key] = value
    with pytest.raises(Refused, match="checked_incomplete|schedule_mismatch"):
        tried(better, checked=checked)


def zero_stream():
    """The fixture again with stream 0 at seat 2 for hand 61: a lawful seed that False would pass for."""
    schedule = copy.deepcopy(SCHEDULE)
    schedule[1]["stream_seed"] = 0
    rows = []
    for arm, nets in (("parent", BASE), ("trial", (-200, 300, -100, 1))):
        for seed, net in zip(SEEDS, nets, strict=True):
            row = record(arm, seed, net)
            if seed == 61:
                frozen = PRESSURE if arm == "parent" else TRIAL
                row.update(stream_seed=0, decisions=played(frozen, SEAT, 61, 0))
            rows.append(row)
    return schedule, rows


def test_a_stream_of_zero_is_a_stream_and_false_is_not():
    schedule, rows = zero_stream()
    assert tried(rows, schedule=schedule).kept is True  # the whole number 0
    for where in ("checked", "schedule", "record"):
        schedule, rows = zero_stream()
        checked = checked_of(rows)
        target = {"checked": next(r for r in checked if (r["arm"], r["schedule"]) == ("trial", "hand-61")), "schedule": schedule[1],
                  "record": rows[at(rows, "trial", 61)]}[where]
        target["stream_seed"] = False
        with pytest.raises(Refused):
            tried(rows, schedule=schedule, checked=checked)
