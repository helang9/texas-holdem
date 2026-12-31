"""CASH-08A: the list of `start_evidence`, with the files really read from a frozen copy and the inputs really named.

Issue #1, plan 8183214286 (1). Reads only: the bytes of the files it is told to, inside the one directory it is
told, and nothing else. It registers nothing, permits nothing, starts nothing; its answer is `start_evidence`'s
list and, like it, no leave to start.

Two sides, kept apart:

  what is expected   `Expected`, fixed before anything is read: for every commit named - the version and each
                     dependency, in full - the files it holds with their SHA-256, and for each of the two runs the
                     paths its entry needs. Nothing read from the copy adds a path to it or supplies a digest for it.
  what is there      `Copy`: a directory, frozen. Each path a run needs is read from it, its bytes and no more, and
                     named by the SHA-256 of what was read. A path is the copy's only as a relative path of plain
                     names that, links followed, still lies inside the copy: anything else - absolute, `..`, a link
                     that leads out - is not read at all, and is a gap. A file that is not there, is not a plain
                     file, or whose reading breaks off is a gap, and is not counted as loaded.

The inputs are named from what the runs are really given, by the entries' own functions - `t0_timing.arm_inputs`,
`cash_trial.training_inputs`, `cash_trial.evaluation_inputs` - and held against the names each run's plan carries:
`given` is, for each run, `("arm", arm, feed_plan)`, `("training", root, scenarios, parent, parameter, value)` or
`("evaluation", manifests, lays)`. Another snapshot, schedule, line-up or stream is another name: the plan's is then
not shown and the one given is one nobody named.

A copy or an expectation marked simulated - and each must say, True or False - makes its lines simulated: however
complete, such an answer says nothing about the project.
"""

import hashlib
import inspect
import os
import stat
import sys
from dataclasses import dataclass

from .joint_prestart import together
from .prestart_check import GAP, HELD
from .start_evidence import (
    PROJECT,
    SECTIONS,
    SIMULATED,
    UNKNOWN,
    Files,
    Listing,
    Seen,
    _said,
    listing,
)

CHUNK = 1 << 16


@dataclass(frozen=True)
class Expected:
    held: tuple  # (commit, ((path, sha256), ...)) for the version and every dependency
    needed: tuple  # per run: the paths its entry needs
    simulated: bool = False


@dataclass(frozen=True)
class Copy:
    root: str  # the directory the frozen copy is in
    simulated: bool = False


def _inside(root, path):
    """The place to read when `path` is the copy's own - relative, of plain names, inside it with links followed -
    else None. It is the path as declared, under the copy's real root: the reading itself goes the declared way,
    part by part, so a way through a name that is not there, or through a file as if it were a directory, is a
    file not there - whatever the same letters come to once they are tidied (review 8183637132, 2)."""
    if not _said(path) or "\0" in path or os.path.isabs(path) or path.startswith(("/", "\\")):
        return None
    parts = path.split("/")
    if any(part in ("", ".", "..") or "\\" in part for part in parts):
        return None
    base = os.path.realpath(root, strict=True)
    said = os.path.join(base, *parts)
    # Every part of the way is there, links and what they name alike - or this raises, and nothing is read: a
    # place not known to be inside the copy is not opened (review 8184309218). A part that is not there is a file
    # not there; any other failure is a reading that failed.
    real = os.path.realpath(said, strict=True)
    return said if os.path.commonpath((base, real)) == base and real != base else None


def _bytes(place):
    """The SHA-256 of the file's bytes, read once from start to end."""
    seen = hashlib.sha256()
    with open(place, "rb") as file:
        while True:
            more = file.read(CHUNK)
            if not more:
                return seen.hexdigest()
            seen.update(more)


def _strictly(place):
    """True when the declared path itself comes to a plain file, as the system walks it: each part there, each
    link's own words too. (`_inside` has already held where it comes to against the copy's root.)"""
    try:
        return stat.S_ISREG(os.stat(place).st_mode)
    except OSError:
        return False


