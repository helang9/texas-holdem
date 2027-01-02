"""CASH-09C: the remaining operations, on made-up calls only. No process is started and nothing of this machine is
touched: `Sim` below is the whole machine, `SystemCalls` is never made, and `worker_gate.main` is never called."""


import pytest

from training import worker_gate
from training.cgroup_system import CgroupSystem, NotStarted
from training.group_supervisor import GroupSupervisor, Unsupervisable
from training.host_adapter import OPS, HostAdapter, StartFailed
from training.linux_ops import (
    GATE_PATH,
    GATE_SHA256,
    PYTHON_PATH,
    READY_US,
    LinuxOps,
    NotMade,
    Refused,
)
from training.linux_reads import DEDICATED, LIMIT, LinuxReads, NotEnabled
from training.worker_gate import GO, WORK

MOUNT = "/sys/fs/cgroup"
ROOT = MOUNT + "/user.slice/" + DEDICATED
PYTHON, GATE = PYTHON_PATH, GATE_PATH  # as the operations fix them: names only here, nothing of either is run
HEAD = "Inter-|   Receive\n face |bytes\n"


class Sim:
    """A machine, made up: files, pipes, processes. Every call is noted in `log`, in order."""

    def __init__(self):
        self.log, self.files, self.fd, self.pid, self.now = [], {}, 10, 100, 0
        self.pipes, self.end_of, self.closed = {}, {}, set()  # pipe -> bytes waiting; fd -> (pipe, "r" | "w")
        self.procs, self.dirs = {}, []  # pid -> {"exited", "used", "group"}
        self.core, self.take, self.ready = 3, None, b""  # what a write takes at most; what the ready pipe says
        self.child = {"network": True, "environ": True}  # what the child manages before it is the gate
        self.fail, self.lingers, self.unwaited = set(), False, False
        self.files[ROOT + "/cgroup.procs"] = ""
        self.files[ROOT + "/cgroup.subtree_control"] = "cpu\n"
        self.files[ROOT + "/cgroup.kill"] = ""
        self.files[ROOT + "/cgroup.events"] = "populated 0\nfrozen 0\n"
        self.files[ROOT + "/cpu.stat"] = "usage_usec 0\n"
        self.files.update({"/proc/self/mountinfo": f"31 24 0:27 / {MOUNT} rw,nosuid - cgroup2 cgroup2 rw\n", "/proc/self/cgroup": "0::/user.slice/session-1.scope\n",
                           ROOT: "", ROOT + "/cgroup.controllers": "cpu memory pids\n", MOUNT + "/user.slice/cgroup.procs": "1\n", PYTHON: "", GATE: ""})
        self.before = 0  # the nanoseconds of processor a worker has used when it is put in its group
        self.wait_once, self.waits = False, {}  # a wait that gives its answer once, as a real one does
        self.digests = {GATE: GATE_SHA256}

    def _op(self, name, *args):
        self.log.append((name, *args))
        if name in self.fail:
            if name == "fork":
                raise NotMade  # refused, and nothing was made: said by the word there is for it
            raise OSError(name)

    def names(self):
        return [entry[0] for entry in self.log]

    # ---- readings (for LinuxReads)
    def read(self, path):
        if path not in self.files:
            raise FileNotFoundError(path)
        return self.files[path]

    def exists(self, path):
        return path in self.files or path in self.dirs

    def affinity(self):
        return (self.core,)

    def owner(self, path):
        return 1000

    def uid(self):
        return 1000

    def writable(self, path):
        return True

    def empty(self, path):
        self._op("empty", path)
        return self.files[path] == ""

    def digest(self, path):
        return self.digests[path]

    def cpu_ns(self, pid):
        self._op("cpu_ns", pid)
        if isinstance(self.before, Exception):
            raise self.before
        return self.before

    def interfaces(self):
        return ("lo",)

    def environ_names(self):
        return ("PATH",)

    def clock_us(self):
        self.now += 1000
        return self.now

    # ---- calls (for LinuxOps)
    def pipe(self, cloexec=False):
        self._op("pipe", cloexec)
        name = len(self.pipes)
        self.pipes[name] = b""
        self.fd += 2
        self.end_of[self.fd - 2], self.end_of[self.fd - 1] = (name, "r"), (name, "w")
        return (self.fd - 2, self.fd - 1)

    def no_wait(self, fd):
        self._op("no_wait", fd)

    def read(self, fd_or_path, size=None):  # noqa: F811 - one name for the two readings, as the two objects ask
        if size is None:
            if fd_or_path not in self.files:
                raise FileNotFoundError(fd_or_path)
            return self.files[fd_or_path]
        self._op("read", fd_or_path)
        name, _ = self.end_of[fd_or_path]
        if name == getattr(self, "ready_pipe", None):
            if self.ready is None:
                raise BlockingIOError
            return self.ready
        data, self.pipes[name] = self.pipes[name][:size], self.pipes[name][size:]
        if data:
            return data
        if any(end == (name, "w") and fd in self.closed for fd, end in self.end_of.items()):
            return b""
        raise BlockingIOError

    def write(self, fd, data):
        self._op("write", fd, bytes(data))
        if self.take == 0:
            raise BlockingIOError
        took = len(data) if self.take is None else min(self.take, len(data))
        self.pipes[self.end_of[fd][0]] += bytes(data[:took])
        return took

    def readable(self, fd, timeout_us):
        self._op("readable", fd, timeout_us)
        return self.ready is not None

    def close(self, fd):
        self._op("close", fd)
        assert fd not in self.closed, "closed twice"
        self.closed.add(fd)

    def fork(self):
        self._op("fork")
        self.pid += 1
        self.procs[self.pid] = {"exited": False, "used": 200_000, "group": None}
        self.ready_pipe = len(self.pipes) - 1
        self.gate_pipe = len(self.pipes) - 2
        proc = f"/proc/{self.pid}"
        self.files[proc + "/cgroup"] = "0::/user.slice/session-1.scope\n"
        self.files[proc + "/status"] = "Name:\tpython\nCpus_allowed_list:\t0-3\n"
        self.files[proc + "/net/dev"] = HEAD + "    lo: 0 0\n" + ("" if self.child["network"] else "  eth0: 0 0\n")
        self.files[proc + "/environ"] = "" if self.child["environ"] else "PATH=/bin\0GH_TOKEN=x\0"
        return self.pid

    def write_text(self, path, text):
        self._op("write_text", path, text)
        folder, _, name = path.rpartition("/")
        if name == "cgroup.procs":
            self.files[path] += text + "\n"
            self.files[folder + "/cgroup.events"] = "populated 1\n"
            self.procs[int(text)]["group"] = folder
            self.files[f"/proc/{text}/cgroup"] = "0::" + folder[len(MOUNT):] + "\n"
        elif name == "cgroup.kill" and not self.lingers:
            for pid, proc in self.procs.items():
                if proc["group"] == folder:
                    self._gone(pid)

    def _gone(self, pid):
        proc = self.procs[pid]
        proc["exited"] = True
        if proc["group"] is not None:
            left = [line for line in self.files[proc["group"] + "/cgroup.procs"].split("\n") if line and line != str(pid)]
            self.files[proc["group"] + "/cgroup.procs"] = "".join(line + "\n" for line in left)
            self.files[proc["group"] + "/cgroup.events"] = "populated 1\n" if left else "populated 0\n"

    def mkdir(self, path):
        self._op("mkdir", path)
        self.dirs.append(path)
        self.files.update({path + "/cgroup.procs": "", path + "/cgroup.events": "populated 0\n", path + "/cgroup.kill": "", path + "/cpu.stat": "usage_usec 0\n"})

    def rmdir(self, path):
        self._op("rmdir", path)
        self.dirs.remove(path)
        for one in [one for one in self.files if one.startswith(path + "/")]:
            del self.files[one]

    def groups(self, path):
        return tuple(sorted(one[len(path) + 1:] for one in self.dirs if one.startswith(path + "/")))

    def bind(self, pid, cores):
        self._op("bind", pid, cores)
        self.files[f"/proc/{pid}/status"] = f"Name:\tpython\nCpus_allowed_list:\t{','.join(str(core) for core in cores)}\n"

    def kill(self, pid):
        self._op("kill", pid)
        if not self.lingers:
            self._gone(pid)

    def wait(self, pid):
        self._op("wait", pid)
        proc = self.procs[pid]
        if not proc["exited"] or self.unwaited:
            return None
        if self.wait_once and self.waits.setdefault(pid, 0):
            raise ChildProcessError(pid)
        self.waits[pid] = self.waits.get(pid, 0) + 1
        return self.said_by_wait(proc) if callable(getattr(self, "said_by_wait", None)) else proc["used"]

    # ---- the child's side
    def close_all_but(self, keep):
        self._op("close_all_but", keep)

    def own_network(self):
        self._op("own_network")

    def become(self, argv):
        self._op("become", argv)

    def end(self, code):
        self._op("end", code)


def ops_on(sim, enabled=True):
    return LinuxOps(sim, LinuxReads(sim, enabled=True), ROOT, MOUNT, PYTHON, GATE, enabled=enabled)


def started(sim, ops=None):
    """One call started as the project starts one: the system makes the group, the adapter starts the worker."""
    ops = ops or ops_on(sim)
    adapter = HostAdapter(ops, enabled=True)
    system = CgroupSystem(adapter, ROOT, "run-t", enabled=True)
    return ops, adapter, system, system.spawn(WORK, ("the order",))


def test_off_by_default_nothing_is_asked_of_the_calls():
    sim = Sim()
    for ops in (ops_on(sim, enabled=False), ops_on(sim, enabled=1), LinuxOps(None, LinuxReads(sim, enabled=True), ROOT, MOUNT, PYTHON, GATE, enabled=True),
                LinuxOps(sim, LinuxReads(sim, enabled=True), ROOT, "/elsewhere", PYTHON, GATE, enabled=True)):
        for call in (ops.pipes, lambda o=ops: o.fork((1, 2)), lambda o=ops: o.mkdir(ROOT + "/run-t-1"), lambda o=ops: o.write_file(ROOT + "/run-t-1/cgroup.kill", "1"),
                     lambda o=ops: o.close_fd(3), lambda o=ops: o.read_fd(3), lambda o=ops: o.write_fd(3, b"x"), lambda o=ops: o.join(ROOT, None),
                     lambda o=ops: o.confine(None), lambda o=ops: o.state(None), lambda o=ops: o.release(None, WORK), lambda o=ops: o.discard(None),
                     lambda o=ops: o.reap(None), lambda o=ops: o.retire(ROOT, None), ops.affinity, ops.clock_us):
            with pytest.raises(NotEnabled):
                call()
    assert sim.log == []


def test_with_the_readings_it_is_all_nineteen_operations():
    assert all(callable(getattr(ops_on(Sim()), name, None)) for name in OPS)


def test_a_start_joins_the_group_and_sees_the_worker_confined_before_the_gate_is_said():
    sim = Sim()
    _ops, _adapter, _system, _group = started(sim)
    path, names = ROOT + "/run-t-1", sim.names()
    said = [index for index, entry in enumerate(sim.log) if entry[0] == "write" and entry[2] == (WORK + "\n").encode()]
    joined = sim.log.index(("write_text", path + "/cgroup.procs", "101"))
    bound = sim.log.index(("bind", 101, (3,)))
    assert names.index("mkdir") < names.index("fork") < joined < bound < said[0] and len(said) == 1
    gate = sim.log[said[0]][1]
    assert sim.log[said[0] + 1:said[0] + 3] == [("write", gate, GO), ("close", gate)] and sim.end_of[gate][0] == sim.gate_pipe
    worker_ends = [fd for fd, end in sim.end_of.items() if end in ((0, "r"), (1, "w"))]
    assert all(sim.log.index(("close", fd)) < said[0] for fd in worker_ends)  # this process let go of the worker's two before
    assert sim.pipes[0].startswith(b"{") and b"order" in sim.pipes[0]  # the order is on its way down
    assert "rmdir" not in names and "kill" not in names


