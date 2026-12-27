"""CASH-02C: the independent evaluation of a frozen candidate and its risk report, from checked run records alone.

Issue #1, comments 8132134110 and 8132733824; denominators by R03
(7865519363) and the ledger rules (7927358466); drawdown as ARENA defines it.
Nothing is played here: `report` reads records of runs and does arithmetic in
whole numbers and fractions. The numbers in the tests are made up.

Separation. `source(root, purpose, *path)` names a random source by an
encoding in which no two paths read alike; the four purposes - training,
screening, evaluation, sealed - never share one. `sources(root, purpose,
lineup, group, seat)` gives a run its deals, the tested seat's stream and the
five opponents' streams. A run record carries all seven, and `report` takes
only records of the evaluation partition that carry the evaluation ones: the
opponents of an evaluation run are instances of their own, with streams and
memories no other partition has, and memories reset for every run.

Manifest. What is to be scored is fixed before it is played:
    root, bb, buy_in, principal (a run's whole stake, at least a buy-in),
    planned_hands (a run), snapshots {arm: id},
    groups {lineup: [group, ...]} - all five lineups, each with a group
Every lineup, group, starting seat 0..5 and arm of it must be there once and
nothing else; a group left out of all three arms alike is still missing.

Lineups. Five independent tables of five frozen opponents each, of equal
weight whatever the number of groups in each: tight and weak, loose and
aggressive, calling too much, bluffing too much, and a strong baseline. Only
the tested seat changes between arms. The six runs of a group share their
deals, so a group is ONE sample, not six. Two arms that hold the same
snapshot have the same stream on the same deals: their records must be the
same, hand for hand, or nothing is scored.

A run record:
    partition "evaluation", lineup, group, start_seat, arm ("initial" |
    "incumbent" | "candidate"), snapshot, opponents (the lineup's five ids),
    deal_source, tested_stream, opponent_streams, memory_reset True, status,
    principal (the manifest's), hands, raises, raise_opportunities
`hands` is the checked record of each hand played, in order: [rebuy, net] -
what was brought to the table before the hand and the net change of the hand
after rake and fees; a pot given back whole is a hand of 0. The money is
followed hand by hand, on the table and off it (ledger rules 7927358466): a
seat with nothing on the table brings exactly one buy-in, and must have it;
a seat with anything on the table - 37 chips - plays on and brings nothing;
no hand loses more than is on the table. status:
    complete   every planned hand was played - also when the last one left
               nothing
    busted     another hand was due, the table was empty and what was left
               off it was less than a buy-in. The net is frozen there and
               the PLANNED hands stay the denominator.
    refused, truncated   no score at all, only the reason
A record that contradicts itself - busted with every planned hand played,
with chips still on the table or with a buy-in still off it, or a hand
played on money that was not there - gives no score either.

For each arm, each figure is the plain mean of the five lineups' figures:
    bb100_planned  net / bb / planned hands x 100
    bb100_played   the same over the hands played
    win_planned    hands won - net change above 0; a hand of 0 is not won -
                   over planned hands
    win_played     hands won over hands played
    completion, bust   share of runs
    raise_rate_lineups   raises over chances to raise
and across the lineups:
    drawdown_p95   each run's largest fall from the highest total it had
                   reached, principal included and settled hand by hand, as a
                   share of that highest total; runs weigh 1/(5 x runs of
                   their lineup); the value at which the running weight first
                   reaches 95%
    raises, raise_opportunities, raise_counts (by lineup), raise_rate_pooled
A zero denominator gives None, never 0. `versus` gives the candidate minus
the initial and minus the incumbent. Nothing here is calibrated: the report
says `calibrated: False`, `verdict: "insufficient_evidence"`, and gives what
was observed.
"""

import hashlib
import json
import re
from fractions import Fraction

from agents.seat_policy import PRESSURE, STATION, SeatAgent, snapshot

