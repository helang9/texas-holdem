"""CASH-07C: what there is to show for two runs before either is begun, item by item, in one reading.

Issue #1, plan 8181621703 (3). Reads only, and keeps no book of its own: the book, the records and the two runs are
put through `joint_prestart.together` (#67's and #68's checks) once, and what that found is set out beside what
was handed in about the files and the host. Nothing is registered, no permit is given, nothing is run again to fill
a gap; an answer with nothing missing is a list checked and no more - no leave to start, for anything.

`listing(stages, book, history, files, host)` gives lines `(section, item, state, what, basis)`:

  files      `Files` handed in - a list of files, not read here. For the version and every dependency the two runs
             name: what that commit holds (`held`: (commit, ((path, digest), ...))). For each run: what it would
             really load (`loaded`). A commit with no list is a gap; a run with none, a gap; a file loaded that no
             named commit holds, or holds with another digest, a conflict - so two runs that name one commit and
             load two different files are found, whichever of them has the other file. A path two named commits
             hold differently is a conflict of the list itself.
  inputs     each input a run's plan names - schedule, line-up, snapshot, stream - with the digest it has
             (`inputs`: per run ((name, digest), ...)). One not shown is a gap; one shown that the plan does not
             name, a conflict; one name the two runs share with two digests, a conflict.
  history    the records handed in, read once: where each is from, the least each share is known to have used and
             what is left of it - or that this is not known. A record of a use only partly known is a gap where
             one of the two runs is of its share, and shown as the bound it is where neither is. Such a share has no balance:
             the least known of it is shown and nothing is worked out from it, nor taken from another share
             (8129000724 shows 64820 ms of the speed share, and no more). The share the two runs are of with no
             balance, the project's own record left out, records that could not be read to their end: gaps.
  names      the two runs' names and trials against the book and the records; a run left unfinished, a trial open,
             a first start already used.
  host       `Seen` handed in - one core, no network, no credentials, a whole group's time metered, its end known
             to be whole - each True, False or None for not known; with what the two supervisors' systems say
             they lack and the calls on record. Not known is a gap, as is lacking; said to be there where a
             supervisor's system says it lacks it, a conflict.

`basis` says what a line rests on: "project" - the project's own records and files; "simulated" - made-up
material, in tests; "unknown" - nothing to rest on, which stays that. With `made_up=True` or a `Files` or `Seen`
marked simulated, the lines that rest on them are simulated, `project` is False, and the answer says nothing about
the project however complete it is. `complete` is every line held; it is never a leave to start.
"""

from dataclasses import dataclass

from .joint_prestart import Joint, Stage, together
from .prestart_check import CONFLICT, GAP, HELD
from .t0_entry import _SHA

SECTIONS = ("files", "inputs", "history", "names", "host")
PROJECT, SIMULATED, UNKNOWN = "project", "simulated", "unknown"
HOST = ("single_core", "no_network", "no_credentials", "group_metering", "group_exit")
# the supervisor's system's own names for what it lacks (`group_supervisor.REQUIRED`), beside each of `HOST`
_LACK = {"single_core": ("one_core",), "no_network": ("no_network",), "no_credentials": ("no_credentials",),
         "group_metering": ("group_cpu",), "group_exit": ("confirmed_kill", "process_groups")}
_STAGE = {"names": ("run_id", "book", "entry"), "history": ("records", "share")}
_JOINT = {"names": ("names", "first", "state"), "history": ("share",)}


@dataclass(frozen=True)
class Files:
    """A list of files as someone made it: nothing here opens one."""

    held: tuple = ()  # (commit, ((path, digest), ...)): what each commit holds of what is run
    loaded: tuple = ()  # per run: ((path, digest), ...) it would really load
    inputs: tuple = ()  # per run: ((name, digest), ...) of what it is given
    simulated: bool = False


@dataclass(frozen=True)
class Seen:
    """What was seen of the host, each True, False or None for not known."""

    single_core: object = None
    no_network: object = None
    no_credentials: object = None
    group_metering: object = None
    group_exit: object = None
    simulated: bool = False


@dataclass(frozen=True)
class Listing:
    complete: bool  # every line held. Not a leave to start.
    project: bool  # every line rests on the project's own material: False for anything simulated or unknown
    lines: tuple  # (section, item, held | gap | conflict, what, basis)
    gaps: tuple  # the lines not held
    joint: object  # `joint_prestart.together`'s own answer, or None
    registered: int = 0  # runs this registered: none, ever
    permits: int = 0  # permits this gave: none, ever