def never_released(sim):
    return not any(entry[0] == "write" and entry[2] == (WORK + "\n").encode() for entry in sim.log)


@pytest.mark.parametrize("amiss, code", [
    (lambda sim: sim.child.update(network=False), "network"),
    (lambda sim: sim.child.update(environ=False), "environment"),
    (lambda sim: sim.fail.add("bind"), "start_failed"),
    (lambda sim: sim.fail.add("write_text"), "start_failed"),
])
def test_a_worker_not_seen_confined_is_never_released_and_is_ended_by_itself(amiss, code):
    """Not out of the network, an environment left, a core it could not be bound to, a group it could not join:
    the gate is closed with nothing said, that one process is ended and waited for, and every end is closed."""
    sim = Sim()
    amiss(sim)
    ops = ops_on(sim)
    adapter = HostAdapter(ops, enabled=True)
    ops.mkdir(ROOT + "/run-t-1")
    with pytest.raises(StartFailed) as failed:
        adapter.start(ROOT + "/run-t-1", WORK, ("the order",))
    assert failed.value.code == code and never_released(sim)
    assert ("kill", 101) in sim.log and ("wait", 101) in sim.log and sim.procs[101]["exited"] is True
    gate = next(fd for fd, end in sim.end_of.items() if end == (sim.gate_pipe, "w"))
    assert sim.log.index(("close", gate)) < sim.log.index(("kill", 101))
    assert {fd for fd, end in sim.end_of.items() if end[0] in (0, 1)} <= sim.closed and adapter.left() == 0


def test_a_core_that_is_not_this_process_s_is_not_one_core_for_both():
    sim = Sim()
    own = sim.bind

    def elsewhere(pid, cores):
        own(pid, (5,))

    sim.bind = elsewhere
    ops = ops_on(sim)
    ops.mkdir(ROOT + "/run-t-1")
    with pytest.raises(StartFailed) as failed:
        HostAdapter(ops, enabled=True).start(ROOT + "/run-t-1", WORK, ("the order",))
    assert failed.value.code == "not_our_core" and never_released(sim) and sim.procs[101]["exited"] is True


@pytest.mark.parametrize("ready", [b"!", None])
def test_a_child_that_did_not_become_the_gate_is_no_worker(ready):
    """It says so on the ready pipe, or says nothing within the limit: ended and waited for here, nothing joined."""
    sim = Sim()
    sim.ready = ready
    ops = ops_on(sim)
    ops.mkdir(ROOT + "/run-t-1")
    with pytest.raises(StartFailed) as failed:
        HostAdapter(ops, enabled=True).start(ROOT + "/run-t-1", WORK, ("the order",))
    assert failed.value.code == "not_forked" and "write_text" not in sim.names() and "bind" not in sim.names()
    assert ("kill", 101) in sim.log and sim.procs[101]["exited"] is True and never_released(sim)
    assert {fd for fd in sim.end_of} <= sim.closed
    waits = [entry for entry in sim.log if entry[0] == "readable"]
    assert len(waits) == 1 and waits[0][2] == READY_US and ("read", waits[0][1]) in sim.log if ready else len(waits) == 1


def test_a_worker_whose_ending_is_not_seen_is_left_and_nothing_more_is_started():
    sim = Sim()
    sim.child["network"] = False
    sim.lingers = True
    ops = ops_on(sim)
    adapter = HostAdapter(ops, enabled=True)
    ops.mkdir(ROOT + "/run-t-1")
    with pytest.raises(StartFailed) as failed:
        adapter.start(ROOT + "/run-t-1", WORK, ("the order",))
    assert failed.value.code == "worker_left" and adapter.left() == 1
    with pytest.raises(StartFailed):
        adapter.affinity()


# ------------------------------------------------------------- the two ways


def test_a_short_write_is_said_as_short_and_one_that_cannot_be_made_as_none():
    sim = Sim()
    ops = ops_on(sim)
    _down_read, down_write, up_read, up_write = ops.pipes()
    assert [entry for entry in sim.log if entry[0] == "no_wait"] == [("no_wait", down_write), ("no_wait", up_read)]
    sim.take = 3
    assert ops.write_fd(down_write, b"abcdefgh") == 3 and sim.pipes[0] == b"abc"
    sim.take = 0
    assert ops.write_fd(down_write, b"defgh") == 0 and sim.pipes[0] == b"abc"
    sim.take = None
    assert ops.read_fd(up_read) == b""  # nothing just now
    sim.pipes[1] = b"xy"
    assert ops.read_fd(up_read) == b"xy" and ops.read_fd(up_read) == b""
    sim.closed.add(up_write)
    assert ops.read_fd(up_read) is None  # the other side has closed: no more will come


def test_pipes_that_break_off_leave_nothing_open():
    sim = Sim()
    sim.fail.add("no_wait")
    with pytest.raises(OSError):
        ops_on(sim).pipes()
    assert set(sim.end_of) == sim.closed and len(sim.end_of) == 4


# ------------------------------------------------------------- release, discard, reap


def a_worker(sim):
    ops = ops_on(sim)
    ops.mkdir(ROOT + "/run-t-1")
    ends = ops.pipes()
    return ops, ops.fork((ends[0], ends[3]))


def test_only_the_one_entry_is_said_through_the_gate_and_once():
    sim = Sim()
    ops, worker = a_worker(sim)
    for step in ("training.chunk_handover:other", "os:system", WORK + " ", None):
        with pytest.raises(Refused):
            ops.release(worker, step)
    assert never_released(sim)
    sim.take = 5
    ops.release(worker, WORK)
    assert sim.pipes[sim.gate_pipe] == (WORK + "\n").encode() + GO  # gone on with, piece by piece
    with pytest.raises(Refused):
        ops.release(worker, WORK)
    with pytest.raises(Refused):
        ops.discard(worker)  # it may be running: the group's to kill
    assert "kill" not in sim.names()


def test_a_gate_that_cannot_be_said_whole_is_closed():
    sim = Sim()
    ops, worker = a_worker(sim)
    sim.take = 0
    gate = worker.gate
    with pytest.raises(BlockingIOError):
        ops.release(worker, WORK)
    assert gate in sim.closed and worker.gate is None


def test_a_worker_s_time_is_given_once_it_has_been_waited_for_and_asked_of_the_system_once():
    sim = Sim()
    ops, worker = a_worker(sim)
    assert ops.reap(worker) is None and ops.reap(worker) is None
    sim._gone(worker.pid)
    assert ops.reap(worker) == 0 and ops.reap(worker) == 0 and worker.child.used == 200_000  # never in a group: none of it a group's
    assert sim.names().count("wait") == 3


def test_what_a_trial_is_charged_with_such_a_worker():
    """A parent's own 100 ms, its children's 300 of which 200 are this worker's - waited for - and the group's 500:
    700. The 200 and the 500 come through these operations; the sum is the trial guard's (CASH-07C)."""
    sim = Sim()
    _ops, adapter, _system, group = started(sim)
    path = ROOT + "/run-t-1"
    sim.files[path + "/cpu.stat"] = "usage_usec 500000\nuser_usec 1\n"
    assert group.waited_us() == "not_yet"  # still running
    group.kill()
    assert group.gone() is True and group.cpu_us() == 500_000 and group.waited_us() == 200_000
    assert 100_000 + 300_000 + group.cpu_us() - group.waited_us() == 700_000 and adapter.unconfirmed() == 0


# ------------------------------------------------------------- the group's directory


def test_groups_are_made_only_under_the_root_and_nothing_is_written_but_a_kill_of_one_s_own():
    sim = Sim()
    ops = ops_on(sim)
    for path in (ROOT, ROOT + "/a/b", MOUNT + "/other/run-t-1", ROOT + "/Run", ROOT + "/", None):
        with pytest.raises(Refused):
            ops.mkdir(path)
    ops.mkdir(ROOT + "/run-t-1")
    with pytest.raises(Refused):
        ops.mkdir(ROOT + "/run-t-1")
    for path, text in ((ROOT + "/cgroup.kill", "1"), (ROOT + "/run-t-1/cgroup.procs", "1"), (ROOT + "/run-t-1/cgroup.kill", "0"),
                       (ROOT + "/run-t-9/cgroup.kill", "1"), (ROOT + "/cgroup.subtree_control", "+cpu"), ("/etc/passwd", "1")):
        with pytest.raises(Refused):
            ops.write_file(path, text)
    ops.write_file(ROOT + "/run-t-1/cgroup.kill", "1")
    assert [entry for entry in sim.log if entry[0] in ("mkdir", "write_text")] == [("mkdir", ROOT + "/run-t-1"), ("write_text", ROOT + "/run-t-1/cgroup.kill", "1")]


def test_a_group_is_taken_away_only_when_gone_and_its_line_written_with_what_it_used():
    sim = Sim()
    ops, _adapter, _system, group = started(sim)
    path, asked = ROOT + "/run-t-1", []
    sim.files[path + "/cpu.stat"] = "usage_usec 500000\n"

    def written(where, used):
        asked.append((where, used))
        return True

    assert ops.retire(path, written) == "members_present" and asked == [] and "rmdir" not in sim.names()
    assert ops.frozen == "members_present"
    ops._why = None  # (made up: the same object, to go on with the case)
    group.kill()
    assert ops.retire(path, written) is True and asked == [(path, 500_000)] and sim.log[-1] == ("rmdir", path) and ops.frozen is None
    with pytest.raises(Refused):
        ops.retire(ROOT + "/run-t-7", written)


@pytest.mark.parametrize("amiss, code", [
    (lambda sim, path: sim.files.__setitem__(path + "/cpu.stat", "user_usec 5\n"), "usage_missing"),
    (lambda sim, path: sim.files.pop(path + "/cpu.stat"), "usage_missing"),
    (lambda sim, path: sim.files.__setitem__(path + "/cgroup.procs", "101\n"), "exit_evidence_conflict"),
    (lambda sim, path: sim.files.pop(path + "/cgroup.events"), "exit_evidence_missing"),
    (lambda sim, path: None, "line_not_written"),
    (lambda sim, path: sim.fail.add("rmdir"), "retire_failed"),
])
def test_a_group_whose_exit_or_last_usage_is_not_known_stays_and_nothing_more_is_started_under_any_name(amiss, code):
    sim = Sim()
    ops, _adapter, system, group = started(sim)
    path = ROOT + "/run-t-1"
    group.kill()
    amiss(sim, path)
    assert ops.retire(path, lambda where, used: code != "line_not_written") == code and ops.frozen == code
    assert path in sim.dirs and ("rmdir", path) not in [entry for entry in sim.log if "rmdir" not in sim.fail]
    with pytest.raises(Refused) as refused:
        ops.mkdir(ROOT + "/run-t-2")
    assert refused.value.code == "frozen" and ops.fork((1, 2)) is None
    with pytest.raises((NotStarted, Refused, StartFailed)):
        system.spawn(WORK, ("the order",))
    forks = sim.names().count("fork")
    # Opened again - the same run or under another name - the group is there, and no group is made beside it.
    for run in ("run-t", "another"):
        again = ops_on(sim)
        with pytest.raises((NotStarted, Refused)) as refused:
            CgroupSystem(HostAdapter(again, enabled=True), ROOT, run, enabled=True).spawn(WORK, ("the order",))
        assert sim.names().count("fork") == forks and sim.dirs == [path]


def test_a_group_of_another_run_s_under_the_root_stops_the_first_group_being_made():
    sim = Sim()
    sim.dirs.append(ROOT + "/earlier-1")
    with pytest.raises(Refused) as refused:
        ops_on(sim).mkdir(ROOT + "/run-t-1")
    assert refused.value.code == "groups_left" and "mkdir" not in sim.names()
    with pytest.raises(Refused):
        ops_on(sim).affinity()  # ... and nothing is ready: asked before a trial is registered
    assert CgroupSystem(HostAdapter(ops_on(sim), enabled=True), ROOT, "run-t", enabled=True).missing() == ("one_core",)


