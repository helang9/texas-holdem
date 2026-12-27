"""CASH-02C: the independent evaluation of a frozen candidate and its risk report, from run records alone.

Issue #1, comment 8132134110; denominators by R03 (7865519363) and the ledger
rules (7927358466). Nothing is played here: `report` reads records of runs
and does arithmetic in whole numbers and fractions. The numbers in the tests
are made up.

Separation. `source(root, purpose, *path)` names a random source; the four
purposes - training, screening, evaluation, sealed - never share one. A run
record carries the source of its group's deals, and `report` takes only
records of the evaluation partition whose source is the evaluation one for
that lineup and group.

Lineups. Five independent tables of five frozen opponents each, of equal
weight whatever the number of groups in each: tight and weak, loose and
aggressive, calling too much, bluffing too much, and a strong baseline. Only
the tested seat changes between arms. In a group the tested policy starts
once from each of the six seats, memories reset; the six runs share their
deals, so a group is ONE sample, not six.

A run record:
    partition "evaluation", lineup, group, start_seat 0..5, arm
    ("initial" | "incumbent" | "candidate"), snapshot (the arm's id),
    opponents (the lineup's five ids), deal_source, memory_reset True,
    bb, planned_hands, played_hands, status, net, drawdown, raises,
    raise_opportunities
status: "complete" (all planned hands), "busted" (the balance ran out
legally: the net is frozen there and the PLANNED hands stay the denominator),
"refused" or "truncated". One refused or truncated run, one missing arm or
seat, or a lineup with no group: no score at all, only the reason.

For each arm, each figure is the plain mean of the five lineups' figures:
    bb100_planned  net / bb / planned hands x 100
    bb100_played   the same over the hands played
    win_planned    share of planned hands that lie in groups of positive net
    win_played     the same over hands played
    completion, bust   share of runs
    drawdown_p95   over runs, each weighing 1/(5 x runs of its lineup): the
                   value at which the running weight first reaches 95%, in bb
    raises, raise_opportunities, raise_rate
A zero denominator gives None, never 0. `versus` gives the candidate minus
the initial and minus the incumbent. Nothing here is calibrated: the report
says `calibrated: False`, `verdict: "insufficient_evidence"`, and gives what
was observed.
"""

import hashlib
from fractions import Fraction

from agents.seat_policy import PRESSURE, STATION, snapshot

PURPOSES = ("training", "screening", "evaluation", "sealed")
ARMS = ("initial", "incumbent", "candidate")
SEATS = 6
RUN_KEYS = ("partition", "lineup", "group", "start_seat", "arm", "snapshot", "opponents", "deal_source", "memory_reset", "bb",
            "planned_hands", "played_hands", "status", "net", "drawdown", "raises", "raise_opportunities")
_LIMIT = 10**15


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
    text = "\x1f".join([str(root), purpose, *(f"{type(x).__name__}:{x}" for x in path)])
    return int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "big")


def _whole(value, low=0):
    return type(value) is int and low <= value <= _LIMIT


def _run_error(run, root, snapshots):
    if type(run) is not dict or set(run) != set(RUN_KEYS):
        return "record_incomplete"
    if run["partition"] != "evaluation":
        return "not_evaluation"
    lineup = run["lineup"] if type(run["lineup"]) is str else None
    if (lineup not in LINEUPS or not _whole(run["group"]) or not _whole(run["start_seat"]) or run["start_seat"] >= SEATS
            or type(run["arm"]) is not str or run["arm"] not in ARMS or run["memory_reset"] is not True
            or not all(_whole(run[k]) for k in ("planned_hands", "played_hands", "drawdown", "raises", "raise_opportunities"))
            or not _whole(run["bb"], 1) or not _whole(run["net"], -_LIMIT) or run["planned_hands"] < 1
            or run["raises"] > run["raise_opportunities"] or run["status"] not in ("complete", "busted", "refused", "truncated")):
        return "record_incomplete"
    if run["snapshot"] != snapshots[run["arm"]] or run["opponents"] != [frozen.id for frozen in LINEUPS[lineup]]:
        return "not_frozen"
    if run["deal_source"] != source(root, "evaluation", lineup, run["group"]):
        return "source_not_evaluation"
    if run["status"] in ("refused", "truncated"):
        return "run_" + run["status"]
    played, planned = run["played_hands"], run["planned_hands"]
    if played > planned or (run["status"] == "complete" and played != planned) or (run["status"] == "busted" and not 0 < played):
        return "record_incomplete"
    return None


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


