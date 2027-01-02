"""CASH-08C: a host for `CgroupSystem` made of operations that are handed in. NOT RELEASED, and off by default.

Issue #1, plan 8183214286 (3). This module calls nothing of the operating system: no fork, no pipe, no file. Every
such thing is an operation of `ops`, handed in; the tests hand in made-up ones, and no real ones are written here or
anywhere. Made without `enabled=True` it does nothing at all: every call fails with `NotEnabled`, `ops` is not
touched, and a `CgroupSystem` on it lacks everything.

What it does with the operations is the order of a start, and that is the point of it:

    pipes()                       the two byte ways, before there is a worker
    fork(keep)                    a worker that runs nothing yet, holding its two ends and no others
    join(path, worker)            into the call's own group - first of all
    read_file(path/cgroup.procs)  ... and it is there, and nothing else is
    confine(worker)               one core, no network, an empty environment
    state(worker)                 ... and that is so: its group, its cores, its network, its environment's names
    close_fd x 2                  this process lets go of the worker's two ends
    release(worker, step)         only now does it run - the named entry, reading its order from its end

Anything amiss on the way is a start that failed (`StartFailed`, a fixed code): the worker is never released, this
process's ends are closed, and the failure goes up to `CgroupSystem.spawn`, which kills the group, and to the
supervisor, which asks whether it is gone and writes the call's line. A worker that was forked and never released
may not be in the group at all - the join is one of the things that can fail - so the group's kill cannot be relied
on for it: `discard(worker)` ends that one worker, which has run nothing, and it is asked for on every such
failure. A group a worker was put in is kept by the adapter until it is seen empty (`unconfirmed()`): while one
has a member, cannot be read, or says two things, `affinity()` fails and `start` makes nothing - for every system
on this adapter, not only the one whose group it is. A discard that fails is `worker_left`, and the adapter keeps the worker: until it has been waited for
(`left()`), `affinity()` fails - so a `CgroupSystem` on this adapter lacks its one core and no supervisor on it is
ready - and `start` makes nothing. Nothing here tells the supervisor that a group is gone.

The four ends of a start are this process's until it closes them, and each is closed once: the worker's two
before the release; the writing end when the supervisor's count is written (the half close - reading goes on);
the reading end when the channel is done or lost, or when the call's group is killed; and all that are still
held when a start breaks off. One that fails to close is not tried again and does not keep the others open.

The channel it hands back is `wire_handover.SupervisorEnd` on the two ends, bounded by `ops.clock_us` (CASH-07A):
`read_fd` and `write_fd` say what can be done just now, a short write is gone on with, a half-closed end is read
on. Where the operations can say whether anything may still be done (`holds()`), the end asks them before a yes is
counted and before every piece of an order or a yes is written. A channel that is done, lost or closed says nothing about the group: only the group's own files do
(`cgroup.events`, `cgroup.procs`), read by `CgroupSystem` as before.

`waited(path)` is what the members of the group at `path` that this process waited for had used - `ops.reap(worker)`
gives a worker's processor time once it has exited and been waited for, None before, and that is `NOT_YET` here and
not nought: a worker that is still to be waited for is no worker that used nothing (review 8204409884). That
much of the group's time is in this process's children's count too, and the trial's guard takes it out once: a
parent's own 100 ms, children's 300 of which 200 are such a worker's, and a group's 500 are 700.

What a real `ops` would still have to be, none of it here: the operations themselves, on a machine checked for
them; removal of a group's directory once its line is written; limits measured rather than taken from constants.
"""

from .group_supervisor import NOT_YET
from .wire_handover import LIMIT, TRIES, SupervisorEnd

OPS = ("read_file", "write_file", "exists", "mkdir", "affinity", "environ", "network", "clock_us", "pipes", "fork", "join", "confine",
       "state", "close_fd", "release", "discard", "read_fd", "write_fd", "reap")


class NotEnabled(Exception):
    """The adapter is off: nothing was asked of the operations."""