def test_a_second_group_is_made_once_the_first_is_seen_gone_and_not_before():
    sim = Sim()
    ops, _adapter, _system, group = started(sim)
    with pytest.raises(Refused) as refused:
        ops.mkdir(ROOT + "/run-t-2")
    assert refused.value.code == "groups_left"
    group.kill()
    ops.mkdir(ROOT + "/run-t-2")
    assert sim.dirs == [ROOT + "/run-t-1", ROOT + "/run-t-2"]


# ------------------------------------------------------------- the child's side, and the gate


def test_the_child_closes_all_but_its_own_leaves_the_network_and_becomes_the_gate():
    sim = Sim()
    sim.end_of[18], sim.pipes[0] = (0, "w"), b""
    ops_on(sim)._child((11, 14), 15, 18, "run-t")
    assert sim.log[:3] == [("close_all_but", (11, 14, 15, 18)), ("own_network",), ("become", (PYTHON, "-I", GATE, "11", "14", "15", "run-t"))]
    assert sim.log[-1] == ("end", 127)  # (a made-up becoming comes back; a real one does not)


@pytest.mark.parametrize("fails", ["close_all_but", "own_network", "become"])
def test_a_child_that_cannot_get_so_far_says_so_and_ends_having_run_nothing(fails):
    sim = Sim()
    sim.fail.add(fails)
    sim.end_of[18] = (0, "w")
    sim.pipes[0] = b""
    ops_on(sim)._child((11, 14), 15, 18, "run-t")
    assert sim.log[-2:] == [("write", 18, b"!"), ("end", 127)] and sim.names().count("become") == (1 if fails == "become" else 0)
    if fails != "become":
        assert "become" not in sim.names()


@pytest.mark.parametrize("said, code, served", [
    ([b""], 0, 0),
    ([(WORK + "\n").encode(), b""], 2, 0),
    ([(WORK + "\n").encode(), GO, b""], 7, 1),
    ([WORK.encode()[:9], WORK.encode()[9:] + b"\n" + GO], 7, 1),
    ([WORK.encode(), b""], 2, 0),
    ([b"os:system\n"], 2, 0),
    ([(WORK + "\nmore").encode()], 2, 0),
    ([(WORK + " \n").encode()], 2, 0),
    ([b"x" * 300], 2, 0),
    ([b"\n"], 2, 0),
])
def test_the_gate_serves_the_one_entry_or_nothing(said, code, served):
    calls, left = [], list(said)
    assert worker_gate.gate(lambda: left.pop(0) if left else b"", lambda: calls.append(1) or 7) == code and len(calls) == served


# ------------------------------------------------------------- review 8197417560


def spawn_fails(sim, ops=None, run="run-t"):
    ops = ops or ops_on(sim)
    adapter = HostAdapter(ops, enabled=True)
    system = CgroupSystem(adapter, ROOT, run, enabled=True)
    try:
        system.spawn(WORK, ("the order",))
    except Exception as broke:  # noqa: BLE001
        return ops, adapter, system, broke
    return ops, adapter, system, None


def not_ready(sim):
    sim.ready = None


def wrong_byte(sim):
    sim.ready = b"!"


def waiting_breaks(sim):
    sim.fail.add("readable")


@pytest.mark.parametrize("amiss", [not_ready, wrong_byte, waiting_breaks])
def test_a_child_that_was_forked_and_is_not_known_gone_is_answered_for(amiss):
    """The ready pipe says nothing in time, or the wrong thing, or the waiting breaks - and the child does not go.
    It is not `not forked`: nothing is ready, nothing is made or taken away, under this name or another, on these
    operations or with the ready pipe mended - until it has been waited for."""
    sim = Sim()
    amiss(sim)
    sim.lingers = True
    ops, _adapter, system, broke = spawn_fails(sim)
    forks, made = sim.names().count("fork"), sim.names().count("mkdir")
    assert broke is not None and forks == 1 and [child.pid for child in ops._owed] == [101] and ops.frozen == "child_left" and "release" not in sim.names()
    assert system.missing() != () and ("write", 11, WORK.encode() + b"\n") not in sim.log
    sim.ready, sim.fail = b"", set()
    for run in ("run-t", "run-u"):
        _, _, other, again = spawn_fails(sim, ops, run)
        assert again is not None and other.missing() != ()
    assert ops.retire(ROOT + "/run-t-1", lambda path, used: True) == "child_left"
    assert (sim.names().count("fork"), sim.names().count("mkdir"), "rmdir" in sim.names()) == (forks, made, False)
    # ... and on new operations over the same machine the group that was made still stands: nothing is ready.
    _, _, _fresh, again = spawn_fails(sim, run="run-v")
    assert again is not None and sim.names().count("fork") == forks


def test_such_a_child_seen_gone_is_owed_no_more():
    sim = Sim()
    sim.ready, sim.lingers = None, True
    ops, _adapter, _system, broke = spawn_fails(sim)
    assert broke is not None and ops.frozen == "child_left"
    sim.ready, sim.lingers = b"", False
    sim._gone(101)
    assert ops.affinity() == (3,) and ops.frozen is None and ops._owed == []


def test_a_child_that_went_when_it_was_ended_is_not_owed():
    sim = Sim()
    sim.ready = None
    ops, _adapter, _system, broke = spawn_fails(sim)
    assert broke is not None and ops._owed == [] and ops.frozen is None and sim.procs[101]["exited"] is True


@pytest.mark.parametrize("before_ns, charged", [(0, 700_000), (50_000_000, 750_000), (59_000_000, 759_000), (59_400_000, 759_400), (59_400_001, 759_401),
                                                 (999, 700_001), (200_000_000, 900_000)])
def test_only_what_the_worker_used_after_it_was_put_in_the_group_is_taken_off(before_ns, charged):
    """Parent 100, children waited for 300 of which 200 are this worker's, group 500. What the worker had used
    when it was put in the group is not the group's: none before, 700; 50 before, 750; 59 before, 759 - read off
    its own clock to the nanosecond and rounded up, so that a part of a tick is not lost."""
    sim = Sim()
    sim.before = before_ns
    _ops, _adapter, _system, group = started(sim)
    sim.files[ROOT + "/run-t-1/cpu.stat"] = "usage_usec 500000\n"
    group.kill()
    assert 100_000 + 300_000 + group.cpu_us() - group.waited_us() == charged


@pytest.mark.parametrize("before", [None, False, -1, True, 1.5, "0", OSError("clock")])
def test_a_worker_whose_time_so_far_cannot_be_read_when_it_is_put_in_its_group_is_not_released(before):
    """Known before the gate is said (review 8198421806): the start fails there, nothing is said through the gate,
    the worker is ended, and - it was in the group and may have used something there - the object is frozen."""
    sim = Sim()
    sim.before = before
    ops, _adapter, _system, broke = spawn_fails(sim)
    assert broke is not None and ops.frozen == "overlap_unknown" and not any(entry[0] == "write" for entry in sim.log)
    assert sim.procs[101]["exited"] is True
    with pytest.raises(Refused):
        ops.mkdir(ROOT + "/run-u-1")
    assert ops.retire(ROOT + "/run-t-1", lambda where, used: True) == "overlap_unknown" and "rmdir" not in sim.names()


@pytest.mark.parametrize("before", [200_000_001, 300_000_000])
def test_more_used_by_then_than_in_its_whole_life_is_found_when_it_has_ended_and_nothing_is_taken_off(before):
    sim = Sim()
    sim.before = before
    ops, _adapter, _system, group = started(sim)
    group.kill()
    with pytest.raises(Exception) as refused:
        assert group.waited_us() is None
    assert refused.type is not AssertionError and ops.frozen == "overlap_unknown"
    with pytest.raises(Refused):
        ops.mkdir(ROOT + "/run-u-1")
    assert ops.retire(ROOT + "/run-t-1", lambda where, used: True) == "overlap_unknown" and "rmdir" not in sim.names()


def test_a_worker_that_failed_before_it_was_in_a_group_has_nothing_of_a_group_s():
    sim = Sim()
    sim.fail.add("write_text")
    _ops, _adapter, _system, broke = spawn_fails(sim)
    assert broke is not None and sim.procs[101]["exited"] is True and sim.procs[101]["group"] is None
    assert sim.read(ROOT + "/run-t-1/cgroup.procs") == ""


def test_a_usage_read_once_through_these_operations_cannot_go_back_at_the_end():
    sim = Sim()
    ops, _adapter, _system, group = started(sim)
    path = ROOT + "/run-t-1"
    sim.files[path + "/cpu.stat"] = "usage_usec 500000\n"
    assert group.cpu_us() == 500_000
    sim.files[path + "/cpu.stat"] = "usage_usec 400000\n"
    group.kill()
    assert ops.retire(path, lambda where, used: True) == "usage_went_back" and "rmdir" not in sim.names()
    sim.files[path + "/cpu.stat"] = "usage_usec 500000\n"
    assert ops.retire(path, lambda where, used: True) == "usage_went_back" and "rmdir" not in sim.names()


def test_frozen_once_a_retire_is_not_tried_again_into_a_yes():
    sim = Sim()
    ops, _adapter, _system, group = started(sim)
    path = ROOT + "/run-t-1"
    group.kill()
    kept = sim.files.pop(path + "/cpu.stat")
    assert ops.retire(path, lambda where, used: True) == "usage_missing"
    sim.files[path + "/cpu.stat"] = kept
    asked = []
    assert ops.retire(path, lambda where, used: asked.append(1) or True) == "usage_missing" and asked == [] and "rmdir" not in sim.names()
    with pytest.raises(Refused):
        ops.mkdir(ROOT + "/run-u-1")


@pytest.mark.parametrize("name, text, code", [
    ("cpu.stat", "usage_usec 500\nusage_usec -1\n", "usage_missing"), ("cpu.stat", "usage_usec -1\nusage_usec 500\n", "usage_missing"),
    ("cgroup.events", "populated 0\npopulated 2\n", "exit_evidence_conflict"), ("cgroup.events", "populated 0\npopulated 0\n", "exit_evidence_conflict"),
])
def test_a_field_said_twice_is_not_cleared_away_and_not_believed_by_the_supervisor(name, text, code):
    sim = Sim()
    ops, _adapter, _system, group = started(sim)
    path = ROOT + "/run-t-1"
    group.kill()
    sim.files[path + "/" + name] = text
    with pytest.raises(Exception) as blocked:
        assert (group.cpu_us() if name == "cpu.stat" else group.gone()) is None
    assert blocked.type is not AssertionError
    assert ops.retire(path, lambda where, used: True) == code and "rmdir" not in sim.names()


def test_a_group_taken_away_is_no_longer_these_operations_to_touch():
    sim = Sim()
    ops, _adapter, _system, group = started(sim)
    path = ROOT + "/run-t-1"
    group.kill()
    assert ops.retire(path, lambda where, used: True) is True
    sim.mkdir(path)  # somebody makes a directory of the same name: another group
    writes = [entry for entry in sim.log if entry[0] == "write_text"]
    with pytest.raises(Exception):  # noqa: B017
        group.kill()
    for call in (lambda: ops.retire(path, lambda where, used: True), lambda: ops.write_file(path + "/cgroup.kill", "1"), lambda: ops.mkdir(path)):
        with pytest.raises(Refused):
            call()
    assert [entry for entry in sim.log if entry[0] == "write_text"] == writes and sim.names().count("rmdir") == 1


def elsewhere(sim):
    other = MOUNT + "/user.slice/other"
    for path in [one for one in sim.files if one == ROOT or one.startswith(ROOT + "/")]:
        sim.files[other + path[len(ROOT):]] = sim.files.pop(path)
    return other


@pytest.mark.parametrize("amiss", [lambda sim: sim.files.pop(PYTHON), lambda sim: sim.files.pop(GATE), lambda sim: sim.files.pop(ROOT + "/cgroup.kill"),
                                   lambda sim: sim.files.__setitem__(ROOT + "/cgroup.events", "populated 0\nfrozen 1\n"),
                                   lambda sim: sim.files.__setitem__("/proc/self/mountinfo", "31 24 0:27 / /sys/fs/cgroup rw - tmpfs tmpfs rw\n")])
