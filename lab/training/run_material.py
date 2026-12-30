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
                   known here. Each line is held to the run and the trial it is of AS THE BOOK HAS THEM, never to what is
                   planned now (review of bbfd12e): `no_run`, `another_trial`, `no_trial`, `another_task`,
                   `another_version`, `another_end` (its call ended otherwise than a trial booked with that reason can
                   have had it, or did not return and the trial went on), `more_than_hands` (a call that trains no hand
                   is a trial's last, so there is one more of them than of its hands at the most), `more_than_charged`.
                   Numbers begin at 1 and leave none out: the first that is not there is `no_line`, and what comes after
                   it `not_in_order`. Where the trial itself was closed because its records were not its calls, the run
                   is named by that, and so is each of its lines: which of them is amiss is not known
                   (`call_unrecorded`, `call_on_record`). That the group of such a line is gone is no evidence of
                   anything, and is not said. What cannot be told: that a run's LAST lines were taken out, or that
                   lines were put after them, as long as their number and their ends would do - the book does not say
                   how many there were, only by its hands and its reason that there were two at the least, or no more; that records were amiss in a trial that failed anyway - it keeps the reason it
                   failed for, and a missing one shows only by its number, or where that reason asks for another last
                   call than is there; or that a value was made another that would do as well: a use in a line within
                   its trial's, the end of a last call where the trial's reason allows of more than one, what a run
                   cost after its trial, what it depended on or was given. A book that contradicts itself
                   (`ledger_audit.audit`'s own words) is no account of the calls

The book is not opened as an entry opens it, which would make tables in it: it is read as `prestart_check` reads one, by
a connection that can only read, and one that is not there is not made. It is opened several times: by each check of a
run, and here once more, after them all. What is given out is of that ONE last view (`_looked_at`): the lines of the
calls are read in it, and what each check answered from the book - the sums, the balances, what stops it, the names, what
waits, the first start - is worked out again in it, for both undertakings, and must be the same. So every such line is
true of one state that was committed, whatever was committed before, between or after. Where one is not the same, the book
was written to while it was read, or it cannot be read, no line that rests on it is held, for either undertaking, and no
balance is given: `book_changed_between`, `another_book`, or the word of whoever could not read it. A gap that was found
in another state stays named. It is not asked whether anything was committed in between that changed no answer. (SQLite's
own count of that, `PRAGMA data_version`, is none for a book with a log that nobody keeps open: it cannot be opened so
that the count goes on without a log and an index being left beside it.) The machine, the files and the judgment are not
of the book: each is as it was when it was asked, which nothing here makes one moment.

Nothing is registered, no permit given, no group made or taken away, no worker started, and nothing run again to fill a
gap; `complete` is every line held and is no leave to start. An entry asks all of it again itself, and the project's
begins nothing: no source is verified.

It is no file of the manifest and no entry imports it. Where what is loaded is watched it is loaded by its path, under
a name outside the packages, as `version_manifest` is - so it names the modules it asks in full.
"""

import itertools
import json
import os
import re
from dataclasses import dataclass
from types import SimpleNamespace

from training import copy_evidence, prestart_check
from training.copy_evidence import Source, gathered
from training.joint_prestart import Stage, _Read
from training.ledger_audit import _bad, audit
from training.prestart_check import CONFLICT, GAP, HELD, _opened
from training.start_evidence import PROJECT, SIMULATED, UNKNOWN
from training.t0_entry import Plan, _runs
from training.trial_guard import (
    _UNKNOWN,
    COMPLETED,
    FAILED,
    REFUSED,
    STOPPED,
    call_lines,
)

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
# how the last call of a trial can have ended, by what `trial_guard.run_trial` closes the trial with: every way it has but
# those that leave the use unknown, of which nothing is asked here. `test_run_material` holds the two to each other
_LAST = {(COMPLETED, COMPLETED): ("returned",), (STOPPED, "hand_limit"): ("returned",),
         **dict.fromkeys(((STOPPED, "cpu_limit"), (STOPPED, "wall_limit")), ("returned", "stopped")),
         **dict.fromkeys(((FAILED, "not_held"), (FAILED, "step_overran"), (FAILED, "bad_step")), ("returned",)),
         (FAILED, "step_failed"): ("raised",), (FAILED, "supervisor_stopped"): ("stopped",),
         **dict.fromkeys(((FAILED, "cpu_overrun"), (FAILED, "wall_overrun"), (FAILED, "meter_failed")), ("returned", "raised", "stopped"))}
_NOT_WHOLE = ("call_unrecorded", "call_on_record")  # the trial's own word for it: its records were not its calls
_NONE_MORE = ("hand_limit", "not_held")  # said before a call is begun: every call there was had trained a hand
_NOT_COUNTED = (COMPLETED, "step_overran", "bad_step", "supervisor_stopped")  # the last call trained no hand that was counted
_CHANGED = "book_changed_between"  # `joint_prestart`'s word for it, of the two runs of one undertaking
_ON_THE_BOOK = ("run_id", "book", "entry", "share", "balance")  # of each run, what is answered from the book ...
_OF_BOTH = ("both:state", "both:share")  # ... and of the two together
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
    except Exception:  # noqa: BLE001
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


def _missing(numbers):
    """The first number of a call that is not there: they begin at 1, and none is left out."""
    return next(number for number in itertools.count(1) if number not in numbers)


def _hands(run, trial):
    """The hands a run's trial is known to have trained, as the run was ended with them. The trial's row can say more: one
    that was cut off is booked its whole budget. That row is gone by where the run says none, and the book is stopped then."""
    try:
        done = json.loads(run[9])[2]
    except Exception:  # noqa: BLE001
        done = None
    return done if _whole(done) else trial[5]


def _fewest(run, trial, last):
    """How many calls there were at the least: two, where a hand was trained and the last call, by the trial's reason or
    by its own end (`last`), trained none that was counted."""
    return 1 + (_hands(run, trial) > 0 and (trial[2] in _NOT_COUNTED or last == "stopped"))


def _apart(seen, run_id, chunk, trial_id, said):
    """Why a line is not one of a call of the run and the trial it is written under, as the book has those, or None."""
    run, trial, numbers = seen.runs.get(run_id), seen.trials.get(trial_id), seen.numbers[run_id]
    if run is None:
        return "no_run"
    if run[7] != trial_id:
        return "another_trial"
    if trial is None:
        return "no_trial"
    if said["task"] != run[1] or said["version"] != run[2]:
        return "another_task" if said["task"] != run[1] else "another_version"
    if chunk > _missing(numbers):
        return "not_in_order"
    if trial[2] in _NOT_WHOLE:
        return trial[2]
    if chunk > _hands(run, trial) + (trial[2] not in _NONE_MORE):
        return "more_than_hands"
    # a call that did not come back is a trial's last, and the trial ended by it
    if chunk < max(numbers):
        can = ("returned",)
    else:
        can = (*_ENDED, "unknown") if trial[1] == _UNKNOWN else _LAST.get(trial[1:3], ())
    if said["ended"] not in can:
        return "another_end"
    return "more_than_charged" if trial[1] != _UNKNOWN and seen.used[trial_id] > trial[6] * 1000 else None


def _call(seen, run_id, chunk, trial_id, line, makers, roots):
    """Of one call the book has a line of: what is not settled in it, whether it is one of the run's it is written
    under, and whether its group is gone."""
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
    group, apart = said["group"], _apart(seen, run_id, chunk, trial_id, said)
    stands = _stands(makers, group) if type(group) is str and group.rpartition("/")[0] in roots else "not_known"
    if apart:
        yield "taking_away", item, GAP, apart  # that a group is gone is no evidence of a call nobody can place; that it stands is said
    if stands or not apart:
        yield "taking_away", item, HELD if stands is None else GAP, "gone" if stands is None else stands


def _marks(path):
    """The file a path names, as far as it can be told without opening it, and what lies beside it. The time of its last
    change of any kind is among them: it cannot be set back as a file's own time can be."""
    real = os.path.realpath(path)
    at = os.stat(real)
    return real, at.st_dev, at.st_ino, at.st_size, at.st_mtime_ns, at.st_ctime_ns, [os.path.exists(real + end) for end in ("-journal", "-wal", "-shm")]


def _done(view):
    view._db.execute("ROLLBACK")
    view._db.close()


def _view(path):
    """The book at `path` in one view of what is committed in it (`prestart_check._opened`), or (None, why)."""
    view, doubt = _opened(SimpleNamespace(book_path=path), _by_path(path))
    if view is not None and doubt:
        _done(view)
    return (None, doubt or "book_unverifiable") if view is None or doubt else (view, None)


def _still(view, path, was):
    """Whether all that was read in `view` was one state. With a log it is SQLite that sees to it. Without, the file was
    read as one that does not change, and nothing is locked: then it must not have - by its marks, and, as two changes may
    fall within one tick of the clock, by its bytes, those that were read against those that are there."""
    if view._db.execute("PRAGMA journal_mode").fetchall() == [("wal",)]:
        return _marks(path)[:3] == was[:3]  # (of a book with a log that nobody keeps open, read as a file, this says `delete`)
    again, _ = _view(path)
    if again is None:
        return False
    try:
        return again._db.serialize() == view._db.serialize() and _marks(path) == was
    finally:
        _done(again)


def _same(view, account, history, checked, stage):
    """Whether what the check of one run answered from the book is what the book says in this view. An answer without any
    of it came from no book that could be read, and has its own gaps."""
    said = dict(checked.evidence)
    if "used_ms" in said:
        if any(said[key] != value for key, value in (("used_ms", tuple(sorted(account.used_ms.items()))), ("unknown", tuple(sorted(account.unknown.items()))), ("stops", account.stops),
                                                     ("waiting", account.waiting), ("names", account.names), ("first_taken", account.first_taken))):
            return False
        if any(left is not None and left != account.left_ms[kind] for kind, left in said["left_ms"]):
            return False
    booked = said.get("calls", (None,))[-1]  # what the calls a supervisor has on record already were found booked with
    return booked is None or booked == prestart_check._booked(view, history, stage.plan, stage.supervisor.run_id)[0]


def _looked_at(asked, records, made_up):
    """The book in ONE view, after everything that was answered from it: `why` nothing that rests on it is held, or None;
    `read`, whether its rows are here - `stops`, `runs`, `trials`, `lines`, and of the lines each run's `numbers`, how the
    `last` of them ended, and each trial's use. `asked`: (the two runs, what was gathered of them) of each undertaking that is one."""
    seen = SimpleNamespace(why="book_unverifiable", read=False)
    try:
        path = asked[0][0][0].plan.book_path
        was = _marks(path)
        view, why = _view(path)
        if view is None:
            seen.why = why
            return seen
        try:
            history = tuple(one for one in records.given if not _bad(one))
            history += tuple(one for one in (() if made_up else prestart_check.ON_RECORD) if one not in history)  # as `prestart` counts them
            account = audit(view, history)
            there = view._db.execute("SELECT count(*) FROM sqlite_master WHERE type = 'table' AND name = 'run'").fetchall() != [(0,)]
            lines, runs, trials = call_lines(view._db), _runs(view._db) if there else [], view._history()
            if lines is None or runs is None or trials is None:
                return seen
            checks = [(one, stage) for stages, found in asked if found.joint is not None for one, stage in zip(found.joint.stages, stages, strict=False)]
            same = all(_same(view, account, history, *one) for one in checks)
            if not _still(view, path, was):
                seen.why = _CHANGED
                return seen
        finally:
            _done(view)
        seen.stops, seen.lines, seen.numbers, seen.used, seen.last = tuple(dict.fromkeys(code for code, _ in account.stops)), lines, {}, {}, {}
        seen.runs, seen.trials = {run[0]: run for run in runs}, {trial[0]: trial for trial in trials[0]}
        for run_id, chunk, trial_id, line in lines:
            seen.numbers.setdefault(run_id, set()).add(chunk)
            cpu, ended = _says(line)
            seen.used[trial_id] = seen.used.get(trial_id, 0) + cpu
            seen.last[run_id] = ended  # (asked of a run with one line only: `_fewest`)
        seen.read, one_book = True, all(stage.plan.book_path == path for stages, _ in asked for stage in stages)
        seen.why = "another_book" if not one_book else None if same else _CHANGED
    except Exception:  # noqa: BLE001 - what cannot be read is no view of anything
        seen.why = "book_unverifiable"
    return seen


def _says(line):
    """The least a line says was used, and how it says its call ended: what it does not say is a gap of its own."""
    try:
        said = json.loads(line)
        return said["cpu_us"] if _whole(said["cpu_us"]) else 0, said["ended"]
    except Exception:  # noqa: BLE001
        return 0, None


def _withdrawn(line, why, called):
    """A line that rests on the book, where the book's one view does not bear it out: not held, and no sum in it. Of what
    was `reclaimed` that is so where a supervisor has calls on record already (`called`): of none, no book was asked."""
    heading, item, state, what, rests = line
    where, _, last = item.partition(":")
    if heading == "taking_away":
        of_book = where in ("book", "call") or (last == "reclaimed" and where in called)
    else:
        of_book = heading in ("run_ids", "history") and (item in _OF_BOTH or (where in ("0", "1") and last.rpartition(":")[2] in _ON_THE_BOOK))
    if not of_book:
        return line
    if state == HELD:
        return heading, item, GAP, "not_known" if last.endswith(":balance") else why, rests if rests in (None, SIMULATED) else UNKNOWN
    return heading, item, state, "not_known" if what.startswith("not_known:") else what, rests


def _booked(stages, seen):
    """Of every call the book has a line of: what `_call` finds. And the calls and runs whose line is not there, or whose
    trial was closed as one whose records are not its calls."""
    if not seen.read:
        yield "taking_away", "book", GAP, seen.why
        return
    yield "taking_away", "book", *((GAP, seen.why or ",".join(seen.stops)) if seen.why or seen.stops else (HELD, f"runs:{len(seen.runs)}:lines:{len(seen.lines)}"))
    makers = [maker for maker in copy_evidence.makers(tuple(stage.supervisor for stage in stages)) if maker is not None]
    for run_id, chunk, trial_id, line in seen.lines:
        yield from _call(seen, run_id, chunk, trial_id, line, makers, _roots(stages))
    for run_id, numbers in seen.numbers.items():
        run = seen.runs.get(run_id)
        trial = None if run is None else seen.trials.get(run[7])
        if (lost := _missing(numbers)) < max(numbers) or (trial is not None and lost <= _fewest(run, trial, seen.last[run_id])):
            yield "taking_away", f"call:{run_id}:{lost}", GAP, "no_line"
    for run_id, run in seen.runs.items():
        if run_id not in seen.numbers and not _refused(run[9]):
            yield "taking_away", f"call:{run_id}", GAP, "no_line"
        if (trial := seen.trials.get(run[7])) is not None and trial[2] in _NOT_WHOLE:
            yield "taking_away", f"call:{run_id}", GAP, trial[2]


def _gathered(mine, history, source, made_up):
    if type(made_up) is not bool or not _well(mine) or type(source) is not Source:
        raise TypeError
    return gathered(mine.stages, _by_path(mine.stages[0].plan.book_path), history, source.expected, source.copy, mine.given, source.host, made_up=made_up)


def _one(which, mine, other, found, seen, source, judgment, made_up):
    simulated = made_up or source.expected.simulated is not False or source.copy.simulated is not False
    own = _own(mine.stages, source.expected)
    lines = [(_heading(section, item, own), item, state, "not_known" if what == "not_known:used_at_least:Nonems" else what, rests)
             for section, item, state, what, rests in found.lines]
    beside = [(*one, None) for one in (*_version(source, judgment, own, simulated), *_between(which, mine, other), *_makers(mine.stages, made_up), *_booked(mine.stages, seen))]
    if seen.why is not None:
        called = [str(number) for number, stage in enumerate(mine.stages) if getattr(stage.supervisor, "records", None)]
        lines, beside = ([_withdrawn(one, seen.why, called) for one in some] for some in (lines, beside))
    for one in beside:
        word = one[2] == GAP or (one[1].partition(":")[0] == "loaded" and not _verified(source))  # a gap, or a judgment that is only somebody's word
        lines.append((*one[:4], SIMULATED if simulated else UNKNOWN if word else PROJECT))
    return found.complete and all(one[2] == HELD for one in lines), sorted(lines, key=lambda one: HEADINGS.index(one[0]))


def material(timing, trial, history, source, judgment=None, made_up=False) -> Material:
    """See the module. `timing` and `trial` are `Planned`, or None for what nobody has planned yet: a gap under every
    heading. `history` are the records beside the book, `source` a `copy_evidence.Source`, `judgment` a
    `version_manifest.Judgment` of what this process holds. Never raises for what it is given."""
    given, lines, whole, found = (timing, trial), [], [], []
    history = _Read(history)  # once: both are held to the same records, and to where the reading broke off
    for one in given:
        try:
            found.append(None if one is None else _gathered(one, history, source, made_up))
        except Exception:  # noqa: BLE001
            found.append(None)
    # and then the book, once, for both: what was answered from it before is held to this
    seen = _looked_at([(one.stages, answer) for one, answer in zip(given, found, strict=True) if answer is not None], history, made_up)
    for number, which in enumerate(UNDERTAKINGS):
        try:
            if type(made_up) is not bool:
                raise TypeError
            if given[number] is None:
                complete, said = False, [(heading, "planned", GAP, "not_shown", UNKNOWN) for heading in HEADINGS]
            elif found[number] is None:
                raise TypeError
            else:
                complete, said = _one(which, given[number], given[1 - number], found[number], seen, source, judgment, made_up)
        except Exception:  # noqa: BLE001 - not looked at is not there
            complete, said = False, [(heading, "planned", GAP, "bad_input", UNKNOWN) for heading in HEADINGS]
        whole.append(complete)
        lines += [(which, *one) for one in said]
    gaps = tuple(one for one in lines if one[3] != HELD)
    complete = all(whole) and not gaps
    return Material(complete, complete and all(one[5] == PROJECT for one in lines), tuple(lines), gaps)