def _pairs(value):
    """((text, text), ...) with every first text once - or None."""
    if type(value) is not tuple or not all(type(one) is tuple and len(one) == 2 and all(type(x) is str and x for x in one) for one in value):
        return None
    return value if len({one[0] for one in value}) == len(value) else None


def _files(stages, files, lines, basis):
    def line(item, state, what=""):
        lines.append(("files", item, state, what, UNKNOWN if state == GAP and basis != SIMULATED else basis))

    held, bad = {}, False
    if type(files.held) is tuple:
        for one in files.held:
            ok = type(one) is tuple and len(one) == 2 and type(one[0]) is str and _SHA.fullmatch(one[0]) and _pairs(one[1]) is not None
            if not ok or one[0] in held:
                bad = True
                continue
            held[one[0]] = dict(one[1])
    else:
        bad = True
    if bad:
        line("list", GAP, "bad_list")
    loaded = files.loaded if type(files.loaded) is tuple and len(files.loaded) == len(stages) else None
    seen = []
    for number, stage in enumerate(stages):
        named = (stage.plan.version, *stage.plan.depends_on)
        for commit in named:
            if commit not in held:
                line(f"{number}:{commit}", GAP, "commit_not_listed")
        whole = {}
        for commit in named:
            for path, digest in held.get(commit, {}).items():
                if whole.setdefault(path, digest) != digest:
                    line(f"{number}:{path}", CONFLICT, "commits_differ")
        mine = _pairs(loaded[number]) if loaded is not None else None
        seen.append(mine)
        if not mine:
            line(f"{number}:loaded", GAP, "not_shown")
            continue
        wrong = [path for path, digest in mine if whole.get(path) != digest]
        for path in wrong:
            line(f"{number}:{path}", CONFLICT, "file_differs" if path in whole else "file_of_no_commit")
        if not wrong and all(commit in held for commit in named):
            line(f"{number}:loaded", HELD)
    if len(stages) == 2 and all(seen) and stages[0].plan.version == stages[1].plan.version:
        first, second = dict(seen[0]), dict(seen[1])
        for path in sorted(first.keys() & second.keys()):
            if first[path] != second[path]:
                line(f"both:{path}", CONFLICT, "ends_differ")


def _inputs(stages, files, lines, basis):
    given = files.inputs if type(files.inputs) is tuple and len(files.inputs) == len(stages) else None
    shown = []
    for number, stage in enumerate(stages):
        mine = _pairs(given[number]) if given is not None else None
        shown.append(dict(mine or ()))
        names = stage.plan.inputs if type(stage.plan.inputs) is tuple else ()
        if not names:
            lines.append(("inputs", f"{number}:named", GAP, "not_said", UNKNOWN))
        for name in names:
            if name in shown[-1]:
                lines.append(("inputs", f"{number}:{name}", HELD, "", basis))
            else:
                lines.append(("inputs", f"{number}:{name}", GAP, "not_shown", basis if basis == SIMULATED else UNKNOWN))
        for name in shown[-1]:
            if name not in names:
                lines.append(("inputs", f"{number}:{name}", CONFLICT, "not_named", basis))
    if len(shown) == 2:
        for name in sorted(shown[0].keys() & shown[1].keys()):
            if shown[0][name] != shown[1][name]:
                lines.append(("inputs", f"both:{name}", CONFLICT, "ends_differ", basis))


