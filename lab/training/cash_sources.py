"""CASH-03A, first part: from a derived source to the seed that is really used, and back.

Issue #1, comment 8142605557. NOT RELEASED: nothing here deals, trains or
measures; it names random sources and checks them.

`evaluation_report.source` derives a 64-bit value from a root, a purpose and
a path. A seed that the referee, the records and the roles take is a whole
number below 2**63, so half of the derived values cannot be used as they
are - `training_sources(1, "hand-63")` gives the deal 11013015225519973353.
The rule here, fixed and replayable:

    seed = derived >> 1          the high 63 bits; nothing is cut off below
                                 a word's width and nothing is taken modulo

Two derived values that differ in their lowest bit alone give one seed. That
is not mended by choosing another: every seed of a plan is held against
every other before anything is dealt, and a plan with two alike - or with a
seed that another partition uses - is refused.

A `Source` carries what it was derived from (root, purpose, path), the
derived value and the seed; `verified` derives it again from the first three
and compares. A record that names a source can so be replayed from the
name, and a seed that was put there by hand, shortened or swapped is seen.
"""

import hashlib
from dataclasses import dataclass
from random import Random

from .evaluation_report import LINEUPS, PURPOSES, source

SEATS = 6
_DERIVED = 2**64
SEED_LIMIT = 2**63  # a seed is below this: what the records, the roles and the referee take


class BadSource(Exception):
    """The source cannot be named or used; `code` says why."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def seed_of(derived: int) -> int:
    """The seed that a derived value stands for. No other rule: not a remainder, not the low bits."""
    if type(derived) is not int or not 0 <= derived < _DERIVED:
        raise BadSource("bad_derived")
    return derived >> 1


@dataclass(frozen=True)
class Source:
    root: int
    purpose: str
    path: tuple
    derived: int
    seed: int


def derive(root: int, purpose: str, *path) -> Source:
    try:
        derived = source(root, purpose, *path)
    except ValueError:
        raise BadSource("bad_source") from None
    return Source(root, purpose, tuple(path), derived, seed_of(derived))


def verified(given) -> bool:
    """Whether `given` is a source whose derived value and seed are the ones its name gives - derived anew."""
    try:
        return type(given) is Source and type(given.path) is tuple and derive(given.root, given.purpose, *given.path) == given \
            and all(type(x) is int for x in (given.derived, given.seed))
    except BadSource:
        return False


def hand_sources(root: int, purpose: str, label, seats: int = SEATS) -> dict:
    """The sources of one hand played at a table of its own: its deal, and a stream for each seat."""
    return {"deal": derive(root, purpose, label, "deal"),
            "streams": tuple(derive(root, purpose, label, "seat", seat) for seat in range(seats))}


def flat(hands) -> list:
    """Every source of the hands given, deals first within each hand."""
    return [one for hand in hands for one in (hand["deal"], *hand["streams"])]


def plan_error(mine, others=(), taken=()):
    """Why these sources may not be used together, or None.

    `mine`: the sources of one side's plan. `others`: the sources of every other partition. `taken`: seeds that are
    in use besides - the roles' own. Each of `mine` must be what its name derives; no two of them may give one
    seed, whatever they are for - a deal's seed that is also a seat's stream is refused like two deals alike; and
    none may be a seed of `others` or of `taken`."""
    # What is judged is what was given, held once: a list or a tuple. Anything that can be read a single time - an
    # iterator, a generator - would be used up by the first check and found empty by the next (review 8143245395).
    if any(type(given) not in (list, tuple) for given in (mine, others, taken)):
        return "bad_container"
    mine, others, taken = tuple(mine), tuple(others), tuple(taken)
    if not mine or not all(verified(one) for one in (*mine, *others)):
        return "source_not_derived"
    if any(type(seed) is not int or not 0 <= seed < SEED_LIMIT for seed in taken):
        return "bad_taken"
    if len({one.seed for one in mine}) != len(mine):
        return "source_collision"
    if {one.seed for one in mine} & ({one.seed for one in others} | set(taken)):
        return "source_shared"
    return None


def evaluation_sources(root: int, groups: dict, hands: int = 0) -> list:
    """Every source that `root` derives outside the training: the three other partitions - screening, evaluation,
    sealed - each lineup, group and starting seat. `groups` is {lineup: [group, ...]}, lists or tuples.

    With the training's own sources as `mine`, `plan_error(mine, evaluation_sources(...))` holds all four apart.

    `hands` (CASH-03C): a group's hands are dealt one after another from sources of their own - hand n of a group
    from (lineup, group, "deal", n), n from 1 - and with `hands` given those are among the sources returned. The
    seed really used is, as everywhere, `derived >> 1`: of a deal and of a stream alike."""
    if type(hands) is not int or not 0 <= hands <= 10**6:
        raise BadSource("bad_hands")
    if type(groups) is not dict or set(groups) - set(LINEUPS) or any(type(numbers) not in (list, tuple) for numbers in groups.values()):
        raise BadSource("bad_groups")
    found = []
    for purpose in PURPOSES:
        if purpose == "training":
            continue
        for lineup, numbers in groups.items():
            for group in numbers:
                found.append(derive(root, purpose, lineup, group, "deal"))
                found.extend(derive(root, purpose, lineup, group, "deal", n) for n in range(1, hands + 1))
                for seat in range(SEATS):
                    found.append(derive(root, purpose, lineup, group, "tested", seat))
                    found.extend(derive(root, purpose, lineup, group, "opponent", seat, n) for n in range(5))
    return found


def stream_mark(generator) -> str:
    """The name of the state a random stream is in. Two generators with one mark give the same numbers from here on."""
    return hashlib.sha256(repr(generator.getstate()).encode()).hexdigest()


def fresh_mark(seed: int) -> str:
    """The mark of the stream that `seed` starts, before anything is drawn from it."""
    if type(seed) is not int:
        raise BadSource("bad_seed")
    return stream_mark(Random(seed))
