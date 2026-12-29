"""CASH-09C: the thirteen operations of `host_adapter.OPS` that are not readings. NOT RELEASED, and off by default.

Issue #1, plan 8196768765 (3). With `linux_reads.LinuxReads` for the six that are, this is the whole of what a
`HostAdapter` asks. Everything that would touch the machine is a call of `calls`, handed in; the tests hand in
made-up ones and no real ones are made here, by the project or by a test. Without `enabled=True` every operation
fails with `NotEnabled` and `calls` is not touched. `SystemCalls` is what the calls would be on a real machine,
each a line; it has never been made or run, on any machine.

What each operation does with the calls, for one worker:

    pipes()            two pipes; the supervisor's two ends told not to wait
    fork(keep)         a gate and a ready pipe, then the fork. The child closes every descriptor but its two ends,
                       the gate and the ready pipe, leaves the network for one of its own with nothing in it, and
                       becomes `worker_gate` by path with an empty environment - which reads the gate and nothing
                       else. The ready pipe closes by itself as the child becomes the gate: the parent waits for
                       that once, within a limit, before it says there is a worker. A child that could not get so far
                       says a byte on it instead and ends; it is ended and waited for here, and there is no worker.
    join(path, w)      the worker's number written to `cgroup.procs` of a group this object made - no other; then
                       what the worker has used so far is read from its own processor clock
    confine(w)         the worker bound to the one core this process is on
    state(w)           read back from the worker's own files in /proc: its group, its cores, whether anything but
                       the loopback is in its network, whether its environment is empty. What cannot be read is
                       not said to be fine.
    release(w, step)   the one entry's name said through the gate, and the gate closed. No other step is said.
    discard(w)         the gate closed with nothing said, that one process ended, and waited for: it ran nothing
    reap(w)            of a worker that has exited and been waited for: its time less what it had used when it
                       was put in its group - the part that is the group's too; None before
    read_fd/write_fd   what can be read or written just now: b"" or 0 when nothing can, None when the other side
                       has closed; a short write is said as short
    close_fd(fd)       closed
    affinity()         the reading - refused while a group this object did not make stands under the root, or it is frozen
    mkdir(path)        a group under the root, of this run's naming - refused while the root holds any group this
                       object did not make, or one of its own that is not known to be gone
    write_file         `1` to `cgroup.kill` of a group this object made - nothing else is written anywhere

`retire(path, written)` takes a group's directory away, and only when all of this holds: this object made it; its
two files say it has no member; its usage can still be read and has not gone back; and `written(path, usage)` -
the caller's, from its ledger - says the call's line stands with that usage. Anything else and the group stays,
and the object is frozen: it makes no more groups. A new object - the same run again or another name - finds the
group there and makes none either.
"""

import os
import sys

from .cgroup_system import _NAME
from .linux_reads import Blocked, Meter, NotEnabled, _members, _usage, placed
from .worker_gate import WORK

OPS = ("write_file", "mkdir", "pipes", "fork", "join", "confine", "state", "close_fd", "release", "discard", "read_fd", "write_fd", "reap")
PIECE = 1 << 16
READY_US = 2_000_000
# What a worker becomes is fixed here and not by whoever makes the operations (review 8197950186): the gate is the
# file beside this module, with these bytes, and the interpreter is the one this process runs on.
GATE_PATH = os.path.join(os.path.dirname(os.path.realpath(__file__)), "worker_gate.py")
GATE_SHA256 = "a6629221cbbb71f49fe326e8f8f407096ca4b51f0900450021165f6362d154a7"
PYTHON_PATH = os.path.realpath(sys.executable)
TRIES = 64


