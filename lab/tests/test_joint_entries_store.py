"""CASH-08D: both entries, on real books, with their files read from a frozen copy and every worker started through
the host adapter over the bounded wire.

Issue #1, plan 8183214286 (4). Needs what no one branch has: `training/copy_evidence.py` and the entries of #75 and
this branch, `training/host_adapter.py` and `training/wire_handover.py` of #76, and `lab/database/*.py` of #20 and
#4 - without any of them this module is skipped. It is run on a temporary copy that has them all. The operations
behind the adapter are made up (test_host_adapter.py): groups in a dict, byte ways in queues, workers that are
threads of this process, a clock that is a number. Nothing is timed; the cents are virtual; every answer here is a
fixture's and says so.
"""

import hashlib

import pytest

pytest.importorskip("database.hand_store", reason="database/hand_store.py of #20 is not in this branch")
pytest.importorskip("database.cash_ledger", reason="database/cash_ledger.py of #4 is not in this branch")
pytest.importorskip("database.cash_feed", reason="database/cash_feed.py of #20 is not in this branch")
# (taken here, not imported below: where the module is not there, an import of it is sorted as another's - review 8188489259)
HostAdapter = pytest.importorskip("training.host_adapter", reason="training/host_adapter.py of #76 is not in this branch").HostAdapter
pytest.importorskip("training.wire_handover", reason="training/wire_handover.py of #72 is not in this branch")

from fractions import Fraction

from training.copy_evidence import Copy, Expected, Source
from training.ledger_audit import ON_RECORD, Earlier
from training.start_evidence import Seen
from training.t0_timing import CASE

from .test_cash_trial import SHA
from .test_cgroup_system import S
from .test_chunk_handover import Working
from .test_host_adapter import START, Sim, every_end_closed_once, starts
from .test_referee_rebuy_ledger import NET
from .test_t0_timing import SHA as TIMED_AT
from .test_table_handover_store import ran as timed
from .test_table_handover_store import written
from .test_trial_chain_store import TRAINED, Stored, cash_left, figures, receipt_lost
from .test_wired_entries_store import amiss

FILES = {"training/cash_trial.py": b"the trial\n" * 30_000, "training/t0_timing.py": b"the timing\n", "database/hand_store.py": b"the store\n"}
SEEN = Seen(True, True, True, True, True, simulated=True)  # what a made-up host shows: never the project's
JOURNALS = pytest.mark.parametrize("journal", ["DELETE", "WAL"])


def source(tmp_path, version):
    root = tmp_path / "copy"
    for path, data in FILES.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes(data)
    held = ((version, tuple((path, hashlib.sha256(data).hexdigest()) for path, data in FILES.items())),)
    return Source(Expected(held, (tuple(FILES), tuple(FILES)), simulated=True), Copy(str(root), simulated=True), SEEN)


class Hosted(HostAdapter):
    """The adapter on made-up operations, showing the fixtures' meters what the made-up host shows them."""

    def __init__(self, sim=None, **more):
        self.sim = sim or Sim(**more)
        super().__init__(self.sim, enabled=True)

    def start(self, path, step, args):
        channel = super().start(path, step, args)
        poll = channel.poll

        def polled(timeout_us):
            began, self.sim.until = self.sim.now, self.sim.now + timeout_us  # the made-up host's time goes by to here, no further
            event = poll(timeout_us)
            assert self.sim.now - began <= timeout_us  # no poll outlasts what it was given
            return event

        channel.poll = polled
        return channel

    used = property(lambda self: self.sim.used)
    members = property(lambda self: self.sim.members)
    now = property(lambda self: self.sim.now)
    failures = property(lambda self: self.sim.failures)


def permits(host, run_id):
    """Permits given over the channels of one run: channels and workers are made in the same order."""
    assert len(host.channels) == len(host.sim.workers)
    return [channel.end.permits for channel, worker in zip(host.channels, host.sim.workers, strict=True) if f"/{run_id}-" in worker.group]


