"""CASH-10D: what is there, and what is not, for the two undertakings that are planned - the T0 timing's two arms and
the first cash trial's training and evaluation - before any of the four runs is begun. NOT RELEASED.

Issue #1, plan 8214497449 (10D). Reads only. It keeps no list and no sum of its own, and one rule that is another's
(what a call's line must say, `call_record.CallRecord.amiss`, for a branch without that module): each undertaking is put
through `copy_evidence.gathered` - which is the files read, `start_evidence`'s list, and in it the two runs' own checks -
and beside that is set what the judgment of the version says (`version_manifest.judged`, handed in), and what is known
of groups that are to be taken away. All of it under seven headings, each gap in the fixed words of whoever found it:

    version        the commit each run names and its files, each file read; what this process loaded, by the judgment
                   handed in; whether the source was verified apart from its caller. `not_judged`, `not_attested`,
                   `not_verified`. A judgment is its caller's word: it is held to have nothing amiss, and what it says
                   was loaded to be the files expected, by path and digest (`nothing_loaded`, `file_of_no_commit`,
                   `file_differs`) - but for the manifest's own file, which no list of the manifest can have. Whether
                   that was all, and really loaded, is not known here: while nobody vouches for the source, what is held
                   on it rests on nothing (`unknown`)
    dependencies   the other commits and their files, each file read - and a file that no named commit holds
    inputs         what each run is really given, against what its plan names
    run_ids        the names of the runs and trials, against the book, the records and each other - the other
                   undertaking's too: `names_cross`, `another_book`, `another_version`. And whether both runs are of the
                   undertaking they are handed in as - arms of the speed share, or parts of a cash trial:
                   `another_undertaking`. What is no plan at all is `not_shown` to the other, and its own `bad_input`
    history        the records, read once for both, and what is known of the share. A use only partly known leaves no
                   balance: the least of it is shown (`not_known:used_at_least:...`), and nothing is worked out from it or
                   lent by another share. With no book read there is no least for the share, only `not_known`: each
                   record says its own
    isolation      what the host is seen to have, and what the supervisors' systems say they lack
    taking_away    whether what makes a run's groups can take one away and may still do anything (`no_maker`,
                   `cannot_retire`, `stopped`, `host_frozen:...`); and of every call the book has a line of, whether its
                   group is gone (`group_stands`, or `not_known` - so too of a group made where these makers make
                   none), its exit was made out (`exit_...`) and its use is known (`end_unknown`, `usage_unknown`,
                   `overlap_unknown`). A line that is not of the call it is written under speaks for no group
                   (`unlabelled`, `bad_chunk`, `not_its_group`), and one that is not a record's text to the letter for
                   nothing (`bad_line`). A run in the book with no line at all is `no_line`: what its groups were is not
                   known here

The book is not opened as an entry opens it, which would make tables in it: it is read as `prestart_check` reads one, by
a connection that can only read, and one that is not there is not made. Nothing is registered, no permit given, no group
made or taken away, no worker started, and nothing run again to fill a gap; `complete` is every line held and is no leave
to start. An entry asks all of it again itself, and the project's begins nothing: no source is verified.

It is no file of the manifest and no entry imports it. Where what is loaded is watched it is loaded by its path, under
a name outside the packages, as `version_manifest` is - so it names the modules it asks in full.
"""

import json
import os
import re
from dataclasses import dataclass
from types import SimpleNamespace

from training import copy_evidence
from training.copy_evidence import Source, gathered
from training.joint_prestart import Stage, _Read
from training.prestart_check import CONFLICT, GAP, HELD, _opened
from training.start_evidence import PROJECT, SIMULATED, UNKNOWN
from training.t0_entry import Plan, _runs
from training.trial_guard import REFUSED, call_lines

UNDERTAKINGS = ("timing", "trial")
HEADINGS = ("version", "dependencies", "inputs", "run_ids", "history", "isolation", "taking_away")
_KIND = {"timing": "speed", "trial": "cash"}  # the share each undertaking's runs are of (`joint_prestart`: one of its two pairs)
_OF = {"inputs": "inputs", "names": "run_ids", "history": "history"}  # `start_evidence`'s sections that are a heading whole
# a line of the book is `call_record.CallRecord.text`, and what is amiss with it is said in that module's own words. It is
# written out again because a branch may lack that module; `test_frozen_material_store` holds the two to each other
_SAYS = {"task", "version", "run_id", "chunk", "group", "ended", "exit", "cpu_us", "overlap_us", "wall_us"}
_ENDED = ("returned", "raised", "stopped", "not_started")
_EXITS = ("not_waited", "unsaid", "not_exited", "no_group")  # beside `waited`
_NOT_ITS = ("unlabelled", "bad_chunk", "not_its_group")
_SHA = re.compile(r"[0-9a-f]{40}")
_NUMBER = re.compile(r"[1-9][0-9]{0,17}")
_INT64 = 2**63 - 1
_APART = "training/version_manifest.py"  # can hold no digest of itself: the judgment holds it to one kept elsewhere (`OUTSIDE`)