def read_copy(copy, needed, stand_in=None):
    """Per run: (((path, sha256), ...) of what was read, ((path, why), ...) of what was not). Only the paths in
    `needed` are looked at; each is read once, whichever runs need it. The bytes are read from the files, always:
    `stand_in` - a reading that is not one - is taken for a copy marked simulated and for no other (review
    8183637132, 1); `gathered` refuses it outright for any other."""
    read, loaded, faults = {}, [], []
    digest = stand_in if stand_in is not None and type(copy) is Copy and copy.simulated is True else _bytes
    if type(copy) is not Copy or not _said(copy.root) or not os.path.isdir(copy.root):
        return tuple(() for _ in needed), tuple((("", "no_copy"),) for _ in needed)
    for paths in needed:
        mine, lost = [], []
        for path in paths if type(paths) is tuple else ():
            if path not in read:
                try:
                    place = _inside(copy.root, path)
                    if place is None:
                        read[path] = (None, "outside_copy")
                    elif not _strictly(place):
                        read[path] = (None, "not_there")
                    else:
                        found = digest(place)
                        read[path] = (found, None) if type(found) is str and len(found) == 64 else (None, "read_failed")
                except (FileNotFoundError, NotADirectoryError):
                    read[path] = (None, "not_there")
                except Exception:  # noqa: BLE001 - a reading that broke off is a file not read
                    read[path] = (None, "read_failed")
            found, why = read[path]
            if why is None:
                mine.append((path, found))
            else:
                lost.append((path, why))
        loaded.append(tuple(mine))
        faults.append(tuple(lost))
    return tuple(loaded), tuple(faults)


def named(what):
    """The names of what a run is really given, by its entry's own function; None when they cannot be made."""
    try:
        kind, *rest = what
        if kind == "arm":
            from .t0_timing import arm_inputs
            names = arm_inputs(*rest)
        elif kind == "training":
            from .cash_trial import training_inputs
            names = training_inputs(*rest)
        elif kind == "evaluation":
            from .cash_trial import evaluation_inputs
            names = evaluation_inputs(*rest)
        else:
            return None
        names = tuple(names)
        return names if names and all(_said(name) for name in names) and len(set(names)) == len(names) else None
    except Exception:  # noqa: BLE001
        return None


def gathered(stages, book, history, expected, copy, given, host, made_up=False, stand_in=None) -> Listing:
    """See the module. Never raises for what it is given."""
    try:
        if type(expected) is not Expected or type(copy) is not Copy or type(expected.simulated) is not bool or type(copy.simulated) is not bool \
                or type(host) is not Seen or type(given) not in (tuple, list) or len(given) != 2:
            raise TypeError
        if stand_in is not None and (copy.simulated is not True or not callable(stand_in)):
            raise TypeError  # a reading that is not one, for a copy said to be the project's: refused, not listed
        needed = expected.needed if type(expected.needed) is tuple and len(expected.needed) == 2 else ((), ())
        loaded, faults = read_copy(copy, needed, stand_in)
        names = tuple(named(one) for one in given)
        simulated = expected.simulated or copy.simulated
        files = Files(expected.held, expected.needed, loaded, tuple(tuple((name, name) for name in one or ()) for one in names), simulated)
        found = listing(stages, book, history, files, host, made_up=made_up)
        if any(line[3] == "bad_input" for line in found.lines):
            return found
        basis = SIMULATED if simulated or made_up is True else UNKNOWN
        extra = [("files", f"{number}:read:{path}", GAP, why, basis) for number, lost in enumerate(faults) for path, why in lost]
        extra += [("inputs", f"{number}:given", GAP, "not_named", basis) for number, one in enumerate(names) if one is None]
        said = PROJECT if basis == UNKNOWN else SIMULATED
        extra += [("files", "copy", HELD, f"read:{len({path for one in loaded for path, _ in one})}", said)]
        lines = sorted((*found.lines, *extra), key=lambda line: SECTIONS.index(line[0]))
        gaps = tuple(line for line in lines if line[2] != HELD)
        complete = found.complete and not gaps
        return Listing(complete, complete and found.project and all(line[4] == PROJECT for line in lines), tuple(lines), gaps, found.joint)
    except Exception:  # noqa: BLE001 - not gathered is not complete
        lines = tuple((section, "listed", GAP, "bad_input", UNKNOWN) for section in SECTIONS)
        return Listing(False, False, lines, lines, None)