def used(ms=41_340_000):
    return (*ON_RECORD, Earlier("cash", "earlier", SHA, "old", ms, True, source="a fixture"))


# ------------------------------------------------------------------------------------- the timing's two arms


@JOURNALS
@pytest.mark.parametrize("chunk", [1, 2])
def test_the_two_hands_of_the_case_arm_for_arm_with_files_read_and_workers_started_through_the_adapter(tmp_path, journal, chunk):
    host = Hosted(cost=S // 4, piece=4096)
    found, trials, files, _path, _ = timed(tmp_path, journal, chunk, host=host, evidence=source(tmp_path, TIMED_AT))
    assert host.failures == [] and (found.valid, found.reason, found.made_up) == (True, None, True)
    assert found.nets == (NET, NET) == (CASE.nets, CASE.nets) and found.difference == (0,) * 6 and found.hands == (2, 2)
    assert sum(NET) == -1200 and amiss(files) == [] and written(files) == [(2, 26), (2, 26)]
    assert found.cost_ms == (500, 500) == (trials[0][6], trials[1][6]) and found.used_ms == 1000  # a made-up 250 ms a hand
    assert permits(host, "speed-a") == permits(host, "speed-b") == [chunk] * (2 // chunk)
    assert starts(host.sim) == [START] * (2 * (2 // chunk))
    every_end_closed_once(host.sim)


# ---------------------------------------------------------------------------------------------- the first trial


@pytest.mark.parametrize("principal, journal, chunk, evaluated, left", [(39_999, "WAL", (4, 7), 171, 1_858_250),
                                                                         (40_000, "DELETE", (4, 180), 180, 1_858_160)])
def test_the_two_rows_of_the_trial_with_files_read_and_workers_started_through_the_adapter(tmp_path, principal, journal, chunk, evaluated, left):
    history = used()
    made = Stored(tmp_path, journal, given={"principal": principal}).handed(Hosted(piece=4096))
    try:
        more = {"measures": {**made.measures(chunk[0]), "history": history}, "evaluating": {**made.measures(chunk[1]), "history": history}}
        found, trials = made.run(chunk=chunk, evidence=source(tmp_path, SHA), **more)
        host = made.host
        assert (found.valid, found.reason, found.made_up) == (True, None, True) and [row[5] for row in trials] == [4, evaluated] and host.failures == []
        assert cash_left(made, history) == (True, left) and left == 43_200_000 - 41_340_000 - 10 * (4 + evaluated)
        bust = principal == 39_999
        assert permits(host, "run-t") == [4] and permits(host, "run-e") == ([7] * 24 + [3, 0] if bust else [180])
        short = [n for n, (stored, _) in enumerate(made.booked()[TRAINED:]) if len(stored) == 1]
        assert short == ([18, 19, 20, 72, 73, 74, 87, 88, 89] if bust else [])
        report = found.report
        assert (report["scored"], report["verdict"]) == (True, "insufficient_evidence")
        for arm in report["arms"].values():
            assert arm["bb100_planned"] == (Fraction(10382, 15) if bust else Fraction(27427, 40))
            assert (arm["completion"], arm["bust"]) == ((Fraction(9, 10), Fraction(1, 10)) if bust else (1, 0))
            assert arm["bb100_planned"] * 200 * 60 / 100 == (83056 if bust else 82281)
        every_end_closed_once(host.sim)
    finally:
        made.close()


def test_with_one_millisecond_more_used_nothing_is_registered_and_no_worker_made(tmp_path):
    history = used(41_340_001)
    made = Stored(tmp_path, "WAL").handed(Hosted())
    try:
        more = {"measures": {**made.measures(4), "history": history}, "evaluating": {**made.measures(180), "history": history}}
        found, trials = made.run(chunk=(4, 180), evidence=source(tmp_path, SHA), **more)
        assert (found.valid, found.report) == (False, None) and trials == [] and made.host.sim.workers == [] and made.host.channels == []
        assert found.reason.endswith(("share_exhausted", "share_short", "share_short_for_both")), found.reason
    finally:
        made.close()


# -------------------------------------------- the first evaluation chunk stored, its receipt lost, and a restart

TRAINING = ("cash:a", "stopped", 4, 500)
ENDS = {"the receipt lost": ("evaluation:step_failed", ("cash:a-evaluation", "failed", 7, 875)),
        "nothing after the receipt": ("evaluation:wall_limit", ("cash:a-evaluation", "stopped", 180, 59_000))}


@pytest.fixture(scope="module")
def reference(tmp_path_factory):
    """The same trial on the made-up host's queue, its first evaluation receipt lost: what seven hands leave in the books."""
    booked = {}
    for journal in ("DELETE", "WAL"):
        made = Stored(tmp_path_factory.mktemp(f"reference-{journal}"), journal).handed(Working(cost=S // 8))
        receipt_lost(made.host, 2)
        try:
            found, trials = made.run(chunk=(4, 7))
            assert (found.valid, found.reason, figures(trials)) == (False, "evaluation:step_failed", [TRAINING, ENDS["the receipt lost"][1]])
            booked[journal] = made.booked()
        finally:
            made.close()
    return booked


@JOURNALS
@pytest.mark.parametrize("what", sorted(ENDS))
def test_the_first_evaluation_chunk_stored_and_its_receipt_lost_is_not_played_again_on_a_restart(tmp_path, journal, what, reference):
    """Plan 8183214286 (4): seven permits of the evaluation given to a worker started through the adapter - three
    tables settled and their six hands written; the seventh hand is of a table not yet settled, and is not written
    - and its receipt never arrives: its end closed with nothing said, or the receipt said and then nothing, neither
    a word nor a close. The seven permits stay given and the six hands written, as the queue's host left them; what
    was used is booked once; the group is gone; no chunk follows and there is no report. Started again - under the same
    names, under others, files read again each time - nothing is made: no group, no worker, no hand."""
    reason, row = ENDS[what]
    first = lambda worker: worker.group.endswith("/run-e-1")
    host = Hosted(cost=S // 8, piece=4096)
    setattr(host.sim, "crash" if what == "the receipt lost" else "mute", first)
    made = Stored(tmp_path, journal).handed(host)
    try:
        found, trials = made.run(chunk=(4, 7), evidence=source(tmp_path, SHA))
        booked, left = made.booked(), cash_left(made, ())[1]
    finally:
        made.close()
    assert (found.valid, found.reason, found.report) == (False, reason, None) and figures(trials) == [TRAINING, row]
    assert permits(host, "run-t") == [4] and permits(host, "run-e") == [7] and len(host.channels) == 2  # no chunk after it
    assert booked == reference[journal] and sum(len(hands) for hands, _ in booked[TRAINED:]) == 6
    assert left == 43_200_000 - 500 - row[3] and host.sim.members[host.sim.workers[1].group] == []
    every_end_closed_once(host.sim)
    for runs, refused in ((("run-t", "run-e"), "training:run_started_before"), (("run-t2", "run-e2"), "training:trial_exists")):
        again = Stored(tmp_path, journal)
        if runs[0] != "run-t":
            again.renamed(*runs)
        again.handed(Hosted(cost=S // 8), runs)
        try:
            once_more, rows_again = again.run(chunk=(4, 7), evidence=source(tmp_path, SHA))
            assert (once_more.valid, once_more.reason, once_more.report) == (False, refused, None)
            assert again.host.channels == [] and again.host.sim.workers == [] and not [one for one in again.host.sim.log if one[0] in ("mkdir", "pipes", "fork")]
            assert figures(rows_again) == [TRAINING, row] and again.booked() == booked and cash_left(again, ())[1] == left
        finally:
            again.close()