PURPOSES = ("training", "screening", "evaluation", "sealed")
ARMS = ("initial", "incumbent", "candidate")
SEATS = 6
RUN_KEYS = ("partition", "lineup", "group", "start_seat", "arm", "snapshot", "opponents", "deal_source", "tested_stream",
            "opponent_streams", "memory_reset", "status", "principal", "hands", "raises", "raise_opportunities")
MANIFEST_KEYS = ("root", "bb", "buy_in", "principal", "planned_hands", "snapshots", "groups")
_LIMIT = 10**15
_HEX = re.compile(r"[0-9a-f]{64}")


def _five(frozen):
    return (frozen,) * 5


# Frozen opponents, written here once. They are test roles with fixed numbers, not trained models.
LINEUPS = {
    "tight_weak": _five(snapshot("station", call_price_bps=1500, call_strength_bps=8000, raise_bps=9800)),
    "loose_aggressive": _five(snapshot("pressure", open_bps=3000, reraise_bps=7000, multiway_bps=200, versus_raiser_bps=1000,
                                       bluff_bps=1500, call_margin_bps=1000, raise_pot_bps=10000, short_stack_bb=15)),
    "calling_too_much": _five(snapshot("station", call_price_bps=6000, call_strength_bps=3000, raise_bps=9900)),
    "bluffing_too_much": _five(snapshot("pressure", open_bps=5200, reraise_bps=8200, multiway_bps=400, versus_raiser_bps=2000,
                                        bluff_bps=4000, call_margin_bps=500, raise_pot_bps=7500, short_stack_bb=12)),
    "strong_baseline": (PRESSURE, PRESSURE, PRESSURE, STATION, STATION),
}


def source(root: int, purpose: str, *path) -> int:
    """The seed of one random source. Sources of different purposes, or of different paths, are different sources."""
    if type(root) is not int or purpose not in PURPOSES or any(type(x) not in (int, str) for x in path):
        raise ValueError("bad_source")
    text = json.dumps([root, purpose, list(path)], ensure_ascii=True, separators=(",", ":"))  # a string is quoted, a number is not
    return int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "big")


def sources(root: int, purpose: str, lineup: str, group: int, seat: int) -> dict:
    """The random sources of one run: the group's deals, the tested seat's stream, the five opponents' streams."""
    return {"deal_source": source(root, purpose, lineup, group, "deal"),
            "tested_stream": source(root, purpose, lineup, group, "tested", seat),
            "opponent_streams": [source(root, purpose, lineup, group, "opponent", seat, n) for n in range(5)]}


def opponents(root: int, purpose: str, lineup: str, group: int, seat: int) -> list:
    """Five new opponents for one run: the lineup's frozen snapshots, each an instance of its own on its own stream.

    Nothing is kept or handed out twice. Every run of every partition, group and starting seat gets agents no
    other run has, so that what one of them has seen of a table cannot reach another - which is what a reset
    of memory means here: there is no memory to reset, because the agents are made anew.
    """
    streams = sources(root, purpose, lineup, group, seat)["opponent_streams"]
    return [SeatAgent(frozen, stream) for frozen, stream in zip(LINEUPS[lineup], streams, strict=True)]


def _whole(value, low=0, high=_LIMIT):
    return type(value) is int and low <= value <= high


def _manifest_error(manifest):
    if type(manifest) is not dict or set(manifest) != set(MANIFEST_KEYS):
        return "manifest_incomplete"
    snapshots, groups = manifest["snapshots"], manifest["groups"]
    if (type(manifest["root"]) is not int or not all(_whole(manifest[k], 1) for k in ("bb", "buy_in", "principal", "planned_hands"))
            or manifest["principal"] < manifest["buy_in"]  # a stake that cannot pay the first buy-in starts nothing
            or type(snapshots) is not dict or set(snapshots) != set(ARMS)
            or any(type(v) is not str or not _HEX.fullmatch(v) for v in snapshots.values())
            or type(groups) is not dict or set(groups) != set(LINEUPS)):
        return "manifest_incomplete"
    for numbers in groups.values():  # the types first: a list in a list is not a group
        if type(numbers) is not list or not numbers or not all(_whole(n) for n in numbers) or len(set(numbers)) != len(numbers):
            return "manifest_incomplete"
    return None


