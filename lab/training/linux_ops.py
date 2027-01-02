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
                       A fork that fails is not known to have made nobody, whatever it fails with, unless the calls
                       say so by `NotMade`; else this object is frozen. `SystemCalls` never says it.
    join(path, w)      the worker's number written to `cgroup.procs` of a group this object made - no other; then
                       what the worker has used so far is read from its own processor clock
    confine(w)         the worker bound to the one core this process is on
    state(w)           read back from the worker's own files in /proc: its group, its cores, whether anything but
                       the loopback is in its network, whether its environment is empty. What cannot be read is
                       not said to be fine.
    release(w, step)   the one entry's name said through the gate, then the byte that lets the worker go (`worker_gate.GO`),
                       and the gate closed. No other step is said. Broken off, the worker is ended, and a gate that may
                       hold that byte stays open until he is known gone. Until it is said a gate closed by this process's
                       end lets nobody in (CASH-11C)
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

`hold(void)` holds all of it to one asking more - what this process loaded, handed on by an entry - and `holds()`
says whether anything may still be done. A group, a fork, a join, a bind and every piece of a release - the last of
them lets the worker go, and nothing is asked between that and the closing of the gate - ask it last;
the wire's end asks it before a yes is counted and before every piece of an order or a yes (review 8202024399).

`within(term)` holds a start to the one moment its call may begin anything until: the same actions look at the clock for
it right before they are done, after everything else they read, and what is asked from memory comes after that look.

`retire(path, written)` takes a group's directory away, and only when all of this holds: this object made it; its
two files say it has no member; its usage can still be read and has not gone back; and `written(path, usage)` -
the caller's, from its ledger - says the call's line stands with that usage. Anything else and the group stays,
and the object is frozen: it makes no more groups. A new object - the same run again or another name - finds the
group there and makes none either.
"""

import os
import sys

from .cgroup_system import _NAME
from .linux_reads import (
    LIMIT,
    Blocked,
    Meter,
    NotEnabled,
    _members,
    _usage,
    field,
    placed,
)
from .worker_gate import GO, WORK

OPS = ("write_file", "mkdir", "pipes", "fork", "join", "confine", "state", "close_fd", "release", "discard", "read_fd", "write_fd", "reap")
PIECE = 1 << 16
READY_US = 2_000_000
# What a worker becomes is fixed here and not by whoever makes the operations (review 8197950186): the gate is the
# file beside this module, with these bytes, and the interpreter is the one this process runs on.
GATE_PATH = os.path.join(os.path.dirname(os.path.realpath(__file__)), "worker_gate.py")
GATE_SHA256 = "3fa2ae0ae3cb72928e3956f731cbc5f523bfea79317df8560cd5b0ee93a67393"
PYTHON_PATH = os.path.realpath(sys.executable)
TRIES = 64
SPOILT = b"\0"  # after whatever is in a gate: `worker_gate.gate` serves nothing on it


class Refused(Exception):
    """An operation this object does not do, or not now. Carries a fixed code only."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


class NotMade(Exception):
    """What the calls' `fork` raises where it knows that there is no child: at the refusal itself, before anything is
    made, and nowhere else. The one no to a fork that is taken for one (review 8219816628): an error of the system's,
    whatever its number and its text, may come from before the child or from after it."""


class _Child:
    """One fork. What its one wait gave is kept here and nowhere by its number: a number is given again once its
    child has been waited for, and the next child of that number is another (review 8198421806)."""

    def __init__(self, pid, path):
        self.pid, self.used, self.bad = pid, None, False  # `bad`: its wait broke or gave no time - what it used is lost
        self.path, self.joined, self.before_us = path, False, None  # the group it was made for, whether it was put
        # there, and what it had used by then
        self.gate = None  # its gate, where it was refused and that may hold the leave: open until the child is known gone


