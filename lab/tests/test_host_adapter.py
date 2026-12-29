"""CASH-08C: the host adapter on made-up operations - control-group files in a dict, byte ways in queues, workers
that are threads of this process, a clock that is a number.

Issue #1, plan 8183214286 (3). No process is started, no pipe made, nothing of the machine read or timed.
"""

import queue
import threading

import pytest

from training.cgroup_system import CgroupSystem
from training.chunk_handover import WORK
from training.chunk_handover import work as real_work
from training.group_supervisor import REQUIRED, GroupSupervisor
from training.host_adapter import OPS, HostAdapter, NotEnabled, StartFailed
from training.wire_handover import decode, serve

from .test_cgroup_system import ROOT, S
from .test_chunk_handover import handed

START = ["pipes", "fork", "join", "procs", "confine", "state", "close_fd", "close_fd", "release"]
# Review 8184309218 (4): the trial's settling and plans here are `handed`'s stand-ins, as in test_chunk_handover.py -
# asked for by each test that runs the trial, and by no other. The real question is 08D's, on the real books.
trial = pytest.mark.usefixtures("stand_in_books")


def every_end_closed_once(sim):
    """Every end ever made was closed by this process, and none twice."""
    counted = {}
    for name, *more in sim.log:
        if name == "close_fd":
            counted[more[0]] = counted.get(more[0], 0) + 1
    assert set(counted) == set(range(10, sim.fds)) and set(counted.values()) <= {1}, counted


class Worker:
    def __init__(self, pid, ends):
        self.pid, self.ends, self.group, self.exited, self.reaped = pid, ends, None, False, False
        self.cores, self.network, self.environ, self.ran = (0, 1, 2, 3), True, ("PATH", "HOME", "API_KEY"), []


