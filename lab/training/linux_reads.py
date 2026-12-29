"""CASH-09B: what a Linux machine says of itself, read only. NOT RELEASED, and off by default.

Issue #1, plan 8196768765 (2). Six of the nineteen operations `host_adapter.OPS` names can be done by reading, and
those are here - `read_file`, `exists`, `affinity`, `environ`, `network`, `clock_us` - with a survey of whether one
control-group directory that is there already could be this project's, and a meter over a group's two counts.
Nothing here writes a file, makes or removes a directory, starts, joins, signals or waits for a process: the other
thirteen operations are not in this module, so a `HostAdapter` on a `LinuxReads` is off whatever it is made with.

Every reading goes through `reads`, handed in. `SystemReads` is the one for a real machine - opening for reading,
`stat`, `access`, the scheduler's affinity of this process, the names of the network interfaces and of the
environment's variables - and it is never made here: a `LinuxReads` without `enabled=True` asks nothing of
whatever it was given, and every call fails with `NotEnabled`. The tests hand in made-up readings.

`survey(root)` goes through the conditions one at a time. Each is `yes`, `no` or `unknown` with a fixed code, and
only all `yes` is ready; what could not be read is `unknown`, which is not `yes`:

    cgroup_v2        `root` lies under a mount of the unified hierarchy
    dedicated_group  `root` is there, is a control group, and bears the project's name - none is made
    apart            this process is not a member of `root` or of anything under it
    delegated        `root`, its `cgroup.procs` and its `cgroup.subtree_control` are this user's and writable, and
                     so is `cgroup.procs` of the nearest group above both `root` and this process's own group
    cpu_handed_down  the cpu controller is there, and is handed down to the children of `root`
    group_usage      `cpu.stat` gives one `usage_usec`, and read again it has not gone back
    no_member        `cgroup.procs` lists none and `cgroup.events` says none: one of the two alone is a conflict
    not_frozen       `cgroup.events` says the group is not frozen
    group_kill       `cgroup.kill` is there
    one_core         this process may run on exactly one core
    no_network       no interface but the loopback is there
    no_credentials   no name in the environment looks like a key, a token, a password or a proxy

A count is taken from a file only when the line that gives it is there once and is that name and a whole number
and nothing else: a second line of the name, good or bad, and there is no count. A reading longer than LIMIT is
not taken for the file. Where this process's own group lies is worked out through the root of the mount, and where
two mounts lie at the one place it is not worked out at all. A group's events, its members and this process's own
group are each read once and judged from that one reading, then read once more at the end: where they differ,
what was judged from them is unknown.

Only the names of the environment are asked for, never a value, and no name is given out: the survey says how the
check came out and nothing more.

`Meter` reads a group's `usage_usec` and whether it has no member left. A usage that is missing, said twice or
smaller than one read before is `Blocked`; so is a group whose two files say different things. Neither is retried
into agreement here.
"""

import re
from dataclasses import dataclass

from .cgroup_system import _SECRET

DEDICATED = "poker-ai-lab"
HERE = ("read_file", "exists", "affinity", "environ", "network", "clock_us")
CONDITIONS = ("cgroup_v2", "dedicated_group", "apart", "delegated", "cpu_handed_down", "group_usage", "no_member", "not_frozen",
              "group_kill", "one_core", "no_network", "no_credentials")
LIMIT = 1 << 20  # a reading longer than this is not taken for whole
_PATH = re.compile(r"(/[A-Za-z0-9][A-Za-z0-9_.@:-]{0,254})+")


class NotEnabled(Exception):
    """Off: nothing was read."""