# ------------------------------------------------------------------------------------- CASH-08B: for the two entries


VERIFIED = ()  # sources of the project's own, verified apart from any caller: none exists


@dataclass(frozen=True)
class Source:
    """What an entry is handed to check its files by: the expectation, the frozen copy, what was seen of the host."""

    expected: Expected
    copy: Copy
    host: Seen
    # CASH-09D: what says whether the modules this process really loaded are the expectation's - called with nothing,
    # None when they stand, else a fixed word (`version_manifest.standing`). None here: nothing is asked. One whose
    # `void()` shows no record to be looked at is turned away before anything is registered (`hold_to`).
    loaded: object = None


def _loaded(source):
    """None when nothing is asked of what was loaded or it stands; else a word. Whatever the asking does or gives
    that is not None or a plain word is `not_judged`."""
    if source.loaded is None:
        return None
    try:
        said = source.loaded()
    except Exception:  # noqa: BLE001
        return "not_judged"
    return said if said is None or (type(said) is str and said and said.isascii() and said.replace("_", "").isalnum()) else "not_judged"


def _loaded_light(source):
    """As `_loaded`, by the asking's own light form where it has one (`loaded.light()`: whether anything of what
    was loaded has changed since it was last judged whole) - cheap enough to be asked before every hand."""
    quick = getattr(source.loaded, "light", None)
    if quick is None:
        return _loaded(source)
    try:
        said = quick()
    except Exception:  # noqa: BLE001
        return "not_judged"
    return said if said is None or (type(said) is str and said and said.isascii() and said.replace("_", "").isalnum()) else "not_judged"


def stands(source):
    """Whether what was loaded is still not known to be amiss: asked last, after everything else that is asked before
    a hand is let go or a result is given (review 8200492309). A light asking can only answer for the moment it
    looked; what was refused while it answered, or while something else was asked after it, is known here - whoever
    caught the refusal. It is read from memory, by the asking's own `void()`, and calls nothing that was handed in
    beside it. An asking with a light form and no `void` cannot say, and does not stand."""
    loaded = getattr(source, "loaded", None)
    if loaded is None:
        return True
    void = getattr(loaded, "void", None)
    if void is None:
        return getattr(loaded, "light", None) is None  # (asked whole each time: there is no earlier answer to go by)
    try:
        return void() is None
    except Exception:  # noqa: BLE001
        return False


def _took(maker, void, made_up):
    """Whether what a supervisor's groups are made with took `void` to ask it before each thing it does. No, broken off
    or no clear yes: it did not (review 8208344982) - and then a yes it is asked for goes out on what an entry saw
    before. A stand-in on a fixture's records that has nothing to hold to anything, and says nothing of groups that
    came back either, makes no group and lets nobody go: the entry's own askings are all there is. So it is where an
    adapter is put before such a stand-in, and says itself that there is nothing under it to hand this on to."""
    try:
        under = _under(maker)
        bare = made_up is True and not hasattr(under, "hold") and not hasattr(under, "turned")
        if bare and not hasattr(maker, "hold"):
            return True
        said = maker.hold(void)
        return said is True or (bare and under is not maker and said is False)
    except Exception:  # noqa: BLE001 - not known to be held is not held
        return False


def _under(maker):
    """What does what a maker is told: the operations an adapter stands before, or the maker itself."""
    return getattr(maker, "_ops", maker)


class _Silent:
    """In the place of one that keeps no words of its own: a stand-in on a fixture's records."""
    _why, _owed, _turned = None, (), 0


_SILENT = (_Silent(), 0)


def _words(under, count):
    """Where a maker's operations have noted what they found amiss, to be looked at without asking them, and how often
    they had read somebody in a group seen gone. Plain fields only: a look at one runs nothing."""
    names = ("_why", "_owed", "_turned")
    if type(count) is not int or any(hasattr(type(under), name) for name in names) or not all(name in getattr(under, "__dict__", ()) for name in names):
        return _SILENT
    return under, count