def nets_of(run):
    return [hand[1] for hand in run["hands"]]


def _run_error(run, manifest):
    if type(run) is not dict or set(run) != set(RUN_KEYS):
        return "record_incomplete"
    if run["partition"] != "evaluation":
        return "not_evaluation"
    lineup, hands = (run["lineup"] if type(run["lineup"]) is str else None), run["hands"]
    if (lineup not in LINEUPS or not _whole(run["group"]) or not _whole(run["start_seat"], 0, SEATS - 1)
            or type(run["arm"]) is not str or run["arm"] not in ARMS or run["memory_reset"] is not True
            or not _whole(run["raises"]) or not _whole(run["raise_opportunities"]) or run["raises"] > run["raise_opportunities"]
            or not _whole(run["principal"], 1) or type(hands) is not list
            or any(type(hand) is not list or len(hand) != 2 or not _whole(hand[0]) or not _whole(hand[1], -_LIMIT) for hand in hands)
            or type(run["status"]) is not str or run["status"] not in ("complete", "busted", "refused", "truncated")):
        return "record_incomplete"
    if run["group"] not in manifest["groups"][lineup]:
        return "not_in_manifest"
    if run["snapshot"] != manifest["snapshots"][run["arm"]] or run["opponents"] != [frozen.id for frozen in LINEUPS[lineup]]:
        return "not_frozen"
    if run["principal"] != manifest["principal"]:
        return "principal_not_fixed"  # the stake is fixed beforehand: another one makes another drawdown of the same hands
    wanted = sources(manifest["root"], "evaluation", lineup, run["group"], run["start_seat"])
    for key, value in wanted.items():  # whole numbers, each of them: a float of the same value is not a seed an agent takes
        given = run[key]
        if type(given) is not type(value) or given != value or (type(value) is list and any(type(x) is not int for x in given)):
            return "source_not_evaluation"
    if run["status"] in ("refused", "truncated"):
        return "run_" + run["status"]
    planned, buy_in = manifest["planned_hands"], manifest["buy_in"]
    table, off = 0, run["principal"]
    for rebuy, net in hands:  # hand by hand, on the table and off it
        if rebuy != (0 if table else buy_in) or rebuy > off or net < -(table + rebuy):
            return "record_contradictory"  # played on money that was not there, or topped up when it may not be
        table, off = table + rebuy + net, off - rebuy
    if run["status"] == "complete":
        return None if len(hands) == planned else "record_incomplete"
    # busted: another hand was due, nothing was on the table and no buy-in was off it. A last hand that leaves
    # nothing is a complete run; 37 chips on the table play on.
    return None if len(hands) < planned and table == 0 and off < buy_in else "record_contradictory"


def _ratio(top, bottom):
    return Fraction(top, bottom) if bottom else None


def _mean(values):
    return None if any(v is None for v in values) else sum(values, Fraction(0)) / len(values)


def _p95(weighted):
    """The value at which the running weight, in rising order of value, first reaches 95% of the whole."""
    whole = sum(w for _, w in weighted)
    running = Fraction(0)
    for value, weight in sorted(weighted):
        running += weight
        if running >= whole * Fraction(95, 100):
            return value
    return None


def drawdown(principal: int, hand_nets) -> Fraction:
    """The largest fall from the highest total reached so far, as a share of that total; the principal is the first total."""
    peak = total = principal
    worst = Fraction(0)
    for net in hand_nets:
        total += net
        peak = max(peak, total)
        worst = max(worst, Fraction(peak - total, peak))
    return worst