class Blocked(Exception):
    """A reading that cannot be gone by. Carries a fixed code only."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


class _Unknown(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Survey:
    items: tuple  # (condition, "yes" | "no" | "unknown", code or None), in the order of CONDITIONS

    @property
    def ready(self):
        return tuple(item[0] for item in self.items) == CONDITIONS and all(item[1] == "yes" for item in self.items)

    @property
    def blocking(self):
        return tuple(item for item in self.items if item[1] != "yes")


class SystemReads:
    """The readings of a real machine. Reads only; made by no code of this project and by no test."""

    def read(self, path):
        with open(path, encoding="ascii") as file:
            text = file.read(LIMIT + 1)
        if len(text) > LIMIT:
            raise OverflowError(path)  # the beginning of a file is not the file (review 8197417560)
        return text

    def exists(self, path):
        import os

        return os.path.exists(path)

    def empty(self, path):
        with open(path, "rb") as file:
            return file.read(1) == b""  # whether there is anything, and none of it

    def digest(self, path):
        import hashlib

        with open(path, "rb") as file:
            return hashlib.sha256(file.read(LIMIT + 1)).hexdigest()

    def owner(self, path):
        import os

        return os.stat(path).st_uid

    def writable(self, path):
        import os

        return os.access(path, os.W_OK)

    def uid(self):
        import os

        return os.geteuid()

    def affinity(self):
        import os

        return tuple(sorted(os.sched_getaffinity(0)))

    def interfaces(self):
        import os

        return tuple(sorted(os.listdir("/sys/class/net")))

    def environ_names(self):
        import os

        return tuple(os.environ)

    def clock_us(self):
        import time

        return time.monotonic_ns() // 1000


def field(text, name, most):
    """The one whole number a file of `name value` lines gives for `name`: None when no line begins with the name,
    False when more than one does or the one that does is not `name` and a number from 0 to `most` and nothing
    else. Lines of other names are not looked at (review 8197417560: one good line beside a bad one is not good)."""
    if type(text) is not str:
        return False
    mine = [line for line in text.split("\n") if line == name or line.startswith((name + " ", name + "\t"))]
    if not mine:
        return None
    if len(mine) != 1:
        return False
    number = mine[0][len(name) + 1:]
    if mine[0][len(name):len(name) + 1] != " " or not number.isascii() or not number.isdigit() or (len(number) > 1 and number[0] == "0") or len(number) > 19:
        return False
    return int(number) if int(number) <= most else False


def _usage(text):
    found = field(text, "usage_usec", 2**63 - 1)
    return None if found is None or found is False else found


def _members(procs, events):
    """Whether the group has a member, from its two files: False, True, or `Blocked` when they disagree, or when
    what `cgroup.events` says of it is not said once and whole."""
    if type(procs) is not str or type(events) is not str:
        raise Blocked("exit_evidence_missing")
    said = field(events, "populated", 1)
    if said is None:
        raise Blocked("exit_evidence_missing")
    if said is False:
        raise Blocked("exit_evidence_conflict")
    lines = procs.split("\n")
    if lines[-1:] == [""]:
        lines = lines[:-1]
    if any(not line.isascii() or not line.isdigit() for line in lines):
        raise Blocked("exit_evidence_conflict")  # a list of members that is no list of numbers
    if bool(lines) != (said == 1):
        raise Blocked("exit_evidence_conflict")
    return bool(lines)


def placed(mount_root, mount_point, own):
    """Where a group named as /proc/<pid>/cgroup names it lies in the files, through a mount of the hierarchy whose
    root is `mount_root`; None when the mount does not show that group at all."""
    root = mount_root.rstrip("/")
    if own != root and not own.startswith(root + "/"):
        return None
    return (mount_point.rstrip("/") + own[len(root):]).rstrip("/") or "/"


def _common(one, other):
    """The nearest place above both, or None."""
    if not one.startswith("/") or not other.startswith("/"):
        return None
    shared = []
    for left, right in zip(one.split("/"), other.split("/"), strict=False):
        if left != right:
            break
        shared.append(left)
    return "/".join(shared) or "/"


class LinuxReads:
    def __init__(self, reads, enabled=False):
        self._reads, self._enabled = reads, enabled is True and reads is not None

    def _on(self):
        if self._enabled is not True:
            raise NotEnabled("off")
        return self._reads

    # ------------------------------------------------------------- the six operations that are readings

    def read_file(self, path):
        return self._on().read(path)

    def exists(self, path):
        return self._on().exists(path) is True

    def affinity(self):
        return tuple(self._on().affinity())

    def environ(self):
        return tuple(self._on().environ_names())

    def network(self):
        """True unless the loopback is known to be the only interface there is."""
        names = self._on().interfaces()
        return not (type(names) is tuple and names == ("lo",))

    def clock_us(self):
        return self._on().clock_us()

    def digest(self, path):
        """The SHA-256 of a file's bytes, as text."""
        return self._on().digest(path)

    def is_empty(self, path):
        """Whether a file has nothing in it - asked without taking what it has."""
        return self._on().empty(path) is True

    # ------------------------------------------------------------- the survey

    def _read(self, path, code):
        try:
            text = self._reads.read(path)
        except FileNotFoundError:
            return None
        except Exception:  # noqa: BLE001
            raise _Unknown(code) from None
        if type(text) is not str or len(text) > LIMIT:
            raise _Unknown(code)  # not a text, or longer than a reading is taken whole
        return text

    def _there(self, path, code):
        try:
            there = self._reads.exists(path)
        except Exception:  # noqa: BLE001
            raise _Unknown(code) from None
        if type(there) is not bool:
            raise _Unknown(code)
        return there

    def _cgroup_v2(self, root):
        table = self._read("/proc/self/mountinfo", "mounts_unreadable")
        if table is None:
            raise _Unknown("mounts_unreadable")
        if len(table) >= LIMIT or not table.endswith("\n"):
            raise _Unknown("mounts_unreadable")  # cut short, perhaps: a mount further down may lie over the group
        over = []
        for line in table.split("\n"):
            left, dash, right = line.partition(" - ")
            fields = left.split(" ")
            if not line:
                continue
            if not dash or len(fields) < 6:
                raise _Unknown("mounts_unreadable")
            point = fields[4]
            if root == point or root.startswith(point.rstrip("/") + "/"):
                over.append((point, fields[3], right.split(" ")[0]))
        if not over:
            return "not_cgroup_v2"
        deepest = max(len(point) for point, _, _ in over)
        last = [one for one in over if len(one[0]) == deepest]
        if len(last) != 1:
            raise _Unknown("mounts_ambiguous")  # two mounts at the one place: which is seen there is not told by the table
        self._mount = (last[0][0], last[0][1]) if last[0][2] == "cgroup2" else None
        return None if self._mount is not None else "not_cgroup_v2"

    def _dedicated(self, root):
        if root.rpartition("/")[2] != DEDICATED or not self._there(root, "group_unreadable"):
            return "no_dedicated_group"
        return None if self._there(root + "/cgroup.controllers", "group_unreadable") else "no_dedicated_group"

    def _first(self, path, code):
        """A reading taken once in a survey: asked again, it is the text that was read then."""
        if path not in self._seen:
            self._seen[path] = self._read(path, code)
        return self._seen[path]

    def _own(self):
        """Where this process's own group lies in the files, by the mount `root` is in - or unknown."""
        mount = getattr(self, "_mount", None)
        own = self._first("/proc/self/cgroup", "own_group_unreadable")  # one reading for where it is and what it may write
        if mount is None or own is None:
            raise _Unknown("own_group_unreadable")
        mine = [line[3:] for line in own.split("\n") if line.startswith("0::")]
        if len(mine) != 1 or not mine[0].startswith("/") or "/../" in mine[0] + "/":
            raise _Unknown("own_group_unreadable")
        where = placed(mount[1], mount[0], mine[0])
        if where is None:
            raise _Unknown("own_group_unreadable")  # its group is not under what this mount shows: where it is cannot be said
        return where

    def _apart(self, root):
        where = self._own()
        return "supervisor_inside" if where == root or where.startswith(root + "/") else None

    def _delegated(self, root):
        try:
            uid = self._reads.uid()
            if type(uid) is not int:
                raise _Unknown("owner_unreadable")
            for path in (root, root + "/cgroup.procs", root + "/cgroup.subtree_control"):
                owner, writable = self._reads.owner(path), self._reads.writable(path)
                if type(owner) is not int or type(writable) is not bool:
                    raise _Unknown("owner_unreadable")
                if owner != uid or writable is not True:
                    return "not_delegated"
            # A worker is made in this process's group and moved into one under `root`: for that this user must be
            # able to write `cgroup.procs` of the nearest group above both (review 8197417560).
            before = self._own()
            above = _common(before, root)
            if above is None or not (above == self._mount[0] or above.startswith(self._mount[0].rstrip("/") + "/")):
                raise _Unknown("source_unreadable")
            writable = self._reads.writable(above + "/cgroup.procs")
            if type(writable) is not bool:
                raise _Unknown("source_unreadable")
            if writable is not True:
                return "not_delegated"
        except _Unknown:
            raise
        except FileNotFoundError:
            return "not_delegated"
        except Exception:  # noqa: BLE001
            raise _Unknown("owner_unreadable") from None
        return None

    def _not_frozen(self, root):
        """`cgroup.events` says `frozen 0`, once and whole. A frozen group has no member running, and none could."""
        events = self._first(root + "/cgroup.events", "frozen_unreadable")  # the one reading `no_member` judged
        said = None if events is None else field(events, "frozen", 1)
        if said is None or said is False:
            raise _Unknown("frozen_unreadable")
        return "frozen" if said == 1 else None

    def _cpu(self, root):
        have, down = self._read(root + "/cgroup.controllers", "controllers_unreadable"), self._read(root + "/cgroup.subtree_control", "controllers_unreadable")
        if have is None or "cpu" not in have.split():
            return "no_cpu_controller"
        return None if down is not None and "cpu" in down.split() else "cpu_not_handed_down"

    def _usage_twice(self, root):
        first = self._read(root + "/cpu.stat", "usage_unreadable")
        second = self._read(root + "/cpu.stat", "usage_unreadable")
        one, two = (None if first is None else _usage(first)), (None if second is None else _usage(second))
        if one is None or two is None:
            return "usage_missing"
        return "usage_went_back" if two < one else None

    def _no_member(self, root):
        procs, events = self._first(root + "/cgroup.procs", "members_unreadable"), self._first(root + "/cgroup.events", "members_unreadable")
        try:
            return "members_present" if _members(procs, events) else None
        except Blocked as blocked:
            return blocked.code

    def _kill(self, root):
        return None if self._there(root + "/cgroup.kill", "kill_unreadable") else "no_group_kill"

    def _one_core(self, _root):
        try:
            cores = self._reads.affinity()
        except Exception:  # noqa: BLE001
            raise _Unknown("affinity_unreadable") from None
        if type(cores) is not tuple or any(type(core) is not int or not 0 <= core < 4096 for core in cores):
            raise _Unknown("affinity_unreadable")
        return None if len(cores) == 1 else "not_one_core"

    def _no_network(self, _root):
        try:
            names = self._reads.interfaces()
        except Exception:  # noqa: BLE001
            raise _Unknown("network_unreadable") from None
        if type(names) is not tuple or not names or any(type(name) is not str or not name for name in names):
            raise _Unknown("network_unreadable")  # not even the loopback listed: this is not a list of what is there
        return None if names == ("lo",) else "network"

    def _no_credentials(self, _root):
        try:
            names = self._reads.environ_names()
        except Exception:  # noqa: BLE001
            raise _Unknown("environment_unreadable") from None
        if type(names) is not tuple or any(type(name) is not str for name in names):
            raise _Unknown("environment_unreadable")
        return "credential_names" if any(_SECRET.search(name) for name in names) else None

    def survey(self, root):
        """Every condition of CONDITIONS for the group at `root`, which is there already: nothing is made, written
        or changed, and a condition that could not be read is `unknown`."""
        self._on()
        if type(root) is not str or not _PATH.fullmatch(root):
            return Survey(tuple((name, "no", "bad_root") for name in CONDITIONS))
        self._mount, self._seen = None, {}
        checks = (self._cgroup_v2, self._dedicated, self._apart, self._delegated, self._cpu, self._usage_twice, self._no_member,
                  self._not_frozen, self._kill, self._one_core, self._no_network, self._no_credentials)
        items = []
        for name, check in zip(CONDITIONS, checks, strict=True):
            try:
                code = check(root)
                items.append((name, "yes" if code is None else "no", code))
            except _Unknown as unknown:
                items.append((name, "unknown", unknown.code))
            except Exception:  # noqa: BLE001 - whatever a reading did: not known
                items.append((name, "unknown", "unreadable"))
        # What several conditions were judged by was read once, and is read once more now (review 8197950186): a
        # group's state put together from two readings is no state, and a process that moved while it was asked
        # is not where it was found. Whatever was said of it, it is not known.
        moved = {"/proc/self/cgroup": ("apart", "delegated", "source_changed"), root + "/cgroup.events": ("no_member", "not_frozen", "changed_while_read"),
                 root + "/cgroup.procs": ("no_member", "changed_while_read")}
        for path, (*names, code) in moved.items():
            try:
                same = path not in self._seen or self._read(path, code) == self._seen[path]  # missing both times is the same
            except Exception:  # noqa: BLE001
                same = False
            if not same:
                items = [(name, "unknown", code) if name in names else (name, said, why) for name, said, why in items]
        return Survey(tuple(items))

    # ------------------------------------------------------------- the meter

    def meter(self, path):
        self._on()
        return Meter(self._reads, path)


class Meter:
    """A group's processor time and whether it has a member left, as its own files say - or `Blocked`."""

    def __init__(self, reads, path):
        self._reads, self._path, self._last = reads, path, None

    def _text(self, name, code):
        try:
            text = self._reads.read(self._path + "/" + name)
        except Exception:  # noqa: BLE001
            raise Blocked(code) from None
        if type(text) is not str or len(text) > LIMIT:
            raise Blocked(code)  # as in the survey: longer than a reading is taken whole, it is not taken (review 8198421806)
        return text

    def usage_us(self):
        """All members' time, running or exited. Never smaller than one read before: a count that went back is
        not a count, and from then on this meter gives none."""
        if self._last == "broken":
            raise Blocked("usage_went_back")
        used = _usage(self._text("cpu.stat", "usage_missing"))
        if used is None:
            raise Blocked("usage_missing")
        if self._last is not None and used < self._last:
            self._last = "broken"
            raise Blocked("usage_went_back")
        self._last = used
        return used

    def gone(self):
        """True when the group lists no member and says it has none; False when it lists some and says so."""
        return not _members(self._text("cgroup.procs", "exit_evidence_missing"), self._text("cgroup.events", "exit_evidence_missing"))