def test_without_a_passing_survey_of_this_root_nothing_is_made_forked_or_released(amiss):
    sim = Sim()
    amiss(sim)
    ops, _adapter, system, broke = spawn_fails(sim)
    assert broke is not None and system.missing() != () and not {"mkdir", "fork", "write", "pipe"} & set(sim.names())
    with pytest.raises(Refused) as refused:
        ops.mkdir(ROOT + "/run-t-1")
    assert refused.value.code == "not_surveyed" and ops.fork((1, 2)) is None and sim.names().count("fork") == 0


def test_a_root_that_is_not_the_project_s_own_group_is_not_surveyed_ready():
    sim = Sim()
    other = elsewhere(sim)
    ops = LinuxOps(sim, LinuxReads(sim, enabled=True), other, MOUNT, PYTHON, GATE, enabled=True)
    system = CgroupSystem(HostAdapter(ops, enabled=True), other, "run-t", enabled=True)
    assert system.missing() != ()
    with pytest.raises(Exception):  # noqa: B017
        system.spawn(WORK, ("the order",))
    with pytest.raises(Refused):
        ops.mkdir(other + "/run-t-1")
    with pytest.raises(Refused):
        ops.write_file(other + "/run-t-1/cgroup.kill", "1")
    assert not {"mkdir", "fork", "write", "write_text", "pipe"} & set(sim.names())
    wrong_gate = LinuxOps(sim, LinuxReads(sim, enabled=True), ROOT, MOUNT, PYTHON, "/copy/lab/training/other.py", enabled=True)
    with pytest.raises(Refused):
        wrong_gate.mkdir(ROOT + "/run-t-1")


def test_of_the_worker_s_environment_only_whether_there_is_any_is_asked():
    sim = Sim()
    sim.child["environ"] = False
    read = []
    own = sim.read
    sim.read = lambda path, size=None: (read.append(path), own(path, size))[1]
    ops, _adapter, _system, broke = spawn_fails(sim)
    assert broke is not None and ("empty", "/proc/101/environ") in sim.log and "/proc/101/environ" not in read
    assert not any("GH_TOKEN" in repr(value) for value in vars(ops).values())


GATE_LINE = WORK.encode() + b"\n" + GO


def in_pieces(data, cuts):
    cuts = sorted({cut for cut in cuts if 0 < cut < len(data)})
    return [data[a:b] for a, b in zip([0, *cuts], [*cuts, len(data)], strict=True)]


@pytest.mark.parametrize("cut", range(len(GATE_LINE) + 5))
def test_the_gate_says_the_same_of_what_was_said_however_it_was_cut(cut):
    """`WORK`, a line end, the leave and more: 2 and nothing served, whether it comes whole or cut at the line end or
    anywhere. That alone: served once, whole, cut anywhere, or a byte at a time."""
    for said, code, served in ((GATE_LINE + b"more", 2, 0), (GATE_LINE, 7, 1), (GATE_LINE + b"\n", 2, 0), (GATE_LINE[:-1], 2, 0), (b"", 0, 0)):
        for pieces in (in_pieces(said, [cut]), in_pieces(said, [cut, len(GATE_LINE)]), [said[i:i + 1] for i in range(len(said))]):
            left, calls = list(pieces), []
            assert worker_gate.gate(lambda left=left: left.pop(0) if left else b"", lambda calls=calls: calls.append(1) or 7) == code, (said, pieces)
            assert len(calls) == served


def test_a_gate_that_breaks_off_or_never_ends_serves_nothing():
    for pieces in ([GATE_LINE], [GATE_LINE[:5]], []):
        left, calls = list(pieces), []

        def read(left=left):
            if left:
                return left.pop(0)
            raise TimeoutError

        assert worker_gate.gate(read, lambda calls=calls: calls.append(1) or 7) == 2 and calls == []
    endless, calls = iter(lambda: b"x" * 64, None), []
    assert worker_gate.gate(lambda: next(endless), lambda: calls.append(1) or 7) == 2 and calls == []


# ------------------------------------------------------------- review 8197950186


def test_a_worker_forked_and_not_put_in_its_group_and_not_gone_is_answered_for_like_any_other():
    """The fork is good and the write that would put it in its group fails; the discard does not see it go. The
    group is empty and reads nought - and is not taken away, and nothing is started beside it, by this object
    or by another, though the write works again."""
    sim = Sim()
    sim.lingers = True
    sim.fail.add("write_text")
    ops, adapter, _system, broke = spawn_fails(sim)
    assert broke is not None and adapter.left() == 1 and [child.pid for child in ops._owed] == [101] and ops.frozen == "child_left"
    sim.fail.clear()
    assert ops.retire(ROOT + "/run-t-1", lambda where, used: True) == "child_left" and "rmdir" not in sim.names()
    forks = sim.names().count("fork")
    for again in (spawn_fails(sim, ops, "run-u"), spawn_fails(sim, run="other")):
        assert again[3] is not None and sim.names().count("fork") == forks and sim.names().count("mkdir") == 1
    sim.lingers = False
    sim._gone(101)
    assert ops.affinity() == (3,) and ops.frozen is None and ops.retire(ROOT + "/run-t-1", lambda where, used: True) is True


@pytest.mark.parametrize("said", [False, True, -1, 1.5, "0", (), b""])
def test_a_wait_that_gives_no_whole_number_from_nought_up_is_no_ending(said):
    sim = Sim()
    sim.ready = None
    sim.said_by_wait = lambda proc: said
    ops, _adapter, _system, broke = spawn_fails(sim)
    assert broke is not None and [child.pid for child in ops._owed] == [101] and ops.frozen == "wait_unknown"
    assert ops.retire(ROOT + "/run-t-1", lambda where, used: True) == "wait_unknown"
    del sim.said_by_wait  # the one wait was had, and gave that: a good answer afterwards is to another question
    with pytest.raises(Refused):
        ops.affinity()
    assert [child.pid for child in ops._owed] == [101] and ops.frozen == "wait_unknown"


def test_a_wait_that_breaks_is_no_ending():
    sim = Sim()
    sim.ready = None
    sim.fail.add("wait")
    ops, _adapter, _system, broke = spawn_fails(sim)
    assert broke is not None and [child.pid for child in ops._owed] == [101] and ops.frozen == "wait_unknown"


def frozen_now(sim):
    sim.files[ROOT + "/cgroup.events"] = "populated 0\nfrozen 1\n"


@pytest.mark.parametrize("amiss", [frozen_now, lambda sim: sim.files.pop(ROOT + "/cgroup.kill"), lambda sim: sim.digests.__setitem__(GATE, "0" * 64),
                                   lambda sim: sim.files.pop(PYTHON), lambda sim: sim.files.__setitem__(ROOT + "/cgroup.procs", "7\n")])
def test_what_was_ready_when_first_asked_is_asked_again_before_a_group_is_made(amiss):
    sim = Sim()
    ops = ops_on(sim)
    assert ops.affinity() == (3,)
    amiss(sim)
    _, _, system, broke = spawn_fails(sim, ops)
    assert broke is not None and not {"mkdir", "fork", "write"} & set(sim.names())
    with pytest.raises(Refused):
        ops.mkdir(ROOT + "/run-t-1")
    assert system.missing() != () and ops.fork((1, 2)) is None and not {"mkdir", "fork", "write"} & set(sim.names())


def test_what_was_ready_when_the_group_was_made_is_asked_again_before_the_fork():
    sim = Sim()
    ops = ops_on(sim)
    ops.mkdir(ROOT + "/run-t-1")
    frozen_now(sim)
    assert ops.fork((1, 2)) is None and "fork" not in sim.names() and "pipe" not in sim.names()


def test_ready_and_unchanged_it_starts_as_before():
    sim = Sim()
    ops = ops_on(sim)
    assert ops.affinity() == (3,)
    assert spawn_fails(sim, ops)[3] is None and (sim.names().count("mkdir"), sim.names().count("fork")) == (1, 1)


@pytest.mark.parametrize("python, gate", [("/else/python", GATE), (PYTHON, "/else/training/worker_gate.py"), ("/else/python", "/else/training/worker_gate.py")])
def test_an_interpreter_or_a_gate_other_than_the_ones_fixed_here_starts_nothing_though_it_is_there(python, gate):
    sim = Sim()
    sim.files.update({python: "", gate: ""})
    sim.digests[gate] = GATE_SHA256
    ops = LinuxOps(sim, LinuxReads(sim, enabled=True), ROOT, MOUNT, python, gate, enabled=True)
    _, _, system, broke = spawn_fails(sim, ops)
    assert broke is not None and system.missing() != () and not {"mkdir", "fork", "write"} & set(sim.names())


def test_the_gate_fixed_here_is_the_file_beside_the_operations_with_these_bytes():
    import hashlib
    import os
    import sys

    from training import linux_ops

    assert GATE_PATH == os.path.join(os.path.dirname(os.path.realpath(linux_ops.__file__)), "worker_gate.py")
    with open(GATE_PATH, "rb") as file:
        assert hashlib.sha256(file.read()).hexdigest() == GATE_SHA256
    assert PYTHON_PATH == os.path.realpath(sys.executable)


def test_the_one_wait_a_failed_start_took_is_kept_for_whoever_asks_after():
    """The bind fails; the discard ends the worker and waits for it - the only wait there is. Asked afterwards what
    that worker used, the adapter is told from what was kept, not by a second wait."""
    sim = Sim()
    sim.wait_once = True
    sim.fail.add("bind")
    ops, adapter, _system, broke = spawn_fails(sim)
    path = ROOT + "/run-t-1"
    assert broke is not None and sim.waits == {101: 1} and [(child.pid, child.used) for child in ops._children] == [(101, 200_000)]
    first = adapter.waited(path)
    assert adapter.waited(path) == first and sim.waits == {101: 1} and first in (0, 200_000)


def test_the_one_wait_of_a_worker_that_ran_is_kept_too():
    sim = Sim()
    sim.wait_once = True
    _ops, _adapter, _system, group = started(sim)
    group.kill()
    assert group.waited_us() == 200_000 and group.waited_us() == 200_000 and sim.waits == {101: 1}


@pytest.mark.parametrize("name, bad, good, code", [
    ("cpu.stat", "usage_usec 500\nusage_usec -1\n", "usage_usec 500\n", "usage_missing"),
    ("cgroup.events", "populated 0\npopulated 2\n", "populated 0\n", "exit_evidence_conflict"),
])
@pytest.mark.parametrize("found_by", ["the supervisor", "the retiring"])
def test_a_bad_reading_freezes_whoever_found_it_and_the_file_put_right_does_not_unfreeze(name, bad, good, code, found_by):
    sim = Sim()
    ops, _adapter, _system, group = started(sim)
    path = ROOT + "/run-t-1"
    group.kill()
    sim.files[path + "/" + name] = bad
    if found_by == "the supervisor":
        with pytest.raises(Exception) as blocked:
            assert (group.cpu_us() if name == "cpu.stat" else group.gone()) is None
        assert blocked.type is not AssertionError
    else:
        assert ops.retire(path, lambda where, used: True) == code
    assert ops.frozen == code
    sim.files[path + "/" + name] = good
    asked = []
    assert ops.retire(path, lambda where, used: asked.append(1) or True) == code and asked == [] and "rmdir" not in sim.names()
    with pytest.raises(Refused):
        ops.mkdir(ROOT + "/run-u-1")


# ------------------------------------------------------------- review 8198421806


def second_start(sim, system, reuse):
    if reuse:
        sim.pid = 100  # the system gives the number again: the child before was waited for
    return system.spawn(WORK, ("the order",))


