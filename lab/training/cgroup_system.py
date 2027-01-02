"""CASH-01 step 4: the smallest `system` for `GroupSupervisor` - control groups, through a host that is handed in.

Issue #1, comment 8129333948. NOT RELEASED: it is off unless made with
`enabled=True`, and this module contains no host. `host` is the only way it
touches anything, and the tests hand in a made-up one; no process has been
started through it. What a real host has to provide, and what each is for:

  read(path) -> str, write(path, text), exists(path) -> bool, mkdir(path)
        the control-group files of one directory this trial may use
  start(path, step, args) -> channel
        start the worker as a member of the group at `path` *before* it runs
        any of the step, with an empty environment, no network and one core;
        the channel has `poll(timeout_us)` and `answer(bool)`
  waited(path) -> microseconds
        the processor time of the members of the group at `path` that the
        host waited for, summed from what each wait returned: that much of
        the group's time is in this process's children's count too
  affinity() -> tuple of cores, environ() -> names of the environment,
  network() -> True if anything but loopback can be reached, clock_us()

What is asked of the machine before anything is started (`missing()`):

  process_groups   `root` is a control-group directory with the cpu
                   controller handed down to its children, so a group of this
                   trial's own can be made and nothing else is in it
  group_cpu        the group's `cpu.stat` gives `usage_usec`: the time of all
                   members, running or exited, waited for or not
  confirmed_kill   `cgroup.kill` exists (all members at once, none can fork
                   away) and `cgroup.events` says when none is left
  one_core         this process may run on exactly one core
  no_network       nothing but loopback can be reached
  no_credentials   no name in the environment looks like a key, a token, a
                   password or a proxy

Lacking any, or switched off, or with a host that fails, it says so and
`GroupSupervisor.ready()` is False: no trial is opened.

Still missing, and not to be written before it is released: the host itself
(fork, join the group, drop the environment, the pipe), and the removal of a
group's directory once its line is written.
"""

import re

from .group_supervisor import REQUIRED

_SECRET = re.compile(r"TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|API_?KEY|PRIVATE|SESSION|COOKIE|PROXY|_KEY$|^SSH_|^AWS_|^GH_|^GITHUB_", re.IGNORECASE)
_NAME = re.compile(r"[a-z0-9][a-z0-9_.-]{0,63}")
_USAGE = re.compile(r"^usage_usec (0|[1-9][0-9]{0,17})$", re.MULTILINE)
_INT64 = 2**63 - 1


class NotStarted(Exception):
    """Nothing was started. Carries a fixed code only."""


class _Group:
    def __init__(self, host, path, channel):
        self._host, self._path, self._channel = host, path, channel

    @property
    def path(self):
        """Which group this is: what a call's record names it by (CASH-10B)."""
        return self._path

    def poll(self, timeout_us):
        return self._channel.poll(timeout_us)

    def answer(self, yes):
        self._channel.answer(yes is True)

    def cpu_us(self):
        """All members, running or exited; None when the file does not say."""
        found = _USAGE.findall(self._host.read(self._path + "/cpu.stat"))
        return int(found[0]) if len(found) == 1 else None

    def waited_us(self):
        """The processor time of this group's members that this process waited for - what their exit added to its
        children's count - as the host kept it from each wait; None from a host that keeps none."""
        waited = getattr(self._host, "waited", None)
        return waited(self._path) if callable(waited) else None

    def shared_us(self):
        """As `waited_us`, of every child there was for this group and not only of the one worker that was started in
        it (CASH-10B); None from a host that cannot answer for the others."""
        shared = getattr(self._host, "shared", None)
        return shared(self._path) if callable(shared) else None

    def kill(self):
        self._host.write(self._path + "/cgroup.kill", "1")

    def gone(self):
        """True only when the group says it has no member left and lists none."""
        events = self._host.read(self._path + "/cgroup.events").split("\n")
        return "populated 0" in events and "populated 1" not in events and self._host.read(self._path + "/cgroup.procs").strip() == ""


