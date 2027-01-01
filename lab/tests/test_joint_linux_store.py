"""CASH-09D: both entries, on real books, with every worker started through the adapter over `LinuxOps` - on a
machine that is made up.

Issue #1, plan 8196768765 (4). Needs what no one branch has: this branch (09A), `training/linux_reads.py` and
`training/linux_ops.py` of 09C, the adapter and the wire of #76, and `lab/database/*.py` of #51, #20 and #4 -
skipped without any of them, and run on a temporary copy that has them all. `Machine` below is every call and
every reading: pipes are queues, a worker is a thread of this process that serves the real entry once its gate is
said, a group is two dicts, the clock is a number. No process is started, nothing is timed, and every answer here
is a fixture's and says so.
"""

import contextlib
import queue
import threading

import pytest

pytest.importorskip("database.hand_store", reason="database/hand_store.py of #20 is not in this branch")
pytest.importorskip("database.cash_ledger", reason="database/cash_ledger.py of #4 is not in this branch")
HostAdapter = pytest.importorskip("training.host_adapter", reason="training/host_adapter.py of #76 is not in this branch").HostAdapter
_ops = pytest.importorskip("training.linux_ops", reason="training/linux_ops.py of 09C is not in this branch")
_reads = pytest.importorskip("training.linux_reads", reason="training/linux_reads.py of 09B is not in this branch")
_wire = pytest.importorskip("training.wire_handover", reason="training/wire_handover.py of #76 is not in this branch")
_gate = pytest.importorskip("training.worker_gate", reason="training/worker_gate.py of 09C is not in this branch")
# (Taken from there and not imported: a file this branch has not got is sorted elsewhere by Ruff than one it has.)
LinuxOps, GATE_PATH, GATE_SHA256, PYTHON_PATH = _ops.LinuxOps, _ops.GATE_PATH, _ops.GATE_SHA256, _ops.PYTHON_PATH
LinuxReads, DEDICATED, decode, serve, WORK = _reads.LinuxReads, _reads.DEDICATED, _wire.decode, _wire.serve, _gate.WORK

import copy
import importlib
import sqlite3
import sys
from dataclasses import replace

from training import version_manifest as vm
from training.chunk_handover import work as real_work
from training.t0_timing import CASE

from . import test_table_handover_store as table_handover
from . import test_trial_chain_store as trial_chain
from .test_cash_trial import SHA
from .test_cgroup_system import ROOT as OLD_ROOT
from .test_cgroup_system import S
from .test_entries_read import timed as timed_alone
from .test_joint_entries_store import (  # noqa: F401 - `reference` is a fixture
    ENDS,
    SEEN,
    TRAINING,
    never_begun,
    permits,
    reference,
    source,
    used,
)
from .test_referee_rebuy_ledger import NET
from .test_t0_timing import SHA as TIMED_AT
from .test_table_handover_store import ran as timed
from .test_table_handover_store import written
from .test_trial_chain_store import TRAINED, Stored, cash_left, figures
from .test_version_manifest import Made
from .test_wired_entries_store import amiss

MOUNT = "/sys/fs/cgroup"


ROOT = MOUNT + "/user.slice/" + DEDICATED  # the project's own group, by the name the survey takes for it


@pytest.fixture(autouse=True)
def _the_project_s_group(monkeypatch):
    """The helpers shared with #78 make their group systems on `/sys/fs/cgroup/trial`, which no survey passes. Here
    they make them on the project's own group: the fixtures are changed, not what is asked of the machine."""
    monkeypatch.setattr(table_handover, "GROUP_ROOT", ROOT)
    monkeypatch.setattr(trial_chain, "GROUP_ROOT", ROOT)


JOURNALS = pytest.mark.parametrize("journal", ["DELETE", "WAL"])


class Proc:
    def __init__(self, pid):
        self.pid, self.group, self.exited, self.cores, self.ends, self.gate = pid, None, False, "0-3", None, None