class StartFailed(Exception):
    """A start that did not get as far as running the step. Carries a fixed code only."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


class _Channel:
    def __init__(self, end, over):
        self.end, self._over = end, over

    def poll(self, timeout_us):
        event = self.end.poll(timeout_us)
        if type(event) is tuple and event and event[0] in ("done", "lost"):
            self._over()  # nothing more is read or written: this process lets go of what it still holds of the two ways
        return event

    def answer(self, yes):
        self.end.answer(yes is True)


class HostAdapter:
    def __init__(self, ops, enabled=False, limit=LIMIT, tries=TRIES):
        self._ops, self._enabled, self._limit, self._tries = ops, enabled is True and all(callable(getattr(ops, name, None)) for name in OPS), limit, tries
        self._workers = {}  # path -> [worker, its time once waited for or None]
        self._ends = {}  # path -> the ends of its two ways this process still holds: each is closed once, and no more
        self._left = []  # workers never released whose ending failed: in no group, and not known to be gone
        self._open = []  # groups a worker of this adapter's was put in that have not yet been seen empty
        self.channels = []
        self._terms = ()  # what the calls being started are held to, the last of them last (`within`)

    def _on(self):
        if self._enabled is not True:
            raise NotEnabled("off")
        return self._ops

    def read(self, path):
        return self._on().read_file(path)

    def write(self, path, text):
        ops = self._on()
        folder, _, name = path.rpartition("/") if type(path) is str else ("", "", "")
        try:
            return ops.write_file(path, text)
        finally:
            if name == "cgroup.kill":  # the call is over, however: what is still held of its two ways is let go
                self._shut_all(folder)

    def _shut(self, path, end, strict=False):
        """Close one end this process holds - once: an end already closed, or tried, is not closed again."""
        held = self._ends.get(path)
        if held is None or end not in held:
            return
        held.remove(end)
        try:
            self._ops.close_fd(end)
        except Exception:
            if strict:
                raise

    def _shut_all(self, path):
        cut = None
        for end in tuple(self._ends.get(path, ())):  # each for itself: one that fails does not keep the others open
            try:
                self._shut(path, end)
            except BaseException as broke:  # noqa: BLE001 - nor does an interruption, which is passed on after the last
                cut = cut or broke
        if cut is not None:
            raise cut

    def hold(self, void):
        """Hand on to the operations one asking more that every action is held to (`LinuxOps.hold`). True when they
        took it; False from operations that have no such thing."""
        hold = getattr(self._on(), "hold", None)
        return callable(hold) and hold(void) is True

    def within(self, term):
        """What the next start is held to (`group_supervisor.Term`); None takes the last one back. The end that writes the call's
        permits keeps it for the call's length; the operations have it while the start lasts, where they ask it themselves
        (`LinuxOps.within`)."""
        self._terms = self._terms[:-1] if term is None else (*self._terms, term)
        hand_on = getattr(self._ops, "within", None)
        if callable(hand_on):
            hand_on(term)

    def frozen(self):
        """Why the operations do nothing more, as they keep it - None while nothing is amiss; asked from memory, no
        file is read and nobody waited for (review 8203185368). "unsaid" from operations that keep no such word."""
        return getattr(self._on(), "frozen", "unsaid")

    def turned(self):
        """How many times somebody was read in a group seen gone, as the operations count it, from memory (review
        8204409884). "unsaid" from operations that keep no such count."""
        return getattr(self._on(), "turned", "unsaid")

    def _still(self, turned):
        """What a call's end asks before a yes is counted, and before each piece of an order or a yes: that anything
        may be done at all, and that no group seen gone was read with somebody in it since the call's start began -
        also when it is empty again by now. None from operations that say neither."""
        ops = self._on()
        holds = getattr(ops, "holds", None)
        if holds is None and turned == "unsaid":
            return None
        return lambda: (holds is None or holds() is True) and getattr(ops, "turned", "unsaid") == turned

    def left(self):
        """How many workers that were never released are not known to be gone: the ending of each failed, and none
        is in a group whose files could say. One is known gone once it has been waited for."""
        still = []
        for worker in self._left:
            try:
                used = self._ops.reap(worker)
                gone = type(used) is int and used >= 0  # a time it used, as `waited` takes one: anything else says nothing
            except Exception:  # noqa: BLE001
                gone = False
            if not gone:
                still.append(worker)
        self._left = still
        return len(still)

    def exists(self, path):
        return self._on().exists(path)

    def mkdir(self, path):
        return self._on().mkdir(path)

    def unconfirmed(self):
        """How many groups this adapter started a worker in are not known to be empty (review 8185413857). Each is
        asked as `CgroupSystem` asks its own - no member by its events, none listed - and one that cannot be read,
        or whose two files disagree, is not empty. Once seen empty a group is not asked again: only those still
        open are looked at, however many went before. Groups this adapter did not start in are not its to ask."""
        still = []
        for path in self._open:
            try:
                events = self._ops.read_file(path + "/cgroup.events").split("\n")
                empty = "populated 0" in events and "populated 1" not in events and self._ops.read_file(path + "/cgroup.procs").strip() == ""
            except Exception:  # noqa: BLE001
                empty = False
            if not empty:
                still.append(path)
        self._open = still
        return len(still)

    def affinity(self):
        ops = self._on()
        if self.unconfirmed():
            # A group of this adapter's still has a member, or cannot say: whichever system asks - the one that made
            # the group or any other on this adapter - the machine is not its trial's alone, and nothing is ready.
            raise StartFailed("group_left")
        if self.left():
            # Review 8184309218 (2): a worker of this adapter's is outside every group and not known to be gone. No
            # empty group says anything of it; the machine is not this trial's one core alone, and nothing is ready.
            raise StartFailed("worker_left")
        return ops.affinity()

    def environ(self):
        return self._on().environ()

    def network(self):
        return self._on().network()

    def clock_us(self):
        return self._on().clock_us()

    def waited(self, path):
        """The time of this path's worker that this process waited for; `NOT_YET` while it has not been; 0 where no
        worker was made."""
        ops, total = self._on(), 0
        held = self._workers.get(path)
        if held is not None:
            if held[1] is None:
                used = ops.reap(held[0])
                if used is None:
                    return NOT_YET
                if type(used) is not int or used < 0:
                    raise StartFailed("bad_reap")
                held[1] = used
            total = held[1]
        return total

    def shares(self):
        """Whether the operations keep the count `shared` asks for. Asks nothing of them."""
        return callable(getattr(self._ops, "shared", None))

    def shared(self, path):
        """The time of every child the operations made for this path, not of the one worker `waited` answers for alone:
        one that never became a worker, or that somebody else put in the group, is the operations' to know of
        (CASH-10B). `NOT_YET` while one of them has not been waited for; None, which is `not said`, from operations
        that keep no such count - which is not that there is no other."""
        ask = getattr(self._on(), "shared", None)
        if not callable(ask):
            return None
        said = ask(path)
        return NOT_YET if said is None else said

    def start(self, path, step, args):
        ops = self._on()
        if type(step) is not str or ":" not in step or type(args) is not tuple or len(args) != 1 or type(args[0]) is not str:
            raise StartFailed("bad_step")  # a name and a text: nothing else crosses to another process
        name = path.rpartition("/")[2] if type(path) is str else ""
        run_id, _, number = name.rpartition("-")
        if not run_id or not number.isdigit() or int(number) < 1 or path in self._workers:
            raise StartFailed("bad_group")
        if self.unconfirmed():
            raise StartFailed("group_left")  # before anything is made: no way, no worker
        if self.left():
            raise StartFailed("worker_left")
        ends, worker, released, turned, term = None, None, False, self.turned(), self._terms[-1] if self._terms else None
        try:
            ends = ops.pipes()
            if type(ends) is not tuple or len(ends) != 4 or len(set(ends)) != 4:
                ends = None
                raise StartFailed("bad_pipes")
            down_read, down_write, up_read, up_write = ends
            self._ends[path] = list(ends)  # all four are this process's until it closes them, the worker's two also
            worker = ops.fork((down_read, up_write))
            if worker is None:
                raise StartFailed("not_forked")
            self._workers[path] = [worker, None]  # from here on the group's to kill, and this process's to wait for
            self._open.append(path)  # ... and, until the group is seen empty, a reason for this adapter to start nothing else
            ops.join(path, worker)
            pid = getattr(worker, "pid", None)
            if type(pid) is not int or ops.read_file(path + "/cgroup.procs").split() != [str(pid)]:
                raise StartFailed("not_in_group")
            ops.confine(worker)
            state = ops.state(worker)
            if type(state) is not dict or state.get("group") != path:
                raise StartFailed("not_in_group")
            cores, ours = state.get("cores"), ops.affinity()
            for one in (cores, ours):  # each a core there is, as `CgroupSystem.missing` asks: one whole number, no other kind
                if type(one) is not tuple or len(one) != 1 or type(one[0]) is not int or not 0 <= one[0] < 4096:
                    raise StartFailed("not_one_core")
            if cores != ours:
                raise StartFailed("not_our_core")  # ... and the very one this process is on: one core for both
            if state.get("network") is not False:
                raise StartFailed("network")
            if state.get("environ") != ():
                raise StartFailed("environment")
            for end in (down_read, up_write):
                self._shut(path, end, strict=True)
            channel = _Channel(SupervisorEnd(lambda: ops.read_fd(up_read), lambda data: ops.write_fd(down_write, data),
                                             lambda: self._shut(path, down_write, strict=True), run_id, int(number), args[0],
                                             limit=self._limit, clock=ops.clock_us, tries=self._tries, still=self._still(turned),
                                             within=None if term is None else term.open), lambda: self._shut_all(path))
            if channel.end.broken is not None:
                raise StartFailed("order_not_sent")
            released = True  # from the asking on: a release that failed may have let it run
            ops.release(worker, step)
        except BaseException as broke:  # noqa: BLE001 - whatever broke it off, the worker and the ends are seen to
            code = broke.code if isinstance(broke, StartFailed) else "start_failed"
            try:
                if worker is not None and not released:
                    # Kept before its ending is tried (review 8184986905): whatever cuts the ending short, nothing is
                    # ready and nothing more is started until the worker is known gone.
                    self._left.append(worker)
                    try:
                        ops.discard(worker)  # it has run nothing, and may be in no group: ended by itself
                        self._left.remove(worker)
                    except Exception:  # noqa: BLE001
                        code = "worker_left"
            finally:
                self._shut_all(path)  # every end this process still holds: a worker that is there reads its end closed
            raise StartFailed(code) from None
        self.channels.append(channel)
        return channel
