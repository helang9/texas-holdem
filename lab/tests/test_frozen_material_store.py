"""CASH-10D: the joint version as it is fixed, and both entries on it, on one copy - files, figures, groups and gaps.

Issue #1, plan 8214497449 (10D). To be run by itself on the joint copy, with what it found shown:

    python -B -m pytest -q -s -p no:cacheprovider tests/test_frozen_material_store.py

Every run here is held to the real manifest: each entry reads the 64 files it needs from this very copy, by the commits
the manifest has them from. Run by itself, it is also held to what this process loaded, load by load from before the
first of it was there (as `test_fresh_load`); among other tests that is proven by nothing, and the one test of it is
skipped. The machine, the records, the books and the clock are made up: nothing here is the project's, no process is
started and nothing is timed. What each single fault comes to is in the files this one takes its machine from
(`test_joint_linux_store`, `test_joint_entries_store`, `test_retired_store`); here it is shown once, whole, with what
became of the groups.
"""

import hashlib
import importlib
import importlib.metadata
import importlib.util
import json
import os
import platform
import shutil
import sqlite3
import sys
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import pytest

LAB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WATCHER, MATERIAL = "training/version_manifest.py", "training/run_material.py"
HELPERS = ("test_joint_linux_store", "test_table_handover_store", "test_trial_chain_store", "test_cash_trial", "test_t0_timing",
           "test_t0_timing_store", "test_joint_entries_store", "test_retired_store", "test_wired_entries_store")


def by_path(name, path):
    """A module loaded by its path under a name outside the packages: no watch takes it for one of the version's."""
    spec = importlib.util.spec_from_file_location(name, os.path.join(LAB, *path.split("/")))
    found = importlib.util.module_from_spec(spec)
    sys.modules[name] = found
    spec.loader.exec_module(found)
    return found


def digest_of(path):
    with open(os.path.join(LAB, *path.split("/")), "rb") as file:
        return hashlib.sha256(file.read()).hexdigest()


def versions():
    return {"python": platform.python_version(), "sqlite": sqlite3.sqlite_version, "pokerkit": importlib.metadata.version("pokerkit")}


@pytest.fixture(scope="module")
def frozen():
    """The version, what was loaded of it, and the helpers the runs are made with."""
    vm = by_path("the_watcher", WATCHER)
    if not all(os.path.exists(os.path.join(LAB, *path.split("/"))) for path, _, _ in vm.MANIFEST):
        pytest.skip("this branch alone is not the joint copy")
    fresh = not any(name.partition(".")[0] in vm.PACKAGES for name in list(sys.modules))
    record = vm.watch(LAB) if fresh else None
    for path in dict.fromkeys(vm.NEEDED[0] + vm.NEEDED[1]):  # all of it now: what comes in after the judgment is a change to it
        importlib.import_module(path[:-3].replace("/", ".").removesuffix(".__init__"))
    with open(os.path.join(LAB, "training", "version_manifest.sha256"), encoding="ascii") as file:
        apart = (tuple(reversed(file.read().split())),)
    at = SimpleNamespace(vm=vm, record=record, apart=apart, **{name[5:]: importlib.import_module("tests." + name) for name in HELPERS})
    at.material = by_path("the_material", MATERIAL)
    at.evidence = importlib.import_module("training.copy_evidence")
    asked = None
    if fresh:
        asked = vm.standing(record, vm.MANIFEST, versions, vm.VERSIONS, vm.ENTRIES, apart=apart, simulated=True)
    at.source = at.evidence.Source(vm.expected(simulated=True), at.evidence.Copy(LAB, simulated=True), at.joint_linux_store.SEEN, asked)
    at.version, at.beside = vm.ASKED, tuple(dict.fromkeys(commit for _, commit, _ in vm.MANIFEST if commit != vm.ASKED))
    yield at
    if fresh:
        vm.unwatch(record)


@pytest.fixture(autouse=True)
def _as_fixed(frozen, monkeypatch):
    """The fixtures' runs named by the version that is fixed, and their groups made under the project's own."""
    for helper in (frozen.table_handover_store, frozen.trial_chain_store, frozen.cash_trial):
        monkeypatch.setattr(helper, "SHA", frozen.version)
    for helper in (frozen.table_handover_store, frozen.trial_chain_store):
        monkeypatch.setattr(helper, "GROUP_ROOT", frozen.joint_linux_store.ROOT)


def judged(frozen):
    vm = frozen.vm
    return vm.judged(frozen.record, vm.MANIFEST, sys.modules, versions(), vm.VERSIONS, vm.ENTRIES, apart=frozen.apart, simulated=True)


# --------------------------------------------------------------------------------- the two entries, held to the version


def timing(frozen, tmp_path, host, journal="WAL", chunk=2, runs=("speed-a", "speed-b"), source=None, listed=None, **more):
    """`test_table_handover_store.ran` on the fixed version: (what it gave, the trials' rows, the arms' files, the book)."""
    feeds = tuple(frozen.t0_timing_store.plan_of(arm) for arm in "ab")
    lines = frozen.t0_timing.lines(runs, feeds, version=frozen.version, depends_on=frozen.beside, **(listed or {}))
    found, trials, files, path, _ = frozen.table_handover_store.ran(tmp_path, journal, chunk, host=host, runs=runs, evidence=source or frozen.source,
                                                                    depends_on=frozen.beside, listed=lines, **more)
    return found, trials, files, path


def made_trial(frozen, tmp_path, host, journal="WAL", principal=40_000, runs=("run-t", "run-e")):
    made = frozen.trial_chain_store.Stored(tmp_path, journal, given={"principal": principal})
    made.plan, made.evaluation_plan = (replace(plan, depends_on=frozen.beside) for plan in (made.plan, made.evaluation_plan))
    if runs[0] != "run-t":
        made.renamed(*runs)
    return made.handed(host, runs)


def trial(frozen, tmp_path, host, chunk=(4, 7), history=None, source=None, **more):
    """(what it gave, the trials' rows, the tables' books, the trial as it was made)."""
    history = frozen.joint_linux_store.used() if history is None else history
    made = made_trial(frozen, tmp_path, host, **more)
    try:
        given = {name: {**made.measures(count), "history": history} for name, count in zip(("measures", "evaluating"), chunk, strict=True)}
        found, trials = made.run(chunk=chunk, evidence=source or frozen.source, **given)
        return found, trials, made.booked(), made
    finally:
        made.close()


def groups(frozen, path, *hosts):
    """What became of the groups: made and gone, in order; those that stand; and of each line in the book its exit and use."""
    short = lambda one: one.rpartition("/")[2]
    sims = list(dict.fromkeys(host.sim for host in hosts))
    log = lambda what: [short(entry[1]) for sim in sims for entry in sim.log if entry[0] == what]
    return {"made": log("mkdir"), "gone": log("rmdir"), "stand": sorted(short(one) for sim in sims for one in sim.used),
            "booked": [(run, number, said["exit"], said["cpu_us"]) for run, number, _, said in frozen.retired_store.lines(path)]}


def shown(title, **figures):
    print(f"\n{title}")
    for name, value in figures.items():
        print(f"    {name:22} {value}")


# ------------------------------------------------------------------------------------------------ (1) the files


def test_every_file_of_the_copy_is_the_manifest_s(frozen):
    vm = frozen.vm
    differ = [path for path, _, digest in vm.MANIFEST if digest_of(path) != digest]
    there = [os.path.relpath(os.path.join(folder, name), LAB).replace(os.sep, "/") for folder, _, names in os.walk(LAB) for name in names]
    beside = sorted(path for path in there if vm._ours(path) and path not in {one[0] for one in vm.MANIFEST})
    of = {name: sum(1 for one in vm.MANIFEST if one[1] == getattr(vm, name)) for name in ("MAIN", "WIRE", "BOOKING", "RESUME", "LEDGER", "ASKED")}
    shown("the files", listed=len(vm.MANIFEST), differ=differ, needed=[len(one) for one in vm.NEEDED], of_each_commit=of, not_listed=beside,
          manifest=digest_of(WATCHER))
    assert differ == [] and beside == [MATERIAL, WATCHER] and frozen.apart == ((WATCHER, digest_of(WATCHER)),)
    assert [len(one) for one in vm.NEEDED] == [64, 64] and all(set(one) <= {path for path, _, _ in vm.MANIFEST} for one in vm.NEEDED)
    assert sum(of.values()) == len(vm.MANIFEST) == 70 and of["RESUME"] == 0  # (its rule gives nothing any more: all it had comes from others)
    assert vm.ATTESTED == () == frozen.evidence.VERIFIED


def test_what_this_process_loaded_is_the_manifest_s(frozen):
    if frozen.record is None:
        pytest.skip("something of the project's was loaded before: to be run by itself")
    found = judged(frozen)
    shown("what was loaded", modules=len(found.loaded), versions=versions(), clear=found.clear, project=found.project)
    assert (found.clear, found.project, found.amiss) == (True, False, ()) and frozen.source.loaded() is None