class CgroupSystem:
    def __init__(self, host, root, run_id, enabled=False):
        self._host, self._root, self._run, self._enabled, self._made, self._groups = host, root, run_id, enabled, 0, []
        self._terms = ()  # what the calls being started are held to, the last of them last (`within`)

    @property
    def run_id(self):
        """The run whose name this system's groups are made under. Read by the check before a start (CASH-05D)."""
        return self._run

    def missing(self):
        if self._enabled is not True or self._host is None or type(self._root) is not str or not self._root.startswith("/"):
            return REQUIRED
        if type(self._run) is not str or not _NAME.fullmatch(self._run):
            return REQUIRED
        host, root, lacking = self._host, self._root, []
        checks = (
            # and no group this run made earlier is still there with a member in it
            ("process_groups", lambda: "cpu" in host.read(root + "/cgroup.subtree_control").split()
             and host.read(root + "/cgroup.procs").strip() == "" and self._none_left()),
            ("group_cpu", lambda: len(_USAGE.findall(host.read(root + "/cpu.stat"))) == 1),
            ("confirmed_kill", lambda: host.exists(root + "/cgroup.kill") is True and host.exists(root + "/cgroup.events") is True),
            ("one_core", lambda: type(cores := host.affinity()) is tuple and len(cores) == 1
             and type(cores[0]) is int and 0 <= cores[0] < 4096),
            ("no_network", lambda: host.network() is False),
            ("no_credentials", lambda: type(names := host.environ()) is tuple
             and not any(type(name) is not str or _SECRET.search(name) for name in names)),
        )
        for name, check in checks:
            try:
                able = check() is True
            except Exception:  # noqa: BLE001 - not known to be there is not there
                able = False
            if not able:
                lacking.append(name)
        return tuple(lacking)

    def _none_left(self):
        """True when no group this run made is still there with a member in it. A group seen gone is not asked
        again (review 8186328298): its name is never made a second time - `spawn` counts on and refuses a group
        that exists - so only the groups not yet seen gone are gone through, however many calls went before. One
        that is not gone, says two things or cannot be asked stays, and is asked again every time."""
        still = []
        for group in self._groups:
            try:
                gone = group.gone() is True
            except Exception:  # noqa: BLE001 - not known to be gone is not gone
                gone = False
            if not gone:
                still.append(group)
        self._groups = still
        return not still

    def clock_us(self):
        return self._host.clock_us()

    def shares(self):
        """Whether the host can answer for every child of a group, and not for its one worker alone (CASH-10B)."""
        ask = getattr(self._host, "shares", None)
        return ask() is True if callable(ask) else callable(getattr(self._host, "shared", None))

    def within(self, term):
        """What the next group is made and started within (`group_supervisor.Term`): said before `spawn`, taken back after it
        with None, and handed on to a host that asks it itself. A call made inside another's start has its own, and leaves
        that one the one it had."""
        self._terms = self._terms[:-1] if term is None else (*self._terms, term)
        hand_on = getattr(self._host, "within", None)
        if callable(hand_on):
            hand_on(term)

    def _begins(self):
        """Raise unless something may still be begun for this call, by the clock as it is read now: asked last before it is."""
        term = self._terms[-1] if self._terms else None
        if term is not None and not term.begins(self.clock_us):
            raise NotStarted("not_in_time" if term.late else "not_held")

    def spawn(self, step, args):
        """A group of this trial's own with the worker in it - or nothing at all."""
        if self.missing() != ():
            raise NotStarted("not_ready")
        self._made += 1
        path = f"{self._root}/{self._run}-{self._made}"
        if self._host.exists(path) is not False:  # never a group that is there already: it may hold another's processes
            raise NotStarted("group_exists")
        self._begins()
        self._host.mkdir(path)
        group = _Group(self._host, path, None)
        self._groups.append(group)  # from here on it is this run's: nothing more is started while it has a member
        started = False
        try:
            if self._host.read(path + "/cgroup.procs").strip() != "":
                raise NotStarted("group_not_empty")
            self._begins()
            started = True
            group._channel = self._host.start(path, step, args)
        except BaseException as failed:
            # Once the start was tried, whatever it started is a member of this group and of no other: it
            # is killed here, and the group goes with the failure to the supervisor, which kills again, asks
            # whether it is gone, reads what it used and writes the line. Before the start, a member that is
            # there - or a group that cannot be read - is not known to be ours: nothing is started and
            # nothing is killed; the group still goes with the failure, to be asked, read and written down.
            # The group is with the failure before the kill is tried, and what cuts this kill short - an
            # interruption too - takes the place of nothing: the supervisor's own comes next (review 8218628930).
            try:
                failed.group, failed.started = group, started
            except Exception:  # noqa: BLE001, S110 - a failure that takes no note
                pass
            if started:
                try:
                    group.kill()
                except BaseException:  # noqa: BLE001, S110 - the failure that is raised is the first one
                    pass
            raise
        return group