def _figures(by_lineup, manifest):
    """One arm's figures from {lineup: [runs]}."""
    bb, planned_each = manifest["bb"], manifest["planned_hands"]
    names = ("bb100_planned", "bb100_played", "win_planned", "win_played", "completion", "bust", "raise_rate_lineups")
    per, falls, counts = {name: [] for name in names}, [], {}
    for lineup, runs in by_lineup.items():
        net = sum(sum(nets_of(run)) for run in runs)
        planned, played = planned_each * len(runs), sum(len(run["hands"]) for run in runs)
        won = sum(x > 0 for run in runs for x in nets_of(run))
        raises, could = sum(run["raises"] for run in runs), sum(run["raise_opportunities"] for run in runs)
        per["bb100_planned"].append(_ratio(net * 100, bb * planned))
        per["bb100_played"].append(_ratio(net * 100, bb * played))
        per["win_planned"].append(_ratio(won, planned))
        per["win_played"].append(_ratio(won, played))
        per["completion"].append(_ratio(sum(run["status"] == "complete" for run in runs), len(runs)))
        per["bust"].append(_ratio(sum(run["status"] == "busted" for run in runs), len(runs)))
        per["raise_rate_lineups"].append(_ratio(raises, could))
        falls += [(drawdown(run["principal"], nets_of(run)), Fraction(1, len(LINEUPS) * len(runs))) for run in runs]
        counts[lineup] = (raises, could)
    raises, could = sum(pair[0] for pair in counts.values()), sum(pair[1] for pair in counts.values())
    return {**{name: _mean(values) for name, values in per.items()}, "drawdown_p95": _p95(falls), "raises": raises,
            "raise_opportunities": could, "raise_counts": counts, "raise_rate_pooled": _ratio(raises, could)}


COMPARED = ("bb100_planned", "bb100_played", "win_planned", "win_played", "completion", "bust", "drawdown_p95",
            "raise_rate_lineups", "raise_rate_pooled")


def report(manifest: dict, runs) -> dict:
    """The report of the evaluation the manifest fixed, or {"scored": False, "reason": code}."""

    def none(reason):
        return {"scored": False, "reason": reason, "calibrated": False, "verdict": "insufficient_evidence"}

    if code := _manifest_error(manifest):
        return none(code)
    if type(runs) is not list:
        return none("record_incomplete")
    table = {}
    for run in runs:  # every record before any figure
        if code := _run_error(run, manifest):
            return none(code)
        key = (run["arm"], run["lineup"], run["group"], run["start_seat"])
        if key in table:
            return none("record_incomplete")
        table[key] = run
    wanted = {(arm, lineup, group, seat) for arm in ARMS for lineup, groups in manifest["groups"].items() for group in groups
              for seat in range(SEATS)}
    if set(table) != wanted:
        return none("manifest_not_met")  # by the list fixed beforehand, not by what one arm happens to hold
    told = ("status", "principal", "hands", "raises", "raise_opportunities")
    for one in ARMS:
        for two in ARMS:
            same = one < two and manifest["snapshots"][one] == manifest["snapshots"][two]
            if same and any(table[one, *rest][k] != table[two, *rest][k] for arm, *rest in wanted if arm == one for k in told):
                return none("aa_mismatch")  # one snapshot, one stream, the same deals: one record
    figures = {arm: _figures({lineup: [table[arm, lineup, group, seat] for group in groups for seat in range(SEATS)]
                              for lineup, groups in manifest["groups"].items()}, manifest) for arm in ARMS}

    def minus(arm):
        return {name: None if None in (figures["candidate"][name], figures[arm][name])
                else figures["candidate"][name] - figures[arm][name] for name in COMPARED}

    return {"scored": True, "reason": None, "calibrated": False, "verdict": "insufficient_evidence",
            "samples": sum(len(groups) for groups in manifest["groups"].values()),  # six seats of one group are one sample
            "arms": figures, "versus": {"initial": minus("initial"), "incumbent": minus("incumbent")}}