def _record(void):
    """The record a version's asking goes by (`version_manifest.standing`), its plain fields to be looked at without
    asking it, or None: it keeps none, or none that can be looked at so - or one that is not the watch's own. What is
    noted from now on is noted in the record that the finder this process asks first holds, and in no other: a copy of
    it has all its fields, and stays as it was when the watch is stopped (review 8215068913)."""
    if "record" not in getattr(void, "__dict__", ()) or hasattr(type(void), "record"):  # kept by `void` itself, and looked up without a call
        return None
    record = void.record
    names = ("odd", "ended", "_finder")
    if not all(name in getattr(record, "__dict__", ()) for name in names) or any(hasattr(type(record), name) for name in names):
        return None
    finder = sys.meta_path[0] if sys.meta_path else None
    return record if finder is record._finder and getattr(finder, "__dict__", {}).get("_record") is record else None


def _shows(loaded, void):
    """Whether what is asked of the version has this `void` to be looked at without anything being called."""
    try:
        kept = inspect.getattr_static(loaded, "void")
        return (kept.__func__ if type(kept) is staticmethod else kept) is void and loaded.void is void
    except AttributeError:
        return False


def hold_to(source, supervisors, made_up=False, beside=None):
    """Hand the asking `stands` goes by down to what each supervisor's groups and workers are really made with, so that
    it is asked there too: right before each group, fork and release, and before each piece of an order or a yes
    (review 8202024399). Between an entry's own last asking and those there are readings of the machine, and a load
    may be refused at any of them. True when there is nothing to hand down or every one took it (`_took`).

    With an entry's `beside`: to the very makers it took, and still in their places afterwards, for as long as the
    entry lasts. The next is held to what it is handed itself (review 8208344982).

    An asking that has no `void()`, or whose `void()` shows no record, is not gone by at all: there is only its word,
    from before the makers were asked, and what was refused since would be known to nobody."""
    loaded = getattr(source, "loaded", None)
    if loaded is None:
        return True
    void = getattr(loaded, "void", None)
    if _record(void) is None or not _shows(loaded, void):
        return False
    if beside is None:
        return all(_took(maker, void, made_up) for maker in makers(supervisors))
    return beside.takes(loaded)


def makers(supervisors):
    """What each supervisor's groups and workers are really made with, taken once before anything is registered."""
    return tuple(getattr(getattr(supervisor, "system", None), "_host", None) for supervisor in supervisors)


def frozen_among(taken, supervisors, made_up):
    """(which, why) of the first of the supervisors whose maker found something amiss that cannot be made out any more,
    or None. Both are asked, the first too: with one maker each, what the first's found after its last start stops
    nothing of the second's (review 8203185368). As it was taken before the start, and as it is there now. Asked last,
    of each maker's memory: no file is read, nobody waited for, no account made again. One that breaks as it is asked
    is `unknown`; one that keeps no such word is let by on a fixture's records alone."""
    now = makers(supervisors)
    for number, both in enumerate(zip(taken, now, strict=True)):
        for maker in both:
            ask = getattr(maker, "frozen", None)
            try:
                why = ask() if callable(ask) else "unsaid"
            except Exception:  # noqa: BLE001 - it cannot say that nothing is amiss
                why = "unknown"
            if why == "unsaid" and made_up is True:
                continue
            if why is not None:
                return number, why if type(why) is str else "unknown"
    return None


def turns(taken):
    """How often each maker had read somebody in a group seen gone, as each counts it, before anything is registered."""
    found = []
    for maker in taken:
        ask = getattr(maker, "turned", None)
        try:
            found.append(ask() if callable(ask) else "unsaid")
        except Exception:  # noqa: BLE001 - it cannot say
            found.append("unknown")
    return tuple(found)


def turned_among(taken, before, supervisors, made_up):
    """The number of the first supervisor whose maker read somebody in a group seen gone since `before` was taken, or
    None (review 8204409884). Asked before every permit, and of both, last of all, before there is a result: the
    group being empty again does not undo it - for this entry; the next begins on what it finds then. From memory. A
    maker put in another's place since, or one that cannot say, is one; one that keeps no such count is let by on a
    fixture's records alone."""
    now = makers(supervisors)
    for number, (maker, count, said) in enumerate(zip(taken, before, turns(now), strict=True)):
        if said == count == "unsaid" and made_up is True:
            continue
        if maker is not now[number] or type(said) is not int or said != count:
            return number
    return None


