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
failure. A discard that fails is `worker_left`. Nothing here tells the supervisor that a group is gone.

The channel it hands back is `wire_handover.SupervisorEnd` on the two ends, bounded by `ops.clock_us` (CASH-07A):
`read_fd` and `write_fd` say what can be done just now, a short write is gone on with, a half-closed end is read
on. A channel that is done, lost or closed says nothing about the group: only the group's own files do
(`cgroup.events`, `cgroup.procs`), read by `CgroupSystem` as before.

`waited(path)` is what the members of the group at `path` that this process waited for had used - `ops.reap(worker)`
gives a worker's processor time once it has exited and been waited for, None before - summed as it comes. That
much of the group's time is in this process's children's count too, and the trial's guard takes it out once: a
parent's own 100 ms, children's 300 of which 200 are such a worker's, and a group's 500 are 700.

What a real `ops` would still have to be, none of it here: the operations themselves, on a machine checked for
them; removal of a group's directory once its line is written; limits measured rather than taken from constants.
"""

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
    def __init__(self, end):
        self.end = end

    def poll(self, timeout_us):
        return self.end.poll(timeout_us)

    def answer(self, yes):
        self.end.answer(yes is True)


class HostAdapter:
    def __init__(self, ops, enabled=False, limit=LIMIT, tries=TRIES):
        self._ops, self._enabled, self._limit, self._tries = ops, enabled is True and all(callable(getattr(ops, name, None)) for name in OPS), limit, tries
        self._workers = {}  # path -> [worker, its time once waited for or None]
        self.channels = []

    def _on(self):
        if self._enabled is not True:
            raise NotEnabled("off")
        return self._ops

    def read(self, path):
        return self._on().read_file(path)

    def write(self, path, text):
        return self._on().write_file(path, text)

    def exists(self, path):
        return self._on().exists(path)

    def mkdir(self, path):
        return self._on().mkdir(path)

    def affinity(self):
        return self._on().affinity()

    def environ(self):
        return self._on().environ()

    def network(self):
        return self._on().network()

    def clock_us(self):
        return self._on().clock_us()

    def waited(self, path):
        """The time of this path's worker that this process waited for; 0 while it has not been."""
        ops, total = self._on(), 0
        held = self._workers.get(path)
        if held is not None:
            if held[1] is None:
                used = ops.reap(held[0])
                if used is not None:
                    if type(used) is not int or used < 0:
                        raise StartFailed("bad_reap")
                    held[1] = used
            total = held[1] or 0
        return total

    def start(self, path, step, args):
        ops = self._on()
        if type(step) is not str or ":" not in step or type(args) is not tuple or len(args) != 1 or type(args[0]) is not str:
            raise StartFailed("bad_step")  # a name and a text: nothing else crosses to another process
        name = path.rpartition("/")[2] if type(path) is str else ""
        run_id, _, number = name.rpartition("-")
        if not run_id or not number.isdigit() or int(number) < 1 or path in self._workers:
            raise StartFailed("bad_group")
        ends, mine, worker, released = None, [], None, False
        try:
            ends = ops.pipes()
            if type(ends) is not tuple or len(ends) != 4 or len(set(ends)) != 4:
                ends = None
                raise StartFailed("bad_pipes")
            down_read, down_write, up_read, up_write = ends
            mine = [down_write, up_read]
            worker = ops.fork((down_read, up_write))
            if worker is None:
                raise StartFailed("not_forked")
            self._workers[path] = [worker, None]  # from here on the group's to kill, and this process's to wait for
            ops.join(path, worker)
            pid = getattr(worker, "pid", None)
            if type(pid) is not int or ops.read_file(path + "/cgroup.procs").split() != [str(pid)]:
                raise StartFailed("not_in_group")
            ops.confine(worker)
            state = ops.state(worker)
            if type(state) is not dict or state.get("group") != path:
                raise StartFailed("not_in_group")
            cores = state.get("cores")
            if type(cores) is not tuple or len(cores) != 1 or type(cores[0]) is not int:
                raise StartFailed("not_one_core")
            if state.get("network") is not False:
                raise StartFailed("network")
            if state.get("environ") != ():
                raise StartFailed("environment")
            for end in (down_read, up_write):
                ops.close_fd(end)
            channel = _Channel(SupervisorEnd(lambda: ops.read_fd(up_read), lambda data: ops.write_fd(down_write, data),
                                             lambda: ops.close_fd(down_write), run_id, int(number), args[0], limit=self._limit,
                                             clock=ops.clock_us, tries=self._tries))
            if channel.end.broken is not None:
                raise StartFailed("order_not_sent")
            released = True  # from the asking on: a release that failed may have let it run
            ops.release(worker, step)
        except BaseException as broke:  # noqa: BLE001 - whatever broke it off, the worker and the ends are seen to
            code = broke.code if isinstance(broke, StartFailed) else "start_failed"
            if worker is not None and not released:
                try:
                    ops.discard(worker)  # it has run nothing, and may be in no group: ended by itself
                except Exception:  # noqa: BLE001
                    code = "worker_left"
            for end in mine:  # this process's ends: a worker that is there reads its end closed
                try:
                    ops.close_fd(end)
                except Exception:  # noqa: BLE001, S110 - the failure raised is the first one
                    pass
            raise StartFailed(code) from None
        self.channels.append(channel)
        return channel