@dataclass(frozen=True)
class Planned:
    """One undertaking as it is planned: its two runs, and what each is really given (`copy_evidence.named`)."""

    stages: tuple  # two `joint_prestart.Stage`
    given: tuple


@dataclass(frozen=True)
class Material:
    complete: bool  # every line of both undertakings held. Not a leave to start.
    project: bool  # complete, and every line rests on the project's own material: never so for anything made up
    lines: tuple  # (undertaking, heading, item, held | gap | conflict, what, basis)
    gaps: tuple  # the lines not held
    registered: int = 0  # runs this registered: none, ever
    permits: int = 0  # permits this gave: none, ever

    def missing(self, undertaking):
        """{heading: ((item, what), ...)} of what is not held for one undertaking, each once."""
        found = {}
        for which, heading, item, _, what, _ in self.gaps:
            if which == undertaking and (item, what) not in found.setdefault(heading, []):
                found[heading].append((item, what))
        return {heading: tuple(found[heading]) for heading in HEADINGS if heading in found}


def _by_path(path):
    """The book at `path` for who only reads: which file it is now, and nothing opened. None is made."""
    try:
        there = os.stat(path)
        file = (there.st_dev, there.st_ino)
    except (OSError, TypeError, ValueError):
        file = None
    return SimpleNamespace(_path=path, _file=file, _gap=None, _db=SimpleNamespace(in_transaction=False))


def _own(stages, expected):
    """The paths of the version's own files, for each of the two runs and for both of them: what its commit holds. Of
    lists that are none, nothing: that they are none is said by who reads the files."""
    try:
        held = {one[0]: {path for path, _ in one[1]} for one in expected.held}
        each = [held.get(stage.plan.version, set()) for stage in stages]
    except Exception:  # noqa: BLE001
        each = [set(), set()]
    return {"0": each[0], "1": each[1], "both": each[0] | each[1]}


def _heading(section, item, own):
    if section == "files":
        where, _, rest = item.partition(":")
        what, _, path = rest.partition(":")
        ours = own.get(where, ())
        return "version" if what == "version" or rest in ours or (what in ("read", "needed", "loaded") and path in ours) else "dependencies"
    if section == "host":
        return "taking_away" if "reclaimed" in item.split(":") else "isolation"
    return _OF[section]


def _judged(judgment, expected, own, made_up):
    """What the judgment of the version says, and whether what it says was loaded are the files expected."""
    if judgment is None:
        return [("version", "loaded", GAP, "not_judged")]
    found = [("dependencies" if section in ("needed", "imports", "disk") and item not in own["both"] else "version", f"{section}:{item}", GAP, why)
             for section, item, why in judgment.amiss]
    if judgment.clear is not True:
        return found or [("version", "loaded", GAP, "not_clear")]
    held = {}
    for _, files in expected.held:
        for path, digest in files:
            held.setdefault(path, digest)
    loads = [one for one in judgment.loaded if one[1] != _APART]
    for _, path, digest in loads:
        if held.get(path) != digest or digest is None:
            found.append(("version" if path in own["both"] else "dependencies", f"loaded:{path}", CONFLICT, "file_differs" if path in held else "file_of_no_commit"))
    if not loads:
        found.append(("version", "loaded", GAP, "nothing_loaded"))
    if judgment.project is not True and not made_up:
        found.append(("version", "loaded", GAP, "not_attested"))  # clear, by a watcher nobody vouches for
    return found or [("version", "loaded", HELD, f"modules:{len(judgment.loaded)}")]


def _version(source, judgment, own, made_up):
    """What this process loaded, as far as a judgment says it, and whether anybody but the caller vouches for the source."""
    try:
        yield from _judged(judgment, source.expected, own, made_up)
    except Exception:  # noqa: BLE001 - what cannot be read judges nothing
        yield "version", "loaded", GAP, "bad_input"
    verified = _verified(source)
    yield "version", "source", HELD if made_up or verified else GAP, "made_up" if made_up else "" if verified else "not_verified"


def _verified(source):
    return any(source is one for one in copy_evidence.VERIFIED)


def _well(planned):
    """Whether it is an undertaking at all: two runs, each with its plan."""
    return type(planned) is Planned and type(planned.stages) is tuple and len(planned.stages) == 2 \
        and all(type(one) is Stage and type(one.plan) is Plan for one in planned.stages)


