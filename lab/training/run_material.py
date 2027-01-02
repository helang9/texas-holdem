"""CASH-10D: what is there, and what is not, for the two undertakings that are planned - the T0 timing's two arms and
the first cash trial's training and evaluation - before any of the four runs is begun. NOT RELEASED.

Issue #1, plan 8214497449 (10D). Reads only. It keeps no list and no sum of its own: each undertaking is put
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
                   `another_version`. Numbers begin at 1 and leave none out: the first that is not there is `no_line`, and
                   what comes after it `not_in_order`. And a closed trial is held whole - its row, its run's word for it, how
                   many lines there are, how each call ended, what it used and how long it took - to ONE table of what the
                   guard can leave (`_WAYS`, `_closing`; reviews of e2595fd and d569cdd), and by it to one course of the guard's
                   readings that leaves all of it at once (`_course`; "What is held to what", in `book_judgment`): `no_such_end`,
                   `another_end`, `more_than_hands`, `not_its_hands`, `more_than_charged`, `not_its_charge`, `not_its_time`; and
                   to what the entry writes with it (`_account`, `_late`, `_begun_with_room`): `run_says_another`,
                   `not_its_budget`, `over_not_marked`, `share_exhausted`. A run that took over the account of the one before it
                   says at what reading of the meter (`_taken_over`): there is such a run, right before it and of its share
                   (`no_run`, `not_taken_over`), and the meter went on from there (`not_its_reading`). Between two such
                   readings what the meter and the groups' lines show is what was charged (`_metered`): `less_than_measured`,
                   `more_than_measured`, `more_shared_than_measured`. Where the trial itself was closed
                   because its records were not its calls, the run is named by that, and so is each of its lines: which of
                   them is amiss is not known (`call_unrecorded`, `call_on_record`). That the group of such a line is gone is
                   no evidence of anything, and is not said; the other lines of a run in doubt are `run_in_doubt`

What is not made out in the book is never put right here, and no charge is made up for it: what rests on it is not held
(`_resting`), for either undertaking, as both are of one book. Where the book is torn (`ledger_audit.audit`'s own words) or
there is no one view of it, all of that. Where a run and its calls are not what the guard and the entry leave, or a line has
no run, the names, the book, the entry, the share and the balance (`calls_in_doubt`) - not the calls of the other runs.
Where only a call's exit or use is not known, what is a sum (`use_in_doubt`).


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

What a book says of its own runs is judged by `book_judgment` (CASH-11A), and what is held to what stands there: an entry asks the
same before it registers a run.

It is no file of the manifest and no entry imports it. Where what is loaded is watched it is loaded by its path, under
a name outside the packages, as `version_manifest` is - so it names the modules it asks in full.
"""

import os
from dataclasses import dataclass
from types import SimpleNamespace

from training import copy_evidence, prestart_check
from training.book_judgment import (
    _EXITS,
    _NOT_ITS,
    DOUBT,
    UNSURE,
    doubts,
    read,
    stops,
    unsure,
)
from training.copy_evidence import Source, gathered
from training.joint_prestart import Stage, _Read
from training.ledger_audit import _bad, audit
from training.prestart_check import CONFLICT, GAP, HELD, _opened
from training.start_evidence import PROJECT, SIMULATED, UNKNOWN
from training.t0_entry import Plan

UNDERTAKINGS = ("timing", "trial")
HEADINGS = ("version", "dependencies", "inputs", "run_ids", "history", "isolation", "taking_away")
_KIND = {"timing": "speed", "trial": "cash"}  # the share each undertaking's runs are of (`joint_prestart`: one of its two pairs)
_OF = {"inputs": "inputs", "names": "run_ids", "history": "history"}  # `start_evidence`'s sections that are a heading whole
_TORN = ("book_inconsistent", "book_unverifiable")  # `audit`'s words for a book that contradicts itself: not which row is wrong
_SUMS = ("balance", "share", "entry", "reclaimed")  # of what is answered from the book, what rests on what was used
_CHANGED = "book_changed_between"  # `joint_prestart`'s word for it, of the two runs of one undertaking
_ON_THE_BOOK = ("run_id", "book", "entry", "share", "balance")  # of each run, what is answered from the book ...
_OF_BOTH = ("both:state", "both:share")  # ... and of the two together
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


def _roots(stages):
    """Where the supervisors' groups are made: of a group anywhere else, what these makers say is not gone by."""
    return {getattr(getattr(stage.supervisor, "system", None), "_root", None) for stage in stages}


