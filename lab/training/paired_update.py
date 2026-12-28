"""CASH-03B: one update of the candidate from two arms that really played the same scenarios.

Issue #1, plan 8142605557. NOT RELEASED: fixed small fixtures, offline,
virtual cents, the stand-in table. Nothing here trains or measures.

`candidate_update.update` compares a parent and a trial on a schedule of
hands, from records it is handed. Here the records are not handed in: they
are taken from a `ScenarioRun` that played every scenario twice - arm
"parent" with the parent snapshot at the hero's seat, arm "trial" with the
one parameter changed, on the same deal and the same streams, each at a
table and in books of its own, each for a permit of its own.

`paired_update(run, expected, parent, name, value)`:

  1. the run's verified evidence under the caller's plan `expected`
     (`ScenarioRun.verified_evidence`): the entry's own record and book, the
     permits in order, the derived sources, each table as planned, each hand
     rebuilt on the engine alone, each settlement the planned accounts';
     and the plan itself, item for item, the one the run was made with -
     arm names too (review 8144437254: a run made with its arms named the
     other way round is not turned into a pairing by an `expected` that
     names them rightly);
  2. the plan is a pairing: every scenario has exactly the arms "parent" and
     "trial", in that order, with `parent` and `parent.changed(name, value)`
     at the hero's seat and nothing else different (`bad_pairing`);
  3. the schedule is one row a scenario - its label, its deal's derived
     name and seed, the hero's seat and stream;
  4. the checked rows are the rebuild's: the number and digest of the hero's
     decisions and the hero's net after rake, as the engine alone gives them;
  5. the records are the seat's own: the views it was shown and its answers,
     from the talk, and the net of the checked hand record;
  6. `update` judges them. No net is taken from the caller. Equal sums - an
     A/A of nets - keep the parent.

Returns (the Update, schedule, checked, records): what was judged goes with
the judgement.
"""

import json

from .candidate_update import Refused, update
from .cash_scenarios import ScenarioRun

ARMS = ("parent", "trial")


def paired_update(run, expected, parent, name, value):
    if type(run) is not ScenarioRun:
        raise Refused("bad_pairing")
    found = run.verified_evidence(expected)  # BadEvidence: no evidence, no update
    try:
        trial = parent.changed(name, value)
    except Exception:  # noqa: BLE001
        raise Refused("bad_trial") from None
    # Judged on the plan the run fixed when it was made - which the evidence has just held equal to `expected`,
    # item for item - and on the tables as they were really seated, permit by permit.
    planned, wanted = list(run.scenarios), {"parent": parent, "trial": trial}
    if list(run.permits) != list(range(1, len(planned) + 1)):
        raise Refused("bad_pairing")
    if len(planned) % 2 or len(planned) != len(found):
        raise Refused("bad_pairing")
    schedule, checked, records = [], [], []
    for at in range(0, len(planned), 2):
        pair = planned[at:at + 2]
        if [one.arm for one in pair] != list(ARMS) or pair[0].label != pair[1].label:
            raise Refused("bad_pairing")
        for one, flow in zip(pair, run.flows[at:at + 2], strict=True):
            if one.lineup[one.hero] != wanted[one.arm] or flow.built["lineup"][one.hero] != wanted[one.arm].id:
                raise Refused("bad_pairing")  # the arm did not seat the snapshot it is named for
        label, hero = pair[0].label, pair[0].hero
        for one, (mine, rebuilt, _), flow in zip(pair, found[at:at + 2], run.flows[at:at + 2], strict=True):
            deal, stream = mine["deal"], mine["streams"][hero]
            name_of = f"training/{deal.root}/{label}/deal/{deal.derived}/{deal.seed}"
            if one.arm == "parent":
                schedule.append({"schedule": label, "partition": "training", "deal": name_of, "seat": hero, "stream_seed": stream.seed})
            (hand,), (talk,) = flow.evidence
            (again,) = rebuilt
            said = [[asked, answer] for asked, answer in talk if json.loads(asked)["seat"] == hero]
            checked.append({"schedule": label, "arm": one.arm, "deal": name_of, "seat": hero, "stream_seed": stream.seed,
                            "decisions": again.decided[hero], "digest": again.decisions[hero], "net": again.net[hero]})
            records.append({"partition": "training", "schedule": label, "arm": one.arm, "snapshot": one.lineup[hero].id, "deal": name_of,
                            "seat": hero, "stream_seed": stream.seed, "decisions": said, "net": hand["report"]["net"][hero],
                            "checked": True})
    return update(parent, name, value, schedule, checked, {"training": records}), schedule, checked, records