def _common(planned):
    """(the names of its runs and trials, the books, the versions with what they depend on) of one undertaking."""
    plans = [stage.plan for stage in planned.stages]
    names = [name for stage in planned.stages for name in (stage.plan.run_id, f"{stage.plan.kind}:{stage.name}")]
    if not all(type(name) is str for name in names):
        raise TypeError
    return names, {plan.book_path for plan in plans}, {(plan.version, plan.depends_on) for plan in plans}


def _between(which, mine, other):
    """Whether the runs are this undertaking's, and what the two are to have in common, and what not."""
    for number, stage in enumerate(mine.stages):
        yield "run_ids", f"{number}:undertaking", *((HELD, "") if stage.plan.kind == _KIND[which] else (CONFLICT, "another_undertaking"))
    names, books, versions = _common(mine)
    try:
        if not _well(other):
            raise TypeError
        more = _common(other)
    except Exception:  # noqa: BLE001 - nobody has planned it, or it is no plan: its own gaps say which
        yield "run_ids", "between:names", GAP, "not_shown"
        return
    names, books, versions = names + more[0], books | more[1], versions | more[2]
    yield "run_ids", "between:names", *((HELD, "") if len(set(names)) == len(names) else (CONFLICT, "names_cross"))
    yield "run_ids", "between:book", *((HELD, "") if len(books) == 1 else (CONFLICT, "another_book"))
    yield "version", "between:version", *((HELD, "") if len(versions) == 1 else (CONFLICT, "another_version"))


def _makers(stages, made_up):
    """Of each run: whether what makes its groups is there, can take one away, and may still do anything. From memory."""
    supervisors = tuple(stage.supervisor for stage in stages)
    for number, maker in enumerate(copy_evidence.makers(supervisors)):
        item = f"{number}:maker"
        if maker is None:
            yield "taking_away", item, GAP, "no_maker"
            continue
        under = copy_evidence._under(maker)
        why = copy_evidence.frozen_among((maker,), supervisors[number:number + 1], made_up)
        if why is not None:
            yield "taking_away", item, GAP, f"host_frozen:{why[1]}"
        elif copy_evidence._takes_away(under) is not True:
            yield "taking_away", item, GAP, "cannot_retire"
        elif copy_evidence._stopped(under):
            yield "taking_away", item, GAP, "stopped"
        else:
            yield "taking_away", item, HELD, ""


def _stands(makers, group):
    """None when every maker says a group is not there; else why it is not known to be gone. Only looked for."""
    said = []
    for maker in makers:
        try:
            said.append(maker.exists(group))
        except Exception:  # noqa: BLE001 - it cannot say
            said.append(None)
    return "group_stands" if True in said else None if said and all(one is False for one in said) else "not_known"


def _refused(ended):
    """Whether a run was refused as it was registered: it had no call, and no group."""
    try:
        return json.loads(ended)[0] == REFUSED
    except (ValueError, TypeError, IndexError):
        return False


def _whole(value, low=0):
    return type(value) is int and low <= value <= _INT64


def _label(value):
    return type(value) is str and 0 < len(value) <= 200 and value.isprintable()


def _amiss(run_id, chunk, said):
    """Why the call written under this run and number is not settled by what its line says, or None: as
    `CallRecord.amiss` has it, and of this call and no other."""
    if not (_label(said["task"]) and _label(said["run_id"]) and type(said["version"]) is str and _SHA.fullmatch(said["version"])):
        return "unlabelled"
    if said["run_id"] != run_id:
        return "not_its_group"
    if said["exit"] == "no_group":
        return "no_group"
    group = said["group"]
    run, _, number = group.rpartition("/")[2].rpartition("-") if type(group) is str and group.startswith("/") else ("", "", "")
    if run != run_id or not _NUMBER.fullmatch(number):
        return "not_its_group"
    if not _whole(said["chunk"], 1):
        return "bad_chunk"
    if not said["chunk"] == int(number) == chunk:
        return "not_its_group"
    if said["exit"] != "waited":
        return said["exit"] if said["exit"] in ("not_waited", "not_exited") else "wait_unknown"
    if said["ended"] not in _ENDED:
        return "end_unknown"
    if not (_whole(said["cpu_us"]) and _whole(said["wall_us"])):
        return "usage_unknown"
    return None if _whole(said["overlap_us"]) and said["overlap_us"] <= said["cpu_us"] else "overlap_unknown"


def _roots(stages):
    """Where the supervisors' groups are made: of a group anywhere else, what these makers say is not gone by."""
    return {getattr(getattr(stage.supervisor, "system", None), "_root", None) for stage in stages}


