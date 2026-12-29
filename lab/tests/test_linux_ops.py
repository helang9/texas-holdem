"""CASH-09C: the remaining operations, on made-up calls only. No process is started and nothing of this machine is
touched: `Sim` below is the whole machine, `SystemCalls` is never made, and `worker_gate.main` is never called."""

import pytest

from training import worker_gate
from training.cgroup_system import CgroupSystem, NotStarted
from training.host_adapter import OPS, HostAdapter, StartFailed
from training.linux_ops import READY_US, LinuxOps, Refused
from training.linux_reads import DEDICATED, LinuxReads, NotEnabled
from training.worker_gate import WORK

MOUNT = "/sys/fs/cgroup"
ROOT = MOUNT + "/user.slice/" + DEDICATED
PYTHON, GATE = "/copy/venv/bin/python", "/copy/lab/training/worker_gate.py"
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
        self.files[ROOT + "/cgroup.kill"] = self.files[ROOT + "/cgroup.events"] = ""
        self.files[ROOT + "/cpu.stat"] = "usage_usec 0\n"

    def _op(self, name, *args):
        self.log.append((name, *args))
        if name in self.fail:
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
        return proc["used"] if proc["exited"] and not self.unwaited else None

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
    assert sim.log[said[0] + 1] == ("close", gate) and sim.end_of[gate][0] == sim.gate_pipe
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
    assert sim.pipes[sim.gate_pipe] == (WORK + "\n").encode()  # gone on with, piece by piece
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
    assert ops.reap(worker) == 200_000 and ops.reap(worker) == 200_000
    assert sim.names().count("wait") == 3


def test_what_a_trial_is_charged_with_such_a_worker():
    """A parent's own 100 ms, its children's 300 of which 200 are this worker's - waited for - and the group's 500:
    700. The 200 and the 500 come through these operations; the sum is the trial guard's (CASH-07C)."""
    sim = Sim()
    _ops, adapter, _system, group = started(sim)
    path = ROOT + "/run-t-1"
    sim.files[path + "/cpu.stat"] = "usage_usec 500000\nuser_usec 1\n"
    assert group.waited_us() == 0  # still running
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
    ops.frozen = None  # (made up: the same object, to go on with the case)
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
    ([(WORK + "\n").encode(), b""], 7, 1),
    ([WORK.encode()[:9], WORK.encode()[9:] + b"\n"], 7, 1),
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