class Sim:
    """Made-up operations. `cost` is counted to a worker's group for each hand it is permitted; `take(data)` says how
    much of a write goes down; `piece` cuts what a worker writes; `at[name]` is called as that operation is made
    (and may raise, or change what it finds)."""

    def __init__(self, cost=S // 100, piece=0, take=None, waits=None, **at):
        self.files = {ROOT + "/cgroup.subtree_control": "cpu memory\n", ROOT + "/cgroup.procs": "", ROOT + "/cpu.stat":
                      "usage_usec 0\nuser_usec 0\n", ROOT + "/cgroup.kill": "", ROOT + "/cgroup.events": "populated 0\n"}
        self.cost, self.piece, self.take, self.at, self.waits = cost, piece, take or len, at, waits or (lambda worker: self.used.get(worker.group, 0))
        self.now, self.used, self.members, self.log, self.workers, self.ways, self.fds = 5 * S, {}, {}, [], [], {}, 10
        self.own, self.others, self.failures, self.stubborn, self.lingers, self.wait = 1.0, 0.0, [], False, False, S
        self.core, self.closed, self.crash, self.dead = (0,), set(), None, None  # `crash(worker)`: gone at its first receipt
        self.until, self.silent, self.mute = self.now, False, None  # `mute(worker)`: say nothing after the receipt, and stay

    def _op(self, name, *more):
        self.log.append((name, *more))
        if name in self.at:
            self.at[name](self, *more)

    # ---- the files of the groups
    def read_file(self, path):
        folder, _, name = path.rpartition("/")
        if name == "cgroup.procs" and folder in self.used:
            self._op("procs", folder)
        if folder in self.used:
            if name == "cpu.stat":
                self._op("cpu.stat", folder)
                return f"usage_usec {self.used[folder]}\nuser_usec 1\nsystem_usec 1\n"
            if name == "cgroup.events":
                return f"populated {1 if self.members[folder] else 0}\nfrozen 0\n"
            if name == "cgroup.procs":
                return "".join(f"{pid}\n" for pid in self.members[folder])
        return self.files[path]

    def write_file(self, path, text):
        folder, _, name = path.rpartition("/")
        assert name == "cgroup.kill" and text == "1" and folder in self.used
        self._op("kill", folder)
        if not self.stubborn:
            self.members[folder] = []
            for worker in self.workers:
                if worker.group == folder:
                    worker.exited = True
                    self.ways[worker.ends[0]].put(None)

    def exists(self, path):
        return path in self.files or path in self.used

    def mkdir(self, path):
        self._op("mkdir", path)
        assert path not in self.used
        self.used[path], self.members[path] = 0, []

    def affinity(self):
        return self.core

    def environ(self):
        return ("PATH", "HOME", "LANG")

    def network(self):
        return False

    def clock_us(self):
        return self.now

    # ---- a start
    def pipes(self):
        self._op("pipes")
        ends = tuple(range(self.fds, self.fds + 4))
        self.fds += 4
        self.ways[ends[0]] = self.ways[ends[1]] = queue.Queue()  # down: read, write
        self.ways[ends[2]] = self.ways[ends[3]] = queue.Queue()  # up: read, write
        self.down = {ends[1]: b""}
        return ends

    def fork(self, keep):
        self._op("fork", keep)
        self.workers.append(Worker(100 + len(self.workers), keep))
        return self.workers[-1]

    def join(self, path, worker):
        self._op("join", path)
        self.members[path].append(worker.pid)
        worker.group = path

    def confine(self, worker):
        self._op("confine")
        worker.cores, worker.network, worker.environ = self.core, False, ()

    def state(self, worker):
        self._op("state")
        return {"group": worker.group, "cores": worker.cores, "network": worker.network, "environ": worker.environ}

    def close_fd(self, fd):
        self.closed.add(fd)
        self._op("close_fd", fd)
        if any(fd == worker.ends[0] + 1 for worker in self.workers) or fd in self.down:  # the supervisor's writing end
            self.ways[fd].put(None)

    def discard(self, worker):
        self._op("discard", worker.pid)
        assert worker.ran == []
        worker.exited = True
        for path in self.members:
            self.members[path] = [pid for pid in self.members[path] if pid != worker.pid]

    def release(self, worker, step):
        self._op("release", step)
        assert step == WORK and worker.group is not None
        run_id = worker.group.rpartition("/")[2].rpartition("-")[0]
        down, up = self.ways[worker.ends[0]], self.ways[worker.ends[1]]
        worker.ran.append((worker.group, worker.cores, worker.network, worker.environ))  # what it runs as
        if worker.group is None or not 0 <= worker.cores[0] < 4096:
            return  # (made up) nothing can run so

        def read():
            try:
                return down.get(timeout=0.002)
            except queue.Empty:
                return b""

        def write(data):
            if self.silent is worker or self.dead is worker:
                return
            if self.crash is not None and self.crash(worker) and b'"kind":"receipt"' in data:
                self.dead = worker  # its end closes with nothing said: what it did never arrives
                up.put(None)
                return
            if self.mute is not None and self.mute(worker) and b'"kind":"receipt"' in data:
                self.silent = worker  # its hands are written and its receipt said: from here on, nothing
            for start in range(0, len(data), self.piece or len(data) or 1):
                up.put(data[start:start + (self.piece or len(data))])

        def run():
            failed = serve(read, write, run_id, real_work)
            if failed is not None:
                self.failures.append(failed)
            if self.silent is worker:
                return  # neither a word nor a close: it hangs
            if not self.lingers:
                worker.exited = True
                self.members[worker.group] = [pid for pid in self.members[worker.group] if pid != worker.pid]
            up.put(None)

        threading.Thread(target=run, daemon=True).start()

    # ---- the two ends
    def waited(self):
        """A try that got nothing: time goes by, and never past the poll's own."""
        self.now += max(1, min(self.wait, self.until - self.now))

    def read_fd(self, fd):
        try:
            return self.ways[fd].get(timeout=0.002)
        except queue.Empty:
            if self.silent is not False:
                self.waited()
            return b""

    def write_fd(self, fd, data):
        self._op("write_fd", fd)
        took = self.take(data)
        if took == 0:
            self.waited()
            return 0
        self.ways[fd].put(data[:took])
        worker = next(one for one in self.workers if one.ends[0] + 1 == fd)
        held = self.down.setdefault(fd, b"") + data[:took]
        *whole, self.down[fd] = held.split(b"\n")
        for line in whole:
            said = decode(line)
            if said["kind"] == "permit" and said["yes"]:  # a hand permitted: its made-up cost, counted to the group
                self.used[worker.group] += self.cost
                self.now += self.cost
        return took

    def reap(self, worker):
        self._op("reap", worker.pid)
        if not worker.exited:
            return None
        worker.reaped = True
        return self.waits(worker)

    def meter(self):
        """This process's own count, and its children's: others, and the workers it has waited for."""
        return self.own, self.others + sum(self.waits(worker) for worker in self.workers if worker.reaped) / S


def chain(tmp_path, sim, name="wire", **more):
    (tmp_path / name).mkdir(exist_ok=True)
    adapter = HostAdapter(sim, enabled=True, **more)
    adapter.shown, start = True, adapter.start

    def started(path, step, args):
        channel = start(path, step, args)
        poll = channel.poll

        def polled(timeout_us):
            began, sim.until = sim.now, sim.now + timeout_us
            event = poll(timeout_us)
            assert sim.now - began <= timeout_us  # no poll outlasts what it was given
            return event

        channel.poll = polled
        return channel

    adapter.start = started
    made = handed(tmp_path / name, host=adapter)
    made.measures = lambda chunk: {"meter": sim.meter, "outer_meter": sim.meter, "clock": lambda: sim.now / S, "cores": lambda: 1, "chunk": chunk}
    return made, adapter


def starts(sim):
    """The operations of each start, in order, up to where it ended or was broken off: without the bytes that
    went down meanwhile, and of the closing only that of the worker's two ends."""
    found, one = [], None
    for name, *more in sim.log:
        if name == "pipes":
            one = []
            found.append(one)
        elif name in ("discard", "kill") or (one is not None and len(one) == len(START)):
            one = None
        if one is not None and name in START and (name != "close_fd" or (more[0] % 4 in (2, 1) and "state" in one)):
            one.append(name)
    return found


# ------------------------------------------------------------------------------------------------- off by default


def test_off_by_default_nothing_is_asked_of_the_operations():
    sim = Sim()
    calls = (("read", ROOT + "/cpu.stat"), ("write", ROOT + "/cgroup.kill", "1"), ("exists", ROOT), ("mkdir", ROOT + "/x"), ("affinity",), ("environ",),
             ("network",), ("clock_us",), ("waited", ROOT + "/x"), ("start", ROOT + "/run-1-1", WORK, ("text",)))
    for adapter in (HostAdapter(sim), HostAdapter(sim, enabled=1), HostAdapter(sim, enabled="yes"), HostAdapter(object(), enabled=True)):
        for name, *more in calls:
            with pytest.raises(NotEnabled):
                getattr(adapter, name)(*more)
        system = CgroupSystem(adapter, root=ROOT, run_id="run-1", enabled=True)
        assert system.missing() == REQUIRED and GroupSupervisor(system, "t", "v", "run-1").ready() is False
    assert sim.log == [] and sim.workers == [] and len(OPS) == 19


# ---------------------------------------------------------------------------------------- the order of a start


@trial
def test_a_worker_is_in_its_group_confined_and_checked_before_it_runs_anything(tmp_path):
    sim = Sim()
    made, _adapter = chain(tmp_path, sim)
    found, _trials = made.run(chunk=(4, 30))
    assert found.valid is True and sim.failures == [] and len(sim.workers) == 1 + 6
    assert starts(sim) == [START] * 7  # each start: joined and seen in its group, then confined and seen so, then released
    for worker in sim.workers:
        assert worker.ran == [(worker.group, (0,), False, ())] and worker.group.startswith(ROOT + "/run-")
    assert len({worker.group for worker in sim.workers}) == 7  # a group of its own, each
    every_end_closed_once(sim)  # 28 ends: the reading ends too, when each channel was done


@trial
@pytest.mark.parametrize("piece, take", [(0, None), (4096, None), (5, lambda data: min(len(data), 3)), (0, lambda data: min(len(data), 227))],
                         ids=["whole", "4096 bytes", "five up, three down", "227 down"])
def test_the_trial_through_the_adapter_is_the_trial_through_the_queue(tmp_path, piece, take):
    (tmp_path / "queue").mkdir()
    plain = handed(tmp_path / "queue")
    wanted, rows = plain.run(chunk=(4, 30))
    sim = Sim(piece=piece, take=take)
    made, adapter = chain(tmp_path, sim)
    found, trials = made.run(chunk=(4, 30))
    assert wanted.valid is True and found.valid is True and sim.failures == []
    assert (found.update_text, found.report) == (wanted.update_text, wanted.report)
    assert [row[5] for row in trials] == [row[5] for row in rows] == [4, 180]
    assert sum(channel.end.permits for channel in adapter.channels) == 184 and len(adapter.channels) == len(plain.host.channels)



def figures(trials):
    return [(row[0], row[1], row[2], row[5], row[6]) for row in trials]


def refused_again(tmp_path, name, rows):
    """The same trial again on the same book - under its names and under others: nothing is started."""
    for runs, reason in ((None, "training:run_started_before"), (("run-t2", "run-e2"), "training:trial_exists")):
        sim = Sim(cost=S // 8)
        made, _adapter = chain(tmp_path, sim, name)
        if runs:
            made.renamed(*runs)
        found, trials = made.run(chunk=(4, 30))
        assert (found.valid, found.reason, found.report) == (False, reason, None) and figures(trials) == rows
        assert sim.workers == [] and not [one for one in sim.log if one[0] in ("mkdir", "pipes", "fork", "kill")]


def boom(sim, *_):
    raise OSError("no")


def once(how, when=lambda sim: True):
    def at(sim, *more):
        if not getattr(sim, "done", False) and when(sim):
            sim.done = True
            how(sim, *more)
    return at


def elsewhere(sim, path):  # joined, and yet not the group's only member
    sim.members[path].append(7)


def unconfined(key, value):
    def how(sim):
        setattr(sim.workers[-1], key, value)
    return how


UNKNOWN_ROW = [("cash:a", "unknown", "supervisor_failed", 4, 1_799_000)]
BROKEN = {
    # what: (the operation it happens at and what happens, the operations made of the start, whether the worker is discarded)
    "no pipes": ({"pipes": once(boom)}, ["pipes"], False),
    "pipes that are not four ends": ({"pipes": once(lambda sim: setattr(sim, "fds", sim.fds - 4))}, None, None),
    "no fork": ({"fork": once(boom)}, ["pipes", "fork"], False),
    "the join fails": ({"join": once(boom)}, ["pipes", "fork", "join"], True),
    "another member in the group": ({"join": once(elsewhere)}, ["pipes", "fork", "join", "procs"], True),
    "the confining fails": ({"confine": once(boom)}, ["pipes", "fork", "join", "procs", "confine"], True),
    "two cores": ({"state": once(unconfined("cores", (0, 1)))}, START[:6], True),
    "a network": ({"state": once(unconfined("network", True))}, START[:6], True),
    "a name in the environment": ({"state": once(unconfined("environ", ("PATH",)))}, START[:6], True),
    "in another group": ({"state": once(unconfined("group", ROOT + "/other"))}, START[:6], True),
    "an end that will not close": ({"close_fd": once(boom)}, START[:7], True),
    "the release fails": ({"release": once(boom)}, START, False),
}
del BROKEN["pipes that are not four ends"]


@trial
@pytest.mark.parametrize("what", sorted(BROKEN))
def test_a_start_that_breaks_off_runs_nothing_and_the_trial_stays_stopped_under_any_name(tmp_path, what):
    """Plan 8183214286 (3): a start broken off at each of its steps, on the training's first call. The worker is not
    released; one that was forked and not released is ended by itself - it may be in no group; this process's ends
    are closed; the group is killed and asked. No hand is played, the trial is `unknown` with all it could still
    have used charged, and neither its names nor others start anything on the book afterwards."""
    at, made_of, discarded = BROKEN[what]
    sim = Sim(cost=S // 8, **at)
    made, adapter = chain(tmp_path, sim)
    found, trials = made.run(chunk=(4, 30))
    assert (found.valid, found.reason, found.report) == (False, "training:supervisor_failed", None) and figures(trials) == UNKNOWN_ROW
    assert starts(sim) == [made_of] and adapter.channels == [] and sim.failures == []
    names = [name for name, *_ in sim.log]
    assert names.count("discard") == (1 if discarded else 0) and "kill" in names and all(worker.ran == [] for worker in sim.workers)
    assert all(worker.exited for worker in sim.workers) or what == "the release fails"
    every_end_closed_once(sim)  # all four of the start that broke off, the worker's two with them - or none was made
    assert sim.members == {ROOT + "/run-t-1": []} or what == "another member in the group"
    refused_again(tmp_path, "wire", UNKNOWN_ROW)


def test_a_worker_that_cannot_be_ended_after_a_start_broke_off_is_said_so(tmp_path):
    sim = Sim(join=boom, discard=boom)
    adapter = HostAdapter(sim, enabled=True)
    sim.mkdir(ROOT + "/run-t-1")
    with pytest.raises(StartFailed) as failed:
        adapter.start(ROOT + "/run-t-1", WORK, ("text",))
    assert failed.value.code == "worker_left" and [name for name, *_ in sim.log if name == "release"] == []


@pytest.mark.parametrize("step, args, path, code", [(real_work, ("t",), ROOT + "/run-t-1", "bad_step"), ("work", ("t",), ROOT + "/run-t-1", "bad_step"),
                                                    (WORK, ("t", "u"), ROOT + "/run-t-1", "bad_step"), (WORK, (b"t",), ROOT + "/run-t-1", "bad_step"),
                                                    (WORK, ("t",), ROOT + "/run-t", "bad_group"), (WORK, ("t",), ROOT + "/run-t-0", "bad_group"),
                                                    (WORK, ("t",), ROOT + "/-1", "bad_group"), (WORK, ("t",), None, "bad_group")])
def test_only_a_named_entry_and_a_text_are_started_in_a_group_that_is_a_call_s(step, args, path, code):
    sim = Sim()
    with pytest.raises(StartFailed) as failed:
        HostAdapter(sim, enabled=True).start(path, step, args)
    assert failed.value.code == code and sim.log == []


def test_a_group_is_started_in_once():
    sim = Sim()
    adapter = HostAdapter(sim, enabled=True)
    sim.mkdir(ROOT + "/run-t-1")
    sim.at["release"] = lambda sim, *_: boom(sim)
    with pytest.raises(StartFailed):
        adapter.start(ROOT + "/run-t-1", WORK, ("text",))
    with pytest.raises(StartFailed) as failed:
        adapter.start(ROOT + "/run-t-1", WORK, ("text",))
    assert failed.value.code == "bad_group" and [name for name, *_ in sim.log].count("fork") == 1


# ------------------------------------------------------------------------------------------------- the time


@trial
def test_the_parent_s_100_the_children_s_300_and_the_group_s_500_of_which_200_are_both_are_700(tmp_path):
    """Plan 8183214286 (3). The training's one call: four hands at a made-up 125 ms, 500 ms of its group. Meanwhile
    this process uses 100 ms of its own; its children's count goes up by 300 - 100 of a child that is in no group,
    and 200 of the worker, waited for: the part of the group's time that is in both. 100 + 300 + 500 - 200."""
    sim = Sim(cost=S // 8, waits=lambda worker: 200_000 if worker.pid == 100 else sim.used[worker.group])

    def meanwhile(sim, *_):
        if len(sim.workers) == 1:
            sim.own, sim.others = sim.own + 0.1, sim.others + 0.1

    sim.at["release"] = meanwhile
    made, adapter = chain(tmp_path, sim)
    found, trials = made.run(chunk=(4, 30))
    assert found.valid is True and figures(trials)[0][0::3] == ("cash:a", 4) and figures(trials)[0][4] == 700, figures(trials)
    assert sim.used[ROOT + "/run-t-1"] == 500_000 and adapter.waited(ROOT + "/run-t-1") == 200_000
    assert [name for name, *_ in sim.log if name == "reap"] and sim.workers[0].reaped is True
    assert figures(trials)[1][3:] == (180, 180 * 125)  # the evaluation's six groups, each waited for whole: counted once


def test_a_worker_not_yet_waited_for_adds_nothing_to_what_was_waited(tmp_path):
    sim = Sim()
    adapter = HostAdapter(sim, enabled=True)
    sim.mkdir(ROOT + "/run-t-1")
    sim.at["release"] = lambda sim, *_: None
    assert adapter.waited(ROOT + "/run-t-1") == 0 and sim.log == [("mkdir", ROOT + "/run-t-1")]


# ------------------------------------------------------------------- an end that closes is not a group that is gone


@trial
def test_a_worker_whose_channel_ended_and_whose_group_is_not_empty_has_not_returned(tmp_path):
    """Plan 8183214286 (3): the channel is done - receipt, both counts, the close - and a member of the group is
    there still. That is no call returned: the group is killed, and the training failed where it stood."""
    sim = Sim(cost=S // 8)
    sim.lingers = True
    made, adapter = chain(tmp_path, sim)
    found, trials = made.run(chunk=(4, 30))
    assert adapter.channels[0].end.poll(1) == ("done", "returned", adapter.channels[0].end.poll(1)[2])  # the channel itself ended well
    assert (found.valid, found.reason, found.report) == (False, "training:step_failed", None)
    assert figures(trials) == [("cash:a", "failed", "step_failed", 4, 500)] and [name for name, *_ in sim.log].count("kill") == 1
    assert len(adapter.channels) == 1
    every_end_closed_once(sim)


@trial
def test_a_group_that_a_kill_does_not_empty_leaves_the_trial_unknown(tmp_path):
    sim = Sim(cost=S // 8)
    sim.lingers = sim.stubborn = True
    made, _adapter = chain(tmp_path, sim)
    found, trials = made.run(chunk=(4, 30))
    rows = [("cash:a", "unknown", "group_not_stopped", 4, 1_799_000)]
    assert (found.valid, found.reason, found.report) == (False, "training:group_not_stopped", None) and figures(trials) == rows
    refused_again(tmp_path, "wire", rows)


@trial
def test_a_group_whose_time_cannot_be_read_stops_the_trial(tmp_path):
    """Plan 8183214286 (3): the meter missing. The group's own count gives nothing at its third reading."""
    seen = []

    def unread(sim, folder):
        seen.append(folder)
        if len(seen) >= 3:
            raise OSError("no")

    sim = Sim(cost=S // 8, **{"cpu.stat": unread})
    made, adapter = chain(tmp_path, sim)
    found, trials = made.run(chunk=(4, 30))
    assert (found.valid, found.report) == (False, None) and found.reason.startswith("training:")
    assert figures(trials)[0][1] == "unknown" and figures(trials)[0][4] == 1_799_000 and len(trials) == 1
    assert "kill" in [name for name, *_ in sim.log] and len(adapter.channels) == 1
    every_end_closed_once(sim)  # the meter failing: the call is ended by the kill, and its ends go with it
    refused_again(tmp_path, "wire", figures(trials))


# --------------------------------------------------------------------------------- bounded, short or half closed


@trial
@pytest.mark.parametrize("what", ["nothing goes down after the order", "nothing comes up after the receipt"])
def test_an_end_that_takes_or_says_nothing_more_is_stopped_at_the_clock_and_not_waited_on(tmp_path, what):
    """Plan 8183214286 (3): short writes and a half-closed end stay bounded. The first call's permits cannot be
    written at all; or its worker, its receipt said and this end's count sent and shut, neither answers nor
    closes. No poll outlasts its time (the fixture holds each to it), and the supervisor's own clock stops the
    call at its wall-clock limit and kills the group."""
    sim = Sim(cost=S // 8)
    if what.startswith("nothing goes down"):
        sim.take = lambda data: len(data) if b'"kind":"order"' in data else 0
        sim.silent = True  # and time goes by while nothing does
    else:
        sim.mute = lambda worker: worker.pid == 100
    made, adapter = chain(tmp_path, sim)
    found, trials = made.run(chunk=(4, 30))
    end = adapter.channels[0].end
    stuck = what.startswith("nothing goes down")
    assert (found.valid, found.report, found.reason) == (False, None, "training:hands_short") and len(adapter.channels) == 1
    assert figures(trials) == [("cash:a", "stopped", "wall_limit", 4, 1_799_000)]  # stopped at its wall-clock limit, all of its time charged
    assert end.broken is None and [name for name, *_ in sim.log].count("kill") == 1 and sim.members[ROOT + "/run-t-1"] == []
    every_end_closed_once(sim)  # stopped at the clock: the writing end not yet shut, or shut already - once either way
    assert end.permits == (1 if stuck else 4), end.permits  # the one permit counted and never taken; or all four, and the count after them
    refused_again(tmp_path, "wire", figures(trials))


# ----------------------------------------------------------------------------------------- review 8184309218


@trial
@pytest.mark.parametrize("cores", [(-1,), (4096,), (1,)], ids=["-1", "4096", "another core"])
def test_a_worker_on_no_core_or_on_another_than_this_process_s_is_not_released(tmp_path, cores):
    """(1) This process is on core 0. The worker's state, read back, says a core that is none, or one that is
    another: not released, no permit, the trial stopped as any start that broke off."""
    sim = Sim(cost=S // 8, state=once(unconfined("cores", cores)))
    made, adapter = chain(tmp_path, sim)
    found, trials = made.run(chunk=(4, 30))
    assert (found.valid, found.reason, found.report) == (False, "training:supervisor_failed", None) and figures(trials) == UNKNOWN_ROW
    names = [name for name, *_ in sim.log]
    assert "release" not in names and names.count("discard") == 1 and adapter.channels == [] and sim.workers[0].ran == []
    every_end_closed_once(sim)
    refused_again(tmp_path, "wire", UNKNOWN_ROW)


@trial
def test_parent_and_worker_on_the_same_core_that_is_not_core_0_go(tmp_path):
    sim = Sim()
    sim.core = (3,)
    made, _adapter = chain(tmp_path, sim)
    found, trials = made.run(chunk=(4, 30))
    assert found.valid is True and [row[5] for row in trials] == [4, 180] and all(worker.ran[0][1] == (3,) for worker in sim.workers)


def test_a_core_is_held_to_this_process_s_at_the_start_itself():
    for cores, ours, code in (((-1,), (-1,), "not_one_core"), ((4096,), (4096,), "not_one_core"), ((True,), (True,), "not_one_core"),
                              ((1,), (0,), "not_our_core"), ((0,), [0], "not_one_core"), ((0, 1), (0, 1), "not_one_core")):
        sim = Sim(state=once(unconfined("cores", cores)))
        sim.core = ours
        sim.mkdir(ROOT + "/run-t-1")
        with pytest.raises(StartFailed) as failed:
            HostAdapter(sim, enabled=True).start(ROOT + "/run-t-1", WORK, ("text",))
        assert failed.value.code == code and "release" not in [name for name, *_ in sim.log]


@trial
def test_a_worker_left_outside_every_group_keeps_everything_on_the_adapter_from_being_ready(tmp_path):
    """(2) The first join fails and the worker cannot be ended: it is in no group and not known to be gone. The
    trial is unknown, charged whole, and stays stopped under any name - and the empty group says nothing of the
    worker: no supervisor on this adapter is ready, the one that was there or a new one, and a start makes nothing,
    until the worker has been waited for."""
    sim = Sim(cost=S // 8, join=once(boom), discard=boom, waits=lambda worker: 0)
    made, adapter = chain(tmp_path, sim)
    found, trials = made.run(chunk=(4, 30))
    assert (found.valid, found.reason, found.report) == (False, "training:supervisor_failed", None) and figures(trials) == UNKNOWN_ROW
    left = sim.workers[0]
    assert (left.group, left.exited, left.ran) == (None, False, []) and sim.members[ROOT + "/run-t-1"] == [] and adapter.left() == 1
    every_end_closed_once(sim)
    old = made.watch[0]
    new = GroupSupervisor(CgroupSystem(adapter, root=ROOT, run_id="run-new", enabled=True), "t", "v", "run-new")
    assert old.ready() is False and new.ready() is False and "one_core" in new.system.missing()
    seen = len(sim.log)
    with pytest.raises(StartFailed) as failed:
        adapter.start(ROOT + "/run-new-1", WORK, ("text",))
    assert failed.value.code == "worker_left"
    assert not [name for name, *_ in sim.log[seen:] if name in ("pipes", "fork", "mkdir", "release")]
    with pytest.raises(Exception) as unstarted:  # the layer above: nothing spawned, no group made
        new.system.spawn(WORK, ("text",))
    assert type(unstarted.value).__name__ == "NotStarted" and not [name for name, *_ in sim.log[seen:] if name in ("pipes", "fork", "mkdir")]
    refused_again(tmp_path, "wire", UNKNOWN_ROW)
    left.exited = True  # ... and once it has been waited for, it is known gone
    assert adapter.left() == 0 and new.ready() is True and left.reaped is True


def test_a_wait_that_fails_leaves_the_worker_not_known_gone():
    sim = Sim(join=boom, discard=boom, reap=boom)
    adapter = HostAdapter(sim, enabled=True)
    sim.mkdir(ROOT + "/run-t-1")
    with pytest.raises(StartFailed):
        adapter.start(ROOT + "/run-t-1", WORK, ("text",))
    sim.workers[0].exited = True
    assert adapter.left() == 1
    with pytest.raises(StartFailed):
        adapter.affinity()


@trial
def test_a_channel_lost_lets_go_of_every_end_once(tmp_path):
    """(3) The worker is gone at its first receipt, its end closed with nothing said."""
    sim = Sim(cost=S // 8)
    sim.crash = lambda worker: worker.pid == 100
    made, adapter = chain(tmp_path, sim)
    found, trials = made.run(chunk=(4, 30))
    assert (found.valid, found.report) == (False, None) and found.reason == "training:step_failed" and len(adapter.channels) == 1
    assert figures(trials)[0][:2] == ("cash:a", "failed")
    every_end_closed_once(sim)


def test_an_end_that_fails_to_close_is_not_tried_again_and_the_others_are_closed():
    for failing in (10, 11, 12, 13):
        def at(sim, fd, failing=failing):
            if fd == failing:
                raise OSError("no")

        sim = Sim(close_fd=at, join=boom)  # a start broken off with all four held
        sim.mkdir(ROOT + "/run-t-1")
        with pytest.raises(StartFailed):
            HostAdapter(sim, enabled=True).start(ROOT + "/run-t-1", WORK, ("text",))
        every_end_closed_once(sim)
    sim = Sim(close_fd=lambda sim, fd: boom(sim) if fd == 13 else None)  # the worker's writing end, before the release
    adapter = HostAdapter(sim, enabled=True)
    sim.mkdir(ROOT + "/run-t-1")
    with pytest.raises(StartFailed) as failed:
        adapter.start(ROOT + "/run-t-1", WORK, ("text",))
    assert failed.value.code == "start_failed" and "release" not in [name for name, *_ in sim.log]
    every_end_closed_once(sim)


# ----------------------------------------------------------------------------------------- review 8184986905


def flickering(said):
    """This process's cores as `said`, once, when they are read back beside the worker's; (0,) before and after."""
    def how(sim):
        real, sim.affinity = sim.affinity, lambda: (setattr(sim, "affinity", real), said)[1]
    return how


@trial
@pytest.mark.parametrize("said", [(False,), (0.0,), [0], (0, 0), None], ids=repr)
def test_this_process_s_own_core_is_held_to_one_whole_number_too(tmp_path, said):
    """(1) The worker says core 0; this process's cores, read back once, are something that only compares equal to
    it. Not released, no permit, no report; the trial stopped as any start that broke off."""
    sim = Sim(cost=S // 8, state=once(flickering(said)))
    made, adapter = chain(tmp_path, sim)
    found, trials = made.run(chunk=(4, 30))
    assert (found.valid, found.reason, found.report) == (False, "training:supervisor_failed", None) and figures(trials) == UNKNOWN_ROW
    assert "release" not in [name for name, *_ in sim.log] and adapter.channels == [] and sim.workers[0].ran == []
    every_end_closed_once(sim)
    refused_again(tmp_path, "wire", UNKNOWN_ROW)


def test_both_cores_are_whole_numbers_before_they_are_compared():
    for cores, ours, code in (((0,), (False,), "not_one_core"), ((0,), (0.0,), "not_one_core"), ((1,), (True,), "not_one_core"),
                              ((1,), (1.0,), "not_one_core"), ((False,), (0,), "not_one_core"), ((1.0,), (1,), "not_one_core"),
                              ((3,), (3,), None), ((0,), (0,), None), ((3,), (0,), "not_our_core")):
        sim = Sim(state=once(unconfined("cores", cores)), release=boom)
        sim.mkdir(ROOT + "/run-t-1")

        def state(sim, ours=ours):
            sim.affinity = lambda: ours

        sim.at["confine"] = state
        with pytest.raises(StartFailed) as failed:
            HostAdapter(sim, enabled=True).start(ROOT + "/run-t-1", WORK, ("text",))
        released = "release" in [name for name, *_ in sim.log]
        assert (failed.value.code, released) == ((code, False) if code else ("start_failed", True)), (cores, ours)


def left_behind(tmp_path, **at):
    sim = Sim(cost=S // 8, join=once(boom), **at)
    made, adapter = chain(tmp_path, sim)
    return sim, made, adapter


def unready(sim, made, adapter, tmp_path):
    """Neither supervisor on the adapter is ready; under another name no group is made and nothing forked - at the
    adapter and through the layer above."""
    new = GroupSupervisor(CgroupSystem(adapter, root=ROOT, run_id="run-new", enabled=True), "t", "v", "run-new")
    assert made.watch[0].ready() is False and new.ready() is False and adapter.left() == 1
    seen = len(sim.log)
    with pytest.raises(StartFailed) as failed:
        adapter.start(ROOT + "/run-new-1", WORK, ("text",))
    assert failed.value.code == "worker_left"
    with pytest.raises(Exception) as unstarted:
        new.system.spawn(WORK, ("text",))
    assert type(unstarted.value).__name__ == "NotStarted"
    assert not [name for name, *_ in sim.log[seen:] if name in ("pipes", "fork", "mkdir", "release")]
    return new


@trial
@pytest.mark.parametrize("said", [None, False, -1, "", 0.0, True, "0", (0,)], ids=repr)
def test_a_worker_left_is_gone_only_when_its_wait_gives_a_time(tmp_path, said):
    """(2) The first join fails and the worker cannot be ended. Whatever its wait gives that is no time - nothing,
    False, a negative, a text, a fraction - it is not known gone: nothing on the adapter is ready, under any name.
    Exited, and waited for with a whole 0, it is."""
    sim, made, adapter = left_behind(tmp_path, discard=boom, waits=lambda worker: said)
    found, trials = made.run(chunk=(4, 30))
    assert (found.valid, found.reason, found.report) == (False, "training:supervisor_failed", None) and figures(trials) == UNKNOWN_ROW
    left = sim.workers[0]
    assert (left.group, left.exited) == (None, False)
    unready(sim, made, adapter, tmp_path)
    left.exited = True  # exited, and its wait still gives what is no time
    new = unready(sim, made, adapter, tmp_path)
    refused_again(tmp_path, "wire", UNKNOWN_ROW)
    sim.waits = lambda worker: 0
    assert adapter.left() == 0 and new.ready() is True and made.watch[0].ready() is True


@trial
def test_a_wait_that_fails_keeps_everything_unready(tmp_path):
    sim, made, adapter = left_behind(tmp_path, discard=boom, reap=boom)
    found, trials = made.run(chunk=(4, 30))
    assert found.valid is False and figures(trials) == UNKNOWN_ROW
    sim.workers[0].exited = True
    unready(sim, made, adapter, tmp_path)


@trial
def test_an_ending_cut_short_leaves_the_worker_to_be_waited_for(tmp_path):
    """(2) The join fails and the ending of the worker is interrupted. The interruption goes up; the worker is
    kept all the same, this process's ends are closed, and the adapter starts nothing more until it is known gone."""
    def interrupted(sim, *_):
        raise KeyboardInterrupt

    sim, made, adapter = left_behind(tmp_path, discard=interrupted, waits=lambda worker: 0)
    with pytest.raises(KeyboardInterrupt):
        made.run(chunk=(4, 30))
    every_end_closed_once(sim)
    assert sim.workers[0].exited is False
    new = unready(sim, made, adapter, tmp_path)
    sim.workers[0].exited = True
    assert adapter.left() == 0 and new.ready() is True


# ----------------------------------------------------------------------------------------- review 8185413857


def nothing_new(sim, adapter, made, code="group_left"):
    """No supervisor on the adapter is ready - the training's, the evaluation's, a new run's - and a new call makes
    no group, no way, no worker, at the adapter or through the layer above."""
    new = GroupSupervisor(CgroupSystem(adapter, root=ROOT, run_id="run-u", enabled=True), "t", "v", "run-u")
    assert [made.watch[0].ready(), made.watch[1].ready(), new.ready()] == [False, False, False]
    seen = len(sim.log)
    with pytest.raises(StartFailed) as failed:
        adapter.start(ROOT + "/run-u-1", WORK, ("text",))
    assert failed.value.code == code
    with pytest.raises(Exception) as refused:  # the supervisor itself: not ready, nothing called
        new.call(WORK, ("text", lambda: True), S, S)
    assert type(refused.value).__name__ in ("Unsupervisable", "NotStarted"), refused.value
    assert not [name for name, *_ in sim.log[seen:] if name in ("mkdir", "pipes", "fork", "release")]
    return new


@trial
@pytest.mark.parametrize("what", ["a member still there", "events and members disagree", "events unreadable", "members unreadable",
                                  "the first release failed and the group will not empty"])
def test_a_group_of_the_adapter_s_not_seen_empty_keeps_every_supervisor_on_it_from_starting(tmp_path, what):
    """Review 8185413857: the training's group keeps its member through the kill. The trial is unknown, charged
    whole, stopped under any name - and on the same adapter neither the evaluation's supervisor nor a new run's
    starts anything, while the group has a member, says two things, or cannot be read. Seen empty, they may."""
    sim = Sim(cost=S // 8)
    sim.lingers = sim.stubborn = True
    if what.startswith("the first release failed"):
        sim.at["release"] = once(boom)
    made, adapter = chain(tmp_path, sim)
    found, trials = made.run(chunk=(4, 30))
    group = ROOT + "/run-t-1"
    assert (found.valid, found.report) == (False, None) and figures(trials)[0][1] == "unknown" and figures(trials)[0][4] == 1_799_000
    assert sim.members[group] == [100] and adapter.unconfirmed() == 1
    real = sim.read_file
    if what == "events and members disagree":
        sim.read_file = lambda path: "populated 0\n" if path == group + "/cgroup.events" else real(path)
    elif what.endswith("unreadable"):
        name = "/cgroup.events" if what.startswith("events") else "/cgroup.procs"
        sim.members[group] = []  # gone, in truth - and not known to be

        def unread(path):
            if path == group + name:
                raise OSError("no")
            return real(path)

        sim.read_file = unread
    new = nothing_new(sim, adapter, made)
    refused_again(tmp_path, "wire", figures(trials))
    sim.read_file, sim.members[group] = real, []  # read, and empty
    assert adapter.unconfirmed() == 0 and [made.watch[1].ready(), new.ready()] == [True, True]


def test_a_group_the_adapter_did_not_start_in_is_not_its_to_ask():
    sim = Sim()
    adapter = HostAdapter(sim, enabled=True)
    sim.mkdir(ROOT + "/another-1")
    sim.members[ROOT + "/another-1"] = [7]  # somebody else's, with a member
    assert adapter.unconfirmed() == 0 and adapter.affinity() == (0,)
    assert not [one for one in sim.log if one[0] == "procs"]  # not even read


@trial
def test_a_group_seen_empty_is_not_asked_again_however_many_calls_follow(tmp_path):
    """The control: calls one after another, each group gone before the next is made. The adapter asks each group
    until it has seen it empty, and never after - the first group is asked no more often in a trial of 27 calls
    than in one of 7."""
    asked = {}
    for name, chunk, calls in (("few", (4, 30), 7), ("many", (4, 7), 27)):
        sim = Sim()
        made, adapter = chain(tmp_path, sim, name)
        seen, real = [], adapter._ops.read_file
        adapter._ops.read_file = lambda path, seen=seen, real=real: seen.append(path) or real(path)
        own = HostAdapter.unconfirmed

        def unconfirmed(self, seen=seen, own=own):
            seen.append("asking")
            try:
                return own(self)
            finally:
                seen.append("asked")

        adapter.unconfirmed = unconfirmed.__get__(adapter)
        found, trials = made.run(chunk=chunk)
        assert found.valid is True and [row[5] for row in trials] == [4, 180] and len(adapter.channels) == calls
        inside, count = False, {}
        for one in seen:
            if one in ("asking", "asked"):
                inside = one == "asking"
            elif inside and one.endswith("/cgroup.events"):
                count[one] = count.get(one, 0) + 1
        asked[name] = count
        # every group but the last was asked once, by the start after it; the last is asked now
        assert len(count) == calls - 1 and set(count.values()) == {1} and adapter.unconfirmed() == 0, count
    assert asked["few"][ROOT + "/run-t-1/cgroup.events"] == asked["many"][ROOT + "/run-t-1/cgroup.events"] == 1


# ----------------------------------------------------------------------------------------- review 8186328298


@trial
def test_no_group_seen_gone_is_read_again_by_anyone_however_the_run_is_cut_into_calls(tmp_path):
    """Every reading of any group's `cgroup.events`, whoever asks - the adapter, the system that made the group, the
    supervisor ending its call: the first evaluation group is read as often in a trial of 27 calls as in one of 7,
    and so is every group; the readings in all grow with the calls and no faster."""
    read = {}
    for name, chunk, calls in (("few", (4, 30), 7), ("many", (4, 7), 27)):
        sim = Sim()
        made, adapter = chain(tmp_path, sim, name)
        count, real = {}, sim.read_file

        def reading(path, count=count, real=real):
            if path.endswith("/cgroup.events"):
                count[path] = count.get(path, 0) + 1
            return real(path)

        sim.read_file = reading
        found, trials = made.run(chunk=chunk)
        assert found.valid is True and [row[5] for row in trials] == [4, 180] and len(adapter.channels) == calls
        read[name] = count
    first = ROOT + "/run-e-1/cgroup.events"
    assert read["few"][first] == read["many"][first] <= 4, (read["few"][first], read["many"][first])
    for name, calls in (("few", 7), ("many", 27)):  # at most four readings a group, first to last: 4 x the calls at the most
        assert len(read[name]) == calls and max(read[name].values()) <= 4 and sum(read[name].values()) <= 4 * calls, read[name]


def test_a_group_not_gone_unreadable_or_of_two_minds_is_asked_every_time():
    """The protection is not weakened: a system's own group that is not known gone keeps it unready, and is asked
    again each time; seen gone at last, it is not asked any more."""
    from .test_cgroup_system import Host

    host = Host()
    system = CgroupSystem(host, root=ROOT, run_id="run-1", enabled=True)
    group = system.spawn("training.chunk_handover:work", ("text",))
    path = ROOT + "/run-1-1"
    assert host.members[path] and "process_groups" in system.missing() and "process_groups" in system.missing()
    asked = []
    real = group.gone
    group.gone = lambda: asked.append(1) or real()
    assert "process_groups" in system.missing() and "process_groups" in system.missing() and len(asked) == 2
    host.members[path] = 0
    assert system.missing() == () and len(asked) == 3
    assert system.missing() == () and len(asked) == 3  # seen gone: not asked again


def test_an_asking_handed_on_reaches_the_operations_and_the_wire_or_is_said_not_to():
    """Review 8202024399: operations that can hold their actions to one asking more are given it; others say so."""
    sim = Sim()
    adapter = HostAdapter(sim, enabled=True)
    assert adapter.hold(lambda: None) is False  # these have no such thing
    taken = []
    sim.hold = lambda void: taken.append(void)
    assert adapter.hold(len) is False and taken == [len]  # and an answer that is no yes is none
    sim.hold = lambda void: True
    assert adapter.hold(len) is True
    with pytest.raises(NotEnabled):
        HostAdapter(sim).hold(len)