def _checked(joint, stages, history, lines, basis):
    """What `together` found, under the sections it belongs to; and of the records, where each is from."""
    try:
        ours = {one.plan.kind for one in stages}
        for one in history:  # a use only partly known is a gap for the share it is of - where a run here is of that share
            lines.append(("history", f"record:{one.run_id}", HELD if one.complete is True or one.kind not in ours else GAP,
                          f"{one.kind}:{'all' if one.complete is True else 'at_least'}:{one.cpu_ms}ms:{one.source or 'no_source'}",
                          SIMULATED if basis == SIMULATED else PROJECT))
    except Exception:  # noqa: BLE001
        lines.append(("history", "records", GAP, "not_read_to_the_end", UNKNOWN))
    if type(joint) is not Joint or len(joint.stages) != 2:
        for section in ("history", "names", "host"):
            lines.append((section, "checked", GAP, "not_checked", UNKNOWN))
        return
    for number, one in enumerate(joint.stages):
        found = {item: (state, what) for item, state, what in one.items}
        seen = dict(one.evidence)
        for section, items in _STAGE.items():
            for item in items:
                state, what = found.get(item, (GAP, "not_checked"))
                lines.append((section, f"{number}:{item}", state, what, basis if state == HELD or basis == SIMULATED else UNKNOWN))
        kind = stages[number].plan.kind
        used, left = dict(seen.get("used_ms", ())).get(kind), dict(seen.get("left_ms", ())).get(kind)
        known = type(left) is int
        lines.append(("history", f"{number}:{kind}:balance", HELD if known else GAP,
                      f"left:{left}ms" if known else f"not_known:used_at_least:{used}ms", basis if known or basis == SIMULATED else UNKNOWN))
    together_ = {item: (state, what) for item, state, what in joint.items}
    for section, items in _JOINT.items():
        for item in items:
            state, what = together_.get(item, (GAP, "not_checked"))
            lines.append((section, f"both:{item}", state, what, basis if state == HELD or basis == SIMULATED else UNKNOWN))


def _host(joint, host, lines):
    basis = SIMULATED if host.simulated is not False else PROJECT
    lacking = []
    if type(joint) is Joint:
        for one in joint.stages:
            found = {item: (state, what) for item, state, what in one.items}
            lacking.append((found.get("isolation", (GAP, "not_checked")), found.get("reclaimed", (GAP, "not_checked")),
                            dict(one.evidence).get("lacking")))
    for key in HOST:
        said = getattr(host, key)
        lacks = [number for number, (_, _, lack) in enumerate(lacking) if type(lack) is tuple and any(x in lack for x in _LACK[key])]
        if said is True and lacks:
            lines.append(("host", key, CONFLICT, "supervisor_lacks_it", basis))
        elif said is True:
            lines.append(("host", key, HELD, "", basis))
        elif said is False:
            lines.append(("host", key, GAP, "lacking", basis))
        else:
            lines.append(("host", key, GAP, "not_known", UNKNOWN))
    for number, (isolation, reclaimed, _) in enumerate(lacking):
        for item, (state, what) in (("isolation", isolation), ("reclaimed", reclaimed)):
            lines.append(("host", f"{number}:{item}", state, what, basis if state == HELD or basis == SIMULATED else UNKNOWN))
    if len(lacking) != 2:
        lines.append(("host", "supervisors", GAP, "not_checked", UNKNOWN))


def listing(stages, book, history, files, host, made_up=False) -> Listing:
    """See the module. Never raises for what it is given."""
    lines, joint = [], None
    try:
        fixed = tuple(stages) if type(stages) in (tuple, list) else ()
        if len(fixed) != 2 or not all(type(one) is Stage for one in fixed) or type(files) is not Files or type(host) is not Seen:
            raise TypeError
        made_up = made_up is True
        try:
            read = tuple(history)
            broken = False
        except Exception:  # noqa: BLE001
            read, broken = (), True
        joint = together(fixed, book, read, made_up=made_up)
        ours = SIMULATED if made_up else PROJECT
        theirs = SIMULATED if made_up or files.simulated is not False else PROJECT
        _files(fixed, files, lines, theirs)
        _inputs(fixed, files, lines, theirs)
        _checked(joint, fixed, read, lines, ours)
        if broken:
            lines.append(("history", "records", GAP, "not_read_to_the_end", UNKNOWN))
        _host(joint, host if not made_up else Seen(*(getattr(host, key) for key in HOST), simulated=True), lines)
    except Exception:  # noqa: BLE001 - not listed is not complete
        lines = [(section, "listed", GAP, "bad_input", UNKNOWN) for section in SECTIONS]
    lines.sort(key=lambda one: SECTIONS.index(one[0]))
    gaps = tuple(one for one in lines if one[2] != HELD)
    complete = not gaps and type(joint) is Joint and joint.clear is True and {one[0] for one in lines} == set(SECTIONS)
    return Listing(complete, complete and all(one[4] == PROJECT for one in lines), tuple(lines), gaps, joint)