class Machine:
    """Every call `LinuxOps` makes and every reading `LinuxReads` asks, made up. `cost` is counted to a worker's
    group for each hand it is permitted; `piece` cuts what a worker writes; `crash(proc)` has a worker gone at its
    first receipt with nothing said; `lingers` keeps every member listed whatever is done to it."""

    def __init__(self, cost=S // 100, piece=0):
        self.cost, self.piece, self.crash, self.lingers = cost, piece, None, False
        self.now, self.until = 5 * S, 5 * S  # time goes by with what is permitted, as the made-up host's does
        self.used, self.members, self.workers, self.failures, self.log = {}, {}, [], [], []
        self.gone = {}  # what each group had used that was taken away since: a count of this process's children keeps it
        self.ways, self.writer, self.reader, self.closed, self.fd, self.down = {}, {}, {}, [], 10, {}
        self.files = {ROOT + "/cgroup.subtree_control": "cpu memory\n", ROOT + "/cgroup.procs": "", ROOT + "/cpu.stat": "usage_usec 0\n",
                      ROOT + "/cgroup.kill": "", ROOT + "/cgroup.events": "populated 0\nfrozen 0\n", ROOT: "",
                      ROOT + "/cgroup.controllers": "cpu memory pids\n", ROOT.rpartition("/")[0] + "/cgroup.procs": "1\n",
                      "/proc/self/mountinfo": f"31 24 0:27 / {MOUNT} rw,nosuid - cgroup2 cgroup2 rw\n",
                      "/proc/self/cgroup": "0::/user.slice/session-1.scope\n", PYTHON_PATH: "", GATE_PATH: ""}

    def _op(self, name, *more):
        self.log.append((name, *more))

    def count(self, name):
        return sum(1 for entry in self.log if entry[0] == name)

    # ---- readings
    def read(self, where, size=None):
        if size is not None:
            return self._read_fd(where)
        folder, _, name = where.rpartition("/")
        if folder in self.used:
            if name == "cpu.stat":
                return f"usage_usec {self.used[folder]}\nuser_usec 1\n"
            if name == "cgroup.events":
                return f"populated {1 if self.members[folder] else 0}\nfrozen 0\n"
            if name == "cgroup.procs":
                return "".join(f"{pid}\n" for pid in self.members[folder])
            if name == "cgroup.kill":
                return ""
        for proc in self.workers:
            if where.startswith(f"/proc/{proc.pid}/"):
                return {"cgroup": "0::" + (proc.group or "/user.slice/session-1.scope")[len(MOUNT) if proc.group else 0:] + "\n",
                        "status": f"Name:\tpython\nCpus_allowed_list:\t{proc.cores}\n", "net/dev": "a\nb\n    lo: 0 0\n", "environ": ""}[where.partition(f"/proc/{proc.pid}/")[2]]
        if where not in self.files:
            raise FileNotFoundError(where)
        return self.files[where]

    def exists(self, path):
        return path in self.files or path in self.used or any(path == folder + "/" + name for folder in self.used for name in ("cgroup.kill", "cgroup.events"))

    def affinity(self):
        return (0,)

    def owner(self, path):
        return 1000

    def uid(self):
        return 1000

    def writable(self, path):
        return True

    def empty(self, path):
        return self.read(path) == ""

    def digest(self, path):
        return {GATE_PATH: GATE_SHA256}[path]

    def cpu_ns(self, pid):
        return 0  # put in its group before it has used anything: all of its time is the group's too

    def interfaces(self):
        return ("lo",)

    def environ_names(self):
        return ("PATH", "HOME", "LANG")

    def clock_us(self):
        return self.now

    # ---- calls: the two ways
    def pipe(self, cloexec=False):
        self._op("pipe")
        way = queue.Queue()
        self.fd += 2
        self.reader[self.fd - 2], self.writer[self.fd - 1] = way, way
        return (self.fd - 2, self.fd - 1)

    def no_wait(self, fd):
        pass

    def readable(self, fd, timeout_us):
        return True

    def _read_fd(self, fd):
        if fd in self.reader and getattr(self, "ready", None) == fd:
            return b""  # the child became the gate
        try:
            data = self.reader[fd].get(timeout=0.002)
        except queue.Empty:
            raise BlockingIOError from None
        return b"" if data is None else data

    def write(self, fd, data):
        self.writer[fd].put(bytes(data))
        proc = next((one for one in self.workers if one.ends is not None and one.ends[0] + 1 == fd), None)
        if proc is not None:  # the supervisor's way down: a hand permitted is its made-up cost, counted to the group
            *whole, self.down[fd] = (self.down.get(fd, b"") + bytes(data)).split(b"\n")
            for line in whole:
                said = decode(line)
                if said["kind"] == "permit" and said["yes"]:
                    self.used[proc.group] += self.cost
                    self.now += self.cost
        return len(data)

    def close(self, fd):
        self._op("close", fd)
        self.closed.append(fd)
        if fd in self.writer and not any(one.ends is not None and one.ends[1] == fd for one in self.workers):
            self.writer[fd].put(None)  # (this process's copy of a worker's own end closes nothing for the reader)
            proc = next((one for one in self.workers if one.gate == fd), None)
            if proc is not None:
                self._gate_closed(proc)

    # ---- calls: the worker
    def fork(self):
        self._op("fork")
        proc = Proc(100 + len(self.workers))
        proc.gate, self.ready = self.fd - 3, self.fd - 2  # the gate's writing end, the ready pipe's reading end
        self.workers.append(proc)
        return proc.pid

    def write_text(self, path, text):
        folder, _, name = path.rpartition("/")
        self._op("write_text", name, folder)
        if name == "cgroup.procs":
            proc = next(one for one in self.workers if one.pid == int(text))
            proc.group = folder
            self.members[folder].append(proc.pid)
        elif name == "cgroup.kill" and not self.lingers:
            for proc in self.workers:
                if proc.group == folder:
                    self._gone(proc)

    def _gone(self, proc):
        proc.exited = True
        if proc.group is not None and not self.lingers:
            self.members[proc.group] = [pid for pid in self.members[proc.group] if pid != proc.pid]
        if proc.ends is not None:
            self.reader[proc.ends[0]].put(None)

    def bind(self, pid, cores):
        self._op("bind", pid)
        next(one for one in self.workers if one.pid == pid).cores = ",".join(str(core) for core in cores)

    def kill(self, pid):
        self._op("kill", pid)
        self._gone(next(one for one in self.workers if one.pid == pid))

    def wait(self, pid):
        proc = next(one for one in self.workers if one.pid == pid)
        return self.used.get(proc.group, 0) if proc.exited else None

    def mkdir(self, path):
        self._op("mkdir", path)
        self.used[path], self.members[path] = 0, []

    def rmdir(self, path):
        self._op("rmdir", path)
        self.gone[path] = self.used.pop(path)
        del self.members[path]

    def groups(self, path):
        return tuple(sorted(folder[len(path) + 1:] for folder in self.used if folder.startswith(path + "/")))

    def _gate_closed(self, proc):
        """The gate closed: what was said through it is the one entry, or the worker ends having run nothing. One that has ended
        already is served no more, whatever is in its gate (review 8277931751)."""
        said = b""
        while not self.writer[proc.gate].empty():
            said += self.writer[proc.gate].get() or b""
        if proc.exited or said != (WORK + "\n").encode():
            return
        self._op("released", proc.pid)
        down, up = self.reader[proc.ends[0]], self.writer[proc.ends[1]]
        run_id = proc.group.rpartition("/")[2].rpartition("-")[0]
        state = {"dead": False}

        def read():
            try:
                return down.get(timeout=0.002)
            except queue.Empty:
                return b""

        def write(data):
            if state["dead"]:
                return
            if self.crash is not None and self.crash(proc) and b'"kind":"receipt"' in data:
                state["dead"] = True  # its end closes with nothing said: what it did never arrives
                up.put(None)
                return
            for start in range(0, len(data), self.piece or len(data) or 1):
                up.put(data[start:start + (self.piece or len(data))])

        def run():
            failed = serve(read, write, run_id, real_work)
            if failed is not None:
                self.failures.append(failed)
            if not self.lingers:
                proc.exited = True
                self.members[proc.group] = [pid for pid in self.members[proc.group] if pid != proc.pid]
            up.put(None)

        threading.Thread(target=run, daemon=True).start()


class OnLinux(HostAdapter):
    """The adapter over `LinuxOps` over a `Machine`, showing the fixtures' meters what the machine shows them."""

    def __init__(self, sim=None, **more):
        self.sim = sim or Machine(**more)
        self.ops = LinuxOps(self.sim, LinuxReads(self.sim, enabled=True), ROOT, MOUNT, PYTHON_PATH, GATE_PATH, enabled=True)
        own = self.ops.pipes

        def pipes():
            ends = own()
            self.sim.pending = ends
            return ends

        self.ops.pipes = pipes
        fork = self.ops.fork

        def forked(keep):
            worker = fork(keep)
            if worker is not None:
                self.sim.workers[-1].ends = (keep[0], keep[1])
            return worker

        self.ops.fork = forked
        super().__init__(self.ops, enabled=True)

    def start(self, path, step, args):
        channel = super().start(path, step, args)
        poll = channel.poll

        def polled(timeout_us):
            began, self.sim.until = self.sim.now, self.sim.now + timeout_us
            event = poll(timeout_us)
            assert self.sim.now - began <= timeout_us
            return event

        channel.poll = polled
        return channel

    # (what the meters count: a group that was taken away used what it used, and has nobody in it)
    used = property(lambda self: {**self.sim.gone, **self.sim.used})
    members = property(lambda self: {**dict.fromkeys(self.sim.gone, ()), **self.sim.members})
    now = property(lambda self: self.sim.now)
    failures = property(lambda self: self.sim.failures)


def each_start_in_order(sim):
    """Call for call: the group made, the fork, the worker put in the group, bound - and only then released; and
    every descriptor ever made closed once."""
    names = [entry[0] for entry in sim.log if entry[0] in ("mkdir", "fork", "write_text", "bind", "released") and entry[1:2] != ("cgroup.kill",)]
    assert names == ["mkdir", "fork", "write_text", "bind", "released"] * len(sim.workers), names
    assert sorted(sim.closed) == list(range(10, sim.fd)), (sim.closed, sim.fd)


# ------------------------------------------------------------------------------------- the two entries, as in #78


@JOURNALS
@pytest.mark.parametrize("chunk", [1, 2])
def test_the_two_hands_of_the_case_arm_for_arm_over_the_linux_operations(tmp_path, journal, chunk):
    host = OnLinux(cost=S // 4, piece=4096)
    found, trials, files, _path, _ = timed(tmp_path, journal, chunk, host=host, evidence=source(tmp_path, TIMED_AT))
    assert host.failures == [] and (found.valid, found.reason, found.made_up) == (True, None, True)
    assert found.nets == (NET, NET) == (CASE.nets, CASE.nets) and found.difference == (0,) * 6 and found.hands == (2, 2)
    assert sum(NET) == -1200 and amiss(files) == [] and written(files) == [(2, 26), (2, 26)]
    assert found.cost_ms == (500, 500) == (trials[0][6], trials[1][6]) and found.used_ms == 1000
    assert permits(host, "speed-a") == permits(host, "speed-b") == [chunk] * (2 // chunk)
    assert found.taken == (2 // chunk,) * 2 and host.sim.count("rmdir") == host.sim.count("mkdir") == 4 // chunk and host.sim.used == {}
    each_start_in_order(host.sim)


@pytest.mark.parametrize("principal, journal, chunk, evaluated, left", [(39_999, "WAL", (4, 7), 171, 1_858_250),
                                                                         (40_000, "DELETE", (4, 180), 180, 1_858_160)])
def test_the_two_rows_of_the_trial_over_the_linux_operations(tmp_path, principal, journal, chunk, evaluated, left):
    """As #78 has them on the made-up host: 4 + 171 and 4 + 180 permits, and what is left of the share."""
    history = used()
    made = Stored(tmp_path, journal, given={"principal": principal}).handed(OnLinux(piece=4096))
    try:
        more = {"measures": {**made.measures(chunk[0]), "history": history}, "evaluating": {**made.measures(chunk[1]), "history": history}}
        found, trials = made.run(chunk=chunk, evidence=source(tmp_path, SHA), **more)
        host = made.host
        assert (found.valid, found.reason, found.made_up) == (True, None, True) and [row[5] for row in trials] == [4, evaluated] and host.failures == []
        assert cash_left(made, history) == (True, left) and left == 43_200_000 - 41_340_000 - 10 * (4 + evaluated)
        bust = principal == 39_999
        assert permits(host, "run-t") == [4] and permits(host, "run-e") == ([7] * 24 + [3, 0] if bust else [180])
        assert (found.report["scored"], found.report["verdict"]) == (True, "insufficient_evidence")
        # CASH-10C: a line a call, and every group gone, in the order they were made
        calls = [("run-t", 1, "cash:a"), *(("run-e", number, "cash:a-evaluation") for number in range(1, 27 if bust else 2))]
        db = sqlite3.connect(f"file:{made.path}?mode=ro", uri=True)
        assert db.execute("SELECT run_id, chunk, trial_id FROM call ORDER BY rowid").fetchall() == calls
        db.close()
        assert found.taken == (1, len(calls) - 1) and host.sim.used == {}
        assert [entry[1] for entry in host.sim.log if entry[0] == "rmdir"] == [f"{ROOT}/{run}-{number}" for run, number, _ in calls]
        each_start_in_order(host.sim)
    finally:
        made.close()


# ------------------------------------------------------------------- what is loaded, changed before the second part


def reference_on_the_made_up_host(*args):
    """`never_begun` of #78 plays its own reference arm on #78's made-up host, whose group is `/sys/fs/cgroup/trial`."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(table_handover, "GROUP_ROOT", OLD_ROOT)
        never_begun(*args)


class Loaded:
    """A made-up copy of one package, loaded under the watch, and the asking of it as a source's `loaded`. `swap`
    has the process load one of its modules again from a place outside the copy - the same bytes."""

    def __init__(self, tmp_path):
        self.made = Made(tmp_path / "loaded")
        self.made.watch()
        self.made.load()
        self.asked, self.swapped, self.when = [], False, lambda: False
        self.lights, self.after, self.at_swap, self.seen = 0, None, lambda: None, None
        self.refused, self.quiet = False, False  # whether the seal stopped the swap; whether whoever tried it says nothing
        self._standing = vm.standing(self.made.record, self.made.manifest, lambda: self.made.versions, self.made.wanted, self.made.entries,
                                     handover=self.made.handover, simulated=True)
        self.void, self.reloads = self._standing.void, False  # what a release is held to last; swap by a plain reload
        self._other = tmp_path / "elsewhere"

    def __call__(self):
        if not self.swapped and self.when():
            self.swap()
        self.asked.append(self._standing())
        return self.asked[-1]

    def light(self):
        """The light asking. With `after` set, the swap comes right after that many of these have been answered:
        whoever asked then was told all was well, and whoever asks next is the first that can know."""
        self.lights += 1
        said = self._standing.light()
        if not self.swapped and self.lights == self.after:
            self.swap()
            if self.refused and not self.quiet:
                raise ImportError("sealed")
        return said

    def swap(self):
        self.seen = self.at_swap()
        pk = self.made.pk
        if self.reloads:  # the module that is there, asked for again: nothing else is touched
            self.swapped = True
            try:
                importlib.reload(sys.modules[pk + ".core"])
            except vm.Sealed:
                self.refused = True
            return
        (self._other / pk).mkdir(parents=True)
        (self._other / pk / "core.py").write_text(self.made.texts[pk + "/core.py"])
        del sys.modules[pk + ".core"]
        sys.modules[pk].__path__.insert(0, str(self._other / pk))
        self.swapped = True
        try:
            importlib.import_module(pk + ".core")
        except vm.Sealed:
            self.refused = True


@pytest.fixture
def loaded(tmp_path):
    one = Loaded(tmp_path)
    yield one
    one.made.close()


def test_what_is_loaded_is_asked_before_the_first_part_and_before_the_second(tmp_path, loaded):
    host = OnLinux(cost=S // 4, piece=4096)
    found, _trials, _files, _path, _ = timed(tmp_path, "WAL", 2, host=host, evidence=replace(source(tmp_path, TIMED_AT), loaded=loaded))
    assert found.valid is True and loaded.asked == [None, None] and loaded.swapped is False


@pytest.mark.parametrize("journal, chunk", [("WAL", 1), ("DELETE", 2)])
def test_a_module_loaded_from_elsewhere_before_the_timing_s_second_arm_gives_that_arm_no_permit(tmp_path, loaded, journal, chunk):
    """Arm a is the case's, played and booked. Before arm b one module of the copy is loaded again from outside it,
    byte for byte the same: what runs is no longer known to be the copy. Arm b is not begun - no group, no worker,
    no permit, its files as they were made - and there is no valid result."""
    host = OnLinux(cost=S // 4, piece=4096)
    loaded.when = lambda: len(host.channels) >= 2 // chunk
    found, trials, files, _path, _ = timed(tmp_path, journal, chunk, host=host, evidence=replace(source(tmp_path, TIMED_AT), loaded=loaded))
    assert loaded.swapped is True and loaded.asked == [None, "loaded_refused_sealed"]
    assert found.valid is False and found.cost_ms == () and found.nets == () and found.reason.startswith("b:"), found.reason
    assert [row[5:7] for row in trials] == [(2, 500)] and permits(host, "speed-a") == [chunk] * (2 // chunk) and permits(host, "speed-b") == []
    assert host.sim.count("fork") == 2 // chunk and written(files) == [(2, 26), (0, 0)]
    reference_on_the_made_up_host(tmp_path, journal, chunk, files, 1)


def test_a_module_loaded_from_elsewhere_before_the_evaluation_gives_it_no_permit(tmp_path, loaded):
    made = Stored(tmp_path, "WAL").handed(OnLinux(piece=4096))
    try:
        loaded.when = lambda: len(made.host.channels) >= 1
        found, trials = made.run(chunk=(4, 180), evidence=replace(source(tmp_path, SHA), loaded=loaded))
        assert loaded.swapped is True and loaded.asked[-1] == "loaded_refused_sealed" and loaded.asked[0] is None
        assert (found.valid, found.report) == (False, None) and "loaded_differs" in found.reason, found.reason
        assert permits(made.host, "run-t") == [4] and permits(made.host, "run-e") == [] and made.host.sim.count("fork") == 1
        assert [row[5] for row in trials][:1] == [4] and sum(len(hands) for hands, _ in made.booked()[TRAINED:]) == 0
    finally:
        made.close()


def test_what_is_loaded_and_not_the_copy_s_from_the_start_registers_nothing(tmp_path, loaded):
    loaded.swap()
    host = OnLinux(cost=S // 4, piece=4096)
    found, trials, files, _path, _ = timed(tmp_path, "WAL", 2, host=host, evidence=replace(source(tmp_path, TIMED_AT), loaded=loaded))
    assert found.valid is False and "loaded:loaded_twice" in found.reason and trials == [] and host.sim.count("fork") == 0
    assert host.channels == [] and written(files) == [(0, 0), (0, 0)]


@pytest.mark.parametrize("says", [lambda: 1 / 0, lambda: True, lambda: "", lambda: "a b", 5])
def test_an_asking_that_breaks_or_says_no_plain_word_is_not_a_yes(tmp_path, says):
    host = OnLinux(cost=S // 4, piece=4096)
    found, trials, _files, _path, _ = timed(tmp_path, "WAL", 2, host=host, evidence=replace(source(tmp_path, TIMED_AT), loaded=says))
    assert found.valid is False and "loaded:not_judged" in found.reason and trials == [] and host.sim.count("fork") == 0


# ---------------------------------------------------------------- the first evaluation chunk stored, its receipt lost


@JOURNALS
def test_the_first_evaluation_chunk_stored_and_its_receipt_lost_over_the_linux_operations(tmp_path, journal, reference):  # noqa: F811
    """As in #78: seven permits stay given, six hands stay written, what was used is booked once, there is no
    report - and started again, under the same names or others, nothing is made: no group, no fork, no hand."""
    reason, row = ENDS["the receipt lost"]
    host = OnLinux(cost=S // 8, piece=4096)
    host.sim.crash = lambda proc: proc.group.endswith("/run-e-1")
    made = Stored(tmp_path, journal).handed(host)
    try:
        found, trials = made.run(chunk=(4, 7), evidence=source(tmp_path, SHA))
        booked, left = made.booked(), cash_left(made, ())[1]
    finally:
        made.close()
    assert (found.valid, found.reason, found.report) == (False, reason, None) and figures(trials) == [TRAINING, row]
    assert permits(host, "run-t") == [4] and permits(host, "run-e") == [7] and len(host.channels) == 2
    assert booked == reference[journal] and sum(len(hands) for hands, _ in booked[TRAINED:]) == 6
    assert left == 43_200_000 - 500 - row[3] and host.sim.members[host.sim.workers[1].group] == []
    for runs, refused in ((("run-t", "run-e"), "training:run_started_before"), (("run-t2", "run-e2"), "training:trial_exists")):
        again = Stored(tmp_path, journal)
        if runs[0] != "run-t":
            again.renamed(*runs)
        again.handed(OnLinux(cost=S // 8), runs)
        try:
            once_more, rows_again = again.run(chunk=(4, 7), evidence=source(tmp_path, SHA))
            assert (once_more.valid, once_more.reason, once_more.report) == (False, refused, None)
            assert again.host.channels == [] and again.host.sim.log == []
            assert figures(rows_again) == [TRAINING, row] and again.booked() == booked and cash_left(again, ())[1] == left
        finally:
            again.close()


# ------------------------------------------------------------------- a group not known to be gone, and a restart


@JOURNALS
def test_a_group_whose_exit_is_not_known_keeps_what_was_used_and_nothing_is_started_beside_it(tmp_path, journal):
    """The first worker of arm a does its call and stays listed in its group, whatever is done to it. What it was
    permitted stays counted; arm b is not begun. Opened again on the same machine - a new adapter, new operations,
    other run names, books of its own - the group is still there: no group is made beside it and nothing forked."""
    machine = Machine(cost=S // 4, piece=4096)
    machine.lingers = True
    (tmp_path / "first").mkdir()
    host = OnLinux(machine)
    found, trials, files, _path, _ = timed(tmp_path / "first", journal, 2, host=host, evidence=source(tmp_path / "first", TIMED_AT))
    assert found.valid is False and found.cost_ms == () and found.reason.startswith("a:"), found.reason
    assert permits(host, "speed-a") == [2] and machine.count("fork") == 1 and [row[5] for row in trials] == [2]
    assert machine.members[ROOT + "/speed-a-1"] == [100] and machine.count("rmdir") == 0 and written(files)[1] == (0, 0)
    for number, runs in enumerate((("speed-a", "speed-b"), ("speed-x", "speed-y"))):
        (tmp_path / f"again{number}").mkdir()
        again = OnLinux(machine)
        once_more, rows, files_again, _path, _ = timed(tmp_path / f"again{number}", journal, 2, host=again, runs=runs,
                                                       evidence=source(tmp_path / f"again{number}", TIMED_AT))
        assert once_more.valid is False and once_more.cost_ms == () and machine.count("fork") == 1 and machine.count("mkdir") == 1
        assert again.channels == [] and written(files_again) == [(0, 0), (0, 0)] and rows == [], rows


# ------------------------------------------------------------------- the project's own path


def test_the_project_s_entries_on_this_manifest_register_nothing_and_fork_nothing(tmp_path):
    """The manifest as an expectation, a copy and a host seen, all said to be the project's: nobody verified them
    apart from the caller (`VERIFIED` is empty), a version is fixed nowhere, and the speed share has no balance.
    Read only: nothing is registered, no group made, no worker forked, no permit given."""
    seen = replace(SEEN, simulated=False)
    (tmp_path / "copy").mkdir()
    made = Stored(tmp_path, "WAL").handed(OnLinux(piece=4096))
    try:
        found, trials = made.run(chunk=(4, 180), made_up=False, evidence=vm.source_of(str(tmp_path / "copy"), seen))
        assert (found.valid, found.report, found.made_up) == (False, None, False) and trials == [] and made.host.sim.log == []
        assert found.reason.startswith(("both:", "training:")), found.reason
    finally:
        made.close()
    (tmp_path / "t").mkdir()
    found, trials, watch, _ = timed_alone(tmp_path / "t", vm.source_of(str(tmp_path / "copy"), seen), made_up=False)
    assert (found.valid, found.made_up) == (False, False) and trials == [] and watch[0].calls == watch[1].calls == [], found.reason


# -------------------------------------------- loaded from elsewhere after the last whole check (review 8197950186)


def test_between_whole_checks_what_is_loaded_is_one_of_the_marks(tmp_path, loaded):
    """The light asking reads no file: nothing loaded since the last clear judgment and every module still the
    object under its name. A reload, a drop, another object, a load from elsewhere - each is another mark."""
    from training.copy_evidence import light

    src = replace(source(tmp_path, TIMED_AT), loaded=loaded)
    assert light(src) is None  # not judged yet: no mark
    assert loaded() is None and light(src)[-1] == ("loaded", None) and light(src) == light(src)
    assert light(source(tmp_path, TIMED_AT)) == light(src)[:-1]  # with nothing asked the marks are #78's
    core = sys.modules[loaded.made.pk + ".core"]
    sys.modules[loaded.made.pk + ".core"] = object()
    assert light(src) is None
    sys.modules[loaded.made.pk + ".core"] = core
    assert light(src)[-1] == ("loaded", None)
    loaded.swap()
    assert loaded.refused is True and light(src) is None and loaded() == "loaded_refused_sealed" and light(src) is None


def all_that_was_done(host, *runs):
    """What has been done so far, each apart: groups made, workers made, and the permits of each run's workers."""
    return host.sim.count("mkdir"), host.sim.count("fork"), *(permits(host, run) for run in runs)


def timing_swapped_after(tmp_path, loaded, journal, chunk, after):
    host = OnLinux(cost=S // 4, piece=4096)
    loaded.after = after
    loaded.at_swap = lambda: all_that_was_done(host, "speed-a", "speed-b")
    found, trials, files, _path, _ = timed(tmp_path, journal, chunk, host=host, evidence=replace(source(tmp_path, TIMED_AT), loaded=loaded))
    return host, found, trials, files


def test_the_marks_asked_in_a_timing_that_stands(tmp_path, loaded):
    host, found, _trials, _files = timing_swapped_after(tmp_path, loaded, "WAL", 2, None)
    assert found.valid is True and loaded.swapped is False and loaded.asked == [None, None] and loaded.lights >= 12
    assert permits(host, "speed-a") == [2] and permits(host, "speed-b") == [2]
    assert loaded.lights <= 40, loaded.lights  # every point of it is tried below


@pytest.mark.parametrize("journal, chunk, caught", [("WAL", 2, False), ("WAL", 2, True), ("DELETE", 1, True)])
@pytest.mark.parametrize("after", range(1, 41))
def test_a_timing_gives_no_permit_after_a_module_was_loaded_from_elsewhere_whenever_that_was(tmp_path, loaded, journal, chunk, caught, after):
    """The swap is tried as the `after`-th light asking is answered, once its answer has been worked out - at every
    point between two askings, the last before the result among them. What was judged is sealed: the swap is not
    done, and the asking it was tried in says so. From there on not one group, worker or permit more; what was
    used before is booked and stays; and no valid result. `caught`: whoever tried it swallows the refusal and the
    asking still says all is well - the refusal is known all the same (review 8200492309)."""
    loaded.quiet = caught
    host, found, trials, files = timing_swapped_after(tmp_path, loaded, journal, chunk, after)
    if not loaded.swapped:
        assert found.valid is True and loaded.lights < after
        return
    assert loaded.refused is True and all_that_was_done(host, "speed-a", "speed-b") == loaded.seen, (after, found.reason)
    assert (found.valid, found.cost_ms) == (False, ()), (after, found.reason)
    a, b = loaded.seen[2:]
    hands = written(files)
    assert hands[0][0] <= sum(a) and hands[1][0] <= sum(b)  # (a hand whose call was not taken over in the end is charged and not stored)
    assert len(trials) == 2 or b == []
    # Where a call's end is not clear the guard books all the call asked for: more than was let go, never less.
    for one, row in zip((a, b), trials, strict=False):
        assert sum(one) <= row[5] <= 2 and row[6] >= 250 * sum(one), (after, trials)
    if sum(a) == 2 and b:
        assert trials[0][5:7] == (2, 500) and hands[0] == (2, 26)  # arm a's own account stays


@pytest.mark.parametrize("journal, chunk, after", [("WAL", 2, 26), ("WAL", 2, 27), ("WAL", 2, 28), ("WAL", 2, 29),
                                                   ("DELETE", 1, 30), ("DELETE", 1, 31), ("DELETE", 1, 32), ("DELETE", 1, 33)])
def test_the_result_is_held_to_what_is_loaded_as_the_last_permit_is(tmp_path, loaded, journal, chunk, after):
    """Review 8199644533: at 27 and 31 all the hands are done and only the result is still to be confirmed - that is the
    asking before the groups are taken away (CASH-10C); then there is one when they are gone, and one, the last, after
    the clock was read once more (review of f0d9629)."""
    host, found, trials, files = timing_swapped_after(tmp_path, loaded, journal, chunk, after)
    assert loaded.swapped is True and (found.valid, found.cost_ms) == (False, ()), found.reason
    assert all_that_was_done(host, "speed-a", "speed-b") == loaded.seen
    last = {"WAL": 29, "DELETE": 33}[journal]
    assert loaded.lights == last or after < last
    assert host.sim.count("rmdir") == (4 // chunk if after >= last - 1 else 0)
    if after >= last - 2:
        assert sum(loaded.seen[2]) == sum(loaded.seen[3]) == 2 and [row[5:7] for row in trials] == [(2, 500)] * 2 and written(files) == [(2, 26)] * 2


@pytest.mark.parametrize("caught", [True, False])
@pytest.mark.parametrize("after", [25, 26, 27, 28, 29])
def test_a_plain_reload_that_was_refused_ends_it_whoever_caught_it(tmp_path, loaded, after, caught):
    """Review 8200492309: the module that is there, by `importlib.reload`, and `Sealed` caught or passed on. It is
    still the module that was judged - and the record is void from there on: at the last permit, and at the result."""
    loaded.quiet, loaded.reloads = caught, True
    core = sys.modules[loaded.made.pk + ".core"]
    host, found, trials, files = timing_swapped_after(tmp_path, loaded, "WAL", 2, after)
    assert loaded.refused is True and core is sys.modules[loaded.made.pk + ".core"] and core.VALUE == 1
    assert loaded.made.record.odd == {loaded.made.pk + ".core": "refused_sealed"} and loaded.void() == "refused_sealed"
    assert all_that_was_done(host, "speed-a", "speed-b") == loaded.seen and (found.valid, found.cost_ms) == (False, ())
    assert trials[0][5:7] == (2, 500) and written(files)[0] == (2, 26)
    if after >= 27:
        assert trials[1][5:7] == (2, 500) and written(files)[1] == (2, 26)


@pytest.mark.parametrize("where", ["the last look at the files", "the seats"])
def test_a_load_refused_in_what_is_asked_after_the_light_asking_is_known_too(tmp_path, loaded, monkeypatch, where):
    """Not in the asking of what is loaded but in one that comes after it, as the last permit is asked for."""
    from training import t0_timing

    host = OnLinux(cost=S // 4, piece=4096)
    loaded.quiet = loaded.reloads = True
    loaded.at_swap = lambda: all_that_was_done(host, "speed-a", "speed-b")
    owner, name = (t0_timing, "_mark") if where == "the last look at the files" else (t0_timing._SentAs, "settles")
    real = getattr(owner, name)

    def asked(*given):
        said = real(*given)
        if not loaded.swapped and sum(permits(host, "speed-b")) == 1 and loaded.lights:
            loaded.swap()
        return said

    monkeypatch.setattr(owner, name, asked)
    found, trials, _files, _path, _ = timed(tmp_path, "WAL", 2, host=host, evidence=replace(source(tmp_path, TIMED_AT), loaded=loaded))
    assert loaded.refused is True and all_that_was_done(host, "speed-a", "speed-b") == loaded.seen
    assert (found.valid, found.cost_ms) == (False, ()) and trials[0][5:7] == (2, 500)


def test_an_asking_with_a_light_form_that_cannot_say_a_load_was_refused_begins_nothing(tmp_path, loaded):
    host = OnLinux(cost=S // 4, piece=4096)

    class Mute:
        def __call__(self):
            return loaded()

        def light(self):
            return loaded.light()

    found, trials, files, _path, _ = timed(tmp_path, "WAL", 2, host=host, evidence=replace(source(tmp_path, TIMED_AT), loaded=Mute()))
    assert found.valid is False and trials == [] and host.sim.log == [] and written(files) == [(0, 0), (0, 0)]


def cash_swapped_after(tmp_path, loaded, after, crash=False):
    host = OnLinux(cost=S // 8, piece=4096)
    if crash:
        host.sim.crash = lambda proc: proc.group.endswith("/run-e-1")
    made = Stored(tmp_path, "WAL").handed(host)
    loaded.after = after
    loaded.at_swap = lambda: all_that_was_done(host, "run-t", "run-e")
    try:
        found, trials = made.run(chunk=(4, 7), evidence=replace(source(tmp_path, SHA), loaded=loaded))
        return host, found, trials, sum(len(hands) for hands, _ in made.booked()[TRAINED:])
    finally:
        made.close()


def test_the_marks_asked_in_a_trial_that_stands(tmp_path, loaded):
    host, found, _trials, _hands = cash_swapped_after(tmp_path, loaded, None)
    assert found.valid is True and loaded.swapped is False and loaded.asked == [None, None]
    assert permits(host, "run-t") == [4] and sum(permits(host, "run-e")) == 180 and loaded.lights >= 100, loaded.lights


@pytest.mark.parametrize("caught", [False, True])
@pytest.mark.parametrize("after", [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 14, 16, 18, 20, 24, 28, 32, 40, 60, 100])
def test_a_trial_gives_no_permit_after_a_module_was_loaded_from_elsewhere_whenever_that_was(tmp_path, loaded, after, caught):
    loaded.quiet = caught
    host, found, trials, hands = cash_swapped_after(tmp_path, loaded, after)
    if not loaded.swapped:
        assert found.valid is True and loaded.lights < after
        return
    assert loaded.refused is True and all_that_was_done(host, "run-t", "run-e") == loaded.seen, (after, found.reason)
    assert (found.valid, found.report) == (False, None), (after, found.reason)
    e = sum(loaded.seen[3])
    assert e == 0 or [row[5] for row in trials] == [4, e], (after, trials)
    assert hands <= e


@pytest.mark.parametrize("caught", [False, True])
@pytest.mark.parametrize("after", [12, 14, 16, 18, 20, 24, 28])
def test_with_the_first_receipt_lost_too_what_was_used_before_the_swap_stays_and_nothing_is_added(tmp_path, loaded, after, caught):
    loaded.quiet = caught
    host, found, trials, hands = cash_swapped_after(tmp_path, loaded, after, crash=True)
    assert (found.valid, found.report) == (False, None)
    if loaded.swapped:
        assert loaded.refused is True and all_that_was_done(host, "run-t", "run-e") == loaded.seen, (after, found.reason)
        t, e = loaded.seen[2:]
        assert hands <= sum(e) and [row[5] for row in trials][:1] == ([sum(t)] if sum(t) else [])  # (the training's, whole or not)


@pytest.mark.parametrize("caught", [True, False])
def test_a_reload_refused_at_the_trial_s_last_asking_leaves_no_report(tmp_path, loaded, monkeypatch, caught):
    """The evaluation is played, booked and gone through; only the result is still to be given."""
    from training import cash_trial

    real, at = cash_trial.light, []
    for name in ("stands", "swapped", "again"):
        (tmp_path / name).mkdir()

    def light(evidence):
        said = real(evidence)
        at.append(loaded.lights)
        return said

    monkeypatch.setattr(cash_trial, "light", light)
    host, found, _trials, _hands = cash_swapped_after(tmp_path / "stands", loaded, None)
    assert found.valid is True and sum(permits(host, "run-e")) == 180
    last = at[-1]
    other = Loaded(tmp_path / "again")
    try:
        other.quiet, other.reloads = caught, True
        host, found, trials, hands = cash_swapped_after(tmp_path / "swapped", other, last)
        assert other.refused is True and (found.valid, found.report) == (False, None), found.reason
        assert all_that_was_done(host, "run-t", "run-e") == other.seen and hands == 180 and [row[5] for row in trials] == [4, 180]
    finally:
        other.made.close()


# The two points of review 8197950186: after the second part's last whole check and before it is registered.


@pytest.mark.parametrize("journal, chunk", [("WAL", 2), ("DELETE", 1)])
@pytest.mark.parametrize("arm, whole", [("a", 1), ("b", 2)])
def test_loaded_from_elsewhere_as_the_meter_is_read_before_an_arm_is_registered_that_arm_has_nothing(tmp_path, loaded, journal, chunk, arm, whole):
    host = OnLinux(cost=S // 4, piece=4096)

    def reading(_host):
        if len(loaded.asked) == whole and not loaded.swapped:
            loaded.at_swap = lambda: (permits(host, "speed-a"), permits(host, "speed-b"), host.sim.count("fork"))
            loaded.swap()

    found, trials, files, _path, _ = timed(tmp_path, journal, chunk, host=host, reading=reading, evidence=replace(source(tmp_path, TIMED_AT), loaded=loaded))
    assert loaded.swapped is True and found.valid is False and found.cost_ms == () and found.nets == (), found.reason
    if arm == "a":
        assert trials == [] and host.sim.log == [] and written(files) == [(0, 0), (0, 0)]
        return
    assert loaded.seen == ([chunk] * (2 // chunk), [], 2 // chunk)
    assert permits(host, "speed-a") == [chunk] * (2 // chunk) and permits(host, "speed-b") == [] and host.sim.count("fork") == 2 // chunk
    assert host.sim.count("mkdir") == 2 // chunk and [row[5:7] for row in trials] == [(2, 500)] and written(files) == [(2, 26), (0, 0)]
    reference_on_the_made_up_host(tmp_path, journal, chunk, files, 1)


@pytest.mark.parametrize("lost", [False, True])
def test_loaded_from_elsewhere_as_the_evaluation_s_clock_is_read_it_has_nothing(tmp_path, loaded, lost):
    host = OnLinux(cost=S // 8, piece=4096)
    if lost:
        host.sim.crash = lambda proc: proc.group.endswith("/run-e-1")
    made = Stored(tmp_path, "WAL").handed(host)
    try:
        evaluating = made.measures(7)
        real = evaluating["clock"]

        def clock():
            if len(loaded.asked) == 2 and not loaded.swapped:
                loaded.swap()
            return real()

        found, trials = made.run(chunk=(4, 7), evidence=replace(source(tmp_path, SHA), loaded=loaded), evaluating={**evaluating, "clock": clock})
        assert loaded.swapped is True and (found.valid, found.report) == (False, None), found.reason
        assert permits(host, "run-t") == [4] and permits(host, "run-e") == [] and (host.sim.count("fork"), host.sim.count("mkdir")) == (1, 1)
        assert figures(trials) == [TRAINING] and sum(len(hands) for hands, _ in made.booked()[TRAINED:]) == 0
    finally:
        made.close()


# ------------------------------------------------------------------- what the operations do not take


@pytest.mark.parametrize("python, gate", [("/copy/python", GATE_PATH), (PYTHON_PATH, "/copy/lab/training/worker_gate.py")])
def test_another_interpreter_or_gate_registers_nothing_through_the_entry(tmp_path, python, gate):
    host = OnLinux(cost=S // 4, piece=4096)
    host.sim.files.update({python: "", gate: ""})
    host.ops._python, host.ops._gate = python, gate
    found, trials, files, _path, _ = timed(tmp_path, "WAL", 2, host=host, evidence=source(tmp_path, TIMED_AT))
    assert found.valid is False and found.reason.startswith("a:isolation:"), found.reason
    assert trials == [] and host.sim.log == [] and written(files) == [(0, 0), (0, 0)]


def test_after_a_timing_a_group_is_gone_and_is_not_taken_away_a_second_time(tmp_path):
    """The entries take their groups away themselves, once booked (CASH-10C, `test_retired_store`): whoever asks the
    same operations for it afterwards is refused, and asked for no line."""
    host = OnLinux(cost=S // 4, piece=4096)
    found, _trials, _files, _path, _ = timed(tmp_path, "WAL", 2, host=host, evidence=source(tmp_path, TIMED_AT))
    paths, looked = [ROOT + "/speed-a-1", ROOT + "/speed-b-1"], []
    assert found.valid is True and found.taken == (1, 1) and host.sim.used == {} and host.sim.gone == dict.fromkeys(paths, S // 2)
    for path in paths:
        with pytest.raises(_ops.Refused, match="not_our_group"):
            host.ops.retire(path, lambda *given: looked.append(given) or True)
    assert looked == [] and host.sim.count("rmdir") == 2 and host.ops.frozen is None


# ------------------------------------------------------------- review 8198938959: an answer that is not `it stands`


@pytest.mark.parametrize("entry", ["timing", "trial"])
@pytest.mark.parametrize("how", ["swapped at the first", "raises", "a word", "not a word"])
def test_a_light_asking_that_never_says_it_stands_begins_nothing(tmp_path, loaded, entry, how):
    """The same `loaded_changed` twice is no steady state: it is twice amiss."""
    host = OnLinux(cost=S // 4, piece=4096)

    class Amiss:
        asked, void = 0, staticmethod(loaded.void)  # (it could be gone by, but for what its light form says)

        def __call__(self):
            return loaded()

        def light(self):
            self.asked += 1
            if how == "swapped at the first":
                if self.asked == 1:
                    loaded.swap()
                return loaded.light()
            if how == "raises":
                raise ValueError("not said")
            return "loaded_changed" if how == "a word" else 7

    amiss = Amiss()
    if entry == "timing":
        found, trials, files, _path, _ = timed(tmp_path, "WAL", 2, host=host, evidence=replace(source(tmp_path, TIMED_AT), loaded=amiss))
        assert found.cost_ms == () and written(files) == [(0, 0), (0, 0)]
    else:
        made = Stored(tmp_path, "WAL").handed(host)
        try:
            found, trials = made.run(chunk=(4, 7), evidence=replace(source(tmp_path, SHA), loaded=amiss))
            assert found.report is None and sum(len(hands) for hands, _ in made.booked()) == 0
        finally:
            made.close()
    assert amiss.asked >= 1 and found.valid is False, found.reason
    assert trials == [] and host.sim.log == []


@pytest.mark.parametrize("how", ["stopped", "taken over", "stopped and loaded again in place", "loaded again in place", "nothing"])
def test_a_record_that_no_longer_watches_before_arm_b_is_registered_gives_it_nothing(tmp_path, loaded, how):
    """After arm b's whole check, as the meter is read for it: the watching ends, or the same module object is run
    again from other bytes and the disk put back. What is on the disk is right again; what runs is not known to be."""
    host, done = OnLinux(cost=S // 4, piece=4096), []
    core = loaded.made.pk + ".core"

    def reading(_host):
        if len(loaded.asked) != 2 or done:
            return
        done.append(how)
        if how.startswith("stopped"):
            vm.unwatch(loaded.made.record)
        if how == "taken over":
            with pytest.raises(RuntimeError):  # no other watch of it is begun over a sealed one
                vm.watch(loaded.made.root, (loaded.made.pk,))
            loaded.made.record.ended = "overtaken"
        if how.endswith("in place"):
            path = loaded.made.root / loaded.made.pk / "core.py"
            text, module = path.read_text(), sys.modules[core]
            path.write_text("VALUE = 7\n")
            importlib.invalidate_caches()
            with pytest.raises(vm.Sealed):  # stopped or not: not run at all
                importlib.reload(module)
            path.write_text(text)
            assert module is sys.modules[core] and module.VALUE == 1

    found, trials, files, _path, _ = timed(tmp_path, "WAL", 2, host=host, reading=reading, evidence=replace(source(tmp_path, TIMED_AT), loaded=loaded))
    assert done == [how]
    if how == "nothing":
        assert found.valid is True and permits(host, "speed-b") == [2]
        return
    assert found.valid is False and found.cost_ms == (), found.reason
    assert permits(host, "speed-a") == [2] and permits(host, "speed-b") == [] and (host.sim.count("mkdir"), host.sim.count("fork")) == (1, 1)
    assert [row[5:7] for row in trials] == [(2, 500)] and written(files) == [(2, 26), (0, 0)]


# --------------------------------- review 8202024399: refused between an entry's last asking and what is really done


class At:
    """One moment inside a call of the machine's: `act` is run there once, just before that call comes back."""

    def __init__(self, host, monkeypatch, run, where, act):
        self.host, self.run, self.act, self.fired, self.answering = host, run, act, False, None
        sim, self.armed, self.pieces = host.sim, False, []
        group = ROOT + f"/{run}-1"
        self.wrap(monkeypatch, sim, "groups", lambda *_: where == "the last look before the group" and self.asking == group)
        self.wrap(monkeypatch, sim, "pipe", lambda *_, cloexec=False: where == "the ready pipe" and cloexec and group in sim.used)
        self.wrap(monkeypatch, sim, "write", lambda _fd, data: where == "the order written" and b'"kind":"order"' in data and self.run_of(data))
        self.wrap(monkeypatch, sim, "bind", lambda *_: where == "the worker bound" and group in sim.used)
        self.wrap(monkeypatch, sim, "clock_us", lambda: self.armed or (where == "the clock before the second yes" and self.answering == 1))
        made = host.ops.mkdir
        self.asking = None

        def mkdir(path):
            self.asking = path
            return made(path)

        monkeypatch.setattr(host.ops, "mkdir", mkdir)
        answer = _wire.SupervisorEnd.answer

        def answered(end, yes):
            self.answering = end.permits if end._run_id == run and yes is True else None
            try:
                return answer(end, yes)
            finally:
                self.answering = None

        monkeypatch.setattr(_wire.SupervisorEnd, "answer", answered)
        if where.startswith("the second yes") or where == "gone on with":
            real = sim.write

            def write(fd, data):
                if self.answering == 1 and not self.pieces:
                    self.pieces.append(len(data))
                    self.armed = where != "gone on with"
                    if where.endswith("not taken"):
                        raise BlockingIOError
                    real(fd, data[:1])
                    return 1
                return real(fd, data)

            monkeypatch.setattr(sim, "write", write)

    def run_of(self, data):
        return f'"run":"{self.run}"'.encode() in data

    def wrap(self, monkeypatch, sim, name, now):
        real = getattr(sim, name)

        def call(*given, **more):
            said = real(*given, **more)
            if not self.fired and now(*given, **more):
                self.fired = True
                self.act()
            return said

        monkeypatch.setattr(sim, name, call)


STARTING = ["the last look before the group", "the ready pipe", "the worker bound", "the order written"]
ANSWERING = ["the clock before the second yes", "the second yes not taken", "the second yes taken by a byte"]


def evidence_amiss(host, path):
    """A group's exit cannot be read for once; whoever asked says nothing of it, and it can be read again."""
    real = host.sim.read

    def read(where, size=None):
        if where == path + "/cgroup.events":
            raise FileNotFoundError(where)
        return real(where, size)

    host.sim.read = read
    with pytest.raises(FileNotFoundError):
        host.ops.read_file(path + "/cgroup.events")
    host.sim.read = real
    assert host.ops.frozen == "exit_evidence_missing"


def yeses(host, run):
    """The permits of a run's workers that got as far as being asked for any."""
    return [channel.end.permits for channel in host.channels if channel.end._run_id == run]


def what_was_done(host, *runs):
    return (host.sim.count("mkdir"), host.sim.count("fork"), host.sim.count("released"), *(yeses(host, run) for run in runs))


@pytest.mark.parametrize("what", ["a load", "evidence"])
@pytest.mark.parametrize("where", STARTING + ANSWERING)
def test_nothing_is_begun_or_given_in_arm_b_once_it_is_refused_whatever_was_on_its_way(tmp_path, loaded, monkeypatch, where, what):
    """Not one group, worker, release or permit more than when it was refused, and no second hand of arm b's - be
    it on the way there, or a yes counted and not yet written out. What arm a did stands; so does what b used."""
    host, seen = OnLinux(cost=S // 4, piece=4096), []
    loaded.quiet = loaded.reloads = True

    def refused():
        seen.append(what_was_done(host, "speed-a", "speed-b"))
        loaded.swap() if what == "a load" else evidence_amiss(host, ROOT + "/speed-a-1")

    at = At(host, monkeypatch, "speed-b", where, refused)
    found, trials, files, _path, _ = timed(tmp_path, "WAL", 2, host=host, evidence=replace(source(tmp_path, TIMED_AT), loaded=loaded))
    assert at.fired is True and what_was_done(host, "speed-a", "speed-b")[:3] == seen[0][:3], (seen, found.reason)
    assert (found.valid, found.cost_ms) == (False, ()) and loaded.refused is (what == "a load"), found.reason
    assert seen[0][:3] == {"the last look before the group": (1, 1, 1), "the ready pipe": (2, 1, 1), "the worker bound": (2, 2, 1),
                           "the order written": (2, 2, 1)}.get(where, (2, 2, 2))
    given = {"the clock before the second yes": [1], "the second yes not taken": [2], "the second yes taken by a byte": [2]}.get(where, [])
    assert yeses(host, "speed-a") == [2] and yeses(host, "speed-b") == given
    assert trials[0][5:7] == (2, 500) and written(files)[0] == (2, 26) and written(files)[1][0] <= (1 if given else 0)
    assert host.sim.used.get(ROOT + "/speed-b-1", 0) == (S // 4 if given else 0)
    if given:  # what was let go is what is booked for it: one hand's time, and a yes the guard had said stays said
        assert trials[1][5:7] == (2, 250)
    else:  # a start that broke off is booked as the guard books one: no less than all it was given
        assert len(trials) == 1 or trials[1][5] == 2
    assert all(proc.exited for proc in host.sim.workers) and sorted(host.sim.closed) == list(range(10, host.sim.fd))


def test_a_second_yes_taken_by_a_byte_is_gone_on_with_once_when_nothing_is_amiss(tmp_path, loaded, monkeypatch):
    host = OnLinux(cost=S // 4, piece=4096)
    at = At(host, monkeypatch, "speed-b", "gone on with", lambda: None)
    found, trials, files, _path, _ = timed(tmp_path, "WAL", 2, host=host, evidence=replace(source(tmp_path, TIMED_AT), loaded=loaded))
    assert len(at.pieces) == 1 and found.valid is True and what_was_done(host, "speed-a", "speed-b") == (2, 2, 2, [2], [2])
    assert [row[5:7] for row in trials] == [(2, 500)] * 2 and written(files) == [(2, 26)] * 2


@pytest.mark.parametrize("where", STARTING + ANSWERING)
def test_nothing_is_begun_or_given_in_the_evaluation_once_a_load_is_refused(tmp_path, loaded, monkeypatch, where):
    host, seen = OnLinux(cost=S // 8, piece=4096), []
    host.sim.crash = lambda proc: proc.group.endswith("/run-e-1")
    loaded.quiet = loaded.reloads = True

    def refused():
        seen.append(what_was_done(host, "run-t", "run-e"))
        loaded.swap()

    at = At(host, monkeypatch, "run-e", where, refused)
    made = Stored(tmp_path, "WAL").handed(host)
    try:
        found, trials = made.run(chunk=(4, 7), evidence=replace(source(tmp_path, SHA), loaded=loaded))
        hands = sum(len(one) for one, _ in made.booked()[TRAINED:])
    finally:
        made.close()
    assert at.fired is loaded.refused is True and what_was_done(host, "run-t", "run-e")[:3] == seen[0][:3], (seen, found.reason)
    given = {"the clock before the second yes": [1], "the second yes not taken": [2], "the second yes taken by a byte": [2]}.get(where, [])
    assert (found.valid, found.report) == (False, None) and yeses(host, "run-t") == [4] and yeses(host, "run-e") == given
    assert hands <= (1 if given else 0) and host.sim.used.get(ROOT + "/run-e-1", 0) == (S // 8 if given else 0)
    assert figures(trials)[0] == TRAINING and all(proc.exited for proc in host.sim.workers)


def test_a_source_s_asking_is_handed_down_to_every_host_that_can_hold_to_it(tmp_path, loaded):
    from types import SimpleNamespace

    from training.copy_evidence import hold_to

    host = OnLinux()
    ours, none = SimpleNamespace(system=SimpleNamespace(_host=host)), SimpleNamespace(system=SimpleNamespace(_host=object()))
    src = replace(source(tmp_path, TIMED_AT), loaded=loaded)
    assert hold_to(src, (ours, ours)) is True and host.ops._voids == [loaded.void]
    assert hold_to(src, (ours, none)) is hold_to(src, (None,)) is False
    assert hold_to(source(tmp_path, TIMED_AT), (none,)) is hold_to(None, (none,)) is True  # nothing asked, nothing to hold to
    assert host.ops.holds() is True
    assert loaded() is None
    loaded.reloads = True
    loaded.swap()
    assert host.ops.holds() is False


# ------------------------------------------ review 8203185368: the end of a call, and what the groups were made with


class Two:
    """A host for each part, each on a machine of its own; to the fixtures' meters and clock they are one."""

    def __init__(self, first, second, kind=OnLinux, **more):
        self.of = {first: kind(**more), second: kind(**more)}

    used = property(lambda self: {path: used for one in self.of.values() for path, used in one.used.items()})
    members = property(lambda self: {path: there for one in self.of.values() for path, there in one.members.items()})
    now = property(lambda self: sum(one.now for one in self.of.values()))

    @staticmethod
    def handed_out(monkeypatch, where):
        real = where.CgroupSystem
        monkeypatch.setattr(where, "CgroupSystem", lambda host, root, run_id, enabled: real(host.of[run_id] if type(host) is Two else host,
                                                                                            root=root, run_id=run_id, enabled=enabled))


def for_run(host, run):
    return host.of[run] if type(host) is Two else host


def after_the_last_wait(host, run, used, act):
    """`act` as the wait for the worker that used all of it has its answer, before whoever waited is given it."""
    sim = for_run(host, run).sim
    real, told = sim.wait, []

    def wait(pid):
        said = real(pid)
        if said == used and not told and next(one for one in sim.workers if one.pid == pid).group.startswith(ROOT + f"/{run}-"):
            told.append(pid)
            act()
        return said

    sim.wait = wait
    return told


# (CASH-10C: the last but two is asked before the groups are taken away, and the others when they are gone: what is found
# then is of a group that stood before, for theirs are not there any more. The last of all comes after the clock was
# read once more - review of f0d9629)
ENDS_AT = ["the last wait", "the meter outside", "the last light asking but two", "the last light asking but one", "the last light asking"]
LIGHT_AT = dict(zip(ENDS_AT[2:], (27, 28, 29), strict=True))


@pytest.mark.parametrize("where", ENDS_AT)
@pytest.mark.parametrize("made_with, arm", [("one host", "a"), ("one host", "b"), ("a host each", "a"), ("a host each", "b")])
def test_a_timing_whose_groups_were_made_by_what_is_frozen_since_is_no_timing(tmp_path, loaded, monkeypatch, made_with, arm, where):
    """All four hands are played and booked, and the evidence of one exit could not be read for once. The accounts,
    the permits and what was used stay as they were; there is no cost, and the reason says whose groups."""
    Two.handed_out(monkeypatch, table_handover)
    host = OnLinux(cost=S // 4, piece=4096) if made_with == "one host" else Two("speed-a", "speed-b", cost=S // 4, piece=4096)
    fired, group = [], ROOT + f"/speed-{arm}-1"
    if where in ENDS_AT[-2:]:
        group = froze_before(for_run(host, f"speed-{arm}"))

    def act():
        if not fired:
            fired.append(where)
            evidence_amiss(for_run(host, f"speed-{arm}"), group)

    more = {}
    if where == "the last wait":
        after_the_last_wait(host, "speed-b", S // 2, act)
    elif where == "the meter outside":
        path = ROOT + "/speed-b-1"
        more["reading"] = lambda _host: act() if host.used.get(path) == S // 2 and host.members[path] == [] else None
    else:
        loaded.after, loaded.swap = LIGHT_AT[where], lambda: (setattr(loaded, "swapped", True), act())
    found, trials, files, _path, _ = timed(tmp_path, "WAL", 2, host=host, evidence=replace(source(tmp_path, TIMED_AT), loaded=loaded), **more)
    whose = "a" if made_with == "one host" else arm
    assert fired == [where] and (found.valid, found.cost_ms, found.reason) == (False, (), f"{whose}:host_frozen:exit_evidence_missing")
    assert [row[5:7] for row in trials] == [(2, 500)] * 2 and written(files) == [(2, 26)] * 2
    assert permits(for_run(host, "speed-a"), "speed-a") == permits(for_run(host, "speed-b"), "speed-b") == [2]
    assert sorted(used for used in host.used.values() if used) == [S // 2] * 2


def test_a_timing_on_a_host_each_with_nothing_amiss_stands(tmp_path, loaded, monkeypatch):
    Two.handed_out(monkeypatch, table_handover)
    host = Two("speed-a", "speed-b", cost=S // 4, piece=4096)
    found, trials, files, _path, _ = timed(tmp_path, "WAL", 2, host=host, evidence=replace(source(tmp_path, TIMED_AT), loaded=loaded))
    assert (found.valid, found.reason, found.cost_ms) == (True, None, (500, 500)) and written(files) == [(2, 26)] * 2
    assert all(len(one.ops._voids) == 2 for one in host.of.values()) and [row[5:7] for row in trials] == [(2, 500)] * 2


@pytest.mark.parametrize("made_with, part", [("one host", "run-t"), ("one host", "run-e"), ("a host each", "run-t"), ("a host each", "run-e"),
                                             ("a host each", None), ("one host", None)])
def test_a_trial_whose_groups_were_made_by_what_is_frozen_since_has_no_report(tmp_path, monkeypatch, made_with, part):
    Two.handed_out(monkeypatch, trial_chain)
    host = OnLinux(piece=4096) if made_with == "one host" else Two("run-t", "run-e", piece=4096)
    history = used()
    made = Stored(tmp_path, "DELETE", given={"principal": 40_000}).handed(host)
    fired = after_the_last_wait(host, "run-e", 180 * (S // 100), lambda: part and evidence_amiss(for_run(host, part), ROOT + f"/{part}-1"))
    try:
        more = {"measures": {**made.measures(4), "history": history}, "evaluating": {**made.measures(180), "history": history}}
        found, trials = made.run(chunk=(4, 180), evidence=source(tmp_path, SHA), **more)
        assert len(fired) == 1 and [row[5:7] for row in trials] == [(4, 40), (180, 1800)] and cash_left(made, history) == (True, 1_858_160)
        assert permits(for_run(host, "run-t"), "run-t") == [4] and permits(for_run(host, "run-e"), "run-e") == [180]
        if part is None:
            assert (found.valid, found.reason, found.report["scored"]) == (True, None, True)
        else:
            whose = "evaluation" if (made_with, part) == ("a host each", "run-e") else "training"
            assert (found.valid, found.report, found.reason) == (False, None, f"{whose}:host_frozen:exit_evidence_missing")
    finally:
        made.close()


@pytest.mark.parametrize("where, hands", [("after its first hand", 1), ("at its last reading", 2)])
def test_the_worker_of_an_arm_that_failed_is_waited_for_before_the_timing_comes_back(tmp_path, monkeypatch, where, hands):
    """Arm b's `cpu.stat` cannot be read once. It is booked all it was given and the book stopped, as before; and its
    worker was waited for, once, before the timing answered."""
    from training.group_supervisor import GroupSupervisor

    host = OnLinux(cost=S // 4, piece=4096)
    path, sim, told, ending, waits = ROOT + "/speed-b-1", host.sim, [], [], []
    real, wait, end = sim.read, sim.wait, GroupSupervisor._end

    def read(asked, size=None):
        if asked == path + "/cpu.stat" and not told and sim.used[path] >= hands * S // 4 and (hands == 1 or ending):
            told.append(sim.used[path])
            raise FileNotFoundError(asked)
        return real(asked, size)

    def waited(pid):
        said = wait(pid)
        if said is not None:
            waits.append((pid, said))
        return said

    def ended(self, group, *given, **more):
        if group._path == path:
            ending.append(True)
        return end(self, group, *given, **more)

    sim.read, sim.wait = read, waited
    monkeypatch.setattr(GroupSupervisor, "_end", ended)
    found, trials, _files, _path, _ = timed(tmp_path, "WAL", 2, host=host, evidence=source(tmp_path, TIMED_AT))
    assert told == [hands * S // 4] and (found.valid, found.reason) == (False, "b:supervisor_failed") and host.ops.frozen == "usage_missing"
    assert trials[0][5:7] == (2, 500) and trials[1][6] == 59_000
    assert waits == [(100, S // 2), (101, sim.used[path])] and host.ops._children[1].used == sim.used[path] >= hands * S // 4
    assert all(proc.exited for proc in sim.workers) and sorted(sim.closed) == list(range(10, sim.fd)) and path in sim.used
    assert host.waited(path) == sim.used[path] and len(waits) == 2


@pytest.mark.parametrize("says, made_up, expected", [
    ((None, None), True, None), ((None, None), False, None), (("x", None), True, (0, "x")), ((None, "x"), True, (1, "x")),
    (("x", "y"), False, (0, "x")), (("unsaid", None), True, None), (("unsaid", None), False, (0, "unsaid")),
    ((None, OSError()), True, (1, "unknown")), ((7, None), True, (0, "unknown"))])
def test_every_maker_is_asked_and_one_that_cannot_say_is_let_by_on_a_fixture_alone(says, made_up, expected):
    from types import SimpleNamespace

    from training.copy_evidence import frozen_among, makers

    def maker(said):
        def frozen():
            if isinstance(said, Exception):
                raise said
            return said

        return SimpleNamespace(system=SimpleNamespace(_host=SimpleNamespace(frozen=frozen)))

    both = tuple(maker(said) for said in says)
    assert frozen_among(makers(both), both, made_up) == expected
    # ... and the one it was made with, though another stands in its place by now
    if expected is not None:
        well = tuple(maker(None) for _ in says)
        assert frozen_among(makers(both), well, made_up) == frozen_among(makers(well), both, made_up) == expected
    none = (SimpleNamespace(system=None),)
    assert frozen_among(makers(none), none, True) is None and frozen_among(makers(none), none, False) == (0, "unsaid")


# ------------------------- review 8204409884: a group seen gone with somebody in it again; a wait that is late


def come_back(host, path, stays):
    """Somebody is read in a group seen gone, by both its files; and, unless `stays`, it is read empty again at once."""
    sim = host.sim
    frozen = host.ops.frozen
    for there in ([555],) if stays else ([555], []):
        sim.members[path] = there
        assert "populated 1" in host.ops.read_file(path + "/cgroup.events") if there else "populated 0" in host.ops.read_file(path + "/cgroup.events")
        assert host.ops.read_file(path + "/cgroup.procs").split() == [str(one) for one in there]
    assert host.ops.frozen is frozen is None and host.turned() >= 1


class Waited(OnLinux):
    """The children's count is what waits really gave, and rises with nothing else. `late`: how many times the wait
    for that worker, ended, is answered with "not yet" before it is answered."""

    def __init__(self, late=None, **more):
        super().__init__(**more)
        self.given, self.late, self.asked, wait = [], dict(late or {}), [], self.sim.wait

        def waited(pid):
            said = wait(pid)
            if said is not None and self.late.get(pid, 0) > 0:
                self.late[pid] -= 1
                said = None
                self.asked.append(pid)
            if said is not None:
                self.given.append((pid, said))
            return said

        self.sim.wait = waited

    members = property(lambda self: {path: [] if any(one.group == path and one.pid in dict(self.given) for one in self.sim.workers) else [1]
                                     for path in self.used})


NEVER = 10**9


@pytest.mark.parametrize("stays", [True, False], ids=["still there", "empty again at once"])
@pytest.mark.parametrize("where", STARTING + ANSWERING)
def test_no_yes_more_is_given_once_an_earlier_group_was_read_with_somebody_in_it(tmp_path, monkeypatch, where, stays):
    host, seen = Waited(cost=S // 4, piece=4096), []

    def act():
        seen.append(what_was_done(host, "speed-a", "speed-b"))
        come_back(host, ROOT + "/speed-a-1", stays)

    At(host, monkeypatch, "speed-b", where, act)
    found, trials, files, _path, _ = timed(tmp_path, "WAL", 2, host=host, evidence=source(tmp_path, TIMED_AT))
    given = {"the clock before the second yes": 1, "the second yes not taken": 2, "the second yes taken by a byte": 2}.get(where, 0)
    assert len(seen) == 1 and (found.valid, found.cost_ms) == (False, ()) and host.ops.frozen is None, found.reason
    assert yeses(host, "speed-a") == [2] and sum(yeses(host, "speed-b")) == given  # a yes that was counted stays counted
    assert host.sim.used.get(ROOT + "/speed-b-1", 0) == (S // 4 if given else 0)  # and arm b played no second hand
    assert trials[0][5:7] == (2, 500) and written(files)[0] == (2, 26) and written(files)[1][0] <= (1 if given else 0)
    if given:
        assert trials[1][5:7] == (2, 250) and host.given == [(100, S // 2), (101, S // 4)]
    else:
        assert what_was_done(host, "speed-a", "speed-b")[:3] == seen[0][:3]


@pytest.mark.parametrize("stays", [True, False], ids=["still there", "empty again at once"])
@pytest.mark.parametrize("where", ENDS_AT)
@pytest.mark.parametrize("made_with, arm", [("one host", "a"), ("one host", "b"), ("a host each", "a"), ("a host each", "b")])
def test_a_timing_beside_a_group_that_had_somebody_in_it_again_is_no_timing(tmp_path, loaded, monkeypatch, made_with, arm, where, stays):
    Two.handed_out(monkeypatch, table_handover)
    host = Waited(cost=S // 4, piece=4096) if made_with == "one host" else Two("speed-a", "speed-b", Waited, cost=S // 4, piece=4096)
    fired, more, group = [], {}, ROOT + f"/speed-{arm}-1"
    if where in ENDS_AT[-2:]:
        group = froze_before(for_run(host, f"speed-{arm}"))

    def act():
        if not fired:
            fired.append(where)
            mine = for_run(host, f"speed-{arm}")
            if where == "the last wait" and arm == "b":  # (the call's own group: seen gone by the wait's time, and read so)
                assert "populated 0" in mine.ops.read_file(ROOT + "/speed-b-1/cgroup.events")
            come_back(mine, group, stays)

    if where == "the last wait":
        after_the_last_wait(host, "speed-b", S // 2, act)
    elif where == "the meter outside":
        path = ROOT + "/speed-b-1"
        more["reading"] = lambda _host: act() if host.used.get(path) == S // 2 and host.members[path] == [] else None
    else:
        loaded.after, loaded.swap = LIGHT_AT[where], lambda: (setattr(loaded, "swapped", True), act())
    found, trials, files, _path, _ = timed(tmp_path, "WAL", 2, host=host, evidence=replace(source(tmp_path, TIMED_AT), loaded=loaded), **more)
    assert fired == [where] and (found.valid, found.cost_ms) == (False, ()), found.reason
    assert where not in ENDS_AT[2:] or found.reason == ("a" if made_with == "one host" else arm) + ":group_back"
    assert [row[5:7] for row in trials] == [(2, 500)] * 2 and written(files) == [(2, 26)] * 2
    assert permits(for_run(host, "speed-a"), "speed-a") == permits(for_run(host, "speed-b"), "speed-b") == [2]
    assert sorted(used for used in host.used.values() if used) == [S // 2] * 2


@pytest.mark.parametrize("made_with, part", [("one host", "run-t"), ("one host", "run-e"), ("a host each", "run-t"), ("a host each", "run-e")])
def test_a_trial_beside_a_group_that_had_somebody_in_it_again_has_no_report(tmp_path, monkeypatch, made_with, part):
    from training.copy_evidence import Beside

    Two.handed_out(monkeypatch, trial_chain)
    host = OnLinux(piece=4096) if made_with == "one host" else Two("run-t", "run-e", piece=4096)
    history, real, asked = used(), Beside.unfit, []
    group = froze_before(for_run(host, part))  # (the trial's own are gone by then: CASH-10C)

    def act():
        asked.append(part)
        come_back(for_run(host, part), group, False)

    def last(*given):  # as the last judgment asks for the frozen: whatever is found from here on, nothing before it knew
        _, undo = as_it_is_asked("frozen", 1, [real], act)
        try:
            return real(*given)
        finally:
            undo()

    monkeypatch.setattr(Beside, "unfit", last)
    made = Stored(tmp_path, "DELETE", given={"principal": 40_000}).handed(host)
    try:
        more = {"measures": {**made.measures(4), "history": history}, "evaluating": {**made.measures(180), "history": history}}
        found, trials = made.run(chunk=(4, 180), evidence=source(tmp_path, SHA), **more)
        whose = "evaluation" if (made_with, part) == ("a host each", "run-e") else "training"
        assert asked == [part] and (found.valid, found.report, found.reason) == (False, None, f"{whose}:group_back")
        assert [row[5:7] for row in trials] == [(4, 40), (180, 1800)] and cash_left(made, history) == (True, 1_858_160)
    finally:
        made.close()


@pytest.mark.parametrize("shown", ["cgroup.procs", "cgroup.events"])
@pytest.mark.parametrize("where", ANSWERING)
@pytest.mark.parametrize("made_with", ["one host", "a host each"])
def test_somebody_shown_by_one_file_once_stops_a_yes_of_whichever_arm_is_under_way(tmp_path, monkeypatch, made_with, where, shown):
    """The adversarial review's own: arm a's group is read with somebody in it by one of its files, and the other,
    read at once after, has nobody - or it is made with another host than arm b. No second hand of arm b's; and an
    entry begun after it on the same host is measured as if nothing had been."""
    if made_with == "one host":
        host = Waited(cost=S // 4, piece=4096)
        of_a = of_b = host
    else:
        Two.handed_out(monkeypatch, table_handover)
        host = Two("speed-a", "speed-b", Waited, cost=S // 4, piece=4096)
        of_a, of_b = host.of["speed-a"], host.of["speed-b"]
    group, seen = ROOT + "/speed-a-1", []

    def once():
        seen.append(yeses(of_b, "speed-b"))
        real = of_a.sim.read
        path = f"{group}/{shown}"

        def read(where, size=None):
            if where != path:
                return real(where, size)
            of_a.sim.read = real
            return "555\n" if shown == "cgroup.procs" else "populated 1\nfrozen 0\n"

        of_a.sim.read = read
        of_a.ops.read_file(path)
        assert of_a.turned() >= 1 and of_a.ops.frozen is None and of_a.ops.read_file(group + "/cgroup.procs").split() == []

    At(of_b, monkeypatch, "speed-b", where, once)
    found, trials, _files, _path, _ = timed(tmp_path, "WAL", 2, host=host, evidence=source(tmp_path, TIMED_AT))
    assert (found.valid, found.cost_ms, found.reason) == (False, (), "b:step_failed")
    assert seen == [yeses(of_b, "speed-b")] and sum(used for path, used in of_b.sim.used.items() if "speed-b" in path) == S // 4
    assert [row[5:7] for row in trials] == [(2, 500), (2, 250)]


def back_before(host):
    """A group seen gone long before, and somebody read in it since: he is there still as the entry begins."""
    group = ROOT + "/run-x-1"
    host.ops.mkdir(group)
    assert "populated 0" in host.ops.read_file(group + "/cgroup.events") and host.ops.read_file(group + "/cgroup.procs").split() == []
    host.sim.members[group] = [555]
    host.ops.read_file(group + "/cgroup.procs")
    host.sim.members[group] = []
    real = host.sim.read

    def read(where, size=None):
        if where != group + "/cgroup.procs":
            return real(where, size)
        host.sim.read = real  # shown once more, to the entry's own first asking; and gone
        return "555\n"

    host.sim.read = read
    return lambda: host.sim.read == real


def test_somebody_shown_to_the_entry_s_own_first_asking_counts_against_it(tmp_path):
    """The second adversarial review's own: he had come back before; the timing's own asking whether all is ready read
    him, and then he was gone. That was before it had begun to count: 500 and 500 ms were given out."""
    host = Waited(cost=S // 4, piece=4096)
    shown = back_before(host)
    found, _trials, _files, _path, _ = timed(tmp_path, "WAL", 2, host=host, evidence=source(tmp_path, TIMED_AT))
    assert shown() and (found.valid, found.reason, found.cost_ms) == (False, "a:group_back", ()) and yeses(host, "speed-a") == []
    (tmp_path / "later").mkdir()
    found, _trials, _files, _path, _ = timed(tmp_path / "later", "WAL", 2, host=host, evidence=source(tmp_path / "later", TIMED_AT))
    assert (found.valid, found.reason, found.cost_ms) == (True, None, (500, 500))


def test_somebody_shown_to_the_first_trial_s_own_first_asking_counts_against_it(tmp_path):
    host = OnLinux(piece=4096)
    shown = back_before(host)
    made = Stored(tmp_path, "DELETE", given={"principal": 40_000}).handed(host)
    try:
        found, trials = made.run(chunk=(4, 180), evidence=source(tmp_path, SHA))
        assert shown() and found.valid is False and found.report is None and all(row[6] == 0 for row in trials)
    finally:
        made.close()


def test_an_entry_broken_off_as_it_hands_out_its_asking_holds_nobody_after_it(tmp_path, monkeypatch):
    Two.handed_out(monkeypatch, table_handover)
    host = Two("speed-a", "speed-b", Waited, cost=S // 4, piece=4096)
    a, b = host.of["speed-a"], host.of["speed-b"]
    group, real = ROOT + "/run-x-1", b.hold
    a.ops.mkdir(group)
    assert "populated 0" in a.ops.read_file(group + "/cgroup.events")

    def cut(void):
        b.hold = real
        raise KeyboardInterrupt

    b.hold = cut
    with pytest.raises(KeyboardInterrupt):
        timed(tmp_path, "WAL", 2, host=host, evidence=source(tmp_path, TIMED_AT))
    come_back(a, group, False)
    assert a.ops.holds() is True
    (tmp_path / "later").mkdir()
    found, _trials, _files, _path, _ = timed(tmp_path / "later", "WAL", 2, host=host, evidence=source(tmp_path / "later", TIMED_AT))
    assert (found.valid, found.reason, found.cost_ms) == (True, None, (500, 500))


def test_a_group_that_came_and_went_before_an_entry_began_does_not_count_against_it(tmp_path):
    host = OnLinux(cost=S // 4, piece=4096)
    host.ops.mkdir(ROOT + "/run-x-1")
    assert "populated 0" in host.ops.read_file(ROOT + "/run-x-1/cgroup.events")
    come_back(host, ROOT + "/run-x-1", False)
    found, trials, _files, _path, _ = timed(tmp_path, "WAL", 2, host=host, evidence=source(tmp_path, TIMED_AT))
    assert (found.valid, found.reason, found.cost_ms) == (True, None, (500, 500)) and [row[5:7] for row in trials] == [(2, 500)] * 2


@JOURNALS
@pytest.mark.parametrize("chunk", [1, 2])
@pytest.mark.parametrize("late", [{}, {100: 1}, {101: 1}, {100: 3, 101: 2}, {100: 63}])
def test_a_wait_that_is_late_is_charged_once_and_to_its_own_arm(tmp_path, journal, chunk, late):
    """Arm a's worker is waited for at the second asking: its 500 ms are arm a's and nobody else's. The first of an
    arm's two calls the same."""
    host = Waited(late, cost=S // 4, piece=4096)
    found, trials, files, _path, _ = timed(tmp_path, journal, chunk, host=host, evidence=source(tmp_path, TIMED_AT))
    assert (found.valid, found.reason, found.cost_ms, found.used_ms) == (True, None, (500, 500), 1000)
    assert [row[5:7] for row in trials] == [(2, 500)] * 2 and written(files) == [(2, 26)] * 2 and host.asked == [pid for pid in late for _ in range(late[pid])]
    assert host.given == [(100 + n, chunk * S // 4) for n in range(4 // chunk)]  # each once


@pytest.mark.parametrize("pid, arm", [(100, "a"), (101, "b")])
def test_a_worker_that_is_not_waited_for_leaves_no_timing_and_no_second_arm(tmp_path, pid, arm):
    host = Waited({pid: NEVER}, cost=S // 4, piece=4096)
    found, trials, _files, _path, _ = timed(tmp_path, "WAL", 2, host=host, evidence=source(tmp_path, TIMED_AT))
    assert (found.valid, found.cost_ms, found.reason) == (False, (), f"{arm}:usage_unknown") and host.ops.frozen is None
    assert len(trials) == (1 if arm == "a" else 2) == host.sim.count("fork") and trials[-1][6] == 59_000 and host.sim.used[ROOT + f"/speed-{arm}-1"] == S // 2
    assert host.given == ([] if arm == "a" else [(100, S // 2)]) and (arm == "a" or trials[0][5:7] == (2, 500))


def test_a_wait_that_breaks_after_it_was_late_is_an_unknown_usage_too(tmp_path):
    host = Waited({100: 1}, cost=S // 4, piece=4096)
    wait = host.sim.wait

    def broken(pid):
        said = wait(pid)
        if said is not None:
            raise ChildProcessError(pid)
        return said

    host.sim.wait = broken
    found, trials, _files, _path, _ = timed(tmp_path, "WAL", 2, host=host, evidence=source(tmp_path, TIMED_AT))
    assert (found.valid, found.reason, found.cost_ms) == (False, "a:usage_unknown", ()) and host.ops.frozen == "wait_unknown"
    assert len(trials) == 1 == host.sim.count("fork") and trials[0][6] == 59_000


@pytest.mark.parametrize("late, valid", [({}, True), ({100: 1}, True), ({101: 1}, True), ({101: NEVER}, False), ({100: NEVER}, False)])
def test_a_late_wait_in_the_trial_of_the_two_rows(tmp_path, late, valid):
    history = used()
    host = Waited(late, piece=4096)
    made = Stored(tmp_path, "DELETE", given={"principal": 40_000}).handed(host)
    try:
        more = {"measures": {**made.measures(4), "history": history}, "evaluating": {**made.measures(180), "history": history}}
        found, trials = made.run(chunk=(4, 180), evidence=source(tmp_path, SHA), **more)
        rows = [row[5:7] for row in trials]
        if valid:
            assert (found.valid, found.reason, found.report["scored"]) == (True, None, True) and host.given == [(100, 40_000), (101, 1_800_000)]
            assert rows == [(4, 40), (180, 1800)] and cash_left(made, history) == (True, 1_858_160)
        else:
            whose = "training" if 100 in late else "evaluation"
            assert (found.valid, found.report, found.reason) == (False, None, f"{whose}:usage_unknown")
            assert len(rows) == (1 if whose == "training" else 2) == host.sim.count("fork") and rows[-1][1] > 1800
            assert whose == "training" or rows[0] == (4, 40)
    finally:
        made.close()


@pytest.mark.parametrize("counts, made_up, expected", [
    ((0, 0), True, None), ((1, 0), True, 0), ((0, 1), False, 1), ((1, 1), False, 0), (("unsaid", 0), True, None), (("unsaid", 0), False, 0),
    ((0, ValueError()), True, 1), ((0, True), True, 1), (("moved", 0), True, 0)])
def test_every_maker_s_count_is_held_to_what_it_was(counts, made_up, expected):
    from types import SimpleNamespace

    from training.copy_evidence import makers, turned_among, turns

    now = [0, 0]

    def maker(number):
        def turned():
            if isinstance(now[number], Exception):
                raise now[number]
            return now[number]
        return SimpleNamespace() if counts[number] == "unsaid" else SimpleNamespace(turned=turned)

    supervisors = [SimpleNamespace(system=SimpleNamespace(_host=maker(number))) for number in (0, 1)]
    taken = makers(supervisors)
    before = turns(taken)
    assert turned_among(taken, before, supervisors, True) is None
    for number, count in enumerate(counts):
        if count == "moved":
            supervisors[number].system._host = maker(number)
        else:
            now[number] = count
    assert turned_among(taken, before, supervisors, made_up) == expected


@contextlib.contextmanager
def does_not_take_it(host, how, times=1):
    """The maker's `hold` breaks, or says no, the first time it is asked - and does as ever afterwards."""
    real, left = host.hold, [None] * times

    def hold(void):
        if not left:
            return real(void)
        left.pop()
        if how == "breaks":
            raise OSError
        if how == "breaks, and took it":
            real(void)
            raise OSError
        return {"no": False, "nothing": None, "no plain yes": 1}[how]

    host.hold = hold
    yield left
    host.hold = real


NOT_TAKEN = ("no", "breaks", "breaks, and took it", "nothing", "no plain yes")


@JOURNALS
@pytest.mark.parametrize("arm", ["a", "b"])
@pytest.mark.parametrize("how", NOT_TAKEN)
def test_a_timing_whose_asking_one_maker_did_not_take_begins_nothing(tmp_path, monkeypatch, how, arm, journal):
    """Review 8208344982: b's maker did not take it once, a's group was read with somebody in it before b's second yes,
    and that yes went out. Nothing is registered or made; and who took it is not held to it afterwards."""
    Two.handed_out(monkeypatch, table_handover)
    host = Two("speed-a", "speed-b", Waited, cost=S // 4, piece=4096)
    with does_not_take_it(host.of[f"speed-{arm}"], how) as left:
        found, trials, files, _path, _ = timed(tmp_path, journal, 2, host=host, evidence=source(tmp_path, TIMED_AT))
    assert left == [] and (found.valid, found.reason, found.cost_ms) == (False, f"{arm}:not_held_to", ())
    assert trials == [] and written(files) == [(0, 0)] * 2 and all(one.sim.log == [] == one.channels for one in host.of.values())
    a = host.of["speed-a"]
    group = ROOT + "/run-x-1"
    a.ops.mkdir(group)
    assert "populated 0" in a.ops.read_file(group + "/cgroup.events")
    come_back(a, group, False)
    assert all(one.ops.holds() is True for one in host.of.values())
    (tmp_path / "later").mkdir()
    found, trials, files, _path, _ = timed(tmp_path / "later", journal, 2, host=host, evidence=source(tmp_path / "later", TIMED_AT))
    assert (found.valid, found.reason, found.cost_ms) == (True, None, (500, 500)) and written(files) == [(2, 26)] * 2
    assert [row[5:7] for row in trials] == [(2, 500)] * 2


@pytest.mark.parametrize("part", ["run-t", "run-e"])
@pytest.mark.parametrize("how", NOT_TAKEN)
def test_a_first_trial_whose_asking_one_maker_did_not_take_begins_nothing(tmp_path, monkeypatch, how, part):
    Two.handed_out(monkeypatch, trial_chain)
    host, history = Two("run-t", "run-e", piece=4096), used()
    for number, whole in enumerate((False, True)):  # and the next, on the same makers, stands
        (folder := tmp_path / str(number)).mkdir()
        made = Stored(folder, "DELETE", given={"principal": 40_000}).handed(host)
        try:
            more = {"measures": {**made.measures(4), "history": history}, "evaluating": {**made.measures(180), "history": history}}
            with contextlib.nullcontext() if whole else does_not_take_it(host.of[part], how):
                found, trials = made.run(chunk=(4, 180), evidence=source(folder, SHA), **more)
            if whole:
                assert (found.valid, found.reason) == (True, None) and [row[5:7] for row in trials] == [(4, 40), (180, 1800)]
            else:
                assert (found.valid, found.report, found.reason) == (False, None, {"run-t": "training", "run-e": "evaluation"}[part] + ":not_held_to")
                assert trials == [] and all(one.sim.log == [] == one.channels for one in host.of.values())
        finally:
            made.close()


@pytest.mark.parametrize("which", ["speed-a", "speed-b"])
def test_what_was_loaded_that_one_maker_did_not_take_begins_nothing_on_a_fixture_either(tmp_path, loaded, monkeypatch, which):
    Two.handed_out(monkeypatch, table_handover)
    host = Two("speed-a", "speed-b", Waited, cost=S // 4, piece=4096)
    real, asked = host.of[which].hold, []
    host.of[which].hold = lambda void: asked.append(void) or (real(void) if len(asked) == 1 else False)
    found, trials, files, _path, _ = timed(tmp_path, "WAL", 2, host=host, evidence=replace(source(tmp_path, TIMED_AT), loaded=loaded))
    assert (found.valid, found.reason) == (False, "both:evidence:not_held_to") and trials == [] and written(files) == [(0, 0)] * 2
    assert all(one.sim.log == [] for one in host.of.values())


@pytest.mark.parametrize("lacking", [False, True])
@JOURNALS
def test_the_two_hands_stand_without_the_asking_of_one_lock_and_a_system_that_cannot_say_begins_nothing(tmp_path, monkeypatch, journal, lacking):
    """Review 8208344982: on the fixed interpreter every book was unknown, and called another's."""
    import fcntl

    from training import trial_guard

    monkeypatch.delattr(fcntl, "F_OFD_GETLK", raising=False)
    if lacking:
        monkeypatch.setattr(trial_guard, "_maps", lambda *_: None)
        monkeypatch.setattr(trial_guard, "_spans", lambda _kind: None)
    host = OnLinux(cost=S // 4, piece=4096)
    found, trials, files, _path, _ = timed(tmp_path, journal, 2, host=host, evidence=source(tmp_path, TIMED_AT))
    if lacking:
        assert (found.valid, found.reason) == (False, "a:book:book_file_untold") and trials == [] and host.sim.log == [] and written(files) == [(0, 0)] * 2
    else:
        assert (found.valid, found.cost_ms) == (True, (500, 500)) and written(files) == [(2, 26)] * 2


@pytest.mark.parametrize("arm", ["a", "b"])
@pytest.mark.parametrize("what", ["another maker for a moment", "another maker from then on"])
def test_what_was_loaded_is_handed_to_the_makers_that_were_taken_and_to_no_other(tmp_path, loaded, monkeypatch, arm, what):
    """The eighth adversarial review's own: another stood in a maker's place as the asking was handed out, and took it."""
    from training import t0_timing

    Two.handed_out(monkeypatch, table_handover)
    host = Two("speed-a", "speed-b", Waited, cost=S // 4, piece=4096)
    real, other, seen = t0_timing.hold_to, OnLinux(), []

    def handed(source_, supervisors, *more):
        system = supervisors["ab".index(arm)].system
        mine, system._host = system._host, other
        found = real(source_, supervisors, *more)
        if what.endswith("a moment"):
            system._host = mine
        seen.append(found)
        return found

    monkeypatch.setattr(t0_timing, "hold_to", handed)
    found, trials, files, _path, _ = timed(tmp_path, "WAL", 2, host=host, evidence=replace(source(tmp_path, TIMED_AT), loaded=loaded))
    assert seen == [False] and (found.valid, found.reason) == (False, "both:evidence:not_held_to") and other.ops._voids == []
    assert trials == [] and written(files) == [(0, 0)] * 2 and all(one.sim.log == [] for one in host.of.values())


@pytest.mark.parametrize("arm", ["a", "b"])
def test_operations_put_under_an_adapter_since_have_taken_nothing(tmp_path, monkeypatch, arm):
    from training import t0_timing

    Two.handed_out(monkeypatch, table_handover)
    host = Two("speed-a", "speed-b", Waited, cost=S // 4, piece=4096)
    real, mine = t0_timing.hold_to, host.of[f"speed-{arm}"]

    def handed(*more):
        found = real(*more)
        mine._ops = OnLinux().ops
        return found

    monkeypatch.setattr(t0_timing, "hold_to", handed)
    found, _trials, files, _path, _ = timed(tmp_path, "WAL", 2, host=host, evidence=source(tmp_path, TIMED_AT))
    assert found.valid is False and "group_back" in found.reason, found.reason
    assert written(files) == [(0, 0)] * 2 and all(one.sim.count("fork") == 0 == len(one.channels) for one in host.of.values())


def test_what_one_maker_took_of_a_source_that_was_refused_is_not_held_against_the_next(tmp_path, loaded, monkeypatch):
    Two.handed_out(monkeypatch, table_handover)
    host = Two("speed-a", "speed-b", Waited, cost=S // 4, piece=4096)
    b, real, asked = host.of["speed-b"], host.of["speed-b"].hold, []

    def hold(void):
        asked.append(void)
        return real(void) if len(asked) == 1 else False

    b.hold = hold
    found, trials, _files, _path, _ = timed(tmp_path, "WAL", 2, host=host, evidence=replace(source(tmp_path, TIMED_AT), loaded=loaded))
    assert (found.valid, found.reason, trials) == (False, "both:evidence:not_held_to", []) and len(asked) == 2
    b.hold = real
    loaded.reloads = True
    loaded.swap()
    assert loaded.refused is True and loaded.void() is not None and host.of["speed-a"].ops.holds() is True
    (tmp_path / "later").mkdir()
    found, _trials, files, _path, _ = timed(tmp_path / "later", "WAL", 2, host=host, evidence=source(tmp_path / "later", TIMED_AT))
    assert (found.valid, found.reason, found.cost_ms) == (True, None, (500, 500)) and written(files) == [(2, 26)] * 2


# --------------------------------- review 8210249786: one side finds what it cannot make out, the other is under way


def froze_before(host):
    """A group of an earlier run on this machine, seen gone: what can be found amiss of it later."""
    group = ROOT + "/run-x-1"
    host.ops.mkdir(group)
    assert "populated 0" in host.ops.read_file(group + "/cgroup.events")
    return group


@pytest.mark.parametrize("made_with", ["one host", "a host each"])
@pytest.mark.parametrize("arm", ["a", "b"])
@pytest.mark.parametrize("where", STARTING + ANSWERING)
def test_nothing_more_is_begun_or_given_in_a_timing_once_either_side_is_frozen(tmp_path, monkeypatch, made_with, arm, where):
    """The other side's exit could not be read for once, and can be read again: b went from one permit to two, 250000
    to 500000 us, with both sides' asking taken. `arm` is the one under way; the other finds it."""
    Two.handed_out(monkeypatch, table_handover)
    host = Waited(cost=S // 4, piece=4096) if made_with == "one host" else Two("speed-a", "speed-b", Waited, cost=S // 4, piece=4096)
    mine, theirs = for_run(host, f"speed-{arm}"), for_run(host, f"speed-{'ba'['ab'.index(arm)]}")
    group = ROOT + "/speed-a-1" if arm == "b" else froze_before(theirs)
    seen = []

    def act():
        seen.append(what_was_done(mine, f"speed-{arm}"))
        evidence_amiss(theirs, group)

    at = At(mine, monkeypatch, f"speed-{arm}", where, act)
    found, trials, files, _path, _ = timed(tmp_path, "WAL", 2, host=host, evidence=source(tmp_path, TIMED_AT))
    assert at.fired is True and what_was_done(mine, f"speed-{arm}")[:3] == seen[0][:3], (seen, found.reason)
    if made_with == "a host each":  # (with one for both, it is the one under way that finds it)
        assert found.reason == f"{'ba'['ab'.index(arm)]}:host_frozen:exit_evidence_missing"
    given = {"the clock before the second yes": [1], "the second yes not taken": [2], "the second yes taken by a byte": [2]}.get(where, [])
    assert (found.valid, found.cost_ms) == (False, ()) and yeses(mine, f"speed-{arm}") == given, found.reason
    assert mine.sim.used.get(ROOT + f"/speed-{arm}-1", 0) == (S // 4 if given else 0)
    if arm == "b":
        assert trials[0][5:7] == (2, 500) and written(files)[0] == (2, 26) and written(files)[1][0] <= (1 if given else 0)
        assert yeses(theirs, "speed-a") == [2]
    else:
        assert len(trials) == 1 and written(files)[1] == (0, 0) and yeses(theirs, "speed-b") == []
    if given:
        assert trials[-1][5:7] == (2, 250)  # what was let go is what is booked for it
    assert all(proc.exited for proc in mine.sim.workers) and sorted(mine.sim.closed) == list(range(10, mine.sim.fd))


@pytest.mark.parametrize("made_with", ["one host", "a host each"])
@pytest.mark.parametrize("part", ["run-t", "run-e"])
@pytest.mark.parametrize("where", ["the last look before the group", "the worker bound", *ANSWERING])
def test_nothing_more_is_begun_or_given_in_a_trial_once_either_side_is_frozen(tmp_path, monkeypatch, made_with, part, where):
    Two.handed_out(monkeypatch, trial_chain)
    host = OnLinux(piece=4096) if made_with == "one host" else Two("run-t", "run-e", piece=4096)
    mine, theirs = for_run(host, part), for_run(host, "run-e" if part == "run-t" else "run-t")
    group = ROOT + "/run-t-1" if part == "run-e" else froze_before(theirs)
    if part == "run-e":  # the first evaluation chunk is stored, and its receipt lost
        mine.sim.crash = lambda proc: proc.group.endswith("/run-e-1")
    seen = []

    def act():
        seen.append(what_was_done(mine, part))
        evidence_amiss(theirs, group)

    at = At(mine, monkeypatch, part, where, act)
    made = Stored(tmp_path, "WAL").handed(host)
    try:
        found, trials = made.run(chunk=(4, 7), evidence=source(tmp_path, SHA))
        hands = sum(len(one) for one, _ in made.booked()[TRAINED:])
    finally:
        made.close()
    assert at.fired is True and what_was_done(mine, part)[:3] == seen[0][:3], (seen, found.reason)
    if made_with == "a host each":
        assert found.reason == f"{'evaluation' if part == 'run-t' else 'training'}:host_frozen:exit_evidence_missing"
    given = {"the clock before the second yes": [1], "the second yes not taken": [2], "the second yes taken by a byte": [2]}.get(where, [])
    assert (found.valid, found.report) == (False, None) and yeses(mine, part) == given, found.reason
    assert mine.sim.used.get(ROOT + f"/{part}-1", 0) == (S // 100 if given else 0)
    if part == "run-e":
        assert trials[0][5:7] == (4, 40) and hands <= (1 if given else 0) and yeses(theirs, "run-t") == [4]
    else:
        assert len(trials) == 1 and yeses(theirs, "run-e") == [] and hands == 0
    assert all(proc.exited for proc in mine.sim.workers)


@pytest.mark.parametrize("entry, frozen, when, reason", [
    ("timing", "speed-b", "as a is registered", "b:host_frozen:exit_evidence_missing"),
    ("trial", "run-e", "as the training is registered", "evaluation:host_frozen:exit_evidence_missing"),
    ("trial", "run-e", "as the training begins", "evaluation:host_frozen:exit_evidence_missing"),
    ("trial", "run-t", "after the training", "training:host_frozen:exit_evidence_missing"),
    ("trial", "run-e", "after the training", "evaluation:host_frozen:exit_evidence_missing")])
def test_a_side_that_is_frozen_is_the_one_that_is_named(tmp_path, monkeypatch, entry, frozen, when, reason):
    from training import cash_trial

    Two.handed_out(monkeypatch, table_handover if entry == "timing" else trial_chain)
    host = Two("speed-a", "speed-b", Waited, cost=S // 4, piece=4096) if entry == "timing" else Two("run-t", "run-e", piece=4096)
    theirs, fired = for_run(host, frozen), []
    group = ROOT + "/run-t-1" if (frozen, when) == ("run-t", "after the training") else froze_before(theirs)

    def act():
        if not fired:
            fired.append(when)
            evidence_amiss(theirs, group)

    if entry == "timing":
        calls = []
        reading = lambda _host: act() if calls.append(None) or len(calls) == 2 else None
        found, trials, files, _path, _ = timed(tmp_path, "WAL", 2, host=host, reading=reading, evidence=source(tmp_path, TIMED_AT))
        assert (found.valid, found.reason) == (False, reason) and trials == [] and written(files) == [(0, 0)] * 2
    else:
        made = Stored(tmp_path, "WAL").handed(host)
        real = cash_trial.paired_update
        try:
            more, at = {}, 2 if when == "as the training is registered" else 5
            if when == "after the training":
                monkeypatch.setattr(cash_trial, "paired_update", lambda *given: (real(*given), act())[0])
            else:
                measures, calls = made.measures(4), []
                meter = measures["meter"]
                more["measures"] = {**measures, "meter": lambda: (calls.append(None), act() if len(calls) == at else None, meter())[-1]}
            found, trials = made.run(chunk=(4, 7), evidence=source(tmp_path, SHA), **more)
        finally:
            made.close()
        assert (found.valid, found.report, found.reason) == (False, None, reason)
        assert [row[5:7] for row in trials] == {"after the training": [(4, 40)], "as the training begins": [(0, 0)]}.get(when, [])
    assert fired == [when] and yeses(host.of.get("speed-b") or host.of["run-e"], "speed-b" if entry == "timing" else "run-e") == []


# -------------------------------------- review 8211730934: what is found amiss as what was loaded is being asked after


def at_the_next_asking(act):
    """`act` is run as `version_manifest.void` is entered next, whoever asks: nothing of it is replaced or answered for."""
    before = sys.getprofile()

    def watch(frame, event, _what):
        if event == "call" and frame.f_code is vm.void.__code__:
            sys.setprofile(before)
            act()

    sys.setprofile(watch)


@pytest.mark.parametrize("found_at", ["at once", "as what was loaded is asked"])
@pytest.mark.parametrize("made_with", ["one host", "a host each"])
@pytest.mark.parametrize("arm", ["a", "b"])
@pytest.mark.parametrize("where", STARTING + ANSWERING)
def test_what_is_found_as_the_version_is_asked_stops_a_timing_too(tmp_path, monkeypatch, found_at, made_with, arm, where):
    Two.handed_out(monkeypatch, table_handover)
    host = Waited(cost=S // 4, piece=4096) if made_with == "one host" else Two("speed-a", "speed-b", Waited, cost=S // 4, piece=4096)
    mine, theirs = for_run(host, f"speed-{arm}"), for_run(host, f"speed-{'ba'['ab'.index(arm)]}")
    group = ROOT + "/speed-a-1" if arm == "b" else froze_before(theirs)
    seen = []

    def act():
        seen.append(what_was_done(mine, f"speed-{arm}"))
        evidence_amiss(theirs, group)

    at = At(mine, monkeypatch, f"speed-{arm}", where, act if found_at == "at once" else lambda: at_the_next_asking(act))
    evidence = replace(source(tmp_path, TIMED_AT), loaded=Loaded(tmp_path))
    found, trials, files, _path, _ = timed(tmp_path, "WAL", 2, host=host, evidence=evidence)
    assert at.fired is True and len(seen) == 1 and what_was_done(mine, f"speed-{arm}")[:3] == seen[0][:3], (seen, found.reason)
    given = {"the clock before the second yes": [1], "the second yes not taken": [2], "the second yes taken by a byte": [2]}.get(where, [])
    assert (found.valid, found.cost_ms) == (False, ()) and yeses(mine, f"speed-{arm}") == given, found.reason
    assert mine.sim.used.get(ROOT + f"/speed-{arm}-1", 0) == (S // 4 if given else 0)
    assert written(files)["ab".index(arm)][0] <= (1 if given else 0) and len(trials) == (2 if arm == "b" else 1)
    assert not given or trials[-1][5:7] == (2, 250)
    assert all(proc.exited for proc in mine.sim.workers) and sorted(mine.sim.closed) == list(range(10, mine.sim.fd))


@pytest.mark.parametrize("found_at", ["at once", "as what was loaded is asked"])
@pytest.mark.parametrize("made_with", ["one host", "a host each"])
@pytest.mark.parametrize("part", ["run-t", "run-e"])
@pytest.mark.parametrize("where", STARTING + ANSWERING)
def test_what_is_found_as_the_version_is_asked_stops_a_trial_too(tmp_path, monkeypatch, found_at, made_with, part, where):
    Two.handed_out(monkeypatch, trial_chain)
    host = OnLinux(piece=4096) if made_with == "one host" else Two("run-t", "run-e", piece=4096)
    mine, theirs = for_run(host, part), for_run(host, "run-e" if part == "run-t" else "run-t")
    group = ROOT + "/run-t-1" if part == "run-e" else froze_before(theirs)
    if part == "run-e":
        mine.sim.crash = lambda proc: proc.group.endswith("/run-e-1")
    seen = []

    def act():
        seen.append(what_was_done(mine, part))
        evidence_amiss(theirs, group)

    at = At(mine, monkeypatch, part, where, act if found_at == "at once" else lambda: at_the_next_asking(act))
    made = Stored(tmp_path, "WAL").handed(host)
    try:
        found, trials = made.run(chunk=(4, 7), evidence=replace(source(tmp_path, SHA), loaded=Loaded(tmp_path)))
        hands = sum(len(one) for one, _ in made.booked()[TRAINED:])
    finally:
        made.close()
    assert at.fired is True and len(seen) == 1 and what_was_done(mine, part)[:3] == seen[0][:3], (seen, found.reason)
    given = {"the clock before the second yes": [1], "the second yes not taken": [2], "the second yes taken by a byte": [2]}.get(where, [])
    assert (found.valid, found.report) == (False, None) and yeses(mine, part) == given, found.reason
    assert mine.sim.used.get(ROOT + f"/{part}-1", 0) == (S // 100 if given else 0)
    if part == "run-e":
        assert trials[0][5:7] == (4, 40) and hands <= (1 if given else 0) and yeses(theirs, "run-t") == [4]
    else:
        assert len(trials) == 1 and yeses(theirs, "run-e") == [] and hands == 0
    assert all(proc.exited for proc in mine.sim.workers)


@pytest.mark.parametrize("entry", ["timing", "trial"])
@pytest.mark.parametrize("which", [0, 1], ids=["the first run", "the second run"])
@pytest.mark.parametrize("asked", ["void", "amiss", "back", "turned"])
@pytest.mark.parametrize("cause", ["frozen", "back in a group", "the version"])
def test_what_is_found_in_the_midst_of_the_last_asking_registers_nothing(tmp_path, monkeypatch, entry, which, asked, cause):
    """The tenth adversarial review's own: as a run is about to be registered, one of the last askings is entered, and
    what another of them speaks for comes to nothing just then."""
    from training import copy_evidence, trial_guard

    Two.handed_out(monkeypatch, table_handover if entry == "timing" else trial_chain)
    names = ("speed-a", "speed-b") if entry == "timing" else ("run-t", "run-e")
    host = Two(*names, Waited, cost=S // 4, piece=4096) if entry == "timing" else Two(*names, piece=4096)
    theirs, loaded, fired, rounds = for_run(host, names[1 - which]), Loaded(tmp_path), [], []
    code = {"void": vm.void, "amiss": copy_evidence.Beside.amiss, "back": copy_evidence.Beside.back, "turned": copy_evidence.turned_among}[asked].__code__
    last = copy_evidence.Beside.last

    def act():
        fired.append(asked)
        if cause == "frozen":
            theirs.ops._freeze("exit_evidence_missing")
        elif cause == "back in a group":
            theirs.ops._turned += 1
        else:
            loaded.swap()

    def asking(beside, evidence):
        rounds.append(None)
        if len(runs_of(book_path[0])) != which or fired or sys._getframe(1).f_code.co_name != "<lambda>":
            return last(beside, evidence)
        before = sys.getprofile()

        def watch(frame, event, _what):
            if event == "call" and frame.f_code is code and not fired:
                sys.setprofile(before)
                act()

        sys.setprofile(watch)
        try:
            return last(beside, evidence)
        finally:
            sys.setprofile(before)

    monkeypatch.setattr(copy_evidence.Beside, "last", asking)
    real, book_path = trial_guard.TrialBook.__init__, []

    def opened(self, path):
        book_path[:] = book_path or [path]
        real(self, path)

    monkeypatch.setattr(trial_guard.TrialBook, "__init__", opened)
    evidence = replace(source(tmp_path, TIMED_AT if entry == "timing" else SHA), loaded=loaded)
    if entry == "timing":
        found = timed(tmp_path, "WAL", 2, host=host, evidence=evidence)[0]
    else:
        made = Stored(tmp_path, "WAL").handed(host)
        try:
            found = made.run(chunk=(4, 7), evidence=evidence)[0]
        finally:
            made.close()
    assert fired == [asked] and found.valid is False and len(runs_of(book_path[0])) == which, found.reason
    assert yeses(for_run(host, names[which]), names[which]) == []


def runs_of(path):
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return db.execute("SELECT run_id FROM run").fetchall() if db.execute("SELECT 1 FROM sqlite_master WHERE name = 'run'").fetchone() else []
    finally:
        db.close()


# ------------------------------------------------ review 8212551610: what comes to nothing while the last is being asked


def as_it_is_asked(function, times, inside, act):
    """`act` as `function` is entered for the `times`th time with `inside` under way - in one and the same judgment, the
    first there is: by a hook, that is taken out first. Nothing is replaced, and nothing answered for. Whether it came
    to that, and the hook's own undoing."""
    from training import copy_evidence, t0_entry

    wanted = {"void": vm.void, "amiss": copy_evidence.Beside.amiss, "frozen": copy_evidence.frozen_among, "back": copy_evidence.Beside.back,
              "turned": copy_evidence.turned_among, "turns": copy_evidence.turns, "makers": copy_evidence.makers,
              "the row read again": t0_entry._runs}[function].__code__
    within = [one.__code__ for one in inside]
    fired, seen, judging, before = [], [], [], sys.getprofile()

    def watch(frame, event, _what):
        if event != "call" or frame.f_code is not wanted:
            return
        frames, at, judgment = [], frame.f_back, None
        while at is not None:
            frames.append(at.f_code)
            if at.f_code is copy_evidence.Beside._both.__code__:
                judgment = at
            at = at.f_back
        if not all(one in frames for one in within):
            return  # (nor is a judgment counted that is made elsewhere: one without the version, before the one with it)
        if judgment is not None and all(judgment is not one for one in judging):
            judging.append(judgment)
        if function == "the row read again" and "row" not in frame.f_back.f_locals:
            return  # the book's rows as they were: this run's own is not made yet
        if len(judging) <= 1:
            seen.append(None)
            if len(seen) == times:
                sys.setprofile(before)
                fired.append(function)
                act()

    sys.setprofile(watch)
    return fired, lambda: sys.setprofile(before)


def comes_to_nothing(cause, theirs, group, loaded):
    if cause == "a refused load":
        loaded.reloads = loaded.quiet = True
        loaded.swap()
        assert loaded.refused is True
    elif cause == "somebody back":
        theirs.ops._turned += 1
    else:
        evidence_amiss(theirs, group)


ASKED = [("void", 1), ("amiss", 1), ("frozen", 1), ("makers", 1), ("back", 1), ("turned", 1), ("makers", 2), ("turns", 1)]
CAUSES = ["frozen", "a refused load", "somebody back"]


@pytest.mark.parametrize("entry", ["timing", "trial"])
@pytest.mark.parametrize("function, times", [*ASKED, ("the row read again", 1)])
@pytest.mark.parametrize("cause", CAUSES)
def test_nothing_is_registered_whichever_is_being_asked_as_it_comes_to_nothing(tmp_path, monkeypatch, entry, function, times, cause):
    """The first run: its row, the trial's and the first start's are none of them there. (What is noted before the last
    judgment is refused by it; there is nothing to be entered between that and the commit.)"""
    from training import copy_evidence, t0_entry

    Two.handed_out(monkeypatch, table_handover if entry == "timing" else trial_chain)
    names = ("speed-a", "speed-b") if entry == "timing" else ("run-t", "run-e")
    host = Two(*names, Waited, cost=S // 4, piece=4096) if entry == "timing" else Two(*names, piece=4096)
    theirs, loaded, paths = for_run(host, names[1]), Loaded(tmp_path), []
    group = froze_before(theirs)
    inside = [t0_entry._run_t0] if function == "the row read again" else [t0_entry._run_t0, copy_evidence.Beside._both]
    real = t0_entry._run_t0

    def entered(plan, *given, **more):
        paths.append(plan.book_path)
        fired, undo = as_it_is_asked(function, times, inside, lambda: comes_to_nothing(cause, theirs, group, loaded))
        try:
            return real(plan, *given, **more)
        finally:
            undo()
            paths.extend(fired)

    inside[0] = real
    monkeypatch.setattr(t0_entry, "_run_t0", entered)
    evidence = replace(source(tmp_path, TIMED_AT if entry == "timing" else SHA), loaded=loaded)
    if entry == "timing":
        found = timed(tmp_path, "WAL", 2, host=host, evidence=evidence)[0]
    else:
        made = Stored(tmp_path, "DELETE").handed(host)
        try:
            found = made.run(chunk=(4, 180), evidence=evidence)[0]
        finally:
            made.close()
    assert function in paths
    db = sqlite3.connect(f"file:{paths[0]}?mode=ro", uri=True)
    try:
        counts = [db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in ("run", "trial", "once")]
    finally:
        db.close()
    assert found.valid is False and counts == [0, 0, 0], (found.reason, counts)


@pytest.mark.parametrize("function, times", ASKED)
@pytest.mark.parametrize("cause", CAUSES)
@pytest.mark.parametrize("part", ["speed-a", "speed-b", "run-t", "run-e"])
def test_no_more_of_a_yes_is_written_whichever_is_being_asked_as_it_comes_to_nothing(tmp_path, monkeypatch, function, times, cause, part):
    """One byte of the second yes is out. The rest never is: 250 ms, or 10, and not the second hand."""
    from training import copy_evidence

    timing = part.startswith("speed")
    Two.handed_out(monkeypatch, table_handover if timing else trial_chain)
    names = ("speed-a", "speed-b") if timing else ("run-t", "run-e")
    host = Two(*names, Waited, cost=S // 4, piece=4096) if timing else Two(*names, piece=4096)
    mine, theirs, loaded = for_run(host, part), for_run(host, names[1 - names.index(part)]), Loaded(tmp_path)
    group = froze_before(theirs) if part == names[0] else ROOT + f"/{names[0]}-1"
    if part == "run-e":
        mine.sim.crash = lambda proc: proc.group.endswith("/run-e-1")
    done, hooks = [], []

    def act():
        done.append(what_was_done(mine, part))
        comes_to_nothing(cause, theirs, group, loaded)

    at = At(mine, monkeypatch, part, ANSWERING[2], lambda: hooks.append(as_it_is_asked(function, times, [copy_evidence.Beside._both], act)))
    evidence = replace(source(tmp_path, TIMED_AT if timing else SHA), loaded=loaded)
    try:
        if timing:
            found, trials, files, _path, _ = timed(tmp_path, "WAL", 2, host=host, evidence=evidence)
            hands = written(files)[names.index(part)][0]
        else:
            made = Stored(tmp_path, "WAL").handed(host)
            try:
                found, trials = made.run(chunk=(4, 7), evidence=evidence)
                hands = sum(len(one) for one, _ in (made.booked()[TRAINED:] if part == "run-e" else made.booked()[:TRAINED]))
            finally:
                made.close()
    finally:
        for _, undo in hooks:
            undo()
    assert at.fired is True and len(done) == 1 and what_was_done(mine, part)[:3] == done[0][:3] and found.valid is False, found.reason
    assert yeses(mine, part) == [2] and mine.sim.used[ROOT + f"/{part}-1"] == (S // 4 if timing else S // 100)
    assert hands == (1 if part == "run-t" else 0)  # (the first yes's own, which the training stores as it is had)
    assert part != "speed-b" or trials[0][5:7] == (2, 500)
    assert part != "run-e" or trials[0][5:7] == (4, 40)


@pytest.mark.parametrize("entry, function, times", [*(("timing", *one) for one in ASKED),  # (a trial is long: the first asked, and the last two)
                                                    ("trial", "void", 1), ("trial", "turned", 1), ("trial", "turns", 1)])
@pytest.mark.parametrize("cause", CAUSES)
@pytest.mark.parametrize("side", [0, 1])
def test_no_result_is_given_whichever_is_being_asked_as_it_comes_to_nothing(tmp_path, monkeypatch, entry, function, times, cause, side):
    from training import copy_evidence

    Two.handed_out(monkeypatch, table_handover if entry == "timing" else trial_chain)
    names = ("speed-a", "speed-b") if entry == "timing" else ("run-t", "run-e")
    host = Two(*names, Waited, cost=S // 4, piece=4096) if entry == "timing" else Two(*names, piece=4096)
    theirs, loaded, real, came = for_run(host, names[side]), Loaded(tmp_path), copy_evidence.Beside.unfit, []
    group = froze_before(theirs)  # (the entry's own are gone by then: CASH-10C)

    def unfit(*given):
        fired, undo = as_it_is_asked(function, times, [real], lambda: comes_to_nothing(cause, theirs, group, loaded))
        try:
            return real(*given)
        finally:
            undo()
            came.append(bool(fired))

    monkeypatch.setattr(copy_evidence.Beside, "unfit", unfit)
    evidence = replace(source(tmp_path, TIMED_AT if entry == "timing" else SHA), loaded=loaded)
    if entry == "timing":
        found, trials, *_ = timed(tmp_path, "WAL", 2, host=host, evidence=evidence)
        assert [row[5:7] for row in trials] == [(2, 500), (2, 500)] and (found.valid or found.cost_ms == ())
        said = "both:copy_changed"
    else:
        made = Stored(tmp_path, "DELETE").handed(host)
        try:
            found, trials = made.run(chunk=(4, 180), evidence=evidence)
        finally:
            made.close()
        assert [row[5:7] for row in trials] == [(4, 40), (180, 1800)] and (found.report is not None) is found.valid
        said = "training:copy_changed"
    assert came == [True] and found.valid is False
    which = ("a", "b")[side] if entry == "timing" else ("training", "evaluation")[side]
    assert found.reason == {"a refused load": said, "frozen": f"{which}:host_frozen:exit_evidence_missing", "somebody back": f"{which}:group_back"}[cause]


# --------------------------------------------- review 8213829098: the same with nothing asked of what was loaded


MAKERS_ASKED = [one for one in ASKED if one[0] != "void"]
ELSEWHERE = [("frozen", 1), ("turned", 1), ("turns", 1)]
LEFT_THERE = [*((part, ANSWERING[2], *one) for part in ("speed-a", "speed-b", "run-t", "run-e") for one in MAKERS_ASKED),
              *((part, where, *one) for part in ("speed-a", "speed-b") for where in (*STARTING, *ANSWERING[:2]) for one in ELSEWHERE),
              *((part, where, *one) for part in ("run-t", "run-e") for where in (STARTING[0], STARTING[2], *ANSWERING[:2]) for one in ELSEWHERE)]


@pytest.mark.parametrize("part, where, function, times, cause", [(*one, cause) for one in LEFT_THERE for cause in ("frozen", "somebody back", "nothing")
                                                                  if cause != "nothing" or one[2] == "turned"])
def test_a_maker_goes_by_both_sides_at_one_moment_with_no_version_to_ask(tmp_path, monkeypatch, part, where, function, times, cause):
    """The review's own: the source as it is given, without the asking of what was loaded. One byte of b's second yes
    was out, and the other side was frozen as the last of the two questions was asked: 500000 us and (2, 26)."""
    from training import copy_evidence

    timing = part.startswith("speed")
    Two.handed_out(monkeypatch, table_handover if timing else trial_chain)
    names = ("speed-a", "speed-b") if timing else ("run-t", "run-e")
    host = Two(*names, Waited, cost=S // 4, piece=4096) if timing else Two(*names, piece=4096)
    mine, theirs = for_run(host, part), for_run(host, names[1 - names.index(part)])
    group = froze_before(theirs) if part == names[0] else ROOT + f"/{names[0]}-1"
    if part == "run-e":
        mine.sim.crash = lambda proc: proc.group.endswith("/run-e-1")
    done, hooks = [], []

    def act():
        done.append(what_was_done(mine, part))
        if cause != "nothing":
            comes_to_nothing(cause, theirs, group, None)

    inside = [copy_evidence.Beside.amiss] if function != "amiss" else []
    at = At(mine, monkeypatch, part, where, lambda: hooks.append(as_it_is_asked(function, times, inside, act)))
    evidence = source(tmp_path, TIMED_AT if timing else SHA)
    assert evidence.loaded is None
    try:
        if timing:
            found, trials, files, _path, _ = timed(tmp_path, "WAL", 2, host=host, evidence=evidence)
            hands = written(files)[names.index(part)][0]
        else:
            made = Stored(tmp_path, "WAL").handed(host)
            try:
                found, trials = made.run(chunk=(4, 7), evidence=evidence)
                hands = sum(len(one) for one, _ in (made.booked()[TRAINED:] if part == "run-e" else made.booked()[:TRAINED]))
            finally:
                made.close()
    finally:
        for _, undo in hooks:
            undo()
    assert at.fired is True and len(done) == 1
    if cause == "nothing":  # it goes on, whoever looked on
        assert yeses(mine, part)[0] >= 2 and ((found.valid, hands) == (True, 2) if timing else hands > 1), found.reason
        return
    given = {ANSWERING[0]: [1], ANSWERING[1]: [2], ANSWERING[2]: [2]}.get(where, [])
    assert what_was_done(mine, part)[:3] == done[0][:3] and found.valid is False, found.reason
    assert yeses(mine, part) == given and mine.sim.used.get(ROOT + f"/{part}-1", 0) == ((S // 4 if timing else S // 100) if given else 0)
    assert hands == (1 if part == "run-t" and given else 0) or (hands <= 1 and where == ANSWERING[0])
    assert part != "speed-b" or trials[0][5:7] == (2, 500)
    assert part != "run-e" or trials[0][5:7] == (4, 40)
    assert all(proc.exited for proc in mine.sim.workers)


def copied(record, finder=False):
    """A record with all the fields of the one that notes the loads - and nothing is noted in it."""
    other = copy.copy(record)
    if finder:
        other._finder = copy.copy(record._finder)
        other._finder._record = other
    return other


@pytest.mark.parametrize("entry", ["timing", "trial"])
@pytest.mark.parametrize("form", ["a bare asking", "a void with no record", "a void with a record that is none", "a void with a copy of the record",
                                  "a void with a copy whose finder is a copy", "as the project's own"])
@pytest.mark.parametrize("arrangement", ["one host", "a host each"])
def test_a_version_that_cannot_be_looked_at_with_the_makers_is_not_gone_by(tmp_path, monkeypatch, loaded, entry, form, arrangement):
    """What the next adversarial review found: with only its word to go by, a load refused while the makers were asked
    let a group, a yes, a registration and a valid timing through."""
    from types import SimpleNamespace

    Two.handed_out(monkeypatch, table_handover if entry == "timing" else trial_chain)
    names, more = (("speed-a", "speed-b"), {"cost": S // 4}) if entry == "timing" else (("run-t", "run-e"), {"cost": S // 100})
    host = Waited(piece=4096, **more) if arrangement == "one host" else Two(*names, Waited, piece=4096, **more)

    class Asks(SimpleNamespace):
        def __call__(self):
            return loaded()

    asks = Asks()
    if form != "a bare asking":
        asks = Asks(void=lambda: loaded.void(), light=loaded.light)
        if form != "a void with no record":
            asks.void.record = loaded.void.record if form.startswith("as") else copied(loaded.void.record, "whose finder" in form) if "copy" in form else object()
    evidence = replace(source(tmp_path, TIMED_AT if entry == "timing" else SHA), loaded=asks)
    if entry == "timing":
        found, trials, files, _path, _ = timed(tmp_path, "WAL", 2, host=host, evidence=evidence)
        hands = [one[0] for one in written(files)]
    else:
        made = Stored(tmp_path, "WAL").handed(host)
        try:
            found, trials = made.run(chunk=(4, 180), evidence=evidence)
            hands = [len(one) for one, _ in made.booked()]
        finally:
            made.close()
    if form.startswith("as"):
        assert found.valid is True and sum(hands) > 0, found.reason
        return
    assert found.valid is False and found.reason.endswith("not_held_to"), found.reason
    assert trials == [] and sum(hands) == 0 and all(for_run(host, name).sim.log == [] for name in names)


LOST = {"the watch is stopped": lambda asks, record: vm.unwatch(record),
        "the record is another's copy": lambda asks, record: setattr(asks.void, "record", copied(record)),
        "the record is gone": lambda asks, record: delattr(asks.void, "record"),
        "the asking is another": lambda asks, record: setattr(asks, "void", shown(record)),
        "the asking is gone": lambda asks, record: delattr(asks, "void"),
        "nothing": lambda asks, record: None}


def shown(record):
    """An asking that finds nothing amiss, and shows the very record."""
    def void():
        return None

    void.record = record
    return void


class Asks:
    """The project's own asking, handed on by another that keeps the `void` and its record itself."""

    def __init__(self, loaded):
        self._loaded, self.light, self.void = loaded, loaded.light, lambda: loaded.void()
        self.void.record = loaded.void.record

    def __call__(self):
        return self._loaded()


@pytest.mark.parametrize("asking", ["the project's own", "handed on by another"])
@pytest.mark.parametrize("what", LOST)
@pytest.mark.parametrize("entry", ["timing", "trial"])
@pytest.mark.parametrize("arranged", ["one host", "a host each"])
def test_nothing_is_registered_once_what_was_bound_is_lost_while_it_is_judged(tmp_path, monkeypatch, loaded, arranged, entry, what, asking):
    """Review 8215869520: `a:not_held` and `training:not_held` - and the run, the trial and the first start on record."""
    from training import copy_evidence, t0_entry

    timing, each = entry == "timing", arranged == "a host each"
    if each:
        Two.handed_out(monkeypatch, table_handover if timing else trial_chain)
        host = Two("speed-a", "speed-b", Waited, cost=S // 4, piece=4096) if timing else Two("run-t", "run-e", piece=4096)
    else:
        host = OnLinux(cost=S // 4, piece=4096) if timing else OnLinux(piece=4096)
    asks, record = loaded._standing if asking.startswith("the") else Asks(loaded), loaded.void.record
    paths, came, real = [], [], t0_entry._run_t0

    def entered(plan, *given, **more):
        paths.append(plan.book_path)
        fired, undo = as_it_is_asked("turned", 1, [real, copy_evidence.Beside._version, copy_evidence.Beside._both], lambda: LOST[what](asks, record))
        try:
            return real(plan, *given, **more)
        finally:
            undo()
            came.append(bool(fired))

    monkeypatch.setattr(t0_entry, "_run_t0", entered)
    evidence = replace(source(tmp_path, TIMED_AT if timing else SHA), loaded=asks)
    if timing:
        found = timed(tmp_path, "WAL", 2, host=host, evidence=evidence)[0]
    else:
        made = Stored(tmp_path, "WAL").handed(host)
        try:
            found = made.run(chunk=(4, 180), evidence=evidence)[0]
        finally:
            made.close()
    db = sqlite3.connect(f"file:{paths[0]}?mode=ro", uri=True)
    try:
        counts = [db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in ("run", "trial", "once")]
    finally:
        db.close()
    assert came[0] is True
    if what == "nothing":
        assert found.valid is True and counts == ([2, 2, 0] if timing else [2, 2, 1]), found.reason
    else:
        assert found.valid is False and counts == [0, 0, 0] and came == [True], (found.reason, counts)


@pytest.mark.parametrize("what", LOST)
@pytest.mark.parametrize("where", ["as a yes goes out", "as the result is judged"])
@pytest.mark.parametrize("part", ["speed-b", "run-e"])
def test_the_record_that_was_bound_is_the_one_gone_by_to_the_end(tmp_path, monkeypatch, loaded, part, where, what):
    """Reviews 8215068913, 8215869520: b went from 250 ms to 500 and two hands, run-e from 10 to 20, and a timing was valid."""
    from training import copy_evidence

    timing = part == "speed-b"
    Two.handed_out(monkeypatch, table_handover if timing else trial_chain)
    names = ("speed-a", "speed-b") if timing else ("run-t", "run-e")
    host = Two(*names, Waited, cost=S // 4, piece=4096) if timing else Two(*names, piece=4096)
    mine, going_out = for_run(host, part), where == "as a yes goes out"
    asks, record = Asks(loaded), loaded.void.record
    if part == "run-e" and going_out:
        mine.sim.crash = lambda proc: proc.group.endswith("/run-e-1")
    done, hooks, real = [], [], copy_evidence.Beside.unfit

    def act():
        done.append(what_was_done(mine, part))
        LOST[what](asks, record)

    def hook():
        hooks.append(as_it_is_asked("turned", 1, [copy_evidence.Beside._version, copy_evidence.Beside._both], act))

    def unfit(*given):
        hook()
        return real(*given)

    if going_out:
        at = At(mine, monkeypatch, part, ANSWERING[2], hook)
    else:
        monkeypatch.setattr(copy_evidence.Beside, "unfit", unfit)
    evidence = replace(source(tmp_path, TIMED_AT if timing else SHA), loaded=asks)
    try:
        if timing:
            found, trials, files, _path, _ = timed(tmp_path, "WAL", 2, host=host, evidence=evidence)
            hands = written(files)[1][0]
        else:
            made = Stored(tmp_path, "WAL").handed(host)
            try:
                found, trials = made.run(chunk=(4, 7 if going_out else 180), evidence=evidence)
                hands = sum(len(one) for one, _ in made.booked()[TRAINED:])
            finally:
                made.close()
    finally:
        for _, undo in hooks:
            undo()
    assert len(done) == 1 and (at.fired is True if going_out else True)
    assert trials[0][5:7] == ((2, 500) if timing else (4, 40))
    if what == "nothing":
        assert found.valid is (timing or not going_out), found.reason
        assert hands > 1
        return
    assert found.valid is False and getattr(found, "report", None) is None
    if going_out:
        assert what_was_done(mine, part)[:3] == done[0][:3] and yeses(mine, part) == [2] and hands == 0
        assert mine.sim.used[ROOT + f"/{part}-1"] == (S // 4 if timing else S // 100)