def _figures(by_lineup):
    """One arm's figures from {lineup: {group: [six runs]}}."""
    per, drawdowns, raises, could = {k: [] for k in ("bb100_planned", "bb100_played", "win_planned", "win_played", "completion",
                                                       "bust")}, [], 0, 0
    for groups in by_lineup.values():
        runs = [run for group in groups.values() for run in group]
        bb = runs[0]["bb"]
        net, planned, played = (sum(run[k] for run in runs) for k in ("net", "planned_hands", "played_hands"))
        won = [group for group in groups.values() if sum(run["net"] for run in group) > 0]
        per["bb100_planned"].append(_ratio(net * 100, bb * planned))
        per["bb100_played"].append(_ratio(net * 100, bb * played))
        per["win_planned"].append(_ratio(sum(run["planned_hands"] for group in won for run in group), planned))
        per["win_played"].append(_ratio(sum(run["played_hands"] for group in won for run in group), played))
        per["completion"].append(_ratio(sum(run["status"] == "complete" for run in runs), len(runs)))
        per["bust"].append(_ratio(sum(run["status"] == "busted" for run in runs), len(runs)))
        drawdowns += [(Fraction(run["drawdown"], bb), Fraction(1, len(LINEUPS) * len(runs))) for run in runs]
        raises += sum(run["raises"] for run in runs)
        could += sum(run["raise_opportunities"] for run in runs)
    return {**{name: _mean(values) for name, values in per.items()}, "drawdown_p95": _p95(drawdowns), "raises": raises,
            "raise_opportunities": could, "raise_rate": _ratio(raises, could)}


def report(root: int, snapshots: dict, runs) -> dict:
    """The report of an evaluation, or {"scored": False, "reason": code}. `snapshots` maps each arm to its frozen id."""

    def none(reason):
        return {"scored": False, "reason": reason, "calibrated": False, "verdict": "insufficient_evidence"}

    if (type(snapshots) is not dict or set(snapshots) != set(ARMS) or any(type(v) is not str for v in snapshots.values())
            or type(runs) is not list or type(root) is not int):
        return none("record_incomplete")
    table = {arm: {lineup: {} for lineup in LINEUPS} for arm in ARMS}
    for run in runs:  # every record before any figure
        if code := _run_error(run, root, snapshots):
            return none(code)
        group = table[run["arm"]][run["lineup"]].setdefault(run["group"], {})
        if run["start_seat"] in group:
            return none("record_incomplete")
        group[run["start_seat"]] = run
    first = table[ARMS[0]]
    for arm in ARMS:
        for lineup, groups in table[arm].items():
            if not groups or set(groups) != set(first[lineup]):
                return none("record_incomplete")
            for number, group in groups.items():
                if set(group) != set(range(SEATS)) or len({run["bb"] for run in group.values()}) != 1:
                    return none("record_incomplete")
                if any(group[seat][k] != first[lineup][number][seat][k] for seat in group for k in ("planned_hands", "bb")):
                    return none("record_incomplete")  # the same schedule for every arm
            if len({run["bb"] for group in groups.values() for run in group.values()}) != 1:
                return none("record_incomplete")
    figures = {arm: _figures({lineup: {n: list(group.values()) for n, group in groups.items()}
                              for lineup, groups in table[arm].items()}) for arm in ARMS}
    compared = ("bb100_planned", "bb100_played", "win_planned", "win_played", "completion", "bust", "drawdown_p95", "raise_rate")

    def minus(arm):
        return {name: None if None in (figures["candidate"][name], figures[arm][name])
                else figures["candidate"][name] - figures[arm][name] for name in compared}

    return {"scored": True, "reason": None, "calibrated": False, "verdict": "insufficient_evidence",
            "samples": sum(len(groups) for groups in first.values()),  # groups: six seats of one group are one sample
            "arms": figures, "versus": {"initial": minus("initial"), "incumbent": minus("incumbent")}}