class Refused(Exception):
    """An operation this object does not do, or not now. Carries a fixed code only."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


class Worker:
    def __init__(self, pid, gate):
        self.pid, self.gate, self.used, self.released = pid, gate, None, False
        self.joined, self.before_us = False, None  # whether it was put in a group, and what it had used by then


class SystemCalls:  # pragma: no cover - never made, never run: what the calls would be
    def pipe(self, cloexec=False):
        import os

        ends = os.pipe()
        for end in ends:
            os.set_inheritable(end, not cloexec)
        return ends

    def no_wait(self, fd):
        import os

        os.set_blocking(fd, False)

    def read(self, fd, size):
        import os

        return os.read(fd, size)

    def write(self, fd, data):
        import os

        return os.write(fd, data)

    def close(self, fd):
        import os

        os.close(fd)

    def readable(self, fd, timeout_us):
        import select

        return bool(select.select([fd], [], [], timeout_us / 1_000_000)[0])

    def fork(self):
        import os

        return os.fork()

    def close_all_but(self, keep):
        import os

        for fd in sorted(int(name) for name in os.listdir("/proc/self/fd")):
            if fd not in keep:
                try:
                    os.close(fd)
                except OSError:
                    pass

    def own_network(self):
        import os

        os.unshare(os.CLONE_NEWNET)

    def become(self, argv):
        import os

        os.execve(argv[0], argv, {})

    def end(self, code):
        import os

        os._exit(code)

    def write_text(self, path, text):
        import os

        fd = os.open(path, os.O_WRONLY)
        try:
            os.write(fd, text.encode("ascii"))
        finally:
            os.close(fd)

    def mkdir(self, path):
        import os

        os.mkdir(path)

    def rmdir(self, path):
        import os

        os.rmdir(path)

    def groups(self, path):
        import os

        return tuple(sorted(entry.name for entry in os.scandir(path) if entry.is_dir(follow_symlinks=False)))

    def bind(self, pid, cores):
        import os

        os.sched_setaffinity(pid, cores)

    def cpu_ns(self, pid):
        import time

        return time.clock_gettime_ns((~pid << 3) | 2)  # the process's own processor clock (never run: see the module)

    def kill(self, pid):
        import os
        import signal

        os.kill(pid, signal.SIGKILL)

    def wait(self, pid):
        import os

        found, _status, used = os.wait4(pid, os.WNOHANG)
        return None if found == 0 else int((used.ru_utime + used.ru_stime) * 1_000_000)


class LinuxOps:
    def __init__(self, calls, reads, root, mount, python, gate, enabled=False):
        """`reads` is a `LinuxReads` (the six readings); `root` the project's group, `mount` where the unified
        hierarchy is mounted, `python` and `gate` the two paths a worker becomes."""
        said = all(type(text) is str and text.startswith("/") for text in (root, mount, python, gate))
        self._enabled = enabled is True and calls is not None and reads is not None and said and (root == mount or root.startswith(mount.rstrip("/") + "/"))
        self._calls, self._reads, self._root, self._mount, self._python, self._gate = calls, reads, root, mount, python, gate
        self._made, self._gone, self._meters, self.frozen = [], set(), {}, None
        self._retired, self._owed, self._surveyed = set(), [], None  # groups taken away; children not known gone; the survey
        self._results = {}  # pid -> what the one wait that can be had of it gave
        for name in ("exists", "environ", "network", "clock_us"):
            setattr(self, name, self._reading(name))

    def _checked(self, fresh=False):
        """The survey of this object's root and what the worker would become: ready, by the same mount, the
        interpreter this process's own and there, the gate the file beside this module with the bytes fixed here
        - or nothing is made, forked or released. Taken anew before every group is made and every fork
        (review 8197950186): what was ready once may be frozen now. A reading in between goes by the last."""
        if fresh or self._surveyed is None:
            try:
                survey = self._reads.survey(self._root)
                mount = getattr(self._reads, "_mount", None)
                self._surveyed = survey.ready is True and mount is not None and mount[0] == self._mount \
                    and self._python == PYTHON_PATH and self._gate == GATE_PATH and self._reads.exists(self._python) is True \
                    and self._reads.exists(self._gate) is True and self._reads.digest(self._gate) == GATE_SHA256
                self._mount_root = mount[1] if self._surveyed else None
            except Exception:  # noqa: BLE001
                self._surveyed = False
        if self._surveyed is not True:
            raise Refused("not_surveyed")

    def _waited(self, pid):
        """What the wait for a child gave: a whole number, none below nought - kept, for it can be had once. None
        while it has not ended, and for anything else a wait may say or do: that is no ending (review 8197950186)."""
        if pid not in self._results:
            try:
                used = self._calls.wait(pid)
            except Exception:  # noqa: BLE001
                return None
            if type(used) is not int or used < 0:
                return None
            self._results[pid] = used
        return self._results[pid]

    def _owe(self, pid):
        """A child there is, and it is not known to be gone: it is this object's to answer for. Nothing is ready,
        made or taken away until it has been waited for - however it came to be left."""
        if pid not in self._owed:
            self._owed.append(pid)
        self.frozen = self.frozen or "child_left"

    def _owing(self):
        """How many children this object forked are not known to be gone. Each is waited for again when asked."""
        self._owed = [pid for pid in self._owed if self._waited(pid) is None]
        if not self._owed and self.frozen == "child_left":
            self.frozen = None
        return len(self._owed)

    def read_file(self, path):
        """The reading - and, of a group this object made, held to what was read of it before: a usage that is not
        one whole line, or less than one read earlier, and an exit said twice or not whole, are `Blocked` for
        whoever asks, the supervisor too (review 8197417560)."""
        self._on()
        text = self._reads.read_file(path)
        folder, _, name = path.rpartition("/") if type(path) is str else ("", "", "")
        if folder in self._made:
            try:
                if name == "cpu.stat":
                    self._meter(folder).noted(text)
                elif name == "cgroup.events":
                    _members("" if "populated 0" in text.split("\n") else "1\n", text)  # said once and whole, whatever it says
            except Blocked as blocked:
                # Whoever found it, it was found (review 8197950186): the file put right afterwards does not unsay it.
                self.frozen = self.frozen or blocked.code
                raise
        return text

    def affinity(self):
        """This process's cores - unless a group stands under the root that this object did not make, or this
        object is frozen: then the machine is not one trial's alone, and nothing is ready. Asked before a trial is
        registered, so none is. (A group of this object's own is the adapter's and the system's to ask after: the
        one being started has its worker in it when this is asked.)"""
        calls = self._on()
        self._checked()
        there = calls.groups(self._root)
        if self._owing() or self.frozen is not None or type(there) is not tuple or any(self._root + "/" + one not in self._made for one in there):
            raise Refused("groups_left")
        return self._reads.affinity()

    def _reading(self, name):
        def read(*args):
            self._on()
            return getattr(self._reads, name)(*args)

        return read

    def _on(self):
        if self._enabled is not True:
            raise NotEnabled("off")
        return self._calls

    # ------------------------------------------------------------- the group's directory

    def _still(self, path):
        """Whether a group of this object's is not known to be gone. Asked of its two files; once gone, not again."""
        if path in self._gone:
            return False
        try:
            if self._meter(path).gone() is True:
                self._gone.add(path)
                return False
        except Exception:  # noqa: BLE001, S110 - not known to be gone is still there
            pass
        return True

    def _meter(self, path):
        if path not in self._meters:
            self._meters[path] = _Noting(_Through(self._reads), path)
        return self._meters[path]

    def mkdir(self, path):
        calls = self._on()
        folder, _, name = path.rpartition("/") if type(path) is str else ("", "", "")
        if folder != self._root or not _NAME.fullmatch(name) or path in self._made or path in self._retired:
            raise Refused("not_our_group")
        self._checked(fresh=True)
        if self._owing() or self.frozen is not None:
            raise Refused("frozen")
        there = calls.groups(self._root)
        if type(there) is not tuple or any(self._root + "/" + one not in self._made for one in there):
            raise Refused("groups_left")  # one this object did not make - an earlier run's, under whatever name
        if any(self._still(one) for one in self._made if one.rpartition("/")[2] in there):
            raise Refused("groups_left")
        calls.mkdir(path)
        self._made.append(path)

    def write_file(self, path, text):
        calls = self._on()
        folder, _, name = path.rpartition("/") if type(path) is str else ("", "", "")
        if name != "cgroup.kill" or folder not in self._made or text != "1":
            raise Refused("not_our_group")  # nothing is written but the kill of a group of this object's own
        calls.write_text(path, "1")

    def retire(self, path, written):
        """See the module. True when the directory was taken away; else the reason, and the object is frozen."""
        calls = self._on()
        if path not in self._made:
            raise Refused("not_our_group")  # never this object's, or taken away already: not its to take away
        self._owing()
        if self.frozen is not None:
            return self.frozen  # frozen is frozen: what could not be read before is not tried again into a yes
        try:
            meter = self._meter(path)
            if meter.gone() is not True:
                raise Blocked("members_present")
            used = meter.usage_us()
            if written(path, used) is not True:
                raise Blocked("line_not_written")
            if meter.gone() is not True or meter.usage_us() != used:
                raise Blocked("changed_while_retired")
            calls.rmdir(path)
        except Blocked as blocked:
            self.frozen = blocked.code
            return blocked.code
        except Exception:  # noqa: BLE001
            self.frozen = "retire_failed"
            return self.frozen
        self._made.remove(path)  # no longer this object's: a directory of the same name is another group
        self._retired.add(path)
        self._gone.discard(path)
        del self._meters[path]
        return True

    # ------------------------------------------------------------- the two ways

    def pipes(self):
        calls = self._on()
        opened = []
        try:
            for _ in range(2):
                opened.extend(calls.pipe())
            down_read, down_write, up_read, up_write = opened
            calls.no_wait(down_write)
            calls.no_wait(up_read)
            return (down_read, down_write, up_read, up_write)
        except BaseException:
            for end in opened:  # what was opened before it broke off is closed: nothing is left behind
                self._close(end)
            raise

    def _close(self, fd):
        try:
            self._calls.close(fd)
        except Exception:  # noqa: BLE001, S110
            pass

    def close_fd(self, fd):
        self._on().close(fd)

    def read_fd(self, fd):
        calls = self._on()
        try:
            data = calls.read(fd, PIECE)
        except BlockingIOError:
            return b""
        return data if data else None  # nothing read with nothing to wait for: the other side has closed

    def write_fd(self, fd, data):
        calls = self._on()
        try:
            return calls.write(fd, data)
        except BlockingIOError:
            return 0

    # ------------------------------------------------------------- the worker

    def _child(self, keep, gate, ready, run_id):
        """The child's side of the fork. Whatever happens it does not come back: it becomes the gate or it ends."""
        calls = self._calls
        try:
            calls.close_all_but((*keep, gate, ready))
            calls.own_network()
            calls.become((self._python, "-I", self._gate, str(keep[0]), str(keep[1]), str(gate), run_id))
        except BaseException:  # noqa: BLE001, S110 - said below, on the ready pipe
            pass
        try:
            calls.write(ready, b"!")  # still here: it did not become the gate
        finally:
            calls.end(127)

    def fork(self, keep):
        calls = self._on()
        if type(keep) is not tuple or len(keep) != 2 or self._owing() or self.frozen is not None or not self._made:
            return None
        try:
            self._checked(fresh=True)
        except Refused:
            return None
        gate_read = gate_write = ready_read = ready_write = pid = None
        try:
            gate_read, gate_write = calls.pipe()
            ready_read, ready_write = calls.pipe(cloexec=True)
            pid = calls.fork()
            if pid == 0:
                self._child(keep, gate_read, ready_write, self._made[-1].rpartition("/")[2].rpartition("-")[0])
                return None  # (a made-up child comes back; a real one has ended)
            calls.close(gate_read)
            gate_read = None
            calls.close(ready_write)
            ready_write = None
            # Waited for within the limit, once; then read: closed with nothing said, and it is the gate now.
            if calls.readable(ready_read, READY_US) is not True or calls.read(ready_read, 1) != b"":
                raise Refused("not_ready")
            calls.close(ready_read)
            return Worker(pid, gate_write)
        except BaseException:  # noqa: BLE001 - no worker: what was opened is closed, and a child that is there is ended
            for end in (gate_read, gate_write, ready_read, ready_write):
                if end is not None:
                    self._close(end)
            if pid and not self._end(pid):
                self._owe(pid)
            return None

    def _end(self, pid):
        """End one process and wait for it. True when it is known gone."""
        try:
            self._calls.kill(pid)
        except Exception:  # noqa: BLE001, S110 - gone already, perhaps: the wait says
            pass
        return any(self._waited(pid) is not None for _ in range(TRIES))

    def join(self, path, worker):
        calls = self._on()
        if path not in self._made or type(worker) is not Worker or worker.released:
            raise Refused("not_our_group")
        calls.write_text(path + "/cgroup.procs", str(worker.pid))
        worker.joined = True
        # What it had used by now is not the group's. Read from the process's own clock, in nanoseconds - `stat`
        # counts in ticks and loses what does not fill one (review 8197950186) - and after the join, so that it is
        # never less than what went before it; rounded up, so that what is taken off is never too much.
        try:
            used_ns = calls.cpu_ns(worker.pid)
            if type(used_ns) is int and used_ns >= 0:
                worker.before_us = -(-used_ns // 1000)
        except Exception:  # noqa: BLE001, S110 - not read: what is the group's of its time is then not known
            pass

    def confine(self, worker):
        calls = self._on()
        cores = self._reads.affinity()
        if type(cores) is not tuple or len(cores) != 1 or type(worker) is not Worker or worker.released:
            raise Refused("not_one_core")
        calls.bind(worker.pid, cores)

    def state(self, worker):
        """What the worker's own files say. A thing that cannot be read is said as it must not be: no group, no
        cores, a network, an environment."""
        self._on()
        proc, found = f"/proc/{worker.pid}", {"group": None, "cores": None, "network": True, "environ": ("?",)}
        try:
            mine = [line[3:] for line in self._reads.read_file(proc + "/cgroup").split("\n") if line.startswith("0::")]
            if len(mine) == 1 and mine[0].startswith("/") and self._surveyed is True:
                found["group"] = placed(self._mount_root, self._mount, mine[0])
        except Exception:  # noqa: BLE001, S110
            pass
        try:
            listed = [line.partition(":")[2].strip() for line in self._reads.read_file(proc + "/status").split("\n") if line.startswith("Cpus_allowed_list:")]
            if len(listed) == 1 and listed[0].isdigit():
                found["cores"] = (int(listed[0]),)
            elif len(listed) == 1:
                found["cores"] = tuple(listed[0].split(","))  # more than one, or a range: not one core
        except Exception:  # noqa: BLE001, S110
            pass
        try:
            lines = self._reads.read_file(proc + "/net/dev").split("\n")[2:]
            names = [line.partition(":")[0].strip() for line in lines if ":" in line]
            found["network"] = names != ["lo"]
        except Exception:  # noqa: BLE001, S110
            pass
        try:
            found["environ"] = () if self._reads.is_empty(proc + "/environ") is True else ("?",)  # only whether there is any: none is taken
        except Exception:  # noqa: BLE001, S110
            pass
        return found

    def release(self, worker, step):
        calls = self._on()
        if step != WORK or type(worker) is not Worker or worker.released or worker.gate is None:
            raise Refused("not_the_entry")
        worker.released, gate, said = True, worker.gate, (WORK + "\n").encode()
        worker.gate = None
        try:
            while said:
                wrote = calls.write(gate, said)
                if type(wrote) is not int or wrote < 1:
                    raise Refused("gate_not_said")
                said = said[wrote:]
        finally:
            self._close(gate)  # closed, said or not: a gate half said is no entry's name, and the worker ends

    def discard(self, worker):
        self._on()
        if type(worker) is not Worker or worker.released:
            raise Refused("released")  # one that may be running is the group's to kill, not this
        if worker.gate is not None:
            self._close(worker.gate)
            worker.gate = None
        if not self._end(worker.pid):
            self._owe(worker.pid)  # as with one that never said it was ready: answered for until it is waited for
            raise Refused("not_gone")

    def reap(self, worker):
        """What of a waited-for worker's time is its group's too - and so counted twice by a trial that counts both.
        The wait gives its whole life (once: it is kept); what it had used when it was put in the group is taken
        off, and a worker that was never put in one has nothing of any group's. Where what it had used by then was
        not read, how much is the group's is not known: `Refused`, and this object is frozen (review 8197417560)."""
        self._on()
        if worker.used is None:
            used = self._waited(worker.pid)  # the one wait, whoever made it: a start that failed has it too
            if used is None:
                return None
            worker.used = used
        if not worker.joined:
            return 0
        if worker.before_us is None or worker.before_us > worker.used:
            # Not read - or more by then than in its whole life: the two do not agree, and nothing is taken off.
            self.frozen = self.frozen or "overlap_unknown"
            raise Refused("overlap_unknown")
        return worker.used - worker.before_us


class _Noting(Meter):
    """A meter that also takes a reading somebody else made of the same file: one history for all who read it."""

    def noted(self, text):
        if self._last == "broken":
            raise Blocked("usage_went_back")
        used = _usage(text)
        if used is None:
            raise Blocked("usage_missing")
        if self._last is not None and used < self._last:
            self._last = "broken"
            raise Blocked("usage_went_back")
        self._last = used
        return used


class _Through:
    """A `LinuxReads` as the readings a `Meter` asks for."""

    def __init__(self, reads):
        self._reads = reads

    def read(self, path):
        return self._reads.read_file(path)
