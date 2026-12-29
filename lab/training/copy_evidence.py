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
import os
import stat
from dataclasses import dataclass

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
