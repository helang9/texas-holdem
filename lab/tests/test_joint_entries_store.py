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
import sqlite3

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
from .test_entries_read import (
    at_return,
    drawn_from,
    evaluation_sent_otherwise,
    other_accounts,
    training_sent_otherwise,
    under_permit,
    workers_runs,
)
from .test_host_adapter import START, Sim, every_end_closed_once, starts
from .test_referee_rebuy_ledger import NET
from .test_t0_timing import SHA as TIMED_AT
from .test_t0_timing_store import (
    button_moved,
    cap_lowered,
    first_seat_another_s,
    first_stream_another,
)
from .test_table_handover_store import (
    another_button,
    another_stream,
    first_order,
    other_accounts_sent,
    streams_turned,
    written,
)
from .test_table_handover_store import ran as timed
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
        self.sim.shared = self._shared  # asked of these operations by their path; without an answer no call's wait is known (CASH-11A)

    def _shared(self, path):
        """What every child made for this path comes to: one worker, if any; None while it has not been waited for."""
        made = [worker for worker in self.sim.workers if worker.group == path]
        return None if any(not worker.reaped for worker in made) else sum(self.sim.waits(worker) for worker in made)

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


# ------------------------------------------------- where a table really writes, and to whose accounts (8189376659)

WRITES = ["two seats settled to each other's accounts", "the books of the table after it", "the books of a table of the other stage"]
WHEN = ["before the entry", "after the training's first hand", "after the training"]


def every_row(made):
    """All that every store and every ledger holds, file by file: every row of every table - the results seat by
    seat too, which a count of entries does not tell apart (review 8190219840)."""
    return rows_of(made.files)


