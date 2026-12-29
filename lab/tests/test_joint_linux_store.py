"""CASH-09D: both entries, on real books, with every worker started through the adapter over `LinuxOps` - on a
machine that is made up.

Issue #1, plan 8196768765 (4). Needs what no one branch has: this branch (09A), `training/linux_reads.py` and
`training/linux_ops.py` of 09C, the adapter and the wire of #76, and `lab/database/*.py` of #51, #20 and #4 -
skipped without any of them, and run on a temporary copy that has them all. `Machine` below is every call and
every reading: pipes are queues, a worker is a thread of this process that serves the real entry once its gate is
said, a group is two dicts, the clock is a number. No process is started, nothing is timed, and every answer here
is a fixture's and says so.
"""

import queue
import threading

import pytest

pytest.importorskip("database.hand_store", reason="database/hand_store.py of #20 is not in this branch")
pytest.importorskip("database.cash_ledger", reason="database/cash_ledger.py of #4 is not in this branch")
HostAdapter = pytest.importorskip("training.host_adapter", reason="training/host_adapter.py of #76 is not in this branch").HostAdapter
LinuxOps = pytest.importorskip("training.linux_ops", reason="training/linux_ops.py of 09C is not in this branch").LinuxOps
LinuxReads = pytest.importorskip("training.linux_reads", reason="training/linux_reads.py of 09B is not in this branch").LinuxReads

import importlib
import sys
from dataclasses import replace

from training.wire_handover import decode, serve
from training.worker_gate import WORK

from training import version_manifest as vm
from training.chunk_handover import work as real_work
from training.t0_timing import CASE

from .test_cash_trial import SHA
from .test_cgroup_system import ROOT, S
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


@pytest.fixture(autouse=True)
def _the_made_up_group(monkeypatch):
    """The fixtures this file shares with #78 name their group `/sys/fs/cgroup/trial`. Here, and only here, that is
    the name the survey takes for the project's own group; the name itself is 09B's and 09C's to test."""
    from training import linux_reads

    monkeypatch.setattr(linux_reads, "DEDICATED", "trial")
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
        self.ways, self.writer, self.reader, self.closed, self.fd, self.down = {}, {}, {}, [], 10, {}
        self.files = {ROOT + "/cgroup.subtree_control": "cpu memory\n", ROOT + "/cgroup.procs": "", ROOT + "/cpu.stat": "usage_usec 0\n",
                      ROOT + "/cgroup.kill": "", ROOT + "/cgroup.events": "populated 0\nfrozen 0\n", ROOT: "",
                      ROOT + "/cgroup.controllers": "cpu memory pids\n", ROOT.rpartition("/")[0] + "/cgroup.procs": "1\n",
                      "/proc/self/mountinfo": f"31 24 0:27 / {MOUNT} rw,nosuid - cgroup2 cgroup2 rw\n",
                      "/proc/self/cgroup": "0::/user.slice/session-1.scope\n", "/copy/python": "", "/copy/lab/training/worker_gate.py": ""}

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
                        "status": f"Name:\tpython\nCpus_allowed_list:\t{proc.cores}\n", "net/dev": "a\nb\n    lo: 0 0\n", "environ": "",
                        "stat": f"{proc.pid} (python) S " + "0 " * 13 + "\n"}[where.partition(f"/proc/{proc.pid}/")[2]]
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

    def ticks(self):
        return 100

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
        del self.used[path], self.members[path]

    def groups(self, path):
        return tuple(sorted(folder[len(path) + 1:] for folder in self.used if folder.startswith(path + "/")))

    def _gate_closed(self, proc):
        """The gate closed: what was said through it is the one entry, or the worker ends having run nothing."""
        said = b""
        while not self.writer[proc.gate].empty():
            said += self.writer[proc.gate].get() or b""
        if said != (WORK + "\n").encode():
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
        self.ops = LinuxOps(self.sim, LinuxReads(self.sim, enabled=True), ROOT, MOUNT, "/copy/python", "/copy/lab/training/worker_gate.py", enabled=True)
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

    used = property(lambda self: self.sim.used)
    members = property(lambda self: self.sim.members)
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
        each_start_in_order(host.sim)
    finally:
        made.close()


# ------------------------------------------------------------------- what is loaded, changed before the second part


class Loaded:
    """A made-up copy of one package, loaded under the watch, and the asking of it as a source's `loaded`. `swap`
    has the process load one of its modules again from a place outside the copy - the same bytes."""

    def __init__(self, tmp_path):
        self.made = Made(tmp_path / "loaded")
        self.made.watch()
        self.made.load()
        self.asked, self.swapped, self.when = [], False, lambda: False
        self._standing = vm.standing(self.made.record, self.made.manifest, lambda: self.made.versions, self.made.wanted, self.made.entries,
                                     handover=self.made.handover, simulated=True)
        self._other = tmp_path / "elsewhere"

    def __call__(self):
        if not self.swapped and self.when():
            self.swap()
        self.asked.append(self._standing())
        return self.asked[-1]

    def swap(self):
        pk = self.made.pk
        (self._other / pk).mkdir(parents=True)
        (self._other / pk / "core.py").write_text(self.made.texts[pk + "/core.py"])
        del sys.modules[pk + ".core"]
        sys.modules[pk].__path__.insert(0, str(self._other / pk))
        importlib.import_module(pk + ".core")
        self.swapped = True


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
    assert loaded.swapped is True and loaded.asked == [None, "loaded_twice"]
    assert found.valid is False and found.cost_ms == () and found.nets == () and found.reason.startswith("b:"), found.reason
    assert [row[5:7] for row in trials] == [(2, 500)] and permits(host, "speed-a") == [chunk] * (2 // chunk) and permits(host, "speed-b") == []
    assert host.sim.count("fork") == 2 // chunk and written(files) == [(2, 26), (0, 0)]
    never_begun(tmp_path, journal, chunk, files, 1)


def test_a_module_loaded_from_elsewhere_before_the_evaluation_gives_it_no_permit(tmp_path, loaded):
    made = Stored(tmp_path, "WAL").handed(OnLinux(piece=4096))
    try:
        loaded.when = lambda: len(made.host.channels) >= 1
        found, trials = made.run(chunk=(4, 180), evidence=replace(source(tmp_path, SHA), loaded=loaded))
        assert loaded.swapped is True and loaded.asked[-1] == "loaded_twice" and loaded.asked[0] is None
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