class Worker:
    def __init__(self, child, gate):
        self.child, self.pid, self.gate, self.released = child, child.pid, gate, False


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
        self._made, self._gone, self._meters, self._why = [], set(), {}, None
        self._retired, self._owed, self._surveyed = set(), [], None  # groups taken away; children not known gone; the survey
        self._counted = {}  # by group, who its children were and what each used there, as `shared` first answered for them
        self._unknown = set()  # groups a child may have been made for that nobody has the number of
        self._children = []  # every fork this object made
        self._emptied, self._again = set(), set()  # groups read as empty since a worker was last put in them; of those, with somebody in now
        self._came_back = set()  # of those, the ones somebody was read in all the same, though nobody is by now
        self._turned = 0  # how many times somebody was read in a group seen gone
        self._asked = {}  # group -> what was last read of it from outside, where that was `said to be empty`
        self._voids = []  # what this object is held to beside itself: see `hold`
        self._terms = ()  # what the calls being started are held to, the last of them last: see `within`
        for name in ("exists", "environ", "network", "clock_us"):
            setattr(self, name, self._reading(name))

    @property
    def frozen(self):
        """Why nothing more is made or taken away, or None. What could not be read or made out is for good; a child
        not known gone is so until it is - and its going lifts that alone, never the other (review 8198938959)."""
        return self._why or ("child_left" if self._owed else None)

    @property
    def turned(self):
        """How many readings showed somebody in a group that had been seen gone (review 8204409884). It only rises: a
        group that is empty again is one that may be started beside, and not one that never had anybody in it. Whoever
        took this number before something was begun, and finds another, began it beside a group it is not known of
        who used the machine from there."""
        return self._turned

    def hold(self, void):
        """Hold every action from here on to `void()` as well: None while what it speaks for stands, else a word - the
        record of what this process loaded, handed on by an entry (review 8202024399). It is asked last of all before
        each action, from memory, and once handed in it is not let go of: a second is held beside the first."""
        self._on()
        if not callable(void):
            raise Refused("not_an_asking")
        if not any(void is one for one in self._voids):
            self._voids.append(void)
        return True

    def holds(self):
        """Whether anything may still be done: this object is not frozen and all it is held to stands. Asked right
        before each group made, fork, join, bind and piece of a release - and, by the wire's end, before a yes is
        counted and before each piece of an order or a yes is written. Ending, closing, waiting, reading and
        taking a booked group away are not held to it."""
        if self._enabled is not True or self.frozen is not None:
            return False
        try:
            return all(void() is None for void in self._voids)
        except Exception:  # noqa: BLE001
            return False

    def within(self, term):
        """What a start is held to while it lasts (`group_supervisor.Term`: a moment on this clock, and what is asked from
        memory after it). None takes the last one back: a start that another was made inside of is held to its own again."""
        self._terms = self._terms[:-1] if term is None else (*self._terms, term)

    def _held(self):
        term = self._terms[-1] if self._terms else None
        in_time = term is None or term.begins(self.clock_us)  # the one reading here, and so the first
        if not self.holds():
            raise Refused("frozen" if self.frozen is not None else "not_held")
        if self._again:
            raise Refused("groups_left")
        if not in_time:
            raise Refused("not_in_time" if term.late else "not_held")

    def _noted(self, path, there):
        """What an asking of a group came to, whoever asked: somebody is there, or nobody. A group is seen gone once
        and not asked again - that stands until somebody is read in it all the same (review 8203185368): then it is
        not gone, and nothing is ready, made or released until its two files say again that it is. Not frozen: two
        files that agree are no gap (review 8200492309)."""
        if there:
            if path in self._gone or path in self._emptied or path in self._again:
                self._again.add(path)
                self._came_back.add(path)
                self._turned += 1  # each reading of him: whoever counts from here on was shown him too
            self._gone.discard(path)
            self._emptied.discard(path)
        else:
            self._again.discard(path)
            self._emptied.add(path)  # (a group whose own worker is put in it later is taken out again as that is done)
        return there

    def _back(self):
        """How many groups seen gone have somebody in them again. Only those are asked, each time."""
        return sum(1 for path in tuple(self._again) if self._still(path))

    def _freeze(self, code):
        self._why = self._why or code

    def _settled(self, child):
        """None when a child has ended and what of its time is its group's is made out; else why not. Not ended, or
        not waited for yet, is `child_not_settled` and may be asked again; the rest freezes."""
        used = self._waited(child)
        if child.bad:
            return "wait_unknown"
        if used is None:
            return "child_not_settled"
        if child.joined and (child.before_us is None or child.before_us > used):
            self._freeze("overlap_unknown")
            return "overlap_unknown"
        return None

    def _unsettled(self):
        """How many children were put in a group that is empty now and have not been waited for: the group says
        nobody is there, and what the child used is not known yet - nothing is ready or made beside that."""
        return sum(1 for child in self._children if child.joined and child.used is None and not self._still(child.path)
                   and self._settled(child) is not None)

    def _beside(self, path, name):
        try:
            text = self._reads.read_file(path + "/" + name)
        except Exception:  # noqa: BLE001
            raise Blocked("exit_evidence_missing") from None
        if type(text) is not str or len(text) > LIMIT:
            raise Blocked("exit_evidence_missing")
        return text

    @staticmethod
    def _observed(seen, name, text):
        """What one reading of one of a group's two files says - whether somebody is there - held to what was read
        of them before in the same asking, `seen`, in the order it was read (review 8202024399). A member goes and
        none comes back: once the group was said to be empty, or listed nobody, nobody is listed any more, and once
        said to be empty it is not said to be anything else. That is `exit_evidence_conflict` the first time it is
        read, whatever the next reading says. (Said not to be empty when nobody was listed is no such thing: the
        list is short first.) An asking may be of two readings from outside - the system and the adapter read what is
        said and then who is listed: `read_file` takes the second for the same asking as the first. From one asking to
        the next nothing is held: two files that agree somebody is there are no gap, whatever an earlier asking found
        (review 8200492309)."""
        if name == "cgroup.events":
            said = field(text, "populated", 1)
            if said is None or said is False:
                raise Blocked("exit_evidence_missing" if said is None else "exit_evidence_conflict")
            there, before = said == 1, name in seen
        else:
            there, before = _members(text, "populated 1\n" if text else "populated 0\n"), bool(seen)
        if there and before:
            raise Blocked("exit_evidence_conflict")
        if not there:
            seen.add(name)
        return there

    def _member(self, path, name, text, seen=()):
        return self._noted(path, self._agreed(path, name, text, seen))

    def _read_in(self, path, seen, name, text):
        """`_observed`, and noted if it shows somebody in a group seen gone: by the one reading, whatever the other file
        says and whatever is read next. Somebody who is gone again by then was there (review 8204409884)."""
        try:
            there = self._observed(seen, name, text)
        except Blocked as blocked:
            if blocked.code == "exit_evidence_conflict":  # somebody there, after nobody was
                self._noted(path, True)
            raise
        if there:
            self._noted(path, True)
        return there

    def _agreed(self, path, name, text, seen):
        """Whether a group of this object's has a member, from its two files: `text` is what `name` said just now,
        and the other is read after it. They are never read at one instant, and a member may go between them: that
        is no gap. Where the two disagree both are read again, until one of these:

            somebody listed         there is a member yet
            nobody, and said so     it is gone
            nobody listed, and still said not to be empty: on its way out while a child of the group is not waited
                                    for, or something it left behind goes; past TRIES, `exit_evidence_conflict`

        Every reading is held to those before it (`_observed`), and to what `seen` says was read for this same asking
        before `text` was. A file missing, or not whole, is `Blocked` as ever."""
        seen = set(seen)
        there = self._read_in(path, seen, name, text)
        other = "cgroup.procs" if name == "cgroup.events" else "cgroup.events"
        if self._read_in(path, seen, other, self._beside(path, other)) == there:
            return there
        for _ in range(TRIES):
            said = self._read_in(path, seen, "cgroup.events", self._beside(path, "cgroup.events"))
            if self._read_in(path, seen, "cgroup.procs", self._beside(path, "cgroup.procs")):
                return True
            if not said:
                return False
            if any(child.path == path and self._waited(child) is None for child in self._children):
                return True  # not known to be gone: asked again whenever it matters
        raise Blocked("exit_evidence_conflict")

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

    def _waited(self, child):
        """What the one wait for a child gave: a whole number, none below nought - kept with the child, for it can
        be had once. None while the wait says it has not ended. A wait that breaks, or gives anything else, is the
        one wait gone with nothing to show for it: the child is `bad`, never known gone, and this object frozen
        for good - what it used cannot be made out any more (review 8198421806)."""
        if child.used is None and not child.bad:
            try:
                used = self._calls.wait(child.pid)
            except Exception:  # noqa: BLE001
                used = False
            if used is None:
                return None
            if type(used) is not int or used < 0:
                child.bad = True
                self._freeze("wait_unknown")
                return None
            child.used = used
        if child.used is not None:  # whoever asked: nobody is behind its gate any more
            self._shut_gate(child)
        return child.used

    def _shut_gate(self, child):
        """Close the gate kept with a child, if there is one - once."""
        gate, child.gate = child.gate, None
        if gate is not None:
            self._close(gate)

    def _owe(self, child):
        """A child there is, and it is not known to be gone: it is this object's to answer for. Nothing is ready,
        made or taken away until it has been waited for - however it came to be left."""
        if child not in self._owed:
            self._owed.append(child)

    def _owing(self):
        """How many children this object forked are not known to be gone. Each is waited for again when asked."""
        self._owed = [child for child in self._owed if self._waited(child) is None]
        return len(self._owed)

    def read_file(self, path):
        """The reading - and, of a group this object made, held to what was read of it before: a usage that is not
        one whole line, or less than one read earlier, and an exit said twice or not whole, are `Blocked` for
        whoever asks, the supervisor too (review 8197417560)."""
        self._on()
        folder, _, name = path.rpartition("/") if type(path) is str else ("", "", "")
        if folder in self._retired and name in ("cgroup.procs", "cgroup.events") and self._reads.exists(folder) is False:
            # Taken away by this object, seen empty, and nothing there since: whoever still asks after it - the system
            # and the adapter that made it - is told it is gone. A directory of that name there now is read as it is.
            return "" if name == "cgroup.procs" else "populated 0\n"
        ours = folder in self._made and name in ("cpu.stat", "cgroup.events", "cgroup.procs")
        missing = "usage_missing" if name == "cpu.stat" else "exit_evidence_missing"
        try:
            text = self._reads.read_file(path)
        except Exception:
            if ours:
                # Not there, or not to be read, is found too (review 8198421806): as a bad field is.
                self._freeze(missing)
            raise
        if ours and (type(text) is not str or len(text) > LIMIT):
            self._freeze(missing)  # no text, or longer than a reading is taken whole: as the meter has it
            raise Blocked(missing)
        if folder in self._made:
            try:
                if name == "cpu.stat":
                    self._meter(folder).noted(text)
                else:
                    # The adapter reads the two and makes of them what it will - no start, and says no more (review
                    # 8200492309): they are held together here, whichever is asked for.
                    # Said to be empty, and then read who is listed: one asking still, whatever the two say by then.
                    asked = self._asked.pop(folder, ())
                    self._member(folder, name, text, asked if name == "cgroup.procs" else ())
                    if name == "cgroup.events" and field(text, "populated", 1) == 0:
                        self._asked[folder] = (name,)
            except Blocked as blocked:
                # Whoever found it, it was found (review 8197950186): the file put right afterwards does not unsay it.
                self._freeze(blocked.code)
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
        left = self._owing() or self._unsettled() or self._back() or type(there) is not tuple or any(self._root + "/" + one not in self._made for one in there)
        cores = self._reads.affinity()
        if left or self.frozen is not None:  # frozen last: what was asked just now may have found something amiss
            raise Refused("groups_left")
        return cores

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
            self._meters[path] = _Noting(_Through(self._reads), path, self._freeze, self._member)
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
        self._back()
        if any(self._still(one) for one in self._made if one.rpartition("/")[2] in there):
            raise Refused("groups_left")
        if any(self._settled(child) is not None for child in self._children):
            raise Refused("child_not_settled")  # one before is not known to have ended, or what it used is not
        self._held()  # by what was asked just now: last, before what cannot be undone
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
            for child in self._children:  # empty is not ended: each child made for it, waited for and made out
                if child.path == path and (why := self._settled(child)) is not None:
                    return why  # not frozen for not having ended yet; the group stays, and may be asked for again
            used, before = meter.usage_us(), [child for child in self._children if child.path == path and child.joined]
            if used and not before:
                raise Blocked("overlap_unknown")  # somebody used time there, and no child is known to have been in it
            # The children the line was made of are the group's still, one for one, and are when it was read (review
            # 8216539558): one more changes what is shared - or used nothing, and is one more all the same.
            counted = self._counted.get(path, self._children_of(path))
            if self._children_of(path) != counted or path in self._came_back:
                # (or somebody was read in it since it was seen empty, whoever read him, and is gone again: what he used
                # there is in no line - review 8217453495)
                raise Blocked("changed_while_retired")
            if written(path, used) is not True:
                raise Blocked("line_not_written")
            if path not in self._made:
                return "changed_while_retired"  # taken away already, by whoever was told: not a second time
            # Seen empty just above, by this same call: somebody listed now is one who came after - but for a child
            # put there meanwhile, who may have.
            put = [child for child in self._children if child.path == path and child.joined]
            try:
                there = self._member(path, "cgroup.procs", self._beside(path, "cgroup.procs"), ("cgroup.events", "cgroup.procs") if put == before else ())
            except Blocked as blocked:
                raise Blocked("changed_while_retired" if blocked.code == "exit_evidence_conflict" else blocked.code) from None
            if there or meter.usage_us() != used:
                raise Blocked("changed_while_retired")
            self._owing()
            if self.frozen is not None:
                # Whoever was told the line may have asked something itself, and found something amiss (review
                # 8200492309): the line stands as it was written, and so does the group.
                return self.frozen
            if any(child.path == path and self._settled(child) is not None for child in self._children) or self._children_of(path) != counted \
                    or path in self._came_back:
                raise Blocked("changed_while_retired")  # one made for it meanwhile: the line does not have what it used
            calls.rmdir(path)
        except Blocked as blocked:
            self._freeze(blocked.code)
            return blocked.code
        except BaseException as failed:
            self._freeze("retire_failed")  # however it broke off: whether the line was written is not known
            if not isinstance(failed, Exception):
                raise
            return self.frozen
        self._made.remove(path)  # no longer this object's: a directory of the same name is another group
        self._retired.add(path)
        for seen in (self._gone, self._emptied, self._again):
            seen.discard(path)
        del self._meters[path]
        self._counted.pop(path, None)
        self._came_back.discard(path)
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
        if any(self._settled(child) is not None for child in self._children):
            return None  # one before is not known to have ended, or what it used is not
        if self._back():
            return None
        try:
            self._checked(fresh=True)
        except Refused:
            return None
        if self.frozen is not None:
            return None
        gate_read = gate_write = ready_read = ready_write = pid = child = None
        asked = False  # a child asked for, and what came of it not noted yet
        try:
            gate_read, gate_write = calls.pipe()
            ready_read, ready_write = calls.pipe(cloexec=True)
            self._held()  # after the last thing asked of the machine, and before there is a child
            asked = True
            pid = calls.fork()
            if type(pid) is not int or pid < 0:
                raise Refused("child_unknown")
            if pid:
                child = _Child(pid, self._made[-1])
                self._children.append(child)
            asked = False
            if pid == 0:
                self._child(keep, gate_read, ready_write, self._made[-1].rpartition("/")[2].rpartition("-")[0])
                return None  # (a made-up child comes back; a real one has ended)
            end, gate_read = gate_read, None  # each is closed once: one whose close fails is not tried again
            calls.close(end)
            end, ready_write = ready_write, None
            calls.close(end)
            # Waited for within the limit, once; then read: closed with nothing said, and it is the gate now.
            if calls.readable(ready_read, READY_US) is not True or calls.read(ready_read, 1) != b"":
                raise Refused("not_ready")
            end, ready_read = ready_read, None
            calls.close(end)
            return Worker(child, gate_write)
        except BaseException as failed:  # noqa: BLE001 - no worker: what was opened is closed, and a child that is there is ended
            if asked and child is None and type(failed) is not NotMade:
                # Broken off in any other way than by that word - an error of the system's too (reviews 8219135004,
                # 8219816628) - there may be a child whose number nobody has: to be ended by nobody, and never waited
                # for (CASH-10B).
                self._unknown.add(self._made[-1])
                self._freeze("child_unknown")
            if child is not None:
                self._owe(child)  # before anything else: whatever cuts this short too, it is answered for until it is waited for
            for end in (gate_read, gate_write, ready_read, ready_write):
                if end is not None:
                    self._close(end)
            if child is not None:
                self._end(child)
            return None

    def _end(self, child):
        """End one child and wait for it. True when it is known gone. Until then it is owed for - from before it is
        tried: an ending that is cut short leaves a child that may be there, and nothing more is made beside it."""
        self._owe(child)
        try:
            self._calls.kill(child.pid)
        except Exception:  # noqa: BLE001, S110 - gone already, perhaps: the wait says
            pass
        gone = any(self._waited(child) is not None for _ in range(TRIES))
        if gone:
            self._owed.remove(child)
        return gone

    def join(self, path, worker):
        calls = self._on()
        if path not in self._made or type(worker) is not Worker or worker.released or worker.child.joined:
            raise Refused("not_our_group")
        self._held()
        child, made_for = worker.child, worker.child.path
        child.joined, child.path = True, path  # before it is tried: a write that breaks off may have been taken
        for seen in (self._gone, self._emptied, self._again):
            seen.discard(path)  # empty until now, perhaps, and seen so: not any more
        self._asked.pop(path, None)
        try:
            calls.write_text(path + "/cgroup.procs", str(worker.pid))
        except BaseException:
            never = False
            try:
                never = self._never_in(path, worker)
            finally:  # whatever cuts the looking short: not proven is not known
                if never:
                    child.joined, child.path = False, made_for
                else:
                    self._freeze("overlap_unknown")  # it was there, or may have been: what of its time is the group's is not known
            raise
        # What it had used by now is not the group's. Read from the process's own clock, in nanoseconds - `stat`
        # counts in ticks and loses what does not fill one (review 8197950186) - and after the join, so that it is
        # never less than what went before it; rounded up, so that what is taken off is never too much.
        try:
            used_ns = calls.cpu_ns(worker.pid)
        except BaseException as failed:
            used_ns = None
            if not isinstance(failed, Exception):
                self._freeze("overlap_unknown")
                raise
        if type(used_ns) is not int or used_ns < 0:
            # Not read: what of its time is the group's cannot be made out later. It is in the group and has used
            # something there already, so this object is frozen now - and it is not released (review 8198421806).
            self._freeze("overlap_unknown")
            raise Refused("overlap_unknown")
        worker.child.before_us = -(-used_ns // 1000)

    def _never_in(self, path, worker):
        """Whether a worker is known not to have been put in the group after all. That the group does not list it is
        not enough: it may have been put there and be gone again (review 8202024399). Its own file says another
        place, read first; then the group is empty by both its files, and has used nothing at all. Anything unread is no proof."""
        try:
            mine = [line[3:] for line in self._reads.read_file(f"/proc/{worker.pid}/cgroup").split("\n") if line.startswith("0::")]
            return len(mine) == 1 and mine[0].startswith("/") and self._surveyed is True and placed(self._mount_root, self._mount, mine[0]) != path \
                and self._meter(path).gone() is True and self._meter(path).usage_us() == 0
        except Exception:  # noqa: BLE001
            return False

    def confine(self, worker):
        calls = self._on()
        cores = self._reads.affinity()
        if type(cores) is not tuple or len(cores) != 1 or type(worker) is not Worker or worker.released:
            raise Refused("not_one_core")
        self._held()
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
        worker.released, gate = True, worker.gate
        worker.gate, whole = None, False
        try:
            for said in ((WORK + "\n").encode(), GO):
                while said:
                    self._held()  # before every piece: what was not said yet is not said once anything is amiss
                    whole = said == GO  # from the asking on, until it is known not to be there: a write that breaks off may have been taken
                    wrote = calls.write(gate, said)
                    if type(wrote) is not int or not 1 <= wrote <= len(said):  # more than was given: how much is there nobody knows
                        raise Refused("gate_not_said")
                    said = said[wrote:]
        except BaseException:
            # The name lets nobody in, and a gate that holds no more is closed. One that may hold `GO` is the child's from here on, and is
            # closed by us only once one byte more is known to be after it, or the child known gone (review 8272800166).
            worker.child.gate = gate
            self._owe(worker.child)
            try:
                if whole:
                    wrote = calls.write(gate, SPOILT)
                    whole = type(wrote) is not int or wrote != 1
            except Exception:  # noqa: BLE001, S110 - the worker is ended all the same
                pass
            finally:
                try:
                    self._end(worker.child)
                finally:
                    if not whole:  # what is said in it is no leave, and the worker ends by its closing
                        self._shut_gate(worker.child)
            raise
        self._close(gate)  # he is let go since `GO` was taken: by this he only learns that nothing more is said

    def discard(self, worker):
        self._on()
        if type(worker) is not Worker or worker.released:
            raise Refused("released")  # one that may be running is the group's to kill, not this
        self._owe(worker.child)  # as with one that never said it was ready: answered for until it is waited for
        if worker.gate is not None:
            gate, worker.gate = worker.gate, None
            self._close(gate)
        if not self._end(worker.child):
            raise Refused("not_gone")

    def reap(self, worker):
        """What of a waited-for worker's time is its group's too - and so counted twice by a trial that counts both.
        The wait gives its whole life (once: it is kept); what it had used when it was put in the group is taken
        off, and a worker that was never put in one has nothing of any group's. Where what it had used by then was
        not read, how much is the group's is not known: `Refused`, and this object is frozen (review 8197417560)."""
        self._on()
        child = worker.child
        why = self._settled(child)  # the one wait, whoever made it: a start that failed has it too
        if why == "child_not_settled":
            return None
        if why is not None:
            raise Refused(why)  # ended, and what it used is lost, or does not agree: not the same as not ended yet
        return child.used - child.before_us if child.joined else 0

    def shared(self, path):
        """How much of a group's time is in this process's children's count too: `reap`, over every child made for the
        group or put in it, whoever asked for it and whether or not it became a worker (CASH-10B). None while one of
        them is not known to have ended. `Refused` for a group that is not this object's, where what one of them used
        there cannot be made out, and where the group used something and no child is known to have been in it."""
        self._on()
        if path not in self._made:
            raise Refused("not_our_group")
        if path in self._unknown:
            raise Refused("child_unknown")
        made = [child for child in self._children if child.path == path]
        for child in made:
            why = self._settled(child)
            if why == "child_not_settled":
                return None
            if why is not None:
                raise Refused(why)
        put = [child for child in made if child.joined]
        if not put and self._meter(path)._last != 0:  # as last read, by whoever read it: no file is read here
            raise Refused("overlap_unknown")
        total = sum(child.used - child.before_us for child in put)
        self._counted.setdefault(path, self._children_of(path))
        return total

    def _children_of(self, path):
        """Who was put in the group, and what each used there. (One made for it that never was in it is none of these.)"""
        return tuple((child, child.used, child.before_us) for child in self._children if child.path == path and child.joined)


class _Noting(Meter):
    """A meter that also takes a reading somebody else made of the same file: one history for all who read it. What
    it finds amiss is told to `found`, whoever asked and whatever they make of it (review 8200492309): a last
    reading missing, or two that disagree, was found - the files put right afterwards do not unsay it."""

    def __init__(self, reads, path, found, member):
        super().__init__(reads, path)
        self._found, self._member = found, member

    def usage_us(self):
        return self._telling(super().usage_us)

    def gone(self):
        return self._telling(lambda: not self._member(self._path, "cgroup.procs", self._text("cgroup.procs", "exit_evidence_missing")))

    def _telling(self, asked):
        try:
            return asked()
        except Blocked as blocked:
            self._found(blocked.code)
            raise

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