# ------------------------------------------------------------------------------------------- (2) the timing's two arms


def hand_by_hand(files):
    """{(hand, seat): the net of it} of each arm, from its ledger: what a seat had off and on the table after each hand,
    against what it had after the one before."""
    arms = []
    for arm, (_, ledger) in zip("ab", files, strict=True):
        db = sqlite3.connect(f"file:{ledger}?mode=ro", uri=True)
        try:
            rows = db.execute("SELECT trajectory_id, unit_index, bank_after_cents + table_after_cents FROM events WHERE type = 'HAND_RESULT'"
                              " ORDER BY trajectory_id, seq").fetchall()
        finally:
            db.close()
        held = {(int(name.rpartition("-")[2]), hand): total for name, hand, total in rows if name.startswith(f"T0-{arm}-")}
        arms.append({(hand, seat): total - held.get((seat, hand - 1), 500_000) for (seat, hand), total in held.items()})
        assert len(rows) == len(held)
    return arms


@pytest.mark.parametrize("chunk, journal", [(1, "DELETE"), (2, "WAL"), (1, "WAL"), (2, "DELETE")])
def test_the_two_arms_differ_by_nothing_in_any_hand_of_any_seat(frozen, tmp_path, chunk, journal):
    joint = frozen.joint_linux_store
    host = joint.OnLinux(cost=joint.S // 4, piece=4096)
    found, trials, files, path = timing(frozen, tmp_path, host, journal, chunk)
    a, b = hand_by_hand(files)
    seats = lambda arm: [[arm[hand, seat] for seat in range(6)] for hand in (1, 2)]
    came = groups(frozen, path, host)
    shown(f"the timing, chunk {chunk}, {journal}", valid=found.valid, arm_a=seats(a), arm_b=seats(b),
          difference=[[b[hand, seat] - a[hand, seat] for seat in range(6)] for hand in (1, 2)], nets=found.nets[0], sum=sum(found.nets[0]),
          cost_ms=found.cost_ms, written=joint.written(files), permits=[joint.permits(host, run) for run in ("speed-a", "speed-b")], **came)
    assert (found.valid, found.reason, found.made_up, found.difference) == (True, None, True, (0,) * 6)
    assert a == b and len(a) == 12 and joint.amiss(files) == []
    assert tuple(map(sum, zip(*seats(a), strict=True))) == found.nets[0] == joint.NET and sum(joint.NET) == 2 * 79_400 - 4 * 40_000 == -1200
    assert found.cost_ms == (500, 500) and [row[5:7] for row in trials] == [(2, 500)] * 2 and joint.written(files) == [(2, 26)] * 2
    names = [f"speed-{arm}-{number}" for arm in "ab" for number in range(1, 2 // chunk + 1)]
    assert came == {"made": names, "gone": names, "stand": [],
                    "booked": [(f"speed-{arm}", number, "waited", chunk * 250_000) for arm in "ab" for number in range(1, 2 // chunk + 1)]}


# ------------------------------------------------------------------------------------------------ (2) the first trial


@pytest.mark.parametrize("principal, chunk, evaluated, left", [(39_999, (4, 7), 171, 1_858_250), (40_000, (4, 180), 180, 1_858_160)])
def test_the_first_trial_whole_from_the_snapshot_before_to_the_five_line_ups(frozen, tmp_path, monkeypatch, principal, chunk, evaluated, left):
    joint, entry = frozen.joint_linux_store, importlib.import_module("training.cash_trial")
    lineups, seat_policy = importlib.import_module("training.evaluation_report").LINEUPS, importlib.import_module("agents.seat_policy")
    host, kept, real = joint.OnLinux(piece=4096), {}, entry.paired_update

    def updating(run, *given):
        """Between the two: the training is played, and of the evaluation nothing."""
        for end, other in kept["made"].evaluations.items():
            for flow, one in zip(other.flows, other.tables, strict=True):
                assert entry._seated(flow) == entry._unplayed(one), end  # its own snapshot, its stream unread, nothing remembered
        kept["agents"] = [agent for flow in run.flows for agent in flow._deal.agents]
        return real(run, *given)

    handed = frozen.trial_chain_store.Stored.handed
    monkeypatch.setattr(frozen.trial_chain_store.Stored, "handed", lambda made, *given: kept.setdefault("made", handed(made, *given)))
    monkeypatch.setattr(entry, "paired_update", updating)
    found, trials, _booked, made = trial(frozen, tmp_path, host, chunk, principal=principal)
    history = joint.used()
    before, tried = seat_policy.PRESSURE, seat_policy.PRESSURE.changed("open_bps", 5000)
    load = importlib.import_module("training.candidate_update")
    update = load.load_update(found.update_text)
    tables, scenarios = made.evaluation.tables, made.scenarios
    came = groups(frozen, made.path, host)
    # what each partition is dealt from, and by whom
    training = {"seeds": set(made.train_seeds), "streams": {stream.seed for one in scenarios
                                                            for stream in importlib.import_module("training.cash_scenarios").scenario_sources(11, one)["streams"]},
                "opponents": {seat.id for one in scenarios for number, seat in enumerate(one.lineup) if number != one.hero}}
    evaluation = {"seeds": {seed for one in tables for seed in one["seeds"]}, "streams": {stream for one in tables for stream in one["streams"]},
                  "opponents": {seat.id for one in tables for number, seat in enumerate(one["lineup"]) if number != one["hero"]}}
    agents = [agent for flow in made.evaluation.flows for agent in flow._deal.agents]
    shared = {name: len(training[name] & evaluation[name]) for name in training}
    permits = [joint.permits(host, run) for run in ("run-t", "run-e")]
    report = found.report
    shown(f"the first trial, {principal}", valid=found.valid, before=before.id,
          tried=tried.id, frozen=found.candidate, kept=found.kept, nets=(update.parent_net, update.trial_net), permits=[sum(one) for one in permits],
          calls=[len(one) for one in permits], left_ms=joint.cash_left(made, history)[1], line_ups=sorted({one["key"][0] for one in tables}), tables=len(tables),
          partitions={name: (len(training[name]), len(evaluation[name])) for name in training}, shared=shared, samples=report["samples"],
          verdict=report["verdict"], bb100_planned={arm: str(one["bb100_planned"]) for arm, one in report["arms"].items()},
          completion={arm: str(one["completion"]) for arm, one in report["arms"].items()},
          versus={arm: str(one["bb100_planned"]) for arm, one in report["versus"].items()},
          groups={"made": len(came["made"]), "gone": len(came["gone"]), "stand": came["stand"], "booked": len(came["booked"])}, taken=found.taken)
    assert (found.valid, found.reason, found.made_up) == (True, None, True) and [row[5] for row in trials] == [4, evaluated]
    assert [sum(one) for one in permits] == [4, evaluated] and joint.cash_left(made, history) == (True, left)
    assert left == 43_200_000 - 41_340_000 - 10 * (4 + evaluated)
    # the snapshot before the update, the one it tries, and the one that is frozen and evaluated
    assert load.load_snapshot(update.before_text) == before and before.id != tried.id == found.candidate == update.after().id and found.kept is True and (update.parent_net, update.trial_net) == (3160, 14613)
    assert made.manifest["snapshots"] == {"initial": before.id, "incumbent": before.id, "candidate": found.candidate}
    assert {(one["key"][3], one["lineup"][one["hero"]].id) for one in tables} == set(made.manifest["snapshots"].items())
    # five line-ups, each at all six seats by all three arms, by opponents of its own - and nothing of the training's
    assert [one["key"] for one in tables] == [(name, 0, seat, arm) for name in lineups for seat in range(6) for arm in ("initial", "incumbent", "candidate")] \
        and len(lineups) == 5 and len(tables) == 90
    assert all([seat for number, seat in enumerate(one["lineup"]) if number != one["hero"]] == list(lineups[one["key"][0]]) for one in tables)
    assert shared == {"seeds": 0, "streams": 0, "opponents": 0} and all(training.values()) and all(evaluation.values())
    assert len({id(agent) for agent in [*kept["agents"], *agents]}) == 94 * 6  # nobody sits at two tables: nothing is remembered from one to another
    assert (report["scored"], report["calibrated"], report["verdict"], report["samples"]) == (True, False, "insufficient_evidence", 5)
    bust = principal == 39_999
    assert {one["bb100_planned"] for one in report["arms"].values()} == {Fraction(10382, 15) if bust else Fraction(27427, 40)}
    calls = [("run-t", 1), *(("run-e", number) for number in range(1, 27 if bust else 2))]
    names = [f"{run}-{number}" for run, number in calls]
    assert (came["made"], came["gone"], came["stand"]) == (names, names, []) and [one[:3] for one in came["booked"]] == [(*one, "waited") for one in calls]
    assert sum(one[3] for one in came["booked"]) == 10_000 * (4 + evaluated) and found.taken == (1, len(calls) - 1) and host.failures == []


# ----------------------------------------------------------------------- (3) what stops a run, and what becomes of the groups


@pytest.mark.parametrize("cause", ["frozen", "nothing"])
@pytest.mark.parametrize("part", ["speed-b", "run-e"])
def test_the_other_side_frozen_after_a_short_write(frozen, tmp_path, monkeypatch, part, cause):
    """The second yes is counted and one byte of it out, as the other side's exit cannot be read for once: on a machine
    each. Beside it the same with nothing amiss - of the evaluation, with its first receipt lost."""
    joint, of_timing = frozen.joint_linux_store, part == "speed-b"
    names = ("speed-a", "speed-b") if of_timing else ("run-t", "run-e")
    joint.Two.handed_out(monkeypatch, frozen.table_handover_store if of_timing else frozen.trial_chain_store)
    host = joint.Two(*names, joint.Waited, cost=joint.S // 4, piece=4096) if of_timing else joint.Two(*names, piece=4096)
    theirs, mine, hooks = host.of[names[0]], host.of[part], []
    if not of_timing:
        mine.sim.crash = lambda proc: proc.group.endswith("/run-e-1")
    real, out, by_then = mine.sim.write, [], []

    def write(fd, data):
        """What really goes out on the second yes's own channel, from that yes on: how much of it, each time."""
        taken = real(fd, data)
        if at.answering == 1 or (out and out[0][0] == fd):
            out.append((fd, taken))
        return taken

    def act():
        by_then.append([taken for _, taken in out])
        if cause == "frozen":
            joint.evidence_amiss(theirs, f"{joint.ROOT}/{names[0]}-1")

    monkeypatch.setattr(mine.sim, "write", write)
    at = joint.At(mine, monkeypatch, part, joint.ANSWERING[2],
                  lambda: hooks.append(joint.as_it_is_asked("turned", 1, [frozen.evidence.Beside.void], act)))
    try:
        if of_timing:
            found, trials, files, path = timing(frozen, tmp_path, host)
            hands = [one[0] for one in joint.written(files)]
        else:
            found, trials, booked, made = trial(frozen, tmp_path, host)
            path, hands = made.path, [sum(len(one) for one, _ in half) for half in (booked[:4], booked[4:])]
    finally:
        for _, undo in hooks:
            undo()
    came = groups(frozen, path, theirs, mine)
    used = [sum(one.sim.used.values()) + sum(one.sim.gone.values()) for one in (theirs, mine)]
    sizes = [taken for _, taken in out][:2]
    shown(f"{part}, one byte of its second yes out, the other side: {cause}", valid=found.valid, reason=found.reason, rows=[row[1:3] + row[5:7] for row in trials],
          used_us=used, hands=hands, yes_bytes={"whole": at.pieces, "out by then": by_then[0], "out in the end": sizes}, **came)
    # the write was short: one byte and no more was out as the other side froze - and none followed it; else all the rest did, next
    assert by_then == [[1]] and len(at.pieces) == 1 and at.pieces[0] > 1 and sizes == ([1] if cause == "frozen" else [1, at.pieces[0] - 1])
    assert at.fired is True and hooks[0][0] == ["turned"] and joint.yeses(theirs, names[0]) == [2 if of_timing else 4]
    first = (2, 500) if of_timing else (4, 40)
    assert trials[0][5:7] == first and hands[0] == first[0] and used[0] == first[1] * 1000
    both = [f"{name}-1" for name in names]
    if of_timing and cause == "nothing":
        assert (found.valid, found.reason) == (True, None) and trials[1][5:7] == (2, 500) and hands[1] == 2 and used[1] == 500_000
        assert came == {"made": both, "gone": both, "stand": [], "booked": [("speed-a", 1, "waited", 500_000), ("speed-b", 1, "waited", 500_000)]}
        return
    # no result: no group is taken away, on neither side; what each used is booked, once
    assert found.valid is False and (came["made"], came["gone"], came["stand"]) == (both, [], sorted(both))
    if cause == "frozen":
        assert found.reason == f"{'a' if of_timing else 'training'}:host_frozen:exit_evidence_missing"
        assert joint.yeses(mine, part) == [2] and used[1] == (250_000 if of_timing else 10_000) and hands[1] == 0
        assert theirs.ops.frozen == "exit_evidence_missing"
    else:
        assert found.reason == "evaluation:step_failed" and joint.yeses(mine, part) == [7] and used[1] == 70_000 and hands[1] == 6
    assert [(one[0], one[1], one[3]) for one in came["booked"]] == [(names[0], 1, used[0]), (part, 1, used[1])]


def settled_down(path):
    """The helpers above look into a book with a log by a connection that cannot write, and one that closes last leaves
    an index behind: to a check that only reads that is a book somebody may be writing. Opened and closed as an entry
    does it, it is gone."""
    from training.trial_guard import TrialBook

    TrialBook(path).close()


def nothing_more(frozen, path, sim, *begun):
    """Each of `begun` in turn, on the machine and the book as they were left: nothing made, nothing changed."""
    was, log, reasons = frozen.retired_store.account(path), list(sim.log), []
    for begin in begun:
        found = begin()
        assert found.valid is False and sim.log == log and frozen.retired_store.account(path) == was, found.reason
        reasons.append(found.reason)
    return reasons


def test_the_first_evaluation_chunk_s_receipt_lost(frozen, tmp_path):
    """Seven permits stay given, six hands written, seventy milliseconds booked once. The training's group and the
    evaluation's stay where they are, both booked; under no name is anything of it done again."""
    joint = frozen.joint_linux_store
    host = joint.OnLinux(piece=4096)
    host.sim.crash = lambda proc: proc.group.endswith("/run-e-1")
    found, trials, booked, made = trial(frozen, tmp_path, host)
    came, left = groups(frozen, made.path, host), joint.cash_left(made, joint.used())
    again = nothing_more(frozen, made.path, host.sim, *(lambda runs=runs: trial(frozen, tmp_path, joint.OnLinux(host.sim), runs=runs)[0]
                                                        for runs in (("run-t", "run-e"), ("run-t2", "run-e2"))))
    hands = [sum(len(one) for one, _ in half) for half in (booked[:4], booked[4:])]
    shown("the first evaluation chunk's receipt lost", reason=found.reason, permits=[joint.permits(host, run) for run in ("run-t", "run-e")],
          rows=[row[1:3] + row[5:7] for row in trials], hands=hands, left_ms=left[1], **came, again=again)
    assert (found.valid, found.report, found.reason) == (False, None, "evaluation:step_failed") and hands == [4, 6]
    assert [joint.permits(host, run) for run in ("run-t", "run-e")] == [[4], [7]] and [row[5:7] for row in trials] == [(4, 40), (7, 70)]
    assert left == (True, 43_200_000 - 41_340_000 - 40 - 70)
    assert came["gone"] == [] and came["stand"] == ["run-e-1", "run-t-1"] and [one[:2] + one[3:] for one in came["booked"]] == [("run-t", 1, 40_000), ("run-e", 1, 70_000)]
    assert again == ["training:run_started_before", "training:trial_exists"]


@pytest.mark.parametrize("entry", ["timing", "trial"])
def test_an_exit_not_known_and_opened_again_under_another_name(frozen, tmp_path, entry):
    """The first worker of the second part stays listed in its group whatever is done to it. The book is stopped, both
    groups stand; what is known of the use is booked. Under the same names, under others on the same book, and on a book
    of its own on the same machine: nothing is made. And what is missing is named for who would plan the next run."""
    joint, of_timing = frozen.joint_linux_store, entry == "timing"
    names, others = (("speed-a", "speed-b"), ("speed-x", "speed-y")) if of_timing else (("run-t", "run-e"), ("run-t2", "run-e2"))
    host = joint.OnLinux(cost=joint.S // 4 if of_timing else joint.S // 100, piece=4096)
    fork = host.sim.fork

    def forked():
        host.sim.lingers = host.sim.count("fork") == 1
        return fork()

    host.sim.fork = forked
    if of_timing:
        found, trials, _files, path = timing(frozen, tmp_path, host)
        begin = lambda place, runs: timing(frozen, place, joint.OnLinux(host.sim), runs=runs)[0]
    else:
        found, trials, _booked, made = trial(frozen, tmp_path, host)
        path, begin = made.path, lambda place, runs: trial(frozen, place, joint.OnLinux(host.sim), runs=runs)[0]
    (tmp_path / "elsewhere").mkdir()
    again = nothing_more(frozen, path, host.sim, lambda: begin(tmp_path, names), lambda: begin(tmp_path, others), lambda: begin(tmp_path / "elsewhere", others))
    came = groups(frozen, path, host)
    settled_down(path)
    was, asked = untouched(path, host.sim), planned(frozen, path, joint.OnLinux(host.sim), runs={entry: others})
    missing = frozen.material.material(asked["timing"], asked["trial"], joint.used(), frozen.source, made_up=True).missing(entry)
    assert untouched(path, host.sim) == was
    shown(f"an exit not known, {entry}", reason=found.reason, rows=[row[1:3] + row[5:7] for row in trials], used_us=dict(host.sim.used),
          members=host.sim.members, **came, again=again, missing_run_ids=missing["run_ids"], missing_taking_away=missing["taking_away"])
    assert found.valid is False and came["gone"] == [] and came["stand"] == sorted(f"{name}-1" for name in names) and host.sim.count("fork") == 2
    assert host.sim.members[f"{joint.ROOT}/{names[1]}-1"] == [101]
    assert again == (["halted:run_left", "halted:run_left", "a:isolation:one_core"] if of_timing else
                     ["training:run_started_before", "training:trial_exists", "training:isolation:one_core"])
    assert (f"call:{names[1]}:1:exit", "exit_not_exited") in missing["taking_away"]
    stand = {item for item, what in missing["taking_away"] if what == "group_stands"}
    assert {f"call:{name}:1" for name, *_ in came["booked"]} == stand and f"call:{names[0]}:1" in stand


# -------------------------------------------------------------------- (4) what the two undertakings that are planned have


def planned(frozen, path, host, runs=None):
    """Both undertakings as their lists would have them, on the book at `path`: nothing of it is begun."""
    runs, joint = {"timing": ("speed-a", "speed-b"), "trial": ("run-t", "run-e"), **(runs or {})}, frozen.joint_linux_store
    from training.cash_trial import ENDS
    from training.cgroup_system import CgroupSystem
    from training.evaluation_run import tables
    from training.group_supervisor import GroupSupervisor
    from training.joint_prestart import Stage
    from training.t0_entry import Plan
    from training.trial_guard import Budget

    store, case, version = frozen.t0_timing_store, joint.CASE, frozen.version
    trial_made = frozen.cash_trial.Made(Path(path).parent, name=Path(path).name)  # (its path and its plans: it opens nothing)
    system = lambda run: None if host is None else CgroupSystem(host, root=joint.ROOT, run_id=run, enabled=True)
    watched = lambda plan: GroupSupervisor(system(plan.run_id), plan.task, plan.version, plan.run_id)
    feeds = tuple(store.plan_of(arm) for arm in "ab")
    lines = frozen.t0_timing.lines(runs["timing"], feeds, version=version, depends_on=frozen.beside)
    arms = [Plan("speed", case.task, version, line.run_id, path, frozen.beside, line.inputs, enabled=True) for line in lines]
    given = {"timing": tuple(("arm", arm, feed) for arm, feed in zip("ab", feeds, strict=True))}
    stages = {"timing": [Stage(line, plan, f"t0-{arm}", case.budget, watched(plan)) for arm, line, plan in zip("ab", lines, arms, strict=True)]}
    trial_made.plan, trial_made.evaluation_plan = (replace(plan, run_id=run, version=version, depends_on=frozen.beside)
                                                   for plan, run in zip((trial_made.plan, trial_made.evaluation_plan), runs["trial"], strict=True))
    _, listed = trial_made.listed()
    wanted = trial_made.wanted()
    lays = {end: tables(*(wanted[end][key] for key in ("manifest", "snapshots", "rules", "plans"))) for end in ENDS}
    given["trial"] = (("training", 11, tuple(trial_made.scenarios), frozen.cash_trial.PRESSURE, "open_bps", 5000),
                      ("evaluation", {end: wanted[end]["manifest"] for end in ENDS}, lays))
    stages["trial"] = [Stage(line, plan, name, Budget(line.cpu_seconds, line.hands), watched(plan)) for line, plan, name in
                       zip(listed, (trial_made.plan, trial_made.evaluation_plan), ("a", "a-evaluation"), strict=True)]
    return {which: frozen.material.Planned(tuple(stages[which]), given[which]) for which in stages}


def untouched(path, *sims):
    """The book's bytes and what lies beside it, and all of the machine."""
    there = sorted((name, os.stat(os.path.join(os.path.dirname(path), name)).st_mtime_ns) for name in os.listdir(os.path.dirname(path)))
    with open(path, "rb") as file:
        data = file.read()
    return there, data, [(list(sim.log), dict(sim.used), {group: list(one) for group, one in sim.members.items()}, dict(sim.files)) for sim in sims]


def empty_book(tmp_path):
    from training.trial_guard import TrialBook

    path = str(tmp_path / "t0.db")
    TrialBook(path).close()
    return path


def clear(frozen):
    """The judgment of this process - or one made up in its place, where others had loaded the project before."""
    return judged(frozen) if frozen.record is not None else SimpleNamespace(clear=True, project=False, amiss=(), loaded=tuple((path, path, digest) for path, _, digest in frozen.vm.MANIFEST))


def test_with_all_of_it_there_and_made_up_nothing_is_missing_and_it_is_not_the_project_s(frozen, tmp_path):
    joint, path = frozen.joint_linux_store, empty_book(tmp_path)
    host = joint.OnLinux()
    was = untouched(path, host.sim)
    asked = planned(frozen, path, host)
    found = frozen.material.material(asked["timing"], asked["trial"], (), frozen.source, clear(frozen), made_up=True)
    shown("both undertakings, made up", complete=found.complete, project=found.project, lines=len(found.lines), gaps=found.gaps)
    assert (found.complete, found.project, found.gaps, found.registered, found.permits) == (True, False, (), 0, 0)
    assert {(one[0], one[1]) for one in found.lines} == {(which, heading) for which in ("timing", "trial") for heading in frozen.material.HEADINGS}
    assert {one[5] for one in found.lines} == {"simulated"} and untouched(path, host.sim) == was and host.ops.frozen is None
    assert sum(1 for one in found.lines if one[2].startswith("0:loaded:")) == 2 * 64


def test_an_undertaking_handed_in_as_the_other_is_none_of_it(frozen, tmp_path):
    """The trial in the timing's place and the timing in the trial's; and the timing in both, with no trial at all."""
    joint, path = frozen.joint_linux_store, empty_book(tmp_path)
    host = joint.OnLinux()
    asked, more = planned(frozen, path, host), planned(frozen, path, host, runs={"timing": ("speed-x", "speed-y")})
    of_another = (("0:undertaking", "another_undertaking"), ("1:undertaking", "another_undertaking"))
    found = frozen.material.material(asked["trial"], asked["timing"], (), frozen.source, clear(frozen), made_up=True)
    twice = frozen.material.material(asked["timing"], more["timing"], (), frozen.source, clear(frozen), made_up=True)
    shown("handed in as the other", timing=found.missing("timing"), trial=found.missing("trial"), timing_in_both=twice.missing("trial"))
    assert found.complete is False and found.missing("timing") == found.missing("trial") == {"run_ids": of_another}
    assert twice.complete is False and set(of_another) <= set(twice.missing("trial")["run_ids"])


def test_what_is_amiss_with_a_line_of_the_book_is_what_the_record_says_of_itself(frozen):
    """The rule for a call's line is written out twice: each word of the one is the other's, on every value here."""
    from itertools import product

    from training.call_record import CallRecord

    root, words = frozen.joint_linux_store.ROOT, set()
    of = {"task": ("t", "", 1), "version": (frozen.version, "main"), "run_id": ("old", ""), "chunk": (1, 2, True, None), "group": (f"{root}/old-1", f"{root}/zzz-1", "old-1", None),
          "ended": ("returned", "raised", "stopped", "not_started", "unknown"), "exit": ("waited", "not_waited", "unsaid", "not_exited", "no_group"),
          "cpu_us": (5, None, -1, 5.0), "overlap_us": (0, 6, None), "wall_us": (7, None, 2**63)}
    for values in product(*of.values()):
        said = dict(zip(of, values, strict=True))
        why = CallRecord(**said).amiss
        assert frozen.material._amiss("old", 1, said) == why, said
        words.add(why)
    assert words == {None, "unlabelled", "no_group", "bad_chunk", "not_its_group", "not_waited", "not_exited", "wait_unknown", "end_unknown", "usage_unknown", "overlap_unknown"}
    assert set(CallRecord.__dataclass_fields__) == frozen.material._SAYS


def test_the_lines_both_entries_really_write_are_the_text_of_a_record(frozen, tmp_path):
    """The book a timing leaves behind, all of it well: every call is known, and gone."""
    joint = frozen.joint_linux_store
    host = joint.OnLinux(cost=joint.S // 4, piece=4096)
    found, _, _, path = timing(frozen, tmp_path, host)
    settled_down(path)
    asked = planned(frozen, path, joint.OnLinux(host.sim), runs={"timing": ("speed-x", "speed-y")})
    said = frozen.material.material(asked["timing"], asked["trial"], joint.used(), frozen.source, clear(frozen), made_up=True)
    calls = [one[2:5] for one in said.lines if one[0] == "trial" and one[2].startswith("call:")]
    shown("the calls of a timing that is over", calls=calls)
    assert found.valid is True and calls == [("call:speed-a:1", "held", "gone"), ("call:speed-b:1", "held", "gone")]


def the_next(frozen, path, host):
    """The two undertakings that would come after a timing: under names that nobody has had."""
    asked = planned(frozen, path, host, runs={"timing": ("speed-x", "speed-y")})
    fresh = tuple(replace(stage, name=f"{stage.name}-fresh", listed=replace(stage.listed, trial=f"speed:{stage.name}-fresh")) for stage in asked["timing"].stages)
    return replace(asked["timing"], stages=fresh), asked["trial"]


def committed(path, *statements):
    db = sqlite3.connect(path, isolation_level=None)
    try:
        db.execute("BEGIN IMMEDIATE")
        for sql, args in statements:
            assert db.execute(sql, args).rowcount == 1, sql
        db.execute("COMMIT")
    finally:
        db.close()


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
def test_a_line_of_the_timing_that_is_over_is_held_to_its_own_run_and_all_of_it_to_one_state(frozen, tmp_path, monkeypatch, journal):
    """The book a timing really leaves, two calls an arm - as it is, with one thing of it another, and with two states
    of it, neither of which would do, in turn under the hands of who reads it."""
    joint = frozen.joint_linux_store
    host = joint.OnLinux(cost=joint.S // 4, piece=4096)
    ran, _, _, path = timing(frozen, tmp_path, host, journal, 1)
    settled_down(path)
    lines = {(run, number): said for run, number, _, said in frozen.retired_store.lines(path)}
    settled_down(path)
    timed, tried = the_next(frozen, path, joint.OnLinux(host.sim))

    def asked():
        was = untouched(path, host.sim)
        found = frozen.material.material(timed, tried, (), frozen.source, clear(frozen), made_up=True)
        assert untouched(path, host.sim) == was and (found.registered, found.permits, found.project) == (0, 0, False)
        return found

    def says(run, number, **change):
        text = frozen.material.json.dumps({**lines[run, number], **change}, sort_keys=True, separators=(",", ":"))
        return "UPDATE call SET line = ? WHERE run_id = ? AND chunk = ?", (text, run, number)

    found = asked()
    assert ran.valid is True and (found.complete, found.gaps) == (True, ()) and ("timing", "taking_away", "book", "held", "runs:2:lines:4", "simulated") in found.lines
    first = frozen.material.json.dumps(lines["speed-a", 1], sort_keys=True, separators=(",", ":"))
    back = ("INSERT INTO call VALUES ('speed-a', 1, 'speed:t0-a', ?)", (first,))
    cases = {
        "another task": ([says("speed-a", 1, task="other")], [says("speed-a", 1)], ("call:speed-a:1", "another_task")),
        "another version": ([says("speed-a", 1, version="e" * 40)], [says("speed-a", 1)], ("call:speed-a:1", "another_version")),
        "the first line gone": ([("DELETE FROM call WHERE run_id = 'speed-a' AND chunk = 1", ())], [back], ("call:speed-a:1", "no_line")),
        "an exit not said": ([says("speed-a", 1, exit="unsaid")], [says("speed-a", 1)], ("call:speed-a:1:exit", "exit_unsaid")),
    }
    came = {}
    for name, (do, undo, gap) in cases.items():
        committed(path, *do)
        found = asked()
        came[name] = found.missing("trial")["taking_away"]
        assert found.complete is False and gap in came[name] and gap in found.missing("timing")["taking_away"]
        committed(path, *undo)
        assert asked().gaps == ()
    # to and fro: an exit not said, and - with that right again - a closing not confirmed
    to_b = says("speed-a", 1), ("INSERT INTO unconfirmed VALUES ('speed:t0-a')", ())
    to_a = says("speed-a", 1, exit="unsaid"), ("DELETE FROM unconfirmed", ())
    real, whole = frozen.material.gathered, []
    committed(path, *to_b)
    assert asked().complete is False

    def gathered(*given, **more):
        committed(path, *to_a)
        try:
            whole.append(real(*given, **more))
        finally:
            committed(path, *to_b)
        return whole[-1]

    monkeypatch.setattr(frozen.material, "gathered", gathered)
    found = frozen.material.material(timed, tried, (), frozen.source, clear(frozen), made_up=True)
    shown(f"a line that is not its run's, {journal}", **came, to_and_fro=found.missing("timing"))
    assert [one.complete for one in whole] == [True, True] and found.complete is False and not [one for one in found.lines if "left:" in one[4]]
    for which in ("timing", "trial"):
        assert ("book", "book_changed_between") in found.missing(which)["taking_away"] and ("both:state", "book_changed_between") in found.missing(which)["run_ids"]


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("what", ["one is lost", "one is altered", "another's line stands"])
def test_a_timing_whose_records_were_not_its_calls_leaves_a_book_that_says_so(frozen, tmp_path, monkeypatch, journal, what):
    """As the second arm is settled one of its records is not there, or not as it was, or its name is taken: the guard
    closes the trial by that. All its groups are gone afterwards, and that is no account of the call without a line. Where the entry has a record that
    the book has no line of, it has marked the book as well (`t0_entry.Accounts`): that stops it for itself, and hides nothing of the
    other. With the mark taken away, as by a person who looked no further, all is as where there was none."""
    from training import trial_guard

    joint, code, trials = frozen.joint_linux_store, "call_on_record" if what.startswith("another") else "call_unrecorded", []
    host = joint.OnLinux(cost=joint.S // 4, piece=4096)
    real = trial_guard._Calls.lines

    def lines(calls):
        trials.append(calls)
        if len(trials) == 2 and what == "one is lost":
            calls._handed._kept.pop()
        elif len(trials) == 2 and what == "one is altered":
            object.__setattr__(calls._handed.records[-1], "cpu_us", 1)
        return real(calls)

    with monkeypatch.context() as patched:
        patched.setattr(trial_guard._Calls, "lines", lines)
        undo = frozen.retired_store.named_before_it_is_settled(patched, host, 2) if code == "call_on_record" else lambda: None
        ran, rows, _, path = timing(frozen, tmp_path, host, journal, 1)
        undo()
    settled_down(path)
    there = [(run, number) for run, number, *_ in frozen.retired_store.lines(path)]
    settled_down(path)
    assert (ran.valid, ran.reason, len(trials)) == (False, f"b:{code}", 2) and [row[1:3] for row in rows] == [("stopped", "hand_limit"), ("failed", code)]
    assert there == [("speed-a", 1), ("speed-a", 2), ("speed-b", 1)]
    timed, tried = the_next(frozen, path, joint.OnLinux())  # a machine on which none of the groups stands
    db = sqlite3.connect(path)
    marks = [json.loads(one)[:2] for one, in db.execute("SELECT trial_id FROM unconfirmed").fetchall()]
    db.close()
    assert marks == ([] if what == "one is lost" else [["account_differs", "speed-b"]])
    if marks:
        found = frozen.material.material(timed, tried, (), frozen.source, clear(frozen), made_up=True)
        shown(f"... and with the entry's mark, {what}, {journal}", missing=found.missing("timing"))
        assert found.complete is False and not [one for one in found.lines if "left:" in one[4]]
        for which in ("timing", "trial"):
            missing = found.missing(which)
            assert missing["taking_away"] == (("book", "settle_unconfirmed"), ("call:speed-b:1", code), ("call:speed-b", code)) and set(missing) == {"run_ids", "history", "taking_away"}
            assert set(missing["run_ids"]) == {(item, "calls_in_doubt") for item in ("0:run_id", "1:run_id", "both:state")} \
                | {(f"{number}:{item}", word) for number in (0, 1) for item, word in (("book", "settle_unconfirmed"), ("entry", "halted:settle_unconfirmed"))}
        committed(path, ("DELETE FROM unconfirmed", ()))
    was = untouched(path, host.sim)
    found = frozen.material.material(timed, tried, (), frozen.source, clear(frozen), made_up=True)
    shown(f"records that were not the calls, {what}, {journal}", lines=there, missing=found.missing("timing"))
    assert untouched(path, host.sim) == was
    assert (found.complete, found.registered, found.permits) == (False, 0, 0)
    for which in ("timing", "trial"):
        missing, kind = found.missing(which), "speed" if which == "timing" else "cash"
        assert missing["taking_away"] == (("book", "calls_in_doubt"), ("call:speed-b:1", code), ("call:speed-b", code)) and set(missing) == {"run_ids", "history", "taking_away"}
        # nor is anything held that rests on a book of which that is so: whose the names are, and what is left
        assert set(missing["run_ids"]) == {(item, "calls_in_doubt") for item in ("0:run_id", "1:run_id", "0:book", "1:book", "0:entry", "1:entry", "both:state")}
        assert {(f"{number}:{kind}:balance", "not_known") for number in (0, 1)} < set(missing["history"]) and not [one for one in found.lines if "left:" in one[4]]
        assert [one[2:5] for one in found.lines if one[0] == which and one[2].startswith("call:speed-a")] == [("call:speed-a:1", "held", "gone"), ("call:speed-a:2", "held", "gone")]


def not_taken(patched, run, number, how):
    """What comes back of this run's call of this number is taken for no receipt, by the real handing on and the real relay before it:
    there is none in it; it is not what the books hold; or its worker's every asking for a permit is with another word than the order's."""
    from training import chunk_handover, group_supervisor

    calls, inner, handing, word = [], group_supervisor.GroupSupervisor.call, chunk_handover.Handing.call, chunk_handover.shown

    def answered(self, *given):
        said = inner(self, *given)
        return replace(said, value=None) if how == "lost" and (self.run_id, len(calls)) == (run, number) else said

    def call(self, step, args, *left):
        calls.extend([run] * (step.__self__._run_id == run))
        if step.__self__._run_id != run or len(calls) != number:
            return handing(self, step, args, *left)
        with patched.context() as once:
            if how == "not its books":
                once.setattr(chunk_handover.Handing, "_written", lambda *_: False)
            if how == "another word":  # (the first to say it is who hands the call on: it is what the permits are held to)
                said = iter(("another",))
                once.setattr(chunk_handover, "shown", lambda *order: next(said, None) or word(*order))
            return handing(self, step, args, *left)

    patched.setattr(group_supervisor.GroupSupervisor, "call", answered)
    patched.setattr(chunk_handover.Handing, "call", call)


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("how, chunk, number, hands", [("lost", 2, 1, 2), ("lost", 1, 1, 1), ("lost", 1, 2, 2), ("not its books", 2, 1, 2),
                                                       ("another word", 2, 1, 0), ("another word", 1, 2, 1)])
def test_a_call_that_returned_and_whose_receipt_was_not_taken_leaves_a_book_that_is_whole(frozen, tmp_path, monkeypatch, journal, how, chunk, number, hands):
    """The second arm's step failed: the guard is told that the call raised, and the supervisor's line says that it returned. All its
    hands may be trained by then, or none in that call. The entry settles it as measured and marks nothing: there is a balance."""
    joint = frozen.joint_linux_store
    host = joint.OnLinux(cost=joint.S // 4, piece=4096)
    with monkeypatch.context() as patched:
        not_taken(patched, "speed-b", number, how)
        ran, rows, _, path = timing(frozen, tmp_path, host, journal, chunk)
    settled_down(path)
    lines = [(run, one, said["ended"]) for run, one, _, said in frozen.retired_store.lines(path)]
    settled_down(path)
    assert (ran.valid, ran.reason) == (False, "b:step_failed") and [row[1:3] + row[5:7] for row in rows] == [("stopped", "hand_limit", 2, 500), ("failed", "step_failed", hands, 250 * hands)]
    assert lines == [*(("speed-a", one, "returned") for one in range(1, 2 // chunk + 1)), *(("speed-b", one, "returned") for one in range(1, number + 1))]
    timed, tried = the_next(frozen, path, joint.OnLinux())  # a machine on which none of the groups stands
    was = untouched(path, host.sim)
    found = frozen.material.material(timed, tried, (), frozen.source, clear(frozen), made_up=True)
    left = [(one[0], one[2], one[4]) for one in found.lines if "left:" in one[4]]
    shown(f"a receipt not taken, {how}, {journal}", lines=lines, missing=found.missing("timing"), left=left)
    assert untouched(path, host.sim) == was and (found.complete, found.gaps, found.registered, found.permits) == (True, (), 0, 0)
    assert left == [("timing", f"{one}:speed:balance", f"left:{7_199_500 - 250 * hands}ms") for one in (0, 1)] + [("trial", f"{one}:cash:balance", "left:43200000ms") for one in (0, 1)]


@pytest.mark.parametrize("run, reason, booked", [("run-t", "training", [(4, 40)]), ("run-e", "evaluation", [(4, 40), (180, 1_800)])])
def test_so_does_a_trial_whose_training_or_whose_evaluation_ended_so(frozen, tmp_path, monkeypatch, run, reason, booked):
    joint = frozen.joint_linux_store
    host = joint.OnLinux(piece=4096)
    with monkeypatch.context() as patched:
        not_taken(patched, run, 1, "lost")
        ran, rows, _, made = trial(frozen, tmp_path, host, (4, 180))
    settled_down(made.path)
    assert (ran.valid, ran.reason) == (False, f"{reason}:step_failed") and [row[5:7] for row in rows] == booked
    timed, _ = the_next(frozen, made.path, joint.OnLinux())
    tried = planned(frozen, made.path, joint.OnLinux(), runs={"trial": ("run-t2", "run-e2")})["trial"]
    found = frozen.material.material(timed, tried, joint.used(), frozen.source, clear(frozen), made_up=True)
    left = {one[4] for one in found.lines if one[2].endswith(":cash:balance")}
    shown(f"a trial whose {reason}'s receipt was lost", missing=found.missing("trial"), left=left)
    assert "taking_away" not in found.missing("trial") and left == {f"left:{joint.cash_left(made, joint.used())[1]}ms"}


def uses(patched, host, run, ended, charged, last):
    """So many microseconds of this process's other children go by: after this run's trial and before what it left is read; before
    its charge; and between that and the last reading of the meter that the entry takes. (An entry's last run.)"""
    from training import cash_trial, t0_entry, t0_timing

    more = lambda us: host.sim.gone.update({f"/elsewhere-{len(host.sim.gone)}": us} if us else {})
    guarded, looked, done = t0_entry.run_trial, t0_entry.Accounts.last, []

    def run_trial(book, trial_id, *given, **told):
        found = guarded(book, trial_id, *given, **told)
        more(ended if trial_id == {"speed-b": "speed:t0-b", "run-e": "cash:a-evaluation"}[run] else 0)
        return found

    def of(module):
        real = module.charge_after

        def charge_after(book, of_run, *given, **told):
            if of_run == run and not done:
                done.append(None)
                more(charged)
            return real(book, of_run, *given, **told)

        patched.setattr(module, "charge_after", charge_after)

    def looks(one):
        if done == [None]:
            done.append(None)
            more(last)
        return looked(one)

    patched.setattr(t0_entry, "run_trial", run_trial)
    of(t0_timing if run.startswith("speed") else cash_trial)
    patched.setattr(t0_entry.Accounts, "last", looks)
    return done


def booked_so(path):
    """(the milliseconds after each trial, whether it is marked over), and whether what was left is the highest reading kept."""
    db = sqlite3.connect(path)
    try:
        (left,), (top,) = (db.execute(f"SELECT own, children FROM {table}").fetchall() for table in ("handover", "highest"))
        return db.execute("SELECT ms, over FROM tail ORDER BY rowid").fetchall(), left == top
    finally:
        db.close()


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("last, ms, over", [(0, 58_199, 0), (1, 58_200, 0), (1_000, 58_200, 0), (1_301_000, 59_500, 0), (1_301_000 - 999, 59_500, 0), (1_301_001, 59_501, 1)])
def test_what_the_last_reading_shows_of_arm_b_is_in_the_summary(frozen, tmp_path, monkeypatch, journal, last, ms, over):
    """A microsecond as it ended, 58197001 by its charge, and what the last reading shows: each rounded up for itself. The book is
    opened again, and what is left of the share is what those leave; over is what is past the sixty seconds, and no more."""
    joint = frozen.joint_linux_store
    host = joint.OnLinux(cost=joint.S // 4, piece=4096)
    with monkeypatch.context() as patched:
        done = uses(patched, host, "speed-b", 1, 58_197_001, last)
        ran, rows, _, path = timing(frozen, tmp_path, host, journal)
    settled_down(path)
    assert len(done) == 2 and (ran.valid, ran.reason) == ((False, "b:over") if over else (True, None)) and [row[5:7] for row in rows] == [(2, 500), (2, 500)]
    assert booked_so(path) == ([(0, 0), (ms, over)], True)
    settled_down(path)
    timed, tried = the_next(frozen, path, joint.OnLinux())
    was = untouched(path, host.sim)
    found = frozen.material.material(timed, tried, (), frozen.source, clear(frozen), made_up=True)
    assert untouched(path, host.sim) == was and (found.complete, found.gaps) == (True, ())
    assert {one[4] for one in found.lines if one[2].endswith(":speed:balance")} == {f"left:{7_200_000 - 1_000 - ms}ms"}


@pytest.mark.parametrize("journal, charged, last, cost, over", [("DELETE", 57_198_001, 1, 59_001, 0), ("WAL", 57_198_001, 1, 59_001, 0), ("WAL", 57_198_001, 999, 59_001, 0), ("DELETE", 57_198_001, 1_000, 59_001, 0),
                                                                ("WAL", 57_198_001, 0, 59_000, 0), ("DELETE", 58_196_001, 1, 59_999, 0), ("WAL", 58_196_001, 1_001, 60_000, 1)])
def test_what_the_last_reading_shows_of_an_evaluation_is_a_third_booking_to_it(frozen, tmp_path, monkeypatch, journal, charged, last, cost, over):
    """The freeze took a microsecond, booked as a millisecond: so the evaluation has 59 whole seconds and what that left of one. Over the whole ones
    by what was booked in three: as it ended, by its charge, by the last reading. Within the 59999 ms it is let nothing is marked, and the summary
    has the balance; past them the entry gave no result and marked it, and there is a balance as well."""
    from training import cash_trial

    joint = frozen.joint_linux_store
    host, real = joint.OnLinux(piece=4096), cash_trial.paired_update
    with monkeypatch.context() as patched:
        patched.setattr(cash_trial, "paired_update", lambda *given: (host.sim.gone.update({"/freezing": 1}), real(*given))[1])
        done = uses(patched, host, "run-e", 1, charged, last)
        ran, rows, _, made = trial(frozen, tmp_path, host, (4, 180), journal=journal)
    settled_down(made.path)
    assert len(done) == 2 and (ran.valid, ran.reason, ran.report is None) == ((False, "report:over_limit", True) if over else (True, None, False))
    assert [row[5:7] for row in rows] == [(4, 40), (180, 1_800)] and booked_so(made.path) == ([(1, 0), (cost - 1_800, over)], True)
    settled_down(made.path)
    timed, _ = the_next(frozen, made.path, joint.OnLinux())
    tried = planned(frozen, made.path, joint.OnLinux(), runs={"trial": ("run-t2", "run-e2")})["trial"]
    was = untouched(made.path, host.sim)
    found = frozen.material.material(timed, tried, joint.used(), frozen.source, clear(frozen), made_up=True)
    left = {one[4] for one in found.lines if one[2].endswith(":cash:balance")}
    shown(f"a third booking of {last} us, {journal}", missing=found.missing("trial"), left=left)
    assert untouched(made.path, host.sim) == was and "taking_away" not in found.missing("trial") and left == {f"left:{43_200_000 - 41_340_000 - 41 - cost}ms"}


def once_a_is_charged(monkeypatch, host):
    """The clock as the second arm begins: when the first was charged. A second of its sixty is kept, and what is gone by after 59 is all it had."""
    from training import t0_timing

    began, real = [], t0_timing.charge_after
    monkeypatch.setattr(t0_timing, "charge_after", lambda *given, **more: (began.append(host.sim.now), real(*given, **more))[1])
    return began


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("nth", [1, 2])
@pytest.mark.parametrize("what", ["the time", "whose it is", "whose the first arm's is"])
def test_a_permit_the_guard_gave_and_the_sender_kept_leaves_a_book_that_is_whole(frozen, tmp_path, monkeypatch, journal, nth, what):
    """The second arm's first or last hand: counted, and not let go, for in the reading of the clock the wire's end takes the time was gone, or whose the
    supervisor is had become another. The one is a stopped call, booked the whole budget; the other one that raised, as measured, with a hand counted
    that nobody used anything for: a step that failed, or a trial that is not held to what it was any more. The summary finds the lines the guard's own,
    and has the balance."""
    from training import chunk_handover, wire_handover

    joint = frozen.joint_linux_store
    host, handing, asked = joint.OnLinux(cost=joint.S // 4, piece=4096), [], []
    call, real, began = chunk_handover.Handing.call, wire_handover.SupervisorEnd.answer, once_a_is_charged(monkeypatch, host)

    def called(self, *given):
        handing.append(self)
        return call(self, *given)

    def answer(one, yes):
        clock = one._clock

        def late():
            if what == "the time":
                host.sim.now = began[0] + 59 * joint.S
            else:
                handing[-1 if what == "whose it is" else 0]._inner.version = "f" * 40
            return clock()

        asked.extend([None] * (handing[-1].run_id == "speed-b"))
        one._clock = late if len(asked) == nth else clock
        try:
            return real(one, yes)
        finally:
            one._clock = clock

    with monkeypatch.context() as patched:
        patched.setattr(chunk_handover.Handing, "call", called)
        patched.setattr(wire_handover.SupervisorEnd, "answer", answer)
        ran, rows, _, path = timing(frozen, tmp_path, host, journal)
    settled_down(path)
    lines = [(run, one, said["ended"], said["cpu_us"]) for run, one, _, said in frozen.retired_store.lines(path)]
    settled_down(path)
    code, booked, ended = {"the time": ("wall_limit", (2, 59_000), "stopped"), "whose it is": ("step_failed", (nth, 250 * (nth - 1)), "raised")}.get(what, ("not_held", (nth, 250 * (nth - 1)), "raised"))
    assert ran.valid is False and (rows[1][2], rows[1][5:7]) == (code, booked) and booked_so(path) == ([(0, 0), (0, 0)], True), (ran.reason, rows)
    assert lines == [("speed-a", 1, "returned", 500_000), ("speed-b", 1, ended, 250_000 * (nth - 1))]
    settled_down(path)
    timed, tried = the_next(frozen, path, joint.OnLinux())
    was = untouched(path, host.sim)
    found = frozen.material.material(timed, tried, (), frozen.source, clear(frozen), made_up=True)
    left = {one[4] for one in found.lines if one[2].endswith(":speed:balance")}
    assert untouched(path, host.sim) == was and found.gaps == () and left == {f"left:{7_200_000 - 500 - booked[1]}ms"}


def settled_marks(path, out=False):
    """How many marks stop the book, for a person; or they are taken out, as one does who has looked into it."""
    db = sqlite3.connect(path)
    try:
        (count,), = db.execute("SELECT count(*) FROM unconfirmed").fetchall()
        if out:
            db.execute("DELETE FROM unconfirmed")
            db.commit()
    finally:
        db.close()
    settled_down(path)
    return count


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("what", ["the time", "whose it is"])
def test_a_call_whose_group_was_not_made_any_more_has_no_line_and_leaves_a_book_that_is_whole(frozen, tmp_path, monkeypatch, journal, what):
    """In the last look for a group of the name, before it is made: the second call of the second arm. It is no call, the first one's hand is booked. A mark
    the entry may have put in the book stops it as any does, and there is no balance; the rows are in no doubt, and once a person took it out there is."""
    from training import chunk_handover

    joint = frozen.joint_linux_store
    host, handing, done = joint.OnLinux(cost=joint.S // 4, piece=4096), [], []
    call, real, began = chunk_handover.Handing.call, host.sim.exists, once_a_is_charged(monkeypatch, host)

    def called(self, *given):
        handing.append(self)
        return call(self, *given)

    def exists(path):
        there = real(path)
        if path.endswith("/speed-b-2") and handing and not done:
            done.append(None)
            if what == "the time":
                host.sim.now = began[0] + 59 * joint.S
            else:
                handing[-1]._inner.version = "f" * 40
        return there

    host.sim.exists = exists
    with monkeypatch.context() as patched:
        patched.setattr(chunk_handover.Handing, "call", called)
        ran, rows, _, path = timing(frozen, tmp_path, host, journal, 1)
    settled_down(path)
    lines = [(run, one, said["ended"], said["cpu_us"]) for run, one, _, said in frozen.retired_store.lines(path)]
    settled_down(path)
    assert done and ran.valid is False and rows[1][2:3] + rows[1][5:7] == ("wall_limit" if what == "the time" else "not_held", 1, 250), (ran.reason, rows)
    assert lines == [(run, one, "returned", 250_000) for run, one in (("speed-a", 1), ("speed-a", 2), ("speed-b", 1))] and booked_so(path) == ([(0, 0), (0, 0)], True)
    settled_down(path)
    marked = settled_marks(path)
    assert marked == 0
    for stopped in ([True] if marked else []) + [False]:
        if marked and not stopped:
            settled_marks(path, out=True)
        timed, tried = the_next(frozen, path, joint.OnLinux())
        was = untouched(path, host.sim)
        found = frozen.material.material(timed, tried, (), frozen.source, clear(frozen), made_up=True)
        left = {one[4] for one in found.lines if "left:" in one[4] and one[2].endswith(":speed:balance")}
        assert untouched(path, host.sim) == was and not [one for one in found.gaps if "in_doubt" in one[4] or one[2].startswith("call:")]
        assert (found.gaps == ()) is not stopped and left == (set() if stopped else {"left:7199250ms"})


def test_the_lines_of_a_trial_that_is_over_are_all_of_its_two_runs(frozen, tmp_path):
    """What a line is held to, on all the calls of a trial: one of the training, and those of the evaluation."""
    joint = frozen.joint_linux_store
    host = joint.OnLinux(piece=4096)
    ran, _, _, made = trial(frozen, tmp_path, host)
    settled_down(made.path)
    timed, _ = the_next(frozen, made.path, joint.OnLinux(host.sim))
    tried = planned(frozen, made.path, joint.OnLinux(host.sim), runs={"trial": ("run-t2", "run-e2")})["trial"]
    found = frozen.material.material(timed, tried, joint.used(), frozen.source, clear(frozen), made_up=True)
    calls = [one for one in found.lines if one[0] == "trial" and one[2].startswith("call:")]
    shown("the calls of a trial that is over", calls=len(calls), missing=found.missing("trial"))
    assert ran.valid is True and len(calls) > 2 and {one[3:5] for one in calls} == {("held", "gone")} and "taking_away" not in found.missing("trial")
    assert found.complete is False and ("0:book", "started_before") in found.missing("trial")["run_ids"]  # it is started once


def copied(frozen, tmp_path):
    """The files both entries need, on a copy of their own."""
    root = tmp_path / "copy"
    for path in frozen.vm.NEEDED[0]:
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(os.path.join(LAB, path), root / path)
    return root


def on_a_copy(act, path="database/cash_ledger.py"):
    def change(frozen, tmp_path, _host):
        root = copied(frozen, tmp_path)
        act(root / path)
        return {"source": replace(frozen.source, copy=frozen.evidence.Copy(str(root), simulated=True))}

    return change


def another_byte(place):
    place.write_bytes(place.read_bytes() + b"\n")


def no_list_of_a_commit(frozen, _tmp_path, _host):
    held = tuple(one for one in frozen.source.expected.held if one[0] != frozen.vm.LEDGER)
    return {"source": replace(frozen.source, expected=replace(frozen.source.expected, held=held))}


def not_seen(frozen, _tmp_path, _host):
    return {"source": replace(frozen.source, host=replace(frozen.source.host, no_network=None))}


def a_name_taken(frozen, _tmp_path, _host):
    from training.ledger_audit import Earlier

    return {"history": tuple(Earlier("mtt", "earlier", frozen.version, run, 5, True, source="a fixture") for run in ("speed-b", "run-e"))}


def a_use_not_known_whole(frozen, _tmp_path, _host):
    from training.ledger_audit import ON_RECORD, Earlier

    return {"history": (*ON_RECORD, Earlier("cash", "earlier", frozen.version, "old", 5, False, source="a fixture"))}


def a_group_of_another_s(frozen, _tmp_path, host):
    group = frozen.joint_linux_store.ROOT + "/run-x-1"
    host.sim.used[group], host.sim.members[group] = 77, []
    return {}


def a_credential(_frozen, _tmp_path, host):
    host.sim.environ_names = lambda: ("PATH", "SOME_TOKEN")
    return {}


# what is missing -> how, and what is said of it: (heading, item, what)
LACKING = {
    "a file of the copy": (on_a_copy(lambda place: place.unlink()), ("dependencies", "0:read:database/cash_ledger.py", "not_there")),
    "a byte of a file": (on_a_copy(another_byte), ("dependencies", "0:database/cash_ledger.py", "file_differs")),
    "a byte of the version's own file": (on_a_copy(another_byte, "training/cash_trial.py"), ("version", "0:training/cash_trial.py", "file_differs")),
    "a commit's files": (no_list_of_a_commit, ("dependencies", "0:database/cash_ledger.py", "file_of_no_commit")),
    "the run's name": (a_name_taken, ("run_ids", "1:entry", "run_on_record")),
    "the balance": (a_use_not_known_whole, ("history", "0:share", "balance_unknown")),
    "what was seen of the network": (not_seen, ("isolation", "no_network", "not_known")),
    "a machine to itself": (a_group_of_another_s, ("isolation", "0:isolation", "one_core")),
    "no credentials": (a_credential, ("isolation", "0:isolation", "one_core,no_credentials")),  # (nor surveyed as ready)
}


@pytest.mark.parametrize("entry", ["timing", "trial"])
@pytest.mark.parametrize("lacking", LACKING)
def test_what_is_missing_is_named_and_the_entry_registers_nothing_and_permits_nothing(frozen, tmp_path, entry, lacking):
    joint, path = frozen.joint_linux_store, empty_book(tmp_path)
    host = joint.OnLinux(cost=joint.S // 100, piece=4096)
    act, wanted = LACKING[lacking]
    more = {"history": (), "source": frozen.source, **act(frozen, tmp_path, host)}
    was, asked = untouched(path, host.sim), planned(frozen, path, host)
    found = frozen.material.material(asked["timing"], asked["trial"], more["history"], more["source"], clear(frozen), made_up=True)
    missing = found.missing(entry)
    shown(f"missing - {lacking}: {entry}", **missing)
    assert found.complete is False and wanted[1:] in missing[wanted[0]] and ("version" in missing) == (wanted[0] == "version") and (found.registered, found.permits) == (0, 0)
    assert untouched(path, host.sim) == was and host.ops.frozen is None
    if entry == "timing":
        came, trials, files, _ = timing(frozen, tmp_path, host, **more)
        assert joint.written(files) == [(0, 0)] * 2
    else:
        came, trials, booked, _ = trial(frozen, tmp_path, host, **more)
        assert sum(len(one) for one, _ in booked) == 0
    print(f"    the entry              {came.reason}")
    assert came.valid is False and trials == [] and joint.runs_of(path) == [] and host.sim.log == was[2][0][0] == [] and host.channels == []


def test_the_project_s_two_undertakings_as_they_stand(frozen, tmp_path, monkeypatch):
    """What there is today: the files are right, and no more than that is. No machine was looked at and none is handed
    in, no book is there, nobody vouches for the source or the watcher; of the speed share the least that was used is
    known, and no balance. The names of the runs are this test's: none is planned on file."""
    from training.ledger_audit import ON_RECORD
    from training.start_evidence import Seen

    path = str(tmp_path / "no-book-yet.db")
    source = replace(frozen.source, expected=frozen.vm.expected(), copy=frozen.evidence.Copy(LAB), host=Seen(), loaded=None)
    asked = planned(frozen, path, None)
    judgment = judged(frozen) if frozen.record is not None else None
    found = frozen.material.material(asked["timing"], asked["trial"], ON_RECORD, source, judgment)
    assert (found.complete, found.project, found.registered, found.permits) == (False, False, 0, 0) and os.listdir(tmp_path) == []
    for which in ("timing", "trial"):
        missing = found.missing(which)
        shown(f"the project's {which}", **missing)
        assert missing["version"] == (("loaded", "not_attested" if judgment else "not_judged"), ("source", "not_verified"))
        assert "dependencies" not in missing and "inputs" not in missing  # the files read, and what would be given named
        assert set(missing) == {"version", "run_ids", "history", "isolation", "taking_away"}
        assert {item: what for item, what in missing["isolation"] if ":" not in item} == dict.fromkeys(
            ("single_core", "no_network", "no_credentials", "group_metering", "group_exit"), "not_known")
        assert {("0:isolation", "system"), ("1:isolation", "system")} <= set(missing["isolation"])
        assert {("0:maker", "no_maker"), ("1:maker", "no_maker"), ("book", "book_unverifiable")} <= set(missing["taking_away"])
        assert ("0:book", "book_unverifiable") in missing["run_ids"]
    assert ("0:speed:balance", "not_known") in found.missing("timing")["history"] and not any("None" in one[4] for one in found.lines)
    # With a book that is there and empty, what is known of the shares can be said - and is not more than that.
    path = empty_book(tmp_path)
    asked, was = planned(frozen, path, None), untouched(path)
    found = frozen.material.material(asked["timing"], asked["trial"], ON_RECORD, source, judgment)
    history = {which: found.missing(which).get("history", ()) for which in ("timing", "trial")}
    shown("... and with a book that is empty", **history, project_left={one[2]: one[4] for one in found.lines if one[2].endswith(":balance")})
    assert {("0:share", "balance_unknown"), ("0:speed:balance", "not_known:used_at_least:64820ms")} <= set(history["timing"]) and history["trial"] == ()
    assert found.complete is False and untouched(path) == was
    # and the project's own entries, on the same: neither begins
    joint = frozen.joint_linux_store
    for which in ("timing", "trial"):
        (tmp_path / which).mkdir()
    host = joint.OnLinux(piece=4096)
    made = made_trial(frozen, tmp_path / "trial", host)
    try:
        came, trials = made.run(chunk=(4, 180), made_up=False, evidence=source)
    finally:
        made.close()
    print(f"    the trial's entry      {came.reason}")
    assert came.reason == "both:evidence:not_verified"
    assert (came.valid, came.report, trials, host.sim.log) == (False, None, [], []) and joint.runs_of(made.path) == []
    real, answers = importlib.import_module("training.t0_timing").timing, []

    def the_project_s(*given, **more):
        answers.append(real(*given, **more))
        return replace(answers[0], made_up=True)  # the helper takes no other answer: what was said is kept

    monkeypatch.setattr(frozen.table_handover_store, "simulated_timing", the_project_s)
    host = joint.OnLinux(piece=4096)
    _, trials, files, at = timing(frozen, tmp_path / "timing", host, source=source, history=ON_RECORD)
    print(f"    the timing's entry     {answers[0].reason}")
    assert (answers[0].valid, answers[0].made_up, trials, host.sim.log) == (False, False, [], []) and joint.runs_of(at) == []
    assert joint.written(files) == [(0, 0)] * 2 and answers[0].reason in ("both:evidence:not_verified", "a:balance_unknown")