def _takes_away(under):
    """Whether what makes the groups can take one away; None when that cannot even be asked."""
    try:
        return callable(getattr(under, "retire", None))
    except Exception:  # noqa: BLE001
        return None


def _stopped(under):
    """Whether operations that are not frozen say beforehand that nothing more may be done with them: an entry before
    did not get its groups away (`Beside.retire`), or something else they are held to for good stands no more. They
    would make no group, and an entry that is begun on them would find that out with its run registered."""
    try:
        holds = getattr(under, "holds", None)
        return callable(holds) and getattr(under, "frozen", None) is None and holds() is not True
    except Exception:  # noqa: BLE001 - it cannot say that anything may be done
        return True


def _word(said):
    """A reason as a plain word, whoever gave it."""
    return said if type(said) is str and said.isascii() and said.replace("_", "").isalnum() else "unknown"


class Beside:
    """For the length of one entry: no yes, no start and no result once somebody was read in a group seen gone, by
    whichever of the two makers (review 8204409884), or once either found something it cannot make out any more and
    does nothing further itself (review 8210249786). Each maker is handed the asking too, for both: with one each,
    what the first's finds while the second's yes is on its way out is known there. When the entry is over it stands
    in nobody's way: what is begun later goes by what is found then. But for one thing: an entry that was to take its
    groups away and did not get through with it (`retire`) stands in the way of these operations for good.

    Made before the entry reads or asks anything outside - what its own first askings show counts too - and put in
    `ending` before a maker is handed anything: however the entry is left, it is over (`end`)."""

    def __init__(self, supervisors, made_up, ending):
        self._supervisors, self._made_up, self._over = supervisors, made_up, False
        self._kept = False  # whether groups were to be taken away and not all of it is known to be done
        # What is asked of the version, its `void` and what notes the loads, once the makers are held to them (`takes`):
        # those, to the end.
        self._loaded = self._void = self._record = None
        self._taken = makers(supervisors)
        self._under = tuple(_under(maker) for maker in self._taken)
        self._before = turns(self._taken)
        ending.append(self)
        self._words = tuple(_words(under, count) for under, count in zip(self._under, self._before, strict=True))
        # What a maker goes by does not hang on whether what was loaded is asked about too (review 8213829098): it is
        # handed the judgment of both as of one moment here, and `takes` adds to it what it says of the version.
        stopped = [_stopped(under) for under in self._under]
        self._took = [_took(maker, lambda: self._asked(lambda: self._both(lambda: None, None)), made_up) for maker in self._taken]
        self._took = [took and not one for took, one in zip(self._took, stopped, strict=True)]
        if made_up is not True:  # what keeps none of its words where they are read at one moment is not gone by
            self._took = [took and words is not _SILENT for took, words in zip(self._took, self._words, strict=True)]

    def _asked(self, asking):
        """What the operations are answered: `asking` while the entry lasts, nothing once it is over - and that a group
        was kept, from when it was to be taken away until all of them are gone, however long after."""
        return "group_kept" if self._kept else None if self._over else asking()

    def back(self):
        for number, (maker, under) in enumerate(zip(self._taken, self._under, strict=True)):
            if _under(maker) is not under:
                return number  # others were put under it, and took nothing: as a maker put in another's place
        return turned_among(self._taken, self._before, self._supervisors, self._made_up)

    def takes(self, loaded):
        """Whether each of the makers took one asking more, for the length of the entry, and is where it was - and there is
        a record to go by: the one there is now, and no other later."""
        self._loaded, self._void = loaded, loaded.void
        self._record = _record(self._void)
        took = [_took(maker, lambda: self._asked(self._version), self._made_up) for maker in self._taken]
        return self._record is not None and all(took) and all(one is now for one, now in zip(self._taken, makers(self._supervisors), strict=True)) and self.amiss() is None

    def _version(self):
        """`_both`, with the version: by the record it was bound to. An asking that shows another by now, or none, is not
        taken for one that was never there - what it says is no longer what is noted. That is looked at with all the
        rest, at the end: it may come to that while the others are asked (review 8215869520)."""
        return "not_held" if self._record is None else self._both(self._void, self._record)

    def _both(self, void, record):
        """None while nothing is amiss with what was loaded and with either maker, or why not: judged as of one moment,
        the last before this is answered (review 8212551610).

        They are asked first, one after the other, in their own words. But whatever is asked first may have come to
        something else by the time the last has answered, however often they are gone round. So what each of them has
        noted is then looked at once more all together, in one expression that calls nothing: a refused load, a watch
        that is over, a freeze, a child left, somebody back in a group are each noted by whoever finds them as they are
        found, and there is no moment between the first and the last of these looks at which anything else is run. What
        is found later comes after this answer: what the answer is asked for is done at once upon it."""
        for asking in (void, self.void):
            if (why := asking()) is not None:
                return why
        (one, had), (other, had_too) = self._words
        try:
            if one._why is None and other._why is None and not one._owed and not other._owed and one._turned == had and other._turned == had_too \
                    and (record is None or (not record.odd and record.ended is None and sys.meta_path and sys.meta_path[0] is record._finder
                                            and record._finder._record is record and void.record is record and self._loaded.void is void)):
                return None
        except AttributeError:  # one of these is not there any more
            return "not_held"
        return void() or self.void() or "not_held"

    def last(self, source):
        """What an entry asks last of all, after every reading: before a run's registration is committed, before a
        permit is counted, before a result is given. The same as the makers do before each thing they do."""
        loaded = getattr(source, "loaded", None)
        if loaded is None and self._record is None:
            return self._both(lambda: None, None)
        if not stands(source):
            return "copy_changed"
        return self._version() if loaded is self._loaded else "not_held"

    def unfit(self, source, names, loaded):
        """Why a result that is made is not given, in an entry's words - `loaded`: what it says of the version - or None."""
        return None if self.last(source) is None else self._worded(source, names, loaded)

    def _worded(self, source, names, loaded):
        if not stands(source):
            return loaded
        return f"{loaded.partition(':')[0]}:not_held" if (amiss := self.amiss()) is None else f"{names[amiss[0]]}:{amiss[1]}"

    def retire(self, source, accounts, names, loaded, unless=lambda: None):
        """Take the groups of both supervisors' calls away, once all of both runs is booked (CASH-10C): (how many of
        each side's were, None) - or ((), why not), in an entry's words. `accounts` (`t0_entry.Accounts`): what this
        process wrote and confirmed of both runs, and whether the book holds it. `unless()`: why the entry would not
        have it done after all.

        Everything is asked of every call of both before the first group is touched: that nothing is amiss
        (`last`), that the record is the supervisor's own and settled, and that the book holds both runs' accounts as
        they were confirmed, all their lines among them (`Accounts.amiss`). A book that is wrong is so found with
        nothing done and nothing frozen. Then one group after the other, in the order they were made, `last` before
        each and both accounts, whole, read again as the operations ask for its line (`Handed.written`,
        `LinuxOps.retire` - which see to the rest: its own group, empty, its children waited for, the usage the
        line's). Each is asked for once. At the first no it ends there: that group and those after it stay as they
        are, and what was taken away before stays booked. When all are gone both accounts are looked up once more, in
        one state of the book and not one after the other: what the groups went on is still in it, or there is no
        result (`line_lost`, `account_differs`). What any of these looks found amiss of the book - or that one of them could
        not be taken - is kept by `accounts` and put in the book, whatever the next one says (review of 717257a). A no that
        is the machine's or this process's - a group that stays, a record that is another - is not: the book is right.

        However it ends short of that - a no, an interruption - the operations of both sides begin nothing further, in
        this entry or in one after it, whether what said no froze them or not (`_asked`, `untaken`): there are groups
        that were to go and stand, or it is not known what they went on, and a person is to look. Operations made
        anew on the machine find the groups and make none beside them.

        No group is taken away that no record of these runs names. Stand-ins that keep no word of their own and take
        none away, on both sides, are let by on a fixture's records alone: then the groups stay, and (None, None)
        says so. Operations that do keep such words (`LinuxOps`) and cannot take a group away are not, there either.
        This is work, and it goes before an entry's last reading; and it is no judgment of the result - what is
        found amiss as it is done, or after, is `unfit`'s to say, last of all."""
        self._kept = True
        if (why := unless()) is not None:
            return (), why
        able = [_takes_away(under) for under in self._under]
        if self._made_up is True and all(can is False and words is _SILENT for can, words in zip(able, self._words, strict=True)):
            self._kept = False
            return (None, None), None
        if able != [True, True]:
            return (), f"{names[0 if able[0] is not True else 1]}:group_kept:cannot_retire"
        if self.last(source) is not None:
            return (), self._worded(source, names, loaded)
        sides = []
        found = accounts.amiss()
        for number, (name, supervisor) in enumerate(zip(names, self._supervisors, strict=True)):
            try:
                handed = supervisor.handed
                calls = handed.records
                why = None if calls else "not_handed_out"  # (a whole run without a call there is not)
                for call in calls:
                    why = why or handed.amiss(call)
                if why is None and found is None and accounts.lines(number) != tuple(call.text() for call in calls):
                    why = "line_not_written"  # not the calls the run was settled with
            except Exception:  # noqa: BLE001 - no records, or none that can be asked
                why = "not_handed_out"
            if why is None and found is not None and found[0] == number:
                why = "line_not_written" if found[1] == "line_lost" else found[1]
            if why is not None:
                return (), f"{name}:group_kept:{_word(why)}"
            sides.append((handed, calls))
        for name, maker, under, (handed, calls) in zip(names, self._taken, self._under, sides, strict=True):
            for call in calls:
                if self.last(source) is not None:
                    return (), self._worded(source, names, loaded)
                try:
                    said = under.retire(call.group, handed.written(call, accounts.line))
                    if said is True and maker.exists(call.group) is not False:
                        said = "still_there"
                except Exception as failed:  # noqa: BLE001 - a refusal, or a look that broke: no crash of the entry's
                    said = getattr(failed, "code", None)
                if said is not True:
                    return (), f"{name}:group_kept:{_word(said)}"
        if (found := accounts.amiss()) is not None:
            return (), f"{names[found[0]]}:{found[1]}"
        self._kept = False
        return tuple(len(calls) for _, calls in sides), None

    def stays(self):
        """The book was found to be another than what was confirmed, whenever it was: what the groups were or are to be
        taken away on is not there, and as after a `retire` that did not get through nothing further is begun."""
        self._kept = True

    def untaken(self):
        """The number of the first supervisor whose maker did not take the asking, or would do nothing on it whatever it
        said (`_stopped`), or None. Then nothing is begun: the other may have taken it, and once this is over (`end`)
        that is in nobody's way."""
        return None if all(self._took) else self._took.index(False)

    def frozen(self):
        return frozen_among(self._taken, self._supervisors, self._made_up)

    def amiss(self):
        """(which, why) of the first of the two that nothing more may be begun or given beside, or None. From memory."""
        if (why := frozen_among(self._taken, self._supervisors, self._made_up)) is not None:
            return why[0], f"host_frozen:{why[1]}"
        return None if (whose := self.back()) is None else (whose, "group_back")

    def frozen_side(self, names, under=None, own=False):
        """Whose operations are frozen and why, in an entry's own words for the two, or None: a run that was refused or
        not gone on with for it is said to be so of that side, whichever was `under` way. That one is asked first: with
        one maker for both, what is frozen is its. With `own` it has words of its own for that, and is left them."""
        order = sorted(range(len(names)), key=lambda number: names[number] != under)
        for number in order:
            why = frozen_among(self._taken[number:number + 1], self._supervisors[number:number + 1], self._made_up)
            if why is not None:
                return None if own and names[number] == under else f"{names[number]}:host_frozen:{why[1]}"
        return None

    def void(self):
        return None if self._over or (why := self.amiss()) is None else why[1].partition(":")[0]

    def end(self):
        self._over = True