@pytest.mark.parametrize("reuse", [True, False])
def test_what_a_wait_gave_is_the_fork_s_and_not_the_number_s(reuse):
    """One worker runs, is waited for (200 ms) and its group taken away. The next has the same number, or the next
    one. While it runs nothing is known of what it used; ended, it used 80 ms - not what the one before did. And
    whoever still holds the first is told what the first used."""
    sim = Sim()
    ops, _adapter, system, first = started(sim)
    first.kill()
    assert first.waited_us() == 200_000 and ops.retire(ROOT + "/run-t-1", lambda where, used: True) is True
    second = second_start(sim, system, reuse)
    pid = 101 if reuse else 102
    assert sim.procs[pid]["exited"] is False and second.waited_us() == "not_yet"
    sim.procs[pid]["used"] = 80_000
    second.kill()
    assert second.waited_us() == 80_000 and second.waited_us() == 80_000
    assert [(child.pid, child.used) for child in ops._children] == [(101, 200_000), (pid, 80_000)]
    assert first.waited_us() == 200_000  # the first, asked again after the second took its number


@pytest.mark.parametrize("reuse", [True, False])
def test_a_second_child_of_the_same_number_that_is_not_gone_is_answered_for(reuse):
    sim = Sim()
    ops, _adapter, system, first = started(sim)
    first.kill()
    assert first.waited_us() == 200_000 and ops.retire(ROOT + "/run-t-1", lambda where, used: True) is True
    sim.ready, sim.lingers = None, True
    with pytest.raises(Exception):  # noqa: B017
        second_start(sim, system, reuse)
    pid = 101 if reuse else 102
    assert [child.pid for child in ops._owed] == [pid] and ops.frozen == "child_left" and system.missing() != ()
    assert ops.retire(ROOT + "/run-t-2", lambda where, used: True) == "child_left" and sim.names().count("rmdir") == 1
    with pytest.raises(Refused):
        ops.mkdir(ROOT + "/run-u-1")


@pytest.mark.parametrize("name, asks, code", [("cpu.stat", "cpu_us", "usage_missing"), ("cgroup.events", "gone", "exit_evidence_missing"),
                                             ("cgroup.procs", "gone", "exit_evidence_missing")])
@pytest.mark.parametrize("how", ["not there", "not to be read"])
def test_a_last_reading_that_is_not_there_freezes_as_a_bad_one_does(name, asks, code, how):
    sim = Sim()
    ops, _adapter, _system, group = started(sim)
    path = ROOT + "/run-t-1"
    group.kill()
    kept = sim.files[path + "/" + name]
    if how == "not there":
        del sim.files[path + "/" + name]
    else:
        sim.files[path + "/" + name] = None  # no text
    with pytest.raises(Exception) as broke:
        assert getattr(group, asks)() is None
    assert broke.type is not AssertionError and ops.frozen == code
    sim.files[path + "/" + name] = kept
    asked = []
    assert ops.retire(path, lambda where, used: asked.append(1) or True) == code and asked == [] and "rmdir" not in sim.names()
    for other in (ROOT + "/run-t-2", ROOT + "/run-u-1"):
        with pytest.raises(Refused):
            ops.mkdir(other)


def wait_raises(proc):
    raise ChildProcessError


@pytest.mark.parametrize("said", [lambda proc: False, lambda proc: -1, lambda proc: 1.0, lambda proc: True, wait_raises])
def test_a_released_worker_that_ended_with_a_wait_that_shows_nothing_is_not_still_running(said):
    """It ran, its group used 200 ms and is empty; the one wait gave no time. That is not `not ended yet`: what it
    used is lost, the object is frozen, and the group is not taken away nor another made."""
    sim = Sim()
    sim.wait_once = True
    ops, _adapter, system, group = started(sim)
    path = ROOT + "/run-t-1"
    sim.files[path + "/cpu.stat"] = "usage_usec 200000\n"
    sim.said_by_wait = said
    group.kill()
    for _ in range(2):
        with pytest.raises(Exception) as broke:
            assert group.waited_us() is None
        assert broke.type is not AssertionError
    assert ops.frozen == "wait_unknown" and system.missing() != () and group.cpu_us() == 200_000  # what is known stays known
    assert ops.retire(path, lambda where, used: True) == "wait_unknown" and "rmdir" not in sim.names()
    with pytest.raises(Refused):
        ops.mkdir(ROOT + "/run-u-1")


def test_a_released_worker_not_ended_yet_and_then_waited_for_is_as_before():
    sim = Sim()
    sim.wait_once = True
    ops, _adapter, system, group = started(sim)
    assert group.waited_us() == group.waited_us() == "not_yet" and ops.frozen is None
    group.kill()
    assert group.waited_us() == 200_000 and group.waited_us() == 200_000 and ops.frozen is None and system.missing() == ()
    assert ops.retire(ROOT + "/run-t-1", lambda where, used: True) is True


# ------------------------------------------------------------- review 8198938959


@pytest.mark.parametrize("name, code", [("cpu.stat", "usage_missing"), ("cgroup.events", "exit_evidence_missing"), ("cgroup.procs", "exit_evidence_missing")])
@pytest.mark.parametrize("late", [True, False])
def test_a_child_that_goes_at_last_lifts_its_own_freeze_and_no_other(name, code, late):
    """The start fails and the child stays; then a last reading is not there. The file is put back and the child
    goes: that it was there is over - that the reading was missing is not."""
    sim = Sim()
    sim.lingers = late
    sim.fail.add("bind")
    ops, adapter, system, broke = spawn_fails(sim)
    path = ROOT + "/run-t-1"
    assert broke is not None and ops.frozen == ("child_left" if late else None)
    sim.fail.clear()
    kept = sim.files.pop(path + "/" + name)
    with pytest.raises(FileNotFoundError):
        adapter.read(path + "/" + name)
    assert ops.frozen == code
    sim.files[path + "/" + name] = kept
    if late:
        sim.lingers = False
        sim._gone(101)
    asked = []
    assert system.missing() != () and ops.retire(path, lambda where, used: asked.append(used) or True) == code
    assert asked == [] and "rmdir" not in sim.names() and ops._owing() == 0 and ops.frozen == code


def test_a_child_that_goes_at_last_with_nothing_else_amiss_lifts_the_freeze():
    sim = Sim()
    sim.lingers = True
    sim.fail.add("bind")
    ops, _adapter, system, _broke = spawn_fails(sim)
    assert ops.frozen == "child_left" and system.missing() != ()
    sim.fail.clear()
    sim.lingers = False
    sim._gone(101)
    assert system.missing() == () and ops.frozen is None and ops.retire(ROOT + "/run-t-1", lambda where, used: True) is True


@pytest.mark.parametrize("ends", ["late", "never", "at nought"])
def test_an_empty_group_whose_child_was_not_waited_for_is_not_taken_away_nor_another_made(ends):
    """The group says nobody is there and used 200 ms; the wait says the child has not ended. While a call goes on
    that is not nought used, and no last account: the group stays, its line is not written, nothing is started."""
    sim = Sim()
    ops, _adapter, system, group = started(sim)
    path = ROOT + "/run-t-1"
    sim.files[path + "/cpu.stat"] = "usage_usec 200000\n"
    if ends == "at nought":
        sim.procs[101]["used"] = 0
    group.kill()
    sim.unwaited = True
    asked = []
    assert group.gone() is True and group.waited_us() == "not_yet"
    for _ in range(2):
        assert ops.retire(path, lambda where, used: asked.append(used) or used == 200_000) == "child_not_settled"
    assert asked == [] and "rmdir" not in sim.names() and system.missing() != () and ops.frozen is None
    with pytest.raises(Exception):  # noqa: B017
        system.spawn(WORK, ("the order",))
    for name in ("run-t-2", "run-u-1"):
        with pytest.raises(Refused):
            ops.mkdir(ROOT + "/" + name)
    assert sim.names().count("fork") == 1 and sim.names().count("mkdir") == 1
    if ends == "never":
        return
    sim.unwaited = False
    assert group.waited_us() == (0 if ends == "at nought" else 200_000) and system.missing() == ()
    assert ops.retire(path, lambda where, used: asked.append(used) or used == 200_000) is True and asked == [200_000]
    assert system.spawn(WORK, ("the order",)) is not None and sim.names().count("fork") == 2


PADDED = [("cpu.stat", "usage_usec 200000\n", "cpu_us", "usage_missing"), ("cgroup.events", "populated 0\n", "gone", "exit_evidence_missing")]


@pytest.mark.parametrize("name, text, asks, code", PADDED)
@pytest.mark.parametrize("over", [0, 1, LIMIT])
def test_the_supervisor_takes_no_reading_longer_than_the_meter_does(name, text, asks, code, over):
    sim = Sim()
    ops, _adapter, _system, group = started(sim)
    path = ROOT + "/run-t-1"
    group.kill()
    kept = sim.files[path + "/" + name]
    sim.files[path + "/" + name] = text + "x" * (LIMIT + over - len(text))
    if not over:
        assert getattr(group, asks)() in (200_000, True) and ops.frozen is None
        return
    with pytest.raises(Exception) as blocked:
        assert getattr(group, asks)() is None
    assert blocked.type is not AssertionError and ops.frozen == code
    sim.files[path + "/" + name] = kept
    assert ops.retire(path, lambda where, used: True) == code and "rmdir" not in sim.names()


@pytest.mark.parametrize("procs", ["\n", " \n", " ", "x\n", "\n\n"])
def test_a_list_of_members_that_is_blank_and_not_empty_is_no_exit_for_the_supervisor(procs):
    sim = Sim()
    ops, _adapter, _system, group = started(sim)
    path = ROOT + "/run-t-1"
    group.kill()
    assert sim.files[path + "/cgroup.procs"] == "" and group.gone() is True and ops.frozen is None
    sim.files[path + "/cgroup.procs"] = procs
    with pytest.raises(Exception) as blocked:
        ops.read_file(path + "/cgroup.procs")
    assert blocked.type is not AssertionError and ops.frozen == "exit_evidence_conflict"
    sim.files[path + "/cgroup.procs"] = ""
    assert ops.retire(path, lambda where, used: True) == "exit_evidence_conflict" and "rmdir" not in sim.names()


# ------------------------------------------------------------- review 8200492309

AMISS = [("procs gone", {"cgroup.procs": None}, "exit_evidence_missing"), ("events gone", {"cgroup.events": None}, "exit_evidence_missing"),
         ("one there, said empty", {"cgroup.procs": "101\n", "cgroup.events": "populated 0\n"}, "exit_evidence_conflict"),
         ("none there, said not", {"cgroup.procs": "", "cgroup.events": "populated 1\n"}, "exit_evidence_conflict"),
         ("both there", {"cgroup.procs": "101\n", "cgroup.events": "populated 1\n"}, None)]


@pytest.mark.parametrize("what, files, code", AMISS, ids=[one[0] for one in AMISS])
def test_what_is_amiss_as_another_run_is_begun_is_found_for_good(what, files, code):
    """The group was seen empty and its child waited for; then its files are amiss as a run of another name asks
    for its group, and right again. Two that agree somebody is there are no gap: it may go yet, and then another run may begin."""
    sim = Sim()
    ops, adapter, _system, group = started(sim)
    path = ROOT + "/run-t-1"
    sim.files[path + "/cpu.stat"] = "usage_usec 200000\n"
    group.kill()
    assert group.gone() is True and group.waited_us() == 200_000
    for name, text in files.items():
        if text is None:
            del sim.files[path + "/" + name]
        else:
            sim.files[path + "/" + name] = text
    with pytest.raises(Exception):  # noqa: B017
        CgroupSystem(adapter, ROOT, "run-u", enabled=True).spawn(WORK, ("the order",))
    assert ops.frozen == code
    sim.files.update({path + "/cgroup.procs": "", path + "/cgroup.events": "populated 0\n"})
    asked = []
    if code is None:
        assert CgroupSystem(adapter, ROOT, "run-v", enabled=True).spawn(WORK, ("the order",)) is not None
        assert sim.names().count("mkdir") == sim.names().count("fork") == 2
        # (... but the group he was in stays, and its line is not asked for: until review 8217453495 it was taken away)
        assert ops.retire(path, lambda where, used: asked.append(used) or used == 200_000) == "changed_while_retired" and asked == []
        assert "rmdir" not in sim.names()
        return
    with pytest.raises(Exception):  # noqa: B017
        CgroupSystem(adapter, ROOT, "run-v", enabled=True).spawn(WORK, ("the order",))
    assert sim.names().count("mkdir") == sim.names().count("fork") == 1
    assert ops.retire(path, lambda where, used: asked.append(used) or True) == code and asked == [] and "rmdir" not in sim.names()