def _call(run_id, chunk, line, makers, roots):
    """Of one call the book has a line of: what is not settled in it, and whether its group is gone."""
    item = f"call:{run_id}:{chunk}"
    try:
        said = json.loads(line)
        if type(said) is not dict or set(said) != _SAYS or json.dumps(said, sort_keys=True, separators=(",", ":")) != line:
            raise ValueError
        why = _amiss(run_id, chunk, said)
    except Exception:  # noqa: BLE001 - whatever it is, it is no record's text
        yield "taking_away", item, GAP, "bad_line"
        return
    if why in _NOT_ITS:
        yield "taking_away", item, GAP, why  # what this call's group was is not known: no other's is asked about for it
        return
    if said["exit"] != "waited":
        yield "taking_away", f"{item}:exit", GAP, f"exit_{said['exit'] if said['exit'] in _EXITS else 'unknown'}"
    elif why is not None:
        yield "taking_away", f"{item}:use", GAP, why
    group = said["group"]
    stands = _stands(makers, group) if type(group) is str and group.rpartition("/")[0] in roots else "not_known"
    yield "taking_away", item, HELD if stands is None else GAP, "gone" if stands is None else stands


def _booked(stages):
    """Of every call the book has a line of: what `_call` finds. And the runs without any line."""
    path = stages[0].plan.book_path
    view, doubt = _opened(stages[0].plan, _by_path(path))
    if view is None:
        yield "taking_away", "book", GAP, doubt or "book_unverifiable"
        return
    try:
        lines = call_lines(view._db)
        there = view._db.execute("SELECT count(*) FROM sqlite_master WHERE type = 'table' AND name = 'run'").fetchall() != [(0,)]
        runs = _runs(view._db) if there else []
    finally:
        view._db.execute("ROLLBACK")
        view._db.close()
    if lines is None or runs is None or doubt:
        yield "taking_away", "book", GAP, doubt or "book_unverifiable"
        return
    yield "taking_away", "book", HELD, f"runs:{len(runs)}:lines:{len(lines)}"
    makers = [maker for maker in copy_evidence.makers(tuple(stage.supervisor for stage in stages)) if maker is not None]
    for run_id, chunk, _, line in lines:
        yield from _call(run_id, chunk, line, makers, _roots(stages))
    for run_id, ended in ((run[0], run[9]) for run in runs):
        if not any(line[0] == run_id for line in lines) and not _refused(ended):
            yield "taking_away", f"call:{run_id}", GAP, "no_line"


def _one(which, mine, other, history, source, judgment, made_up):
    if not _well(mine) or type(source) is not Source:
        raise TypeError
    simulated = made_up or source.expected.simulated is not False or source.copy.simulated is not False
    own = _own(mine.stages, source.expected)
    found = gathered(mine.stages, _by_path(mine.stages[0].plan.book_path), history, source.expected, source.copy, mine.given, source.host, made_up=made_up)
    lines = [(_heading(section, item, own), item, state, "not_known" if what == "not_known:used_at_least:Nonems" else what, rests)
             for section, item, state, what, rests in found.lines]
    beside = [*_version(source, judgment, own, simulated), *_between(which, mine, other), *_makers(mine.stages, made_up), *_booked(mine.stages)]
    for one in beside:
        word = one[2] == GAP or (one[1].partition(":")[0] == "loaded" and not _verified(source))  # a gap, or a judgment that is only somebody's word
        lines.append((*one, SIMULATED if simulated else UNKNOWN if word else PROJECT))
    return found.complete and all(one[2] == HELD for one in lines), sorted(lines, key=lambda one: HEADINGS.index(one[0]))


def material(timing, trial, history, source, judgment=None, made_up=False) -> Material:
    """See the module. `timing` and `trial` are `Planned`, or None for what nobody has planned yet: a gap under every
    heading. `history` are the records beside the book, `source` a `copy_evidence.Source`, `judgment` a
    `version_manifest.Judgment` of what this process holds. Never raises for what it is given."""
    given, lines, whole = (timing, trial), [], []
    history = _Read(history)  # once: both are held to the same records, and to where the reading broke off
    for number, which in enumerate(UNDERTAKINGS):
        try:
            if type(made_up) is not bool:
                raise TypeError
            if given[number] is None:
                complete, found = False, [(heading, "planned", GAP, "not_shown", UNKNOWN) for heading in HEADINGS]
            else:
                complete, found = _one(which, given[number], given[1 - number], history, source, judgment, made_up)
        except Exception:  # noqa: BLE001 - not looked at is not there
            complete, found = False, [(heading, "planned", GAP, "bad_input", UNKNOWN) for heading in HEADINGS]
        whole.append(complete)
        lines += [(which, *one) for one in found]
    gaps = tuple(one for one in lines if one[3] != HELD)
    complete = all(whole) and not gaps
    return Material(complete, complete and all(one[5] == PROJECT for one in lines), tuple(lines), gaps)