def light(source):
    """What the needed files are without reading them: for each declared path, the file it comes to and its size and
    times - and, where the source says how to ask what was loaded, that it stands. None when any cannot be asked,
    or what was loaded does not stand. The same answer twice is no proof the bytes are the same - they are read
    whole before each run - but a file put in another's place, written or touched in between gives another."""
    try:
        base, found = os.path.realpath(source.copy.root, strict=True), []
        for path in sorted({path for paths in source.expected.needed for path in paths}):
            if _inside(source.copy.root, path) is None:
                return None
            there = os.stat(os.path.join(base, *path.split("/")))
            if not stat.S_ISREG(there.st_mode):
                return None
            found.append((path, there.st_dev, there.st_ino, there.st_size, there.st_mtime_ns, there.st_ctime_ns))
        if getattr(source, "loaded", None) is not None:
            # CASH-09D (review 8197950186): what is loaded is one of the marks. The entries ask for the marks under
            # each registration's lock and before every permit, so a source loaded from elsewhere after the last
            # whole check - the bytes the same - is another mark there, and nothing more is registered or let go.
            # Only `None` - it stands - is a mark: a word is no answer to hold a later one to (review 8198938959).
            # The same word twice is twice amiss, not twice the same.
            if _loaded_light(source) is not None or not stands(source):
                return None
            found.append(("loaded", None))
        return tuple(found)
    except Exception:  # noqa: BLE001
        return None