@pytest.mark.parametrize("name, code", [("cgroup.events", "exit_evidence_missing"), ("cgroup.procs", "exit_evidence_missing"), ("cpu.stat", "usage_missing"), (None, None)])
def test_a_group_is_not_taken_away_when_its_line_was_written_and_something_found_amiss_meanwhile(name, code):
    sim = Sim()
    ops, adapter, _system, group = started(sim)
    path = ROOT + "/run-t-1"
    sim.files[path + "/cpu.stat"] = "usage_usec 200000\n"
    group.kill()
    assert group.gone() is True and ops.affinity() is not None
    lines = []

    def written(where, used):
        lines.append((where, used))
        if name is not None:
            kept = sim.files.pop(path + "/" + name)
            with pytest.raises(FileNotFoundError):
                adapter.read(path + "/" + name)
            sim.files[path + "/" + name] = kept
        return used == 200_000

    said = ops.retire(path, written)
    assert lines == [(path, 200_000)] and ops.frozen == code
    assert said == (True if code is None else code) and sim.names().count("rmdir") == (1 if code is None else 0)
    if code is not None:
        assert path in ops._made and ops.retire(path, written) == code and len(lines) == 1


def test_a_group_taken_away_by_whoever_was_told_its_line_is_not_taken_away_twice():
    sim = Sim()
    ops, _adapter, _system, group = started(sim)
    path = ROOT + "/run-t-1"
    group.kill()
    assert group.gone() is True
    assert ops.retire(path, lambda where, used: ops.retire(path, lambda *_: True) is True) == "changed_while_retired"
    assert sim.names().count("rmdir") == 1


# ------------------------------------------------------------- found on the way to answering review 8200492309


def after(sim, path, act):
    """`act` runs right after the next reading of `path` was given."""
    real, done = sim.read, []

    def read(where, size=None):
        said = real(where, size)
        if where == path and not done:
            done.append(True)
            act()
        return said

    sim.read = read


@pytest.mark.parametrize("asks", ["affinity", "mkdir", "read events", "read procs"])
def test_a_worker_that_goes_between_the_two_readings_is_no_gap(asks):
    sim = Sim()
    ops, adapter, _system, group = started(sim)
    path = ROOT + "/run-t-1"
    first = "/cgroup.events" if asks == "read events" else "/cgroup.procs"
    after(sim, path + first, lambda: sim._gone(101))
    if asks == "affinity":
        assert ops.affinity() == (3,)
    elif asks == "mkdir":
        ops.mkdir(ROOT + "/run-u-1")
    else:
        assert adapter.read(path + first) != ""
    assert ops.frozen is None and group.gone() is True and group.waited_us() == 200_000 and ops.retire(path, lambda *_: True) is True


def test_what_a_worker_left_behind_may_go_between_the_two_readings_too():
    sim = Sim()
    ops, _adapter, system, group = started(sim)
    path = ROOT + "/run-t-1"
    sim._gone(101)
    sim.files.update({path + "/cgroup.procs": "555\n", path + "/cgroup.events": "populated 1\n"})
    assert group.gone() is False and group.waited_us() == 200_000 and ops.frozen is None
    after(sim, path + "/cgroup.events", lambda: sim.files.update({path + "/cgroup.procs": "", path + "/cgroup.events": "populated 0\n"}))
    system.missing()
    assert ops.frozen is None and system.missing() == () and ops.retire(path, lambda *_: True) is True


@pytest.mark.parametrize("child", ["not waited for", "waited for", "none"])
def test_said_empty_and_then_somebody_listed_is_a_conflict_whether_a_child_was_waited_for_or_not(child):
    sim = Sim()
    path = ROOT + "/run-t-1"
    if child == "none":
        sim.fail.add("fork")
        ops, _adapter, system, broke = spawn_fails(sim)
        sim.fail.clear()
        group = broke.group
    else:
        ops, _adapter, system, group = started(sim)
        group.kill()
        if child == "waited for":
            assert group.waited_us() == 200_000
    sim.files[path + "/cgroup.procs"] = "101\n"
    with pytest.raises(Exception):  # noqa: B017
        assert group.gone() is None
    sim.files[path + "/cgroup.procs"] = ""
    assert ops.frozen == "exit_evidence_conflict" and system.missing() != () and ops.retire(path, lambda *_: True) == "exit_evidence_conflict"


def test_nobody_listed_and_still_said_to_be_there_is_waited_for_while_a_child_may_be_going():
    """On its way out: the list is empty before the group is said to be. A conflict only once every child has ended."""
    sim = Sim()
    ops, _adapter, _system, group = started(sim)
    path = ROOT + "/run-t-1"
    sim.files[path + "/cgroup.procs"] = ""
    with pytest.raises(Refused):
        ops.mkdir(ROOT + "/run-u-1")
    assert group.gone() is False and ops.frozen is None
    sim._gone(101)
    sim.files[path + "/cgroup.events"] = "populated 1\n"
    with pytest.raises(Exception):  # noqa: B017
        assert group.gone() is None
    assert ops.frozen == "exit_evidence_conflict"


@pytest.mark.parametrize("events, code", [(None, "exit_evidence_missing"), ("populated 0\npopulated 1\n", "exit_evidence_conflict")])
def test_the_asking_that_finds_it_amiss_is_the_first_that_is_refused(events, code):
    sim = Sim()
    ops, _adapter, _system, _group = started(sim)
    path = ROOT + "/run-t-1/cgroup.events"
    if events is None:
        del sim.files[path]
    else:
        sim.files[path] = events
    with pytest.raises(Refused):
        ops.affinity()
    assert ops.frozen == code


@pytest.mark.parametrize("ended", [True, False])
def test_a_child_made_for_a_group_while_its_line_was_written_keeps_it(ended):
    sim = Sim()
    ops, _adapter, _system, group = started(sim)
    path = ROOT + "/run-t-1"
    sim.files[path + "/cpu.stat"] = "usage_usec 200000\n"
    group.kill()
    assert group.waited_us() == 200_000

    def written(where, used):
        ends = ops.pipes()
        worker = ops.fork((ends[0], ends[3]))
        ops.join(path, worker)
        ops.write_file(path + "/cgroup.kill", "1")
        sim.unwaited = not ended
        return True

    # (ended or not: until review 8216539558 one that had ended by then was let pass)
    assert ops.retire(path, written) == "changed_while_retired" == ops.frozen and "rmdir" not in sim.names()


@pytest.mark.parametrize("taken", [True, False])
def test_a_join_that_broke_off_is_told_by_the_group_s_own_list(taken):
    sim = Sim()
    real = sim.write_text

    def write_text(path, text):
        if path.endswith("/cgroup.procs"):
            if taken:
                real(path, text)
            raise OSError("close")
        real(path, text)

    sim.write_text = write_text
    ops, _adapter, _system, broke = spawn_fails(sim)
    assert ops.frozen == ("overlap_unknown" if taken else None)
    if taken:
        with pytest.raises(Refused):
            broke.group.waited_us()
    else:
        assert broke.group.waited_us() == 0


def test_a_worker_is_put_in_one_group_and_in_no_other_after_it():
    sim = Sim()
    ops = ops_on(sim)
    ops.mkdir(ROOT + "/run-t-1")
    ops.mkdir(ROOT + "/run-t-2")
    ends = ops.pipes()
    worker = ops.fork((ends[0], ends[3]))
    ops.join(ROOT + "/run-t-1", worker)
    with pytest.raises(Refused):
        ops.join(ROOT + "/run-t-2", worker)
    assert worker.child.path == ROOT + "/run-t-1" and sim.files[ROOT + "/run-t-2/cgroup.procs"] == ""


def test_a_line_that_was_broken_off_is_not_asked_for_again():
    sim = Sim()
    ops, _adapter, _system, group = started(sim)
    group.kill()
    assert group.waited_us() == 200_000

    def written(where, used):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        ops.retire(ROOT + "/run-t-1", written)
    assert ops.frozen == "retire_failed" and ops.retire(ROOT + "/run-t-1", lambda *_: True) == "retire_failed" and "rmdir" not in sim.names()


def test_the_same_system_goes_on_after_its_group_was_taken_away_and_another_s_of_that_name_is_read_as_it_is():
    """The directory is gone with its files: the system that made it asks after it still, and is told it is gone."""
    sim = Sim()
    ops, adapter, system, group = started(sim)
    path = ROOT + "/run-t-1"
    group.kill()
    assert group.gone() is True and group.waited_us() == 200_000 and ops.retire(path, lambda *_: True) is True
    assert path + "/cgroup.procs" not in sim.files and system.missing() == () and adapter.unconfirmed() == 0
    assert system.spawn(WORK, ("the order",)) is not None and sim.names().count("fork") == 2
    sim.mkdir(path)  # somebody else's
    sim.files.update({path + "/cgroup.procs": "9\n", path + "/cgroup.events": "populated 1\n"})
    assert ops.read_file(path + "/cgroup.procs") == "9\n"
    with pytest.raises(Refused):
        ops.affinity()


# ------------------------------------------------------------- review 8202024399


@pytest.mark.parametrize("lasts", [False, True])
@pytest.mark.parametrize("asks", ["gone", "unconfirmed", "missing"])
def test_said_empty_and_then_somebody_listed_is_kept_the_first_time_it_is_read(asks, lasts):
    """The worker was waited for. Said to be empty, then one listed: no exit gives that - put right at once or not."""
    sim = Sim()
    ops, adapter, system, group = started(sim)
    path = ROOT + "/run-t-1"
    sim.files[path + "/cpu.stat"] = "usage_usec 200000\n"
    group.kill()
    assert group.waited_us() == 200_000
    sim.files[path + "/cgroup.procs"] = "101\n"
    if not lasts:
        after(sim, path + "/cgroup.procs", lambda: sim.files.update({path + "/cgroup.procs": ""}))
    try:
        said = {"gone": group.gone, "unconfirmed": adapter.unconfirmed, "missing": system.missing}[asks]()
        assert said == {"gone": False, "unconfirmed": 1, "missing": ("process_groups", "one_core")}[asks]
    except Exception as failed:  # noqa: BLE001
        assert not isinstance(failed, AssertionError)
    assert ops.frozen == "exit_evidence_conflict"
    sim.files[path + "/cgroup.procs"] = ""
    with pytest.raises(Exception):  # noqa: B017
        CgroupSystem(adapter, ROOT, "run-u", enabled=True).spawn(WORK, ("the order",))
    assert ops.retire(path, lambda *_: True) == "exit_evidence_conflict" and sim.names().count("fork") == 1 and "rmdir" not in sim.names()


@pytest.mark.parametrize("how", ["not done", "still listed", "gone again", "gone again, its own file too", "gone again, nothing used yet"])
def test_a_join_that_broke_off_is_no_overlap_only_where_that_is_proven(how):
    """The write was taken, the worker used 200 ms in the group and ended before anybody looked: not listed is not
    `never there`. Only its own file saying another place, and a group that used nothing, is."""
    sim = Sim()
    real, path = sim.write_text, ROOT + "/run-t-1"

    def write_text(where, text):
        if not where.endswith("/cgroup.procs"):
            return real(where, text)
        if how != "not done":
            real(where, text)
            if how != "gone again, nothing used yet":
                sim.files[path + "/cpu.stat"] = "usage_usec 200000\n"
        if how.startswith("gone again"):
            sim._gone(101)
        if how == "gone again, its own file too":
            del sim.files["/proc/101/cgroup"]
        raise OSError("close")

    sim.write_text = write_text
    ops, adapter, _system, broke = spawn_fails(sim)
    booked = []
    if how == "not done":
        assert broke.group.waited_us() == 0 and ops.frozen is None
        assert ops.retire(path, lambda _path, used: booked.append(used) or True) is True and booked == [0]
        return
    with pytest.raises(Refused):
        broke.group.waited_us()
    assert ops.frozen == "overlap_unknown" and ops.retire(path, lambda *_: booked.append(1) or True) == "overlap_unknown" and booked == []
    with pytest.raises(Exception):  # noqa: B017
        CgroupSystem(adapter, ROOT, "run-u", enabled=True).spawn(WORK, ("the order",))
    assert sim.names().count("fork") == 1 and "rmdir" not in sim.names() and sim.procs[101]["exited"] is True