def _call(item, said, why, apart, makers, roots):
    """Of one call the book has a line of: what is not settled in it, whether it is one of the run's it is written
    under (`apart`: why not), and whether its group is gone."""
    if said is None or why in _NOT_ITS:
        yield "taking_away", item, GAP, why  # what this call's group was is not known: no other's is asked about for it
        return
    if said["exit"] != "waited":
        yield "taking_away", f"{item}:exit", GAP, f"exit_{said['exit'] if said['exit'] in _EXITS else 'unknown'}"
    elif why is not None:
        yield "taking_away", f"{item}:use", GAP, why
    group = said["group"]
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
    `read`, whether its rows are here - `stops`, `runs`, `trials`, `tails`, what is `left`, what was `begun`, the `top`, how many `lines`, of each run its
    `calls` {number: (trial, what the line says, what is not settled in it)}, what of all that is in doubt (`book_judgment.doubts`), and
    whether a call's exit or use is not made out (`unsure`). `asked`: (the two runs, what was gathered of them) of each
    undertaking that is one."""
    seen = SimpleNamespace(why="book_unverifiable", read=False, stops=(), doubts=[], unsure=False)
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
            rows, same_word = read(view), stops(view)
            if rows is None:
                return seen
            checks = [(one, stage) for stages, found in asked if found.joint is not None for one, stage in zip(found.joint.stages, stages, strict=False)]
            same = all(_same(view, account, history, *one) for one in checks)
            if not _still(view, path, was):
                seen.why = _CHANGED
                return seen
        finally:
            _done(view)
        # (what the audit has of the same judgment is left to what is found here, which says it of each call; what it finds itself is not)
        seen.stops = tuple(dict.fromkeys(code for code, what in account.stops if code not in (DOUBT, UNSURE) or (code, what) not in same_word))
        for name, value in vars(rows).items():
            setattr(seen, name, value)
        seen.doubts, seen.unsure = doubts(rows), bool(unsure(rows)) or UNSURE in seen.stops
        seen.read, one_book = True, all(stage.plan.book_path == path for stages, _ in asked for stage in stages)
        seen.why = "another_book" if not one_book else None if same else _CHANGED
    except Exception:  # noqa: BLE001 - what cannot be read is no view of anything
        seen.why = "book_unverifiable"
    return seen


def _resting(seen):
    """(why, on what of the book what was held is not held any more), or None. All of it, where there is no one view, or the
    book is torn: nothing says which row is right. Where a run and its calls are not what the guard and the entry leave,
    all but the calls of the other runs: the names as well - a row that is gone, or says another thing, may have had any.
    Where a call's exit or use is not made out, what was used and what is left."""
    if seen.why is not None:
        return seen.why, "all"
    if torn := [code for code in seen.stops if code in _TORN]:
        return torn[0], "all"
    return (DOUBT, "book") if seen.doubts else (UNSURE, "sums") if seen.unsure else None


def _withdrawn(line, why, what, called):
    """A line that rests on the book, where that does not bear it out (`_resting`): not held, and no sum in it. Of what
    was `reclaimed` that is so where a supervisor has calls on record already (`called`): of none, no book was asked."""
    heading, item, state, said, rests = line
    where, _, last = item.partition(":")
    last = last.rpartition(":")[2]
    if heading == "taking_away":
        of_book = (last == "reclaimed" and where in called) or (what == "all" and where in ("book", "call"))
    else:
        of_book = heading in ("run_ids", "history") and (item in _OF_BOTH or (where in ("0", "1") and last in _ON_THE_BOOK))
    if not of_book or (what == "sums" and last not in _SUMS):
        return line
    if state == HELD:
        return heading, item, GAP, "not_known" if last == "balance" else why, rests if rests in (None, SIMULATED) else UNKNOWN
    return heading, item, state, "not_known" if said.startswith("not_known:") else said, rests


def _booked(stages, seen):
    """The book as an account of the calls, and of every call it has a line of what `_call` finds. Then what is in doubt of a
    run (`book_judgment.doubts`) and is no line's: a call that has none, or the run's own row or its trial's. Where anything is, no
    other line of that run is held either: `run_in_doubt`."""
    if not seen.read:
        yield "taking_away", "book", GAP, seen.why
        return
    why = seen.why or ",".join(seen.stops) or (DOUBT if seen.doubts else None)
    yield "taking_away", "book", *((GAP, why) if why else (HELD, f"runs:{len(seen.runs)}:lines:{seen.lines}"))
    makers = [maker for maker in copy_evidence.makers(tuple(stage.supervisor for stage in stages)) if maker is not None]
    words, doubted = {}, {run_id for run_id, *_ in seen.doubts}
    for run_id, chunk, word in seen.doubts:
        words.setdefault((run_id, chunk), word)
    for run_id, lines in seen.calls.items():
        for chunk, (_, said, why) in lines.items():
            yield from _call(f"call:{run_id}:{chunk}", said, why, words.get((run_id, chunk), "run_in_doubt" if run_id in doubted else None), makers, _roots(stages))
    for run_id, chunk, word in seen.doubts:
        if chunk not in seen.calls.get(run_id, ()):
            yield "taking_away", f"call:{run_id}" if chunk is None else f"call:{run_id}:{chunk}", GAP, word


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
    if (resting := _resting(seen)) is not None:
        called = [str(number) for number, stage in enumerate(mine.stages) if getattr(stage.supervisor, "records", None)]
        lines, beside = ([_withdrawn(one, *resting, called) for one in some] for some in (lines, beside))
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