def entry(stages, book, history, source, given, made_up, joint=together):
    """For an entry, before its first run is registered: (the joint check, a code or None, the files' light marks).

    With no source there is the joint check alone, and that is enough for a fixture's entry only: the project's
    gets `no_evidence`. With one, the list is gathered here and now - the same joint check, on the same reading of
    the records, inside it - and must be complete; for the project's entry it must be the project's too, in every
    line, and of a source verified apart from the caller - of which there is none: the project's entry begins nothing. Nothing gathered elsewhere or earlier is taken: there is nothing to hand in but the source. The marks
    are taken before the reading and after it, and must be the same."""
    if source is None:
        return joint(stages, book, history, made_up=made_up), None if made_up is True else "no_evidence", None
    if type(source) is not Source:
        return None, "no_evidence", None
    # Review 8186328298: an expectation, a copy and a host seen are all a caller's to make - five marks set True and
    # nothing marked simulated is no proof of where any of it is from. There is no source of the project's that is
    # verified apart from its caller, so the project's entry stops here, whatever it is handed, before anything is
    # read or registered. (`VERIFIED` is where such a source would be named; it is empty.)
    if made_up is not True and not any(source is one for one in VERIFIED):
        return joint(stages, book, history, made_up=made_up), "evidence:not_verified", None
    word = _loaded(source)  # judged whole before the marks are taken: they are the marks of what was judged
    before = light(source)
    found = gathered(stages, book, history, source.expected, source.copy, given, source.host, made_up=made_up)
    after = light(source)
    if found.joint is not None and not found.joint.clear:
        return found.joint, None, None  # said as the joint check says it
    if not found.complete:
        section, item, _, what, _ = found.gaps[0] if found.gaps else ("files", "listed", GAP, "not_complete", UNKNOWN)
        return found.joint, f"{section}:{item}:{what}", None
    if made_up is not True and found.project is not True:
        return found.joint, "evidence:not_the_project_s", None
    if word is not None:
        return found.joint, f"loaded:{word}", None  # the files are right and what runs is not known to be them
    if found.joint is None or before is None or before != after:
        return found.joint, "files:copy:changed_while_read", None
    return found.joint, None, after


def reread(source, number, held):
    """Before a later run is begun: its needed files read whole once more and held to what is expected of them, and
    all the files' marks to what they were. None when they stand; else a fixed code."""
    try:
        if light(source) != held or held is None:
            return "copy_changed"
        if _loaded(source) is not None:
            return "loaded_differs"  # CASH-09D: asked again before every later run, not only before the first
        wanted = {}
        for _, files in source.expected.held:
            for path, digest in files:
                if wanted.setdefault(path, digest) != digest:
                    return "copy_differs"
        loaded, faults = read_copy(source.copy, source.expected.needed)
        if faults[number] or dict(loaded[number]) != {path: wanted.get(path) for path in source.expected.needed[number]}:
            return "copy_differs"
        return None if light(source) == held else "copy_changed"
    except Exception:  # noqa: BLE001
        return "copy_differs"