def done(sim):
    """Groups made, workers forked, what the last one's gate was told."""
    return sim.names().count("mkdir"), sim.names().count("fork"), sim.pipes[sim.gate_pipe]


@pytest.mark.parametrize("what", ["evidence", "a load", "an asking that breaks"])
@pytest.mark.parametrize("at", ["groups", "ready pipe", "cpu_ns", "bind", "order", "release", "never"])
def test_nothing_more_is_done_from_the_moment_something_is_found_amiss(at, what):
    """Found inside a call of the machine's, caught there, and the file put right. The call it was found in is done;
    nothing after it is: no group, no fork, no join, no bind, not one more byte of the gate - and who was forked
    is ended and waited for, with every descriptor closed once."""
    sim = Sim()
    ops = ops_on(sim)
    adapter = HostAdapter(ops, enabled=True)
    void = []
    assert adapter.hold(lambda: 1 // (0 if void == ["breaks"] else 1) and None if not void or void == ["breaks"] else void[0]) is True
    first = CgroupSystem(adapter, ROOT, "run-s", enabled=True).spawn(WORK, ("the order",))
    first.kill()
    assert first.gone() is True and first.waited_us() == 200_000
    before = done(sim)
    seen = []

    def amiss():
        seen.append(True)
        if what == "evidence":
            path = ROOT + "/run-s-1/cgroup.events"
            text = sim.files.pop(path)
            with pytest.raises(FileNotFoundError):
                ops.read_file(path)
            sim.files[path] = text
        else:
            void.append("refused_sealed" if what == "a load" else "breaks")

    name = {"groups": "groups", "ready pipe": "pipe", "cpu_ns": "cpu_ns", "bind": "bind", "order": "write", "release": "write"}.get(at)
    if name:
        real = getattr(sim, name)

        def call(*given, **more):
            if at == "release" and given[1] == (WORK + "\n").encode():
                sim.take = 1
            said = real(*given, **more)
            now = {"groups": lambda: sim.names().count("exists") == 0 and len(sim.dirs) == 1, "ready pipe": lambda: more.get("cloexec") is True,
                   "order": lambda: b'"order"' in given[1], "release": lambda: sim.take == 1}.get(at, lambda: True)
            if not seen and now():
                amiss()
            return said

        setattr(sim, name, call)
    system = CgroupSystem(adapter, ROOT, "run-t", enabled=True)
    if at == "never":
        assert system.spawn(WORK, ("the order",)) is not None and done(sim)[:2] == (2, 2)
        return
    with pytest.raises(Exception):  # noqa: B017
        system.spawn(WORK, ("the order",))
    assert seen == [True]
    made, forked, said = done(sim)
    assert (made - before[0], forked - before[1]) == {"groups": (0, 0), "ready pipe": (1, 0)}.get(at, (1, 1))
    assert said == (before[2] if forked == before[1] else b"t" if at == "release" else b"")
    assert ("bind" in sim.names()[len(sim.names()) - sim.names()[::-1].index("fork"):]) is (at in ("bind", "order", "release")) or forked == before[1]
    assert all(proc["exited"] for proc in sim.procs.values()) and ops._owing() == 0
    assert sorted(sim.closed) == sorted(fd for fd in sim.end_of), (sim.closed, sim.end_of)
    assert ops.holds() is False and ops.frozen == ("exit_evidence_missing" if what == "evidence" else None)
    again = done(sim)
    with pytest.raises(Exception):  # noqa: B017
        CgroupSystem(adapter, ROOT, "run-u", enabled=True).spawn(WORK, ("the order",))
    assert done(sim) == again


def test_what_the_operations_are_held_to_is_not_let_go_of_by_holding_them_to_something_else():
    sim = Sim()
    ops = ops_on(sim)
    first = []
    asking = lambda: first[0] if first else None
    assert ops.holds() is True and ops.hold(asking) is ops.hold(asking) is True and len(ops._voids) == 1
    assert ops.hold(lambda: None) is True and ops.holds() is True
    first.append("refused_sealed")
    assert ops.holds() is False
    with pytest.raises(Refused, match="not_held"):
        ops.mkdir(ROOT + "/run-t-1")
    for bad in (None, 5, "void"):
        with pytest.raises(Refused, match="not_an_asking"):
            ops.hold(bad)
    with pytest.raises(NotEnabled):
        ops_on(sim, enabled=False).hold(asking)
    assert ops_on(sim, enabled=False).holds() is False and "mkdir" not in sim.names()


# ------------------------------------------------------------- found on the way to answering review 8202024399


def nth(sim, path, number, act):
    """`act` runs right after the `number`-th reading of `path` from here on was given."""
    real, count = sim.read, [0]

    def read(where, size=None):
        said = real(where, size)
        if where == path:
            count[0] += 1
            if count[0] == number:
                act()
        return said

    sim.read = read


@pytest.mark.parametrize("asks", ["gone", "unconfirmed", "missing"])
def test_the_two_readings_of_one_asker_are_one_asking(asks):
    """Said to be empty; then somebody is there and both files agree on it, before the asker reads who is listed."""
    sim = Sim()
    ops, adapter, system, group = started(sim)
    path = ROOT + "/run-t-1"
    group.kill()
    assert group.waited_us() == 200_000
    there = {path + "/cgroup.procs": "101\n", path + "/cgroup.events": "populated 1\n"}
    nth(sim, path + "/cgroup.procs", 1, lambda: sim.files.update(there))
    try:
        assert {"gone": group.gone, "unconfirmed": adapter.unconfirmed, "missing": system.missing}[asks]() in (1, ("process_groups", "one_core"))
    except Exception as failed:  # noqa: BLE001
        assert not isinstance(failed, AssertionError)
    assert ops.frozen == "exit_evidence_conflict"
    sim.files.update({path + "/cgroup.procs": "", path + "/cgroup.events": "populated 0\n"})
    assert ops.retire(path, lambda *_: True) == "exit_evidence_conflict" and "rmdir" not in sim.names()


@pytest.mark.parametrize("what, frozen", [({"cgroup.events": "populated 1\n"}, "overlap_unknown"), ({}, None)])
def test_a_group_that_says_somebody_is_there_does_not_prove_that_nobody_ever_was(what, frozen):
    sim = Sim()

    def write_text(where, text):
        if where.endswith("/cgroup.procs"):
            sim.files.update({where.rpartition("/")[0] + "/" + name: said for name, said in what.items()})
            raise OSError("not taken")

    sim.write_text = write_text
    ops, _adapter, _system, _broke = spawn_fails(sim)
    assert ops.frozen == frozen


def test_time_used_in_a_group_nobody_is_known_to_have_been_in_is_not_booked():
    sim = Sim()
    sim.fail.add("fork")
    ops, _adapter, _system, _broke = spawn_fails(sim)
    path, booked = ROOT + "/run-t-1", []
    sim.files[path + "/cpu.stat"] = "usage_usec 7\n"
    assert ops.retire(path, lambda *_: booked.append(1) or True) == "overlap_unknown" and booked == [] and "rmdir" not in sim.names()


@pytest.mark.parametrize("stays", [True, False])
def test_somebody_who_came_while_the_line_was_written_keeps_the_group_gone_again_or_not(stays):
    sim = Sim()
    ops, _adapter, _system, group = started(sim)
    path = ROOT + "/run-t-1"
    group.kill()
    assert group.waited_us() == 200_000

    def written(_path, _used):
        sim.files.update({path + "/cgroup.procs": "555\n", path + "/cgroup.events": "populated 1\n"})
        if not stays:
            nth(sim, path + "/cgroup.procs", 1, lambda: sim.files.update({path + "/cgroup.procs": "", path + "/cgroup.events": "populated 0\n"}))
        return True

    assert ops.retire(path, written) == ops.frozen == "changed_while_retired" and "rmdir" not in sim.names()


@pytest.mark.parametrize("at", ["its own file", "the clock"])
def test_whatever_cuts_a_join_short_leaves_the_overlap_unknown(at):
    sim = Sim()
    real, armed = sim.write_text, []
    if at == "its own file":
        def write_text(where, text):
            real(where, text)
            if where.endswith("/cgroup.procs"):
                armed.append(True)
                raise OSError("close")

        sim.write_text = write_text
    else:
        sim.before = KeyboardInterrupt()

        def cpu_ns(_pid):
            raise KeyboardInterrupt

        sim.cpu_ns = cpu_ns
    read = sim.read

    def reading(where, size=None):
        if armed and where == "/proc/101/cgroup":
            armed.clear()
            raise KeyboardInterrupt
        return read(where, size)

    sim.read = reading
    ops, _adapter, system, _broke = spawn_fails(sim)
    assert ops.frozen == "overlap_unknown" and ops.holds() is False and system.missing() != ()


def test_a_group_seen_empty_before_its_worker_was_put_in_it_is_asked_again_after():
    sim = Sim()
    ops = ops_on(sim)
    ops.mkdir(ROOT + "/run-t-1")
    ops.mkdir(ROOT + "/run-t-2")
    ends = ops.pipes()
    worker = ops.fork((ends[0], ends[3]))
    ops.join(ROOT + "/run-t-1", worker)
    sim._gone(101)
    assert ops.reap(worker) == 200_000
    sim.files.update({ROOT + "/run-t-1/cgroup.procs": "555\n", ROOT + "/run-t-1/cgroup.events": "populated 1\n"})
    with pytest.raises(Refused, match="groups_left"):
        ops.mkdir(ROOT + "/run-t-3")


@pytest.mark.parametrize("number", [1, 2, 3])
def test_a_close_that_fails_as_a_worker_is_made_is_not_tried_again(number):
    sim = Sim()
    real, count = sim.close, [0]

    def close(fd):
        real(fd)  # (it asserts that nothing is closed twice)
        count[0] += 1
        if count[0] == number:
            raise OSError("said so after it was closed")

    sim.close = close
    ops, _adapter, _system, _broke = spawn_fails(sim)
    closes = [entry[1] for entry in sim.log if entry[0] == "close"]
    assert len(closes) == len(set(closes)) == len(sim.end_of) and sim.procs[101]["exited"] is True and ops._owing() == 0


# --------------------------------------------------------------- review 8203185368: a group seen gone, and somebody in it


def two_gone(sim):
    """Two calls of one system, each group's worker ended, waited for and accounted for; everything ready."""
    ops, adapter, system, first = started(sim)
    groups = [first]
    for number in (1, 2):
        if number == 2:
            groups.append(system.spawn(WORK, ("the order",)))
        sim.files[ROOT + f"/run-t-{number}/cpu.stat"] = "usage_usec 200000\n"
        groups[-1].kill()
        assert groups[-1].gone() is True and (groups[-1].cpu_us(), groups[-1].waited_us()) == (200_000, 200_000)
        assert system.missing() == ()
    return ops, adapter, system, groups


def occupied(sim, path, by="555\n"):
    sim.files.update({path + "/cgroup.procs": by, path + "/cgroup.events": f"populated {1 if by else 0}\n"})


def on(adapter, system, who):
    return system if who == "the same system" else CgroupSystem(adapter, ROOT, "run-u", enabled=True)


@pytest.mark.parametrize("asks", ["gone", "the events", "the list"])
@pytest.mark.parametrize("number", [1, 2])
@pytest.mark.parametrize("who", ["the same system", "another on the adapter"])
def test_a_group_seen_gone_and_read_with_somebody_in_it_starts_nothing_until_it_is_empty_again(who, number, asks):
    sim = Sim()
    ops, adapter, system, groups = two_gone(sim)
    path = ROOT + f"/run-t-{number}"
    occupied(sim, path)
    if asks == "gone":
        assert groups[number - 1].gone() is False
    else:
        ops.read_file(path + ("/cgroup.events" if asks == "the events" else "/cgroup.procs"))
    done = (sim.names().count("mkdir"), sim.names().count("fork"))
    for _ in range(2):
        next_one = on(adapter, system, who)
        assert next_one.missing() == ("one_core",)
        with pytest.raises(NotStarted, match="not_ready"):
            next_one.spawn(WORK, ("the order",))
        with pytest.raises(Refused, match="groups_left"):
            ops.mkdir(ROOT + "/run-v-1")
    assert (sim.names().count("mkdir"), sim.names().count("fork")) == done == (2, 2) and ops.frozen is None
    occupied(sim, path, "")
    next_one = on(adapter, system, who)
    assert next_one.missing() == () and next_one.spawn(WORK, ("the order",)) is not None and sim.names().count("fork") == 3


@pytest.mark.parametrize("at", ["mkdir", "pipe", "write_text", "bind", "write"])
def test_somebody_read_in_an_old_group_midway_through_a_start_ends_the_start(at):
    """Read by whoever asks, as the start goes on: no fork, no worker released after it."""
    sim = Sim()
    ops, _adapter, system, groups = two_gone(sim)
    real, told = getattr(sim, at), []

    def call(*given, **more):
        said = real(*given, **more)
        if not told and (at != "write_text" or given[0].endswith("cgroup.procs")):
            told.append((sim.names().count("fork"), ))
            occupied(sim, ROOT + "/run-t-1")
            assert groups[0].gone() is False
        return said

    setattr(sim, at, call)
    with pytest.raises(Exception, match="start_failed|not_forked|not_ready|groups_left"):
        system.spawn(WORK, ("the order",))
    assert told and sim.names().count("fork") == told[0][0] and all(proc["exited"] for proc in sim.procs.values())
    assert sum(1 for entry in sim.log if entry[0] == "write" and entry[2] == (WORK + "\n").encode()) == 2 and ops.frozen is None


def test_an_old_group_read_as_it_was_costs_no_asking_of_every_group_there_was():
    sim = Sim()
    ops, _adapter, system, _groups = two_gone(sim)
    asked, real = [], sim.read
    sim.read = lambda path, size=None: (asked.append(path) if size is None else None) or real(path, size)
    assert system.missing() == () and not any("/run-t-1/" in path for path in asked)
    assert ops._again == set()


def test_somebody_in_an_old_group_within_one_asking_still_freezes():
    sim = Sim()
    ops, _adapter, _system, groups = two_gone(sim)
    sim.files[ROOT + "/run-t-1/cgroup.procs"] = "555\n"  # said to be empty, and somebody listed
    with pytest.raises(Exception, match="exit_evidence_conflict"):
        groups[0].gone()
    occupied(sim, ROOT + "/run-t-1", "")
    assert ops.frozen == "exit_evidence_conflict"


# ------------------------------------------------------------------ review 8203185368: the worker of a call that failed


def supervised(sim, act=lambda: None):
    ops = ops_on(sim)
    adapter = HostAdapter(ops, enabled=True)
    system = CgroupSystem(adapter, ROOT, "run-t", enabled=True)
    return ops, adapter, GroupSupervisor(system, "task", "0" * 40, "run-t")


def failing_at(sim, monkeypatch, where):
    """cpu.stat of the group cannot be read once: midway through the call, or as the call is ended."""
    path, ending, told = ROOT + "/run-t-1/cpu.stat", [], []
    real, end = sim.read, GroupSupervisor._end

    def read(asked, size=None):
        if asked == path and not told and bool(ending) == (where == "the last reading"):
            told.append(where)
            raise FileNotFoundError(asked)
        return real(asked, size)

    def ended(self, *given, **more):
        ending.append(True)
        return end(self, *given, **more)

    sim.read = read
    monkeypatch.setattr(GroupSupervisor, "_end", ended)
    monkeypatch.setattr("training.host_adapter._Channel.poll", lambda self, _us: ("done", "returned", 1))
    return told


@pytest.mark.parametrize("waits", ["ended", "not yet", "breaks"])
@pytest.mark.parametrize("where", ["midway", "the last reading"])
def test_the_worker_of_a_call_that_failed_is_waited_for_before_the_failure_is_given_on(monkeypatch, where, waits):
    sim = Sim()
    sim.wait_once = True
    ops, adapter, supervisor = supervised(sim)
    told = failing_at(sim, monkeypatch, where)
    sim.unwaited = waits == "not yet"
    if waits == "breaks":
        def wait(pid):
            sim.log.append(("wait", pid))
            raise ChildProcessError(pid)

        sim.wait = wait
    if where == "the last reading":  # the worker ended by itself, as one that returned does
        poll = lambda self, _us: (sim._gone(101), ("done", "returned", 1))[1]
        monkeypatch.setattr("training.host_adapter._Channel.poll", poll)
    with pytest.raises(FileNotFoundError if where == "midway" else Unsupervisable) as failed:
        supervisor.call(WORK, ("the order", lambda: True), 10**9, 10**9)
    assert told == [where] and failed.value.least_cpu_us == 0 and ops.frozen == "usage_missing"
    assert ops._children[0].used == (200_000 if waits == "ended" else None)
    assert supervisor.records[-1]["ended"] == "unknown" and len(supervisor.records) == 1 and "rmdir" not in sim.names()
    tries = sim.names().count("wait")
    assert tries >= 1
    sim.unwaited = False
    if waits == "breaks":
        with pytest.raises(Refused, match="wait_unknown"):
            adapter.waited(ROOT + "/run-t-1")
    else:
        assert adapter.waited(ROOT + "/run-t-1") == adapter.waited(ROOT + "/run-t-1") == 200_000
    assert sim.names().count("wait") == tries + (waits == "not yet")  # had once, and not asked for again
    assert ops.retire(ROOT + "/run-t-1", lambda *_: True) == "usage_missing" and supervisor.missing() != ()


def test_the_worker_of_a_call_that_ended_well_is_waited_for_once(monkeypatch):
    sim = Sim()
    sim.wait_once = True
    _ops, _adapter, supervisor = supervised(sim)
    monkeypatch.setattr("training.host_adapter._Channel.poll", lambda self, _us: (sim._gone(101), ("done", "returned", 1))[1])
    sim_usage = ROOT + "/run-t-1/cpu.stat"
    real = sim._gone
    sim._gone = lambda pid: (real(pid), sim.files.update({sim_usage: "usage_usec 200000\n"}))[0]
    said = supervisor.call(WORK, ("the order", lambda: True), 10**9, 10**9)
    assert (said.ended, said.cpu_us, said.waited_us) == ("returned", 200_000, 200_000) and sim.waits == {101: 1}


def test_the_adapter_says_from_memory_whether_the_operations_do_nothing_more():
    sim = Sim()
    ops, adapter, _system, _group = started(sim)
    before = len(sim.log)
    assert adapter.frozen() is None
    ops._freeze("usage_missing")
    assert adapter.frozen() == "usage_missing" and len(sim.log) == before


@pytest.mark.parametrize("what", ["fork", "readable", "no_wait"])
@pytest.mark.parametrize("who", ["the same system", "another on the adapter"])
def test_somebody_read_in_a_group_whose_start_failed_before_a_worker_was_in_it_starts_nothing_either(what, who):
    sim = Sim()
    ops, adapter, supervisor = supervised(sim)
    ops.mkdir(ROOT + "/run-b-1")  # another's group, made before: a worker started in it asks for no new one
    sim.fail.add(what)
    with pytest.raises(StartFailed):
        supervisor.call(WORK, ("the order", lambda: True), 10**9, 10**9)
    sim.fail.clear()
    system = on(adapter, supervisor.system, who)
    assert supervisor.records[-1]["group_gone"] is True and system.missing() == ()
    occupied(sim, ROOT + "/run-t-1")
    ops.read_file(ROOT + "/run-t-1/cgroup.procs")
    forks = sim.names().count("fork")
    assert system.missing() == ("one_core",) and ops.frozen is None
    with pytest.raises(StartFailed, match="not_forked"):
        adapter.start(ROOT + "/run-b-1", WORK, ("the order",))
    assert sim.names().count("fork") == forks
    occupied(sim, ROOT + "/run-t-1", "")
    assert system.missing() == () and system.spawn(WORK, ("the order",)) is not None


# ------------------------------------------------------------- review 8204409884


def test_how_often_a_group_seen_gone_had_somebody_in_it_is_counted_by_every_reading_and_never_taken_back():
    sim = Sim()
    ops, adapter, system, groups = two_gone(sim)
    path = ROOT + "/run-t-1"
    assert ops.turned == adapter.turned() == 0
    for _ in (1, 2):
        occupied(sim, path)
        for _ in range(3):  # each reading of him, so that one who counts from any moment on is told
            before = ops.turned
            assert groups[0].gone() is False and ops.turned == adapter.turned() > before
        occupied(sim, path, "")
        before = ops.turned
        assert groups[0].gone() is True and system.missing() == () and ops.turned == before and ops.frozen is None
    asked = len(sim.log)
    assert adapter.turned() >= 6 and len(sim.log) == asked  # from memory


@pytest.mark.parametrize("first", ["cgroup.procs", "cgroup.events"])
def test_somebody_shown_by_one_file_and_by_nothing_read_after_it_was_there(first):
    """The other file, read at once after, has nobody, and so has every reading since: the group is empty, nothing is
    frozen - and it is counted all the same, once."""
    sim = Sim()
    ops, adapter, system, groups = two_gone(sim)
    path, real = f"{ROOT}/run-t-1/{first}", sim.read

    def read(where, size=None):
        if where != path:
            return real(where, size)
        sim.read = real
        return "555\n" if first == "cgroup.procs" else "populated 1\nfrozen 0\n"

    sim.read = read
    ops.read_file(path)
    assert ops.turned == adapter.turned() == 1 and ops.frozen is None
    assert groups[0].gone() is True and system.missing() == () and ops.turned == 1


@pytest.mark.parametrize("again", [False, True], ids=["still there", "empty again at once"])
def test_a_worker_let_go_before_has_no_further_yes_once_an_earlier_group_had_somebody_in_it(again):
    """The channel of a running worker: a yes stands; then the first group is read with somebody in it. No yes more
    is counted or written, also when the group is empty again. A call started after that has its own."""
    sim = Sim()
    ops, _adapter, system, groups = two_gone(sim)
    running = system.spawn(WORK, ("the order",))
    still = running._channel.end._still
    assert still() is True and ops.holds() is True
    occupied(sim, ROOT + "/run-t-1")
    ops.read_file(ROOT + "/run-t-1/cgroup.events")
    if again:
        occupied(sim, ROOT + "/run-t-1", "")
        assert groups[0].gone() is True
    assert still() is False and ops.holds() is True and ops.frozen is None  # nothing is frozen: this call's yes is gone
    end = running._channel.end
    end._open, end._asked = True, 1
    wrote = sim.names().count("write")
    end.answer(True)
    assert (end.permits, end.broken) == (0, "not_held") and sim.names().count("write") == wrote
    running.kill()
    occupied(sim, ROOT + "/run-t-1", "")
    assert groups[0].gone() is running.gone() is True and running.waited_us() == 200_000 and system.missing() == ()
    later = system.spawn(WORK, ("the order",))
    assert later._channel.end._still() is True and still() is False


def test_operations_that_keep_no_count_are_held_to_what_they_do_say():
    from types import SimpleNamespace

    adapter = HostAdapter(ops_on(Sim()), enabled=True)
    adapter._ops = SimpleNamespace()
    assert adapter.turned() == "unsaid" and adapter._still("unsaid") is None
    adapter._ops = SimpleNamespace(holds=lambda: True)
    assert adapter._still("unsaid")() is True
    adapter._ops = SimpleNamespace(holds=lambda: 1)
    assert adapter._still("unsaid")() is False