def rows_of(files):
    found = []
    for pair in files:
        rows = []
        for path in pair:
            db = sqlite3.connect(path)
            try:
                names = [name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
                rows.append(tuple((name, tuple(sorted(db.execute(f"SELECT * FROM {name}"), key=repr))) for name in names))
            finally:
                db.close()
        found.append(tuple(rows))
    return found


def miswritten(made, when, what):
    """One table made to write elsewhere, where the table itself holds it: the scenarios, the listing, what each
    table noted of its making and the runs' own lists of books stay as they were."""
    run = made.evaluation if when == "after the training" else made.training
    at = 1 if when == "after the training's first hand" else 0
    flow = run._flows[at]
    if what == WRITES[0]:
        other_accounts(flow)
    elif what == WRITES[1]:
        after = run._flows[at + 1]
        flow._books, after._books = (flow._books[0], *after._books[1:3], flow._books[3]), (after._books[0], *flow._books[1:3], after._books[3])
    else:
        flow._books = (flow._books[0], *made.books[0 if when == "after the training" else TRAINED], flow._books[3])


@pytest.mark.usefixtures("stand_in_calls_here")  # calls made here, by no supervisor: no record of any
@pytest.mark.parametrize("path", ["called here", "through workers"])
@pytest.mark.parametrize("what", WRITES)
@pytest.mark.parametrize("when", WHEN)
def test_a_table_that_would_write_elsewhere_or_to_other_accounts_writes_nothing(tmp_path, when, what, path):
    """Review 8189376659, on real stores and ledgers: a table of the run's settling to other accounts, or writing
    into another table's files or the other stage's. Before the entry: nothing registered, nothing written
    anywhere. After the training's first hand: that hand and its table's files stay, nothing more - no second call,
    no update, no evaluation. After the training: its four tables stay as they were written and the evaluation
    gets no permit and writes nothing. Found before a hand is dealt on the table, not when the report is read."""
    made = Stored(tmp_path, "WAL")
    if path == "through workers":
        made.handed()
    try:
        assert made.training.prepared() is None and all(run.prepared() is None for run in made.evaluations.values())
        untouched = every_row(made)
        assert all(len(hands) == 0 for hands, _ in made.booked())
        first = 1 if when == WHEN[1] else 4
        stage = 0 if when == WHEN[1] else 1  # the call after which it is done
        call, done = made.watch[0].call, []

        def called(*args):
            said = call(*args)
            if not done:
                done.append(1)
                miswritten(made, when, what)
            return said

        if when == WHEN[0]:
            miswritten(made, when, what)
        else:
            made.watch[0].call = called
        history = used()
        found, trials = made.run(chunk=(first, 2), measures={**made.measures(first), "history": history},
                                 evaluating={**made.measures(2), "history": history}, evidence=source(tmp_path, SHA))
        booked = made.booked()
        changed = [n for n, (was, now) in enumerate(zip(untouched, every_row(made), strict=True)) if was != now]
        assert (found.valid, found.report) == (False, None), found.reason
        if when == WHEN[0]:
            assert found.reason == "training:inputs_changed" and trials == [] and changed == []
        elif when == WHEN[1]:
            assert found.reason.startswith("training:") and found.update_text is None and [row[5] for row in trials] == [1], (found.reason, trials)
            assert changed == [0] and len(booked[0][0]) == 1 and stage == 0
        else:
            assert found.reason == "evaluation:inputs_changed" and [row[5] for row in trials] == [4], (found.reason, trials)
            assert changed == list(range(TRAINED)) and all(len(hands) == 1 for hands, _ in booked[:TRAINED])
    finally:
        made.close()


@pytest.mark.parametrize("journal, chunk", [("WAL", 1), ("DELETE", 4)])
@pytest.mark.parametrize("what", [WRITES[0], WRITES[2]])
def test_a_table_changed_when_its_permit_is_given_writes_nothing_anywhere(tmp_path, journal, chunk, what):
    """Review 8190219840: the training's first permit given, and then its table would settle to other accounts, or
    into the evaluation's first files. The permit and what it used stay; not a row is written to any file, the
    evaluation's or its own; no further permit though the call was for four; no update, no evaluation."""
    made = Stored(tmp_path, journal)
    try:
        assert made.training.prepared() is None and all(run.prepared() is None for run in made.evaluations.values())
        untouched = every_row(made)
        given = under_permit(made.watch[0], 1, lambda: miswritten(made, WHEN[0], what))
        history = used()
        found, trials = made.run(chunk=(chunk, 2), measures={**made.measures(chunk), "history": history},
                                 evaluating={**made.measures(2), "history": history}, evidence=source(tmp_path, SHA))
        assert (found.valid, found.report, found.update_text) == (False, None, None) and found.reason.startswith("training:"), found.reason
        assert len(given) == 1 and [row[5:7] for row in trials] == [(1, 250)], trials
        assert every_row(made) == untouched
    finally:
        made.close()


@pytest.mark.usefixtures("stand_in_calls_here")  # calls made here, by no supervisor: no record of any
def test_accounts_changed_at_the_evaluation_s_second_permit_write_neither_of_its_table_s_hands(tmp_path):
    """... and at the second permit of the evaluation's first table: the training's four tables stay as written,
    both permits stay used, the table is not settled and neither of its hands is written; no report."""
    made = Stored(tmp_path, "DELETE")
    try:
        assert made.training.prepared() is None and all(run.prepared() is None for run in made.evaluations.values())
        untouched = every_row(made)
        given = under_permit(made.watch[1], 2, lambda: other_accounts(made.evaluation._flows[0]))
        history = used()
        found, trials = made.run(chunk=(4, 2), measures={**made.measures(4), "history": history},
                                 evaluating={**made.measures(2), "history": history}, evidence=source(tmp_path, SHA))
        assert (found.valid, found.report) == (False, None) and found.reason.startswith("evaluation:"), found.reason
        assert len(given) == 2 and [row[5] for row in trials] == [4, 2]
        now = every_row(made)
        assert [n for n, (was, is_) in enumerate(zip(untouched, now, strict=True)) if was != is_] == list(range(TRAINED))
    finally:
        made.close()


@pytest.mark.parametrize("path", ["called here", "through workers"])
@pytest.mark.parametrize("what", ["into the training's first files", "the first two tables' files in each other's place"])
@pytest.mark.parametrize("end", ["trial", "parent"])
def test_an_evaluation_table_set_to_write_elsewhere_before_the_entry_uses_nothing_of_the_training_s(tmp_path, end, what, path):
    """Review 8190219840: before the entry, a table of either evaluation - the one that will be run or the other -
    holds other files than its place's. Nothing is registered, no permit, no update, not a row written."""
    made = Stored(tmp_path, "WAL")
    if path == "through workers":
        made.handed()
    try:
        assert made.training.prepared() is None and all(run.prepared() is None for run in made.evaluations.values())
        untouched = every_row(made)
        flows = made.evaluations[end]._flows
        first, second = flows[0], flows[1]
        if what.startswith("into"):
            first._books = (first._books[0], *made.books[0], first._books[3])
        else:
            first._books, second._books = (first._books[0], *second._books[1:3], first._books[3]), (second._books[0], *first._books[1:3], second._books[3])
        history = used()
        found, trials = made.run(chunk=(4, 2), measures={**made.measures(4), "history": history},
                                 evaluating={**made.measures(2), "history": history}, evidence=source(tmp_path, SHA))
        assert (found.valid, found.report, found.update_text, found.reason) == (False, None, None, "evaluation:inputs_changed"), found.reason
        assert trials == [] and every_row(made) == untouched
    finally:
        made.close()


# -------------------------------------------------------------- the worker's own tables, on real files (8191179345)

HOSTS = ["the queue's host", "the adapter over the wire"]


def handed_to(made, host):
    return made.handed() if host == HOSTS[0] else made.handed(Hosted(piece=4096))


@pytest.mark.parametrize("host, journal", [(HOSTS[0], "WAL"), (HOSTS[1], "DELETE")])
@pytest.mark.parametrize("what", [WRITES[0], WRITES[1]])
def test_a_worker_s_training_table_changed_under_its_permit_writes_nothing_anywhere(tmp_path, monkeypatch, host, journal, what):
    """Review 8191179345: the table that writes is the worker's, made from the order. The training's first permit
    given, it would settle to other accounts, or into the next table's files. One permit and its 10 ms stay; not a
    row is written to any file; no second permit though four were asked for; no update, no evaluation."""
    made = handed_to(Stored(tmp_path, journal), host)
    try:
        untouched = every_row(made)
        runs = workers_runs(monkeypatch)

        def change():
            flows = runs[-1].flows
            if what == WRITES[0]:
                other_accounts(flows[0])
            else:
                flows[0]._books = (flows[0]._books[0], *flows[1]._books[1:3], flows[0]._books[3])

        given = under_permit(made.watch[0], 1, change)
        history = used()
        found, trials = made.run(chunk=(4, 2), measures={**made.measures(4), "history": history},
                                 evaluating={**made.measures(2), "history": history}, evidence=source(tmp_path, SHA))
        assert (found.valid, found.report, found.update_text) == (False, None, None) and found.reason.startswith("training:"), found.reason
        assert len(given) == 1 and [row[5:7] for row in trials] == [(1, 10)], trials
        assert every_row(made) == untouched and len(runs) == 1
    finally:
        made.close()


@pytest.mark.parametrize("host, journal", [(HOSTS[0], "WAL"), (HOSTS[1], "DELETE")])
@pytest.mark.parametrize("chunk, nth", [(2, 1), (2, 2), (1, 2)])
def test_a_worker_s_evaluation_table_changed_under_a_permit_writes_neither_of_its_hands(tmp_path, monkeypatch, host, journal, chunk, nth):
    """... and the evaluation's first table, of two hands, at its first permit or its second - in one call, or in
    the second of two, where the worker's table is one gone on with from a receipt. The training's four tables and
    their 40 ms stay; the one or two permits given stay; neither hand of the table is written; no report."""
    made = handed_to(Stored(tmp_path, journal), host)
    try:
        untouched = every_row(made)
        runs = workers_runs(monkeypatch)
        given = under_permit(made.watch[1], nth, lambda: other_accounts(runs[-1].flows[0]))
        history = used()
        found, trials = made.run(chunk=(4, chunk), measures={**made.measures(4), "history": history},
                                 evaluating={**made.measures(chunk), "history": history}, evidence=source(tmp_path, SHA))
        assert (found.valid, found.report) == (False, None) and found.reason.startswith("evaluation:"), found.reason
        assert len(given) == nth and [row[5:7] for row in trials] == [(4, 40), (nth, 10 * nth)], trials
        assert [n for n, (was, now) in enumerate(zip(untouched, every_row(made), strict=True)) if was != now] == list(range(TRAINED))
    finally:
        made.close()


# -------------------------------------------------------------- what is sent, on real files (review 8191996874)


def ran(made, tmp_path, chunk):
    history = used()
    return made.run(chunk=chunk, measures={**made.measures(chunk[0]), "history": history},
                    evaluating={**made.measures(chunk[1]), "history": history}, evidence=source(tmp_path, SHA))


@pytest.mark.parametrize("host, journal", [(HOSTS[0], "WAL"), (HOSTS[1], "DELETE")])
@pytest.mark.parametrize("end", ["trial", "parent"])
def test_an_evaluation_that_would_be_sent_with_other_accounts_before_the_entry_uses_nothing(tmp_path, end, host, journal):
    """The plans an evaluation holds to be sent are not the tables it holds: one of them put anew before the entry,
    two seats' accounts each other's, the tables as they were. Nothing registered, no permit, no update, not a row."""
    made = handed_to(Stored(tmp_path, journal), host)
    try:
        assert made.training.prepared() is None and all(run.prepared() is None for run in made.evaluations.values())
        untouched = every_row(made)
        evaluation_sent_otherwise(made.evaluations[end])
        found, trials = ran(made, tmp_path, (4, 2))
        assert (found.valid, found.report, found.update_text, found.reason) == (False, None, None, "evaluation:inputs_changed"), found.reason
        assert trials == [] and every_row(made) == untouched
    finally:
        made.close()


@pytest.mark.parametrize("host, journal, chunk, stage, nth, hands", [
    (HOSTS[1], "DELETE", (4, 2), 0, 1, [(4, 40)]), (HOSTS[1], "DELETE", (2, 2), 0, 2, [(4, 40)]),
    (HOSTS[0], "WAL", (4, 1), 1, 1, [(4, 40), (1, 10)])])
def test_an_evaluation_that_would_be_sent_with_other_accounts_later_writes_none_of_its_tables(tmp_path, host, journal, chunk, stage, nth, hands):
    """... put anew when the training's last call is back, or the evaluation's first: what was used stays, the
    training's four tables stay, no further permit, and not a row in any of the evaluation's files; no report."""
    made = handed_to(Stored(tmp_path, journal), host)
    try:
        untouched = every_row(made)
        at_return(made.watch[stage], nth, lambda: evaluation_sent_otherwise(made.evaluation))
        found, trials = ran(made, tmp_path, chunk)
        assert (found.valid, found.report) == (False, None), found.reason
        assert [row[5:7] for row in trials] == hands, trials
        assert [n for n, (was, now) in enumerate(zip(untouched, every_row(made), strict=True)) if was != now] == list(range(TRAINED))
    finally:
        made.close()


@pytest.mark.parametrize("host, journal", [(HOSTS[0], "WAL"), (HOSTS[1], "DELETE")])
def test_a_training_that_would_be_sent_with_other_accounts_writes_no_further_table(tmp_path, host, journal):
    """... and the training's second scenario and plan, when its first call - of one table - is back: one permit and
    its 10 ms, the first table as written and no other; no update, no evaluation."""
    made = handed_to(Stored(tmp_path, journal), host)
    try:
        untouched = every_row(made)
        at_return(made.watch[0], 1, lambda: training_sent_otherwise(made.training))
        found, trials = ran(made, tmp_path, (1, 2))
        assert (found.valid, found.report, found.update_text) == (False, None, None) and found.reason.startswith("training:"), found.reason
        assert [row[5:7] for row in trials] == [(1, 10)], trials
        assert [n for n, (was, now) in enumerate(zip(untouched, every_row(made), strict=True)) if was != now] == [0]
    finally:
        made.close()


# -------------------------------------------------------------- the timing's first order (review 8192913512)


def never_begun(tmp_path, journal, chunk, files, arm):
    """The arm that failed holds, table for table and row for row, what files just made hold - and arm a, when it
    is arm b that failed, what arm a of the case run whole holds: every account's rows (review 8194249020)."""
    from .test_referee_rebuy_ledger_store import fresh

    (tmp_path / "made-anew").mkdir()
    fresh(tmp_path / "made-anew", journal)
    anew = rows_of([(str(tmp_path / "made-anew" / "hands.db"), str(tmp_path / "made-anew" / "ledger.db"))])
    assert rows_of(files[arm:arm + 1]) == anew
    if arm:
        (tmp_path / "whole").mkdir()
        found, _, whole, _path, _ = timed(tmp_path / "whole", journal, chunk, host=Working(cost=S // 4), evidence=source(tmp_path, TIMED_AT))
        assert found.valid is True and rows_of(files[:1]) == rows_of(whole[:1])


@pytest.mark.parametrize("over, journal, chunk, arm", [("the queue's host", "WAL", 2, 0), ("the adapter over the wire", "DELETE", 1, 1),
                                                       ("the adapter over the wire", "WAL", 2, 1), ("the queue's host", "DELETE", 1, 0)])
@pytest.mark.parametrize("change", [another_stream, streams_turned, other_accounts_sent, another_button])
def test_an_arm_of_the_timing_whose_first_order_would_say_another_table_starts_no_worker(tmp_path, over, journal, chunk, arm, change):
    """What the arm's run holds to be sent - a seat's stream, the streams' order, two seats' accounts, the button -
    changed before the arm's first call is handed on, the entry's table, list, permits and receipts as they were.
    No worker is started for the arm and no leave given; its files hold nothing, account by account; no valid
    result. Arm a's failing starts no arm b; arm b's leaves arm a's two hands, read to be the case's, and 500 ms."""
    host = Working(cost=S // 4) if over == "the queue's host" else Hosted(cost=S // 4, piece=4096)
    found, trials, files, _path, _ = timed(tmp_path, journal, chunk, host=host, evidence=source(tmp_path, TIMED_AT),
                                           reading=lambda host: first_order(host, arm, change))
    assert found.valid is False and found.cost_ms == () and found.nets == () and found.reason.startswith("ab"[arm] + ":"), found.reason
    assert written(files) == [(2, 26), (0, 0)][1 - arm:] + [(0, 0)] * (1 - arm)
    assert [row[5:7] for row in trials] == [(2, 500), (0, 0)][1 - arm:], trials
    never_begun(tmp_path, journal, chunk, files, arm)
    assert len(getattr(host, "channels", getattr(getattr(host, "sim", None), "channels", ()))) in (0, arm * (2 // chunk))
    for number, (store, ledger) in enumerate(files):
        for path in (store, ledger):
            db = sqlite3.connect(path)
            try:
                rows = sum(db.execute(f"SELECT count(*) FROM {name}").fetchone()[0]
                           for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'") if name in ("hands", "events", "entries"))
            finally:
                db.close()
            assert (rows > 0) == (number < arm), (number, path, rows)


# -------------------------------------------------------------- after the permit, at the worker's table (8193721090)


def another_stream_seated(flow):
    from random import Random

    flow._deal.agents[0]._stream = Random(107)


@pytest.mark.parametrize("over, journal, chunk, arm", [("the queue's host", "WAL", 2, 1), ("the adapter over the wire", "DELETE", 1, 0)])
@pytest.mark.parametrize("change", [drawn_from, another_stream_seated])
def test_a_seat_s_stream_changed_at_the_worker_when_the_arm_s_first_permit_is_given_deals_nothing(tmp_path, monkeypatch, over, journal, chunk, arm, change):
    """The order, the seeds it names, the permit and the receipt as they were: at the worker's own table, the first
    permit given, a seat's stream is drawn from once more or is another. The hand is not dealt and the arm's table
    not written; one permit and its 250 ms stay; no valid result. Arm b's failing leaves arm a's two hands."""
    host = Working(cost=S // 4) if over == "the queue's host" else Hosted(cost=S // 4, piece=4096)
    runs = workers_runs(monkeypatch)

    def reading(host):
        watch = host.watch[arm]
        if not getattr(watch, "wrapped", False):
            watch.wrapped = True
            under_permit(watch, 1, lambda: change(runs[-1].flow))

    found, trials, files, _path, _ = timed(tmp_path, journal, chunk, host=host, evidence=source(tmp_path, TIMED_AT), reading=reading)
    assert found.valid is False and found.cost_ms == () and found.nets == (), found.reason
    assert [row[5:7] for row in trials] == [(2, 500), (1, 250)][1 - arm:], trials
    assert written(files) == [(2, 26), (0, 0)][1 - arm:] + [(0, 0)] * (1 - arm)


@pytest.mark.parametrize("stage, hands", [(0, [(1, 10)]), (1, [(4, 40), (1, 10)])])
def test_a_seat_s_stream_drawn_from_at_the_worker_when_the_stage_s_first_permit_is_given_deals_nothing(tmp_path, monkeypatch, stage, hands):
    """... and in the trial of 4 and 180 hands: the training's first permit - one permit, 10 ms, no update, no
    evaluation, not a row; the evaluation's - the training's four tables and its update stay, one permit, 10 ms,
    not a row in the evaluation's files, no report."""
    made = handed_to(Stored(tmp_path, "WAL", given={"principal": 40_000}), HOSTS[0])
    try:
        untouched = every_row(made)
        runs = workers_runs(monkeypatch)
        given = under_permit(made.watch[stage], 1, lambda: drawn_from(runs[-1].flows[0]))
        found, trials = ran(made, tmp_path, (4, 180))
        assert (found.valid, found.report) == (False, None) and (found.update_text is None) == (stage == 0), found.reason
        assert len(given) == 1 and [row[5:7] for row in trials] == hands, trials
        assert [n for n, (was, now) in enumerate(zip(untouched, every_row(made), strict=True)) if was != now] == list(range(TRAINED))[:4 * stage]
    finally:
        made.close()


# -------------------------------------------------------------- the hands after the first, at the worker (8194249020)


def later_seed_another(flow):
    flow._seeds = (60, 62)


def later_seed_gone(flow):
    flow._seeds = (60,)


@pytest.mark.parametrize("over, journal", [("the queue's host", "WAL"), ("the adapter over the wire", "DELETE")])
@pytest.mark.parametrize("arm", [0, 1])
@pytest.mark.parametrize("change", [later_seed_another, later_seed_gone])
def test_an_arm_whose_later_seeds_are_changed_at_the_worker_under_its_first_permit_writes_nothing(tmp_path, monkeypatch, over, journal, arm, change):
    """Two hands to a call; the worker's table, its first permit given, is to deal its second hand from another
    seed, or has none - the order and the list say 60 and 61. One permit and its 250 ms stay, no second; the arm's
    files are as files just made; arm a, when arm b fails, is the case's arm a row for row."""
    host = Working(cost=S // 4) if over == "the queue's host" else Hosted(cost=S // 4, piece=4096)
    runs = workers_runs(monkeypatch)

    def reading(host):
        watch = host.watch[arm]
        if not getattr(watch, "wrapped", False):
            watch.wrapped = True
            under_permit(watch, 1, lambda: change(runs[-1].flow))

    found, trials, files, _path, _ = timed(tmp_path, journal, 2, host=host, evidence=source(tmp_path, TIMED_AT), reading=reading)
    assert found.valid is False and found.cost_ms == () and found.nets == (), found.reason
    assert [row[5:7] for row in trials] == [(2, 500), (1, 250)][1 - arm:], trials
    monkeypatch.undo()
    never_begun(tmp_path, journal, 2, files, arm)


@pytest.mark.parametrize("over, journal", [("the queue's host", "WAL"), ("the adapter over the wire", "DELETE")])
@pytest.mark.parametrize("arm", [0, 1])
def test_a_seat_s_stream_drawn_from_at_the_worker_between_an_arm_s_two_calls_gets_no_second_permit(tmp_path, monkeypatch, over, journal, arm):
    """A hand to a call: the worker of the arm's second call has taken the first hand over from its receipt, and
    before it goes on a seat's stream is drawn from once more. The second hand goes on from what the first left or
    is not dealt: no second permit, the arm not settled, no valid result - not a valid timing of no difference."""
    from training import chunk_handover

    host = Working(cost=S // 4) if over == "the queue's host" else Hosted(cost=S // 4, piece=4096)
    own, made = chunk_handover._run_of, []

    def run_of(order, opened):
        run = own(order, opened)
        made.append(run)
        if len(made) == 2 * arm + 2:
            drawn_from(run.flow)
        return run

    monkeypatch.setattr(chunk_handover, "_run_of", run_of)
    found, trials, files, _path, _ = timed(tmp_path, journal, 1, host=host, evidence=source(tmp_path, TIMED_AT))
    assert found.valid is False and found.cost_ms == () and found.nets == (), found.reason
    assert [row[5:7] for row in trials] == [(2, 500), (1, 250)][1 - arm:], trials
    monkeypatch.undo()
    never_begun(tmp_path, journal, 1, files, arm)


# -------------------------------------------------------------- a table put in the place of the one gone on with (8195055113)


def later_seed_of_another_kind(flow):
    flow._seeds = (60, 61.0)


@pytest.mark.parametrize("over, journal", [("the queue's host", "WAL"), ("the adapter over the wire", "DELETE")])
@pytest.mark.parametrize("arm", [0, 1])
@pytest.mark.parametrize("how", ["copied flat and drawn from", "copied flat"])
def test_a_flat_copy_put_in_the_place_of_the_worker_s_table_between_an_arm_s_two_calls_gets_no_second_permit(tmp_path, monkeypatch, over, journal, arm, how):
    """The worker of the arm's second call has taken the first hand over; then its table is a flat copy of that
    table - and a seat's stream is drawn from once more. Nothing is noted of the copy: it is not gone on with,
    whether it was drawn from or not. No second permit, the arm not settled, no valid result."""
    import copy

    from training import chunk_handover

    host = Working(cost=S // 4) if over == "the queue's host" else Hosted(cost=S // 4, piece=4096)
    own, made = chunk_handover._run_of, []

    def run_of(order, opened):
        run = own(order, opened)
        made.append(run)
        if len(made) == 2 * arm + 2:
            run._flow = copy.copy(run.flow)
            if how.endswith("drawn from"):
                drawn_from(run.flow)
        return run

    monkeypatch.setattr(chunk_handover, "_run_of", run_of)
    found, trials, files, _path, _ = timed(tmp_path, journal, 1, host=host, evidence=source(tmp_path, TIMED_AT))
    assert found.valid is False and found.cost_ms == () and found.nets == (), found.reason
    assert [row[5:7] for row in trials] == [(2, 500), (1, 250)][1 - arm:], trials
    monkeypatch.undo()
    never_begun(tmp_path, journal, 1, files, arm)


@pytest.mark.parametrize("over, journal", [("the queue's host", "WAL"), ("the adapter over the wire", "DELETE")])
@pytest.mark.parametrize("arm", [0, 1])
def test_a_later_seed_of_another_kind_at_the_worker_under_the_first_permit_gets_no_second(tmp_path, monkeypatch, over, journal, arm):
    """61.0 where the schedule says 61: equal, and not it. One permit and its 250 ms, as for any other schedule."""
    host = Working(cost=S // 4) if over == "the queue's host" else Hosted(cost=S // 4, piece=4096)
    runs = workers_runs(monkeypatch)

    def reading(host):
        watch = host.watch[arm]
        if not getattr(watch, "wrapped", False):
            watch.wrapped = True
            under_permit(watch, 1, lambda: later_seed_of_another_kind(runs[-1].flow))

    found, trials, files, _path, _ = timed(tmp_path, journal, 2, host=host, evidence=source(tmp_path, TIMED_AT), reading=reading)
    assert found.valid is False and found.cost_ms == () and found.nets == (), found.reason
    assert [row[5:7] for row in trials] == [(2, 500), (1, 250)][1 - arm:], trials
    monkeypatch.undo()
    never_begun(tmp_path, journal, 2, files, arm)


# -------------------------------------------------------------- the worker's table as it is prepared (8195947181)


def as_the_worker_prepares(monkeypatch, arm, change):
    """`change(flow)` when the worker of the arm's first call prepares the table it made from the order - the
    entry's own table, the order and what it says the table is made with as they were."""
    from training import t0_timing, table_run

    made, own, done = t0_timing.TableRun, table_run.TableRun.prepared, []
    here = []

    def entry_s(*args, **more):
        here.append(made(*args, **more))
        return here[-1]

    def prepared(self):
        if not done and self._trial_id == f"speed:t0-{'ab'[arm]}" and all(self is not one for one in here):
            done.append(1)
            change(self.flow)
        return own(self)

    monkeypatch.setattr(t0_timing, "TableRun", entry_s)
    monkeypatch.setattr(table_run.TableRun, "prepared", prepared)
    return done


@pytest.mark.parametrize("over, journal", [("the queue's host", "WAL"), ("the adapter over the wire", "DELETE")])
@pytest.mark.parametrize("arm", [0, 1])
@pytest.mark.parametrize("change", [button_moved, first_seat_another_s, first_stream_another, cap_lowered])
def test_a_worker_s_table_that_is_not_the_order_s_as_it_is_prepared_gets_no_permit(tmp_path, monkeypatch, over, journal, arm, change):
    """The order says the case; the table the worker made of it holds another button, first seat, first stream or
    cap as it is prepared. What the table opens as was said from the order before: it is not begun, no permit is
    given, the arm's files are files just made and there is no valid result - not, with stream 107 for 101, a
    valid timing of no difference. Arm b's failing leaves arm a the case's, row for row."""
    host = Working(cost=S // 4) if over == "the queue's host" else Hosted(cost=S // 4, piece=4096)
    done = as_the_worker_prepares(monkeypatch, arm, change)
    found, trials, files, _path, _ = timed(tmp_path, journal, 2, host=host, evidence=source(tmp_path, TIMED_AT))
    assert done == [1] and found.valid is False and found.cost_ms == () and found.nets == (), found.reason
    assert [row[5:7] for row in trials] == [(2, 500), (0, 0)][1 - arm:], trials
    monkeypatch.undo()
    never_begun(tmp_path, journal, 2, files, arm)
