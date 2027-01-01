"""CASH-04B: one call of a run's step handed to a worker that shares nothing with the caller but text.

Issue #1, comment 8153211340. NOT RELEASED: there is no host here, and nothing in this module starts a process.
The tests hand `CgroupSystem` a made-up host that runs the worker in this process, from the text alone.

A run's step was handed to the supervisor as a bound method - the run itself, with its tables, its agents and its
connections. A process of its own can be handed none of that. What goes across here, both ways, is one text:

  out   an `Order`: what the run was made with (its plan, in plain values), the path of the book, the paths of each
        table's store and ledger, every receipt taken over so far, and what this call is asked for;
  back  the `Receipt` of what the call did (`cash_scenarios.Receipt`).

`pack` writes plain values and nothing else: None, True, False, whole numbers, exact fractions, text, lists,
tuples, dicts, a namespace of such, and the few fixed record types named in `_RECORDS` - with what the books
answer when a table is settled (`Settled`, and its seats' scores where the cash-game chain is part of the
checkout), every field of it and its fractions as they are. A callable, a connection, a file, a number that is
neither whole nor a fraction, a type that is not named: `BadWire`. `unpack` builds new objects from the text;
nothing it makes is the caller's. A text that says one thing twice - a name given two values, at any depth - is
no text of this module's (review 8154514861).

An order names each table's files twice: by path, for the worker to open, and by what the caller's own open store
and ledger are on disk (device and file number). `Handing` holds the paths against its run's books before it
starts anything, and the worker holds what it opened against the order before it asks for a permit: the paths in
another order, a pair of another table's, one file under two names - no permit, nothing written.

`work(text, permit)` is the worker: it makes a run of its own from the order - new tables, new agents, a
connection of its own to the book and to every store - takes over the receipts in order (each hand of them dealt
again and found the same, none of them written again), does the one call, and gives the receipt back as text. It
has no permit of its own: every hand is asked of `permit`, which is the caller's, one hand at a time.

`Handing` is the supervisor a run is given in its supervisor's place (inside the run's own relay): it writes the
order, has the inner supervisor start the worker by its fixed name `WORK` - a name, not a function - with that
text, and reads the receipt. What it cannot read as a receipt is handed on as no receipt: the run's relay fails the
run, the permits given stay booked, and no other call is made. Nothing is done again on its own account.
"""

import copy
import dataclasses
import hashlib
import importlib
import json
import os
import sqlite3
import types
import urllib.parse
import weakref
from fractions import Fraction

from agents.seat_policy import Snapshot
from database.referee_rebuy_ledger import Settled
from database.referee_session import MATCHED, check_session
from engine.game_engine import Rules

from .cash_flow import FlowError, opened_as_told, opens_as
from .cash_scenarios import Receipt, Scenario, ScenarioRun, _file_of, scenario_sources
from .evaluation_run import EvaluationRun, tables
from .group_supervisor import Unsupervisable
from .t0_entry import run_in_progress
from .table_run import MADE as _TABLE_MADE
from .table_run import TableRun
from .trial_guard import HAND_LIMIT, Roles, Supervised

FORMAT = "cash-chunk/1"
WORK = "training.chunk_handover:work"  # the one entry a host may start for an order
_LIMIT = 64 * 1024 * 1024  # characters of one text


class BadWire(Exception):
    """The value is not plain, or the text is not a value this module wrote. Carries a fixed code only."""


@dataclasses.dataclass(frozen=True)
class Order:
    kind: str  # training | evaluation
    made: dict  # what the run is made with, by the names of `_MADE[kind]`
    run_id: str
    trial_id: str
    book_path: str  # the trial book: the worker reads it by a connection of its own
    books: tuple  # (store path or None, ledger path or None) of each table, in order
    files: tuple  # ((device, file number) or None, the same of the ledger) of each table: what the caller's own are
    receipts: tuple  # the text of every receipt taken over so far, in order
    request: int
    train_seeds: tuple
    train_opponents: tuple
    # CASH-05B: (tables settled, the table of each permit given for them) the receipts start from. The tables before
    # that are the caller's, confirmed by it; the worker does not deal them again.
    resume: tuple = (0, ())


_RECORDS = {one.__name__: one for one in (Rules, Snapshot, Scenario, Roles, Receipt, Order, Settled)}
_MADE = {"training": ("root", "scenarios", "roles", "groups", "evaluation_hands"),
         "evaluation": ("manifest", "snapshots", "rules", "plans", "roles"), "table": _TABLE_MADE}


def _records():
    """The record types that may cross; with the feed plan of the cash-game chain where that is part of the checkout."""
    try:  # by name, when they are asked for: they are no part of this branch
        FeedPlan = importlib.import_module("database.cash_feed").FeedPlan
        SeatScore = importlib.import_module("database.cash_reconcile").SeatScore
    except ImportError:
        return _RECORDS
    return {**_RECORDS, "FeedPlan": FeedPlan, "SeatScore": SeatScore}


def _plain(value, records, depth=0):
    if depth > 40:
        raise BadWire("too_deep")
    kind = type(value)
    if value is None or kind in (bool, int, str):
        return value
    step = depth + 1
    if kind is list:
        return [_plain(one, records, step) for one in value]
    if kind is tuple:
        return {"#": "tuple", "v": [_plain(one, records, step) for one in value]}
    if kind is dict:
        return {"#": "dict", "v": [[_plain(key, records, step), _plain(one, records, step)] for key, one in value.items()]}
    if kind is Fraction:  # exact: the two whole numbers it is
        return {"#": "fraction", "v": [value.numerator, value.denominator]}
    if kind is types.SimpleNamespace:
        return {"#": "names", "v": {name: _plain(one, records, step) for name, one in vars(value).items()}}
    if records.get(kind.__name__) is kind:
        return {"#": kind.__name__, "v": {field.name: _plain(getattr(value, field.name), records, step)
                                          for field in dataclasses.fields(value)}}
    raise BadWire("not_plain")  # a function, a connection, a number that is not whole, a type that is not named


def pack(value) -> str:
    """The text of a plain value. BadWire for anything else."""
    try:
        text = json.dumps({"format": FORMAT, "value": _plain(value, _records())}, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=True, allow_nan=False)
    except BadWire:
        raise
    except Exception:  # noqa: BLE001 - a key that is not text, a value that cannot be walked
        raise BadWire("not_plain") from None
    if len(text) > _LIMIT:
        raise BadWire("too_long")
    return text


def _made(value, records, depth=0):
    if depth > 40:
        raise BadWire("too_deep")
    kind = type(value)
    if value is None or kind in (bool, int, str):
        return value
    step = depth + 1
    if kind is list:
        return [_made(one, records, step) for one in value]
    if kind is not dict or set(value) != {"#", "v"} or type(value["#"]) is not str:
        raise BadWire("bad_text")
    tag, held = value["#"], value["v"]
    if tag == "tuple" and type(held) is list:
        return tuple(_made(one, records, step) for one in held)
    if tag == "fraction":
        if type(held) is not list or [type(x) for x in held] != [int, int] or held[1] < 1:
            raise BadWire("bad_text")
        found = Fraction(*held)
        if [found.numerator, found.denominator] != held:
            raise BadWire("bad_text")  # one number has one text: lowest terms
        return found
    if tag == "dict" and type(held) is list and all(type(pair) is list and len(pair) == 2 for pair in held):
        found = {}
        for key, one in held:
            key = _made(key, records, step)
            if key in found:
                raise BadWire("bad_text")
            found[key] = _made(one, records, step)
        return found
    if type(held) is not dict or any(type(name) is not str or not name.isidentifier() or name.startswith("_") for name in held):
        raise BadWire("bad_text")
    fields = {name: _made(one, records, step) for name, one in held.items()}
    if tag == "names":
        return types.SimpleNamespace(**fields)
    if tag not in records or set(fields) != {field.name for field in dataclasses.fields(records[tag])}:
        raise BadWire("bad_text")
    return records[tag](**fields)


def _no_floats(text):
    raise BadWire("bad_text")


def _once(pairs):
    """An object of the text as a dict - when no name in it is given twice."""
    found = dict(pairs)
    if len(found) != len(pairs):
        raise BadWire("bad_text")  # which of the two is meant cannot be told: neither is taken
    return found


def unpack(text):
    """The value a text of `pack` holds, made anew. BadWire for any other text."""
    if type(text) is not str or len(text) > _LIMIT:
        raise BadWire("bad_text")
    try:
        held = json.loads(text, parse_float=_no_floats, parse_constant=_no_floats, object_pairs_hook=_once)
        if type(held) is not dict or set(held) != {"format", "value"} or held["format"] != FORMAT:
            raise BadWire("bad_text")
        return _made(held["value"], _records())
    except BadWire:
        raise
    except Exception:  # noqa: BLE001 - not JSON, a record its type refuses, a key that cannot be one
        raise BadWire("bad_text") from None


def _on_disk(path):
    found = os.stat(path)
    return (found.st_dev, found.st_ino)


def _stat(path):
    """What a database file is on disk without its being opened: the file and, where there is one, its write-ahead
    log and its rollback journal - which file and how long (not when written: a store is written to, to no
    change, by being opened). Opening and closing the file itself, to read it, lets go of every lock this process
    holds on it (review 8167235565): the locks of the connections that are using it."""
    found = []
    for name in (path, path + "-wal", path + "-journal"):
        try:
            one = os.stat(name)
        except FileNotFoundError:
            if name == path:
                raise
            found.append(None)
            continue
        found.append((one.st_dev, one.st_ino, one.st_size))
    return tuple(found)


def _light(path):
    """Which file a database file is and when it was last written to or put there, without its being opened or
    read (review 8178472751): the file, its write-ahead log and its rollback journal - which, how long, when
    written and (but for the log) when changed. Anyone's commit moves it, in either journal mode, and so does
    another file put at the path, or the same one put back."""
    found = []
    for name in (path, path + "-wal", path + "-journal"):
        try:
            one = os.stat(name)
        except FileNotFoundError:
            if name == path:
                raise
            found.append(None)
            continue
        # The log's own "changed" moves when a reader opens the file, to no change of it: not taken. A commit to
        # the log makes it longer or writes into it.
        found.append((one.st_dev, one.st_ino, one.st_size, one.st_mtime_ns, None if name.endswith("-wal") else one.st_ctime_ns))
    return tuple(found)


def _raw(path):
    """What a database file is and holds now (review 8166177579): what `_stat` says of it, and its every page as it
    is committed, read on a connection opened for the reading and closed after - not on one held from before,
    which with a statement left open goes on seeing the file as it was when that began. The file is never opened
    but by SQLite, which keeps this process's locks on it whole (review 8167235565); and a page read is the page,
    the count of changes at its head with it - a row written over with itself is a change."""
    db = sqlite3.connect("file:" + urllib.parse.quote(path) + "?mode=rw", uri=True)
    try:
        db.execute("SELECT count(*) FROM sqlite_master").fetchone()  # the file as it stands, read before it is copied
        return (_stat(path), hashlib.sha256(db.serialize()).hexdigest())
    finally:
        db.close()


def _path_of(held):
    """The path of the file a store or ledger was opened on."""
    files = [path for _, name, path in held._db.execute("PRAGMA database_list").fetchall() if name == "main"]
    if len(files) != 1 or not files[0]:
        raise OSError("no main database")
    return files[0]


def _looked(path, query):
    """One answer of the file at `path` as it is committed now, on a connection opened for it and closed after
    (review 8166177579) - not one held from before. A path with no file is not made one."""
    db = sqlite3.connect("file:" + urllib.parse.quote(path) + "?mode=rw", uri=True)
    try:
        return db.execute(query).fetchone()[0]
    finally:
        db.close()


class _Fresh:
    """A table's store and ledger opened anew from their paths, for one reading, and closed after it."""

    def __init__(self, pair):
        self._pair, self._opened = pair, []

    def __enter__(self):
        store_path, ledger_path = self._pair
        _on_disk(store_path), _on_disk(ledger_path)  # before anything is opened: opening may make a file
        store = importlib.import_module("database.hand_store").HandStore(store_path)
        self._opened.append(store)
        ledger = importlib.import_module("database.cash_ledger").CashLedger(ledger_path)
        self._opened.append(ledger)
        return store, ledger

    def __exit__(self, *failed):
        for held in self._opened:
            held.close()
        return False


def _open_pair(pair, files, opened):
    """A table's store and ledger, opened anew from their paths and held against what the order says they are.
    Whatever is opened is put in `opened` at once: it is the caller's to close, however this ends."""
    if type(pair) is not tuple or len(pair) != 2 or type(files) is not tuple or len(files) != 2:
        raise FlowError("bad_order")
    if pair == (None, None) and files == (None, None):
        return (None, None), None  # a table with neither (the stand-in path)
    if any(type(path) is not str for path in pair) or any(type(one) is not tuple for one in files):
        raise FlowError("bad_order")
    try:
        cash_ledger = importlib.import_module("database.cash_ledger")
        HandStore = importlib.import_module("database.hand_store").HandStore
    except ImportError:
        raise FlowError("stores_missing") from None  # the cash-game chain is not part of this checkout
    try:
        if (_on_disk(pair[0]), _on_disk(pair[1])) != files:  # before anything is opened: opening may make a file
            raise FlowError("books_differ")
        store = HandStore(pair[0])
        opened.append(store)
        ledger = cash_ledger.CashLedger(pair[1])
        opened.append(ledger)
        if (_file_of(store), _file_of(ledger)) != files:
            raise FlowError("books_differ")
    except FlowError:
        raise
    except Exception:  # noqa: BLE001 - a path that is none, a file that is no store
        raise FlowError("books_differ") from None
    return (store, ledger), cash_ledger


def shown(text, files):
    """The word a worker asks every permit with, and the caller holds it to (review 8155082574): the order as it
    was read, to the letter, and the file of every table's store and ledger as it was opened, in the order's order.
    An order changed on its way - two tables' paths and files changed about together - is another word, and so is
    a store that is another file than the caller's."""
    return hashlib.sha256(pack((text, tuple(files))).encode()).hexdigest()


def _files_of(books):
    """The file each table's store and ledger really is, as it is open: `(None, None)` for a table with neither."""
    return tuple((None, None) if tuple(pair) == (None, None) else (_file_of(pair[0]), _file_of(pair[1])) for pair in books)


def _flows_of(run):
    return [run._flow] if type(run) is TableRun else run._flows


class _Fixed:
    """Where each table of a worker's run settles, fixed when the run is made from the order (review 8191179345):
    the plan the order gives it - its accounts, seat by seat - the store and the ledger opened for its place, the
    files the order says they are, and the interface. Held apart from the tables. A table is asked about before
    each permit that is its turn, and again at the writing itself, where it writes by what is held here and not by
    what it then holds; a table that holds anything else writes nothing."""

    def __init__(self, run, books, files, api, plans):
        flows = _flows_of(run)
        if len(flows) != len(books) or len(files) != len(books) or len(plans) != len(books):
            raise FlowError("bad_order")
        self._run, self._flows = run, list(flows)  # the very tables made from the order: no other is gone on with
        # the plan and the schedule of each as the order says them (review 8195947181), not as the table holds them
        self._held = [(copy.deepcopy(plan), pair[0], pair[1], api, tuple(file), tuple(seeds))
                      for pair, file, (plan, seeds) in zip(books, files, plans, strict=True)]
        for at, flow in enumerate(flows):
            if not self._same(at, flow):
                raise FlowError("books_differ")
            flow._bound = self.bound

    def _same(self, at, flow):
        plan, store, ledger, api, files, seeds = self._held[at]
        if flow is not self._flows[at] or [(type(seed), seed) for seed in flow._seeds] != [(type(seed), seed) for seed in seeds]:
            return False
        there = (None, None) if (store, ledger) == (None, None) else (_file_of(store), _file_of(ledger))
        return type(flow._books[0]) is type(plan) and flow._books[0] == plan and flow._books[1] is store and flow._books[2] is ledger \
            and flow._books[3] is api and there == files

    def bound(self, flow):
        at = next(number for number, one in enumerate(_flows_of(self._run)) if one is flow)
        if not self._same(at, flow):
            raise ValueError("inputs_changed")
        plan, store, ledger, api, _, _ = self._held[at]
        return (copy.deepcopy(plan), store, ledger, api)

    def in_turn(self):
        """The table whose turn it is settles where it was fixed to: asked before each permit, of that one table."""
        try:
            flows = _flows_of(self._run)
            at = 0 if type(self._run) is TableRun else self._run.done
            return at >= len(flows) or self._same(at, flows[at])
        except Exception:  # noqa: BLE001
            return False


def _run_of(order, opened):
    """A run of the worker's own, made from the order and standing where its receipts leave it."""
    if type(order) is not Order or order.kind not in _MADE or type(order.made) is not dict \
            or tuple(order.made) != _MADE[order.kind] or type(order.books) is not tuple or type(order.receipts) is not tuple \
            or type(order.files) is not tuple or len(order.files) != len(order.books) \
            or any(type(x) is not str or not x for x in (order.run_id, order.trial_id, order.book_path)):
        raise FlowError("bad_order")
    pairs = [_open_pair(pair, files, opened) for pair, files in zip(order.books, order.files, strict=True)]
    api = next((api for _, api in pairs if api is not None), None)
    books, path = [pair for pair, _ in pairs], order.book_path
    live = lambda run_id, trial_id: run_in_progress(path, run_id, trial_id)
    made = order.made
    if order.kind == "table":  # CASH-05A: the one table of a `FullFlow`
        run = TableRun(*(made[name] for name in _TABLE_MADE[:-1]), books, api, run_id=order.run_id, trial_id=order.trial_id, live=live,
                       hero_may_bust=made["hero_may_bust"])
    elif order.kind == "training":
        run = ScenarioRun(made["root"], made["scenarios"], made["roles"], made["groups"], books, api, run_id=order.run_id,
                          trial_id=order.trial_id, live=live, evaluation_hands=made["evaluation_hands"])
    else:
        run = EvaluationRun(made["manifest"], made["snapshots"], made["rules"], made["plans"], made["roles"], books, api,
                            run_id=order.run_id, trial_id=order.trial_id, live=live)
    said = _said_of(order.kind, made)
    if order.kind == "table":  # its table is there before it is prepared: said now, from the order, and held to in the preparing
        opens_as(run.flow, **said[0])
    if code := run.prepared():
        raise FlowError(code)
    flows = _flows_of(run)
    if len(flows) != len(said):
        raise FlowError("order_differs")
    for flow, one in zip(flows, said, strict=True):
        opens_as(flow, **one)
        if not opened_as_told(flow, seated=flow._deal is not None and not flow._hands):
            raise FlowError("order_differs")
    plans = [(plan, one["seeds"]) for (plan, _), one in zip(laid_of(order.kind, made), said, strict=True)]
    run._fixed = _Fixed(run, books, order.files, api, plans)  # before any receipt is taken over: the tables gone on with are held too
    if type(order.resume) is not tuple or len(order.resume) != 2:
        raise FlowError("bad_order")
    if order.resume != (0, ()) and run._resume(*order.resume) is not None:
        raise FlowError("order_differs")
    for text in order.receipts:  # in order; each hand dealt again here and found the same, nothing written again
        try:
            receipt = unpack(text)
        except BadWire:
            raise FlowError("bad_order") from None
        if run._take(receipt) is not None:
            raise FlowError("order_differs")
    return run


def work(text, permit) -> str:
    """The worker's whole task: the order's one call, on a run made here from the order; the receipt as text.

    Every hand is asked of `permit` first, one at a time - the caller's, across whatever the two are apart by.
    Raises (a fixed code) when the order is none, when the run it describes cannot be made or does not stand where
    its receipts say, when its files are not the caller's, or when the call fails; the host says of that only that
    the worker failed. Whatever it opened is closed before it answers, however it ends - and a store that will not
    close is a call that failed, whatever the call did (review 8154514861)."""
    try:
        order = unpack(text)
    except BadWire:
        raise FlowError("bad_order") from None
    if not callable(permit):
        raise FlowError("bad_order")
    opened, done, shut = [], None, True
    try:
        run = _run_of(order, opened)
        word = shown(text, _files_of(run._books))  # what this worker read and what it has open, said with every question
        fixed = run._fixed

        def asked():
            if not fixed.in_turn():
                raise FlowError("inputs_changed")  # no permit is asked for a table that would write elsewhere
            return permit(word)

        done = pack(run._chunk(order.request, order.train_seeds, order.train_opponents, asked))
    except BadWire:
        raise FlowError("bad_receipt") from None
    finally:
        for held in opened:
            try:
                held.close()
            except Exception:  # noqa: BLE001 - the others are still closed
                shut = False
    if not shut:
        raise FlowError("close_failed")
    return done


def made_of(run):
    """(kind, what `run` was made with), in plain values - what `Order.made` carries."""
    if type(run) is ScenarioRun:
        return "training", {"root": run._root, "scenarios": run._scenarios, "roles": run._roles, "groups": run._groups,
                            "evaluation_hands": run._evaluation_hands}
    if type(run) is EvaluationRun and run._given is not None:
        manifest, snapshots, rules, plans = run._given
        return "evaluation", {"manifest": manifest, "snapshots": snapshots, "rules": rules, "plans": plans, "roles": run._roles}
    if type(run) is TableRun:
        return "table", dict(run._made)
    raise BadWire("not_plain")


_SENT = weakref.WeakKeyDictionary()  # for each run handed over, its last order as it was read back - kept here, not on the run


def _said_of(kind, made):
    """What each table of a run an order describes opens as, worked out from the order alone."""
    if kind == "table":
        return [{"table": made["table"], "funding": made["funding"], "button": made["button"], "rules": made["rules"],
                 "lineup": made["lineup"], "streams": made["streams"], "hero": made["hero"], "seeds": made["roles"].train_seeds}]
    if kind == "training":
        found = []
        for one in made["scenarios"]:
            mine = scenario_sources(made["root"], one)
            found.append({"table": one.table, "funding": one.funding, "button": one.button, "rules": one.rules, "lineup": one.lineup,
                          "streams": tuple(stream.seed for stream in mine["streams"]), "hero": one.hero, "seeds": (mine["deal"].seed,)})
        return found
    return [{name: one[name] for name in ("table", "funding", "button", "rules", "lineup", "streams", "hero", "seeds")}
            for one in tables(made["manifest"], made["snapshots"], made["rules"], made["plans"])]


def laid_of(kind, made):
    """The (plan, funding) of each table of what an order says a run is made with."""
    if kind == "table":
        return [(made["plan"], made["funding"])]
    if kind == "training":
        return [(one.plan, one.funding) for one in made["scenarios"]]
    return [(one["plan"], one["funding"]) for one in tables(made["manifest"], made["snapshots"], made["rules"], made["plans"])]


def _to_the_letter(records):
    """Records as they are held to be compared: every word of each with what kind of value it is (review
    8168972633) - 1 is not True and 250000.0 not 250000, though each equals the other."""
    return [tuple(sorted((repr(name), type(value).__qualname__, repr(value)) for name, value in dict(one).items())) for one in records]


_MOST_CALLS = HAND_LIMIT + 1  # of one run: every call but the last has a permit or ends the trial


def _pinned(inner):
    """What there is of a supervisor's calls, taken down word for word: its lines (`records`) and, where it hands any out,
    its records of them (`handed`, CASH-10B). Plain values, and names that are looked up without a call."""
    handed = getattr(inner, "handed", None)
    return (tuple(tuple(dict(one).items()) for one in inner.records),
            () if handed is None else tuple((type(one), tuple((name.name, getattr(one, name.name)) for name in dataclasses.fields(one)))
                                            for one in handed.records))


def _alike(now, was):
    return now is was or (type(now) is type(was) and now == was)  # 1 is not True


def _as_pinned(inner, held):
    """Whether that is what there is now: as many, in that order, each with those words and no other, each word the same and of
    the same kind - whoever changed it, and whatever object stands there. It reads memory and nothing else, and has an end
    that is known beforehand: no more than `_MOST_CALLS` calls, each word of each compared once, and none when there is
    another number of them."""
    lines, records = held
    if max(len(lines), len(records)) > _MOST_CALLS or type(inner.records) is not list or len(inner.records) != len(lines):
        return False
    for one, was in zip(inner.records, lines, strict=True):
        if type(one) is not dict or len(one) != len(was) or any(name not in one or not _alike(one[name], value) for name, value in was):
            return False
    handed = getattr(inner, "handed", None)
    there = () if handed is None else handed.records
    return len(there) == len(records) and all(
        type(one) is kind and all(_alike(getattr(one, name), value) for name, value in words) for one, (kind, words) in zip(there, records, strict=True))


class Handing:
    """The supervisor a run is given: each call of its step is an order to a worker started by name.

    `inner` is the supervisor that really starts and measures (`GroupSupervisor`); `book_path` the trial book;
    `books` the path of each table's store and ledger - `(None, None)` for a table with neither. The run still
    takes every receipt over itself (its own relay does), dealing its hands again from what it had confirmed.

    Before anything is started the paths are held against the run's own books, table by table: each path must be
    the very file the run's store, and its ledger, has open. If not, nothing is started and the call is one that
    failed - no permit asked, nothing written, the run failed by its relay."""

    def __init__(self, inner, book_path, books):
        self._inner, self._run, self._book_path, self._books = inner, None, book_path, tuple(books)
        self._last = None  # the receipt of the last call, as it was held to the books
        self._stood = None  # where every table's books stood then: `_counts`, kept from call to call
        # What the supervisor that starts and measures is the supervisor of, as it was when the run was handed this
        # one (review 8163540338): the entry holds that to its plan before anything is begun, and it is held to
        # here at every call, with every permit, and when a call comes back - a supervisor that is another task's,
        # version's or run's by then starts nothing more, and what it brings back is not taken.
        self._named = self._names()
        # ... and what it is held to from its first call on (review 8164316715): the files its paths were when that
        # call was handed on, and every record its supervisor has made of a call of this run, each as it was made.
        self._pinned, self._seen, self._spare = None, [], None
        self._held = ((), ())  # ... and the same word for word, to be asked after when nothing may take long (`still`)
        self._made = None  # what the first order said the run is made with, to the letter
        try:
            # ... the files, from here: what the paths are as this supervisor is made, before any check of them
            # and any call (review 8165272768) - a path looked up again later says what is there then.
            self._pinned = self._on_disk()
        except Exception:  # noqa: BLE001
            # Paths whose files could not be told when it was made are held to nothing (review 8166177579): this
            # supervisor starts no call, now or when they can be told.
            self._pinned = False

    def intact(self):
        """Whether what this supervisor confirmed still stands (review 8164316715): every path is the file it was
        at the first call - not another put in its place, not gone - and the records of the calls before are the
        records that were made of them, all of them, in their order."""
        try:
            if self._pinned is False or self._on_disk() != self._pinned:
                return False
            records = self._inner.records
            return len(records) == len(self._seen) and _to_the_letter(records) == self._seen
        except Exception:  # noqa: BLE001
            return False

    def still(self):
        """Whether the records of its calls are the ones that were made of them, asked when what is done is counted to nobody
        (review of f0d9629): that there are as many says nothing of one that was altered, replaced, moved, or taken out
        for another. `intact` writes every word of every record down and looks at the files, and is asked where that is
        counted. This only compares what is in memory, and there is a most to it (`_as_pinned`). Whose supervisor it is, is
        in memory too: its task, version and run, and the run of the system that makes its groups."""
        try:
            return self._pinned is not False and self._named is not None and self._names() == self._named and _as_pinned(self._inner, self._held)
        except Exception:  # noqa: BLE001
            return False

    def _on_disk(self):
        return tuple((None, None) if pair == (None, None) else (_on_disk(pair[0]), _on_disk(pair[1])) for pair in self._books)

    def _names(self):
        try:
            names = tuple(getattr(self._inner, name) for name in ("task", "version", "run_id"))
            # ... down to the system that really makes the groups (review 8175502618): a supervisor whose system is
            # another run's is not this run's supervisor, whatever it is called itself - at every call and permit.
            system = getattr(self._inner, "system", None)
            if system is not None and system.run_id != names[2]:
                return None
        except Exception:  # noqa: BLE001
            return None
        return names if all(type(name) is str and name for name in names) else None

    def _recorded(self, said, wall_left):
        """Take the supervisor's record of the call that has just come back into what is held: True; "unmeasured"
        where what the call used and whether what it started is gone is not known; False where it is known and the
        call is no call of this run's all the same.

        First, and whatever else is wrong (review 8168442794), the call's own record: one and no more (review
        8165272768), with every word a record has (review 8167235565), and saying of the call what the supervisor
        answered of it - how it ended, that its group is gone, what it used, a time it lasted that is a count
        (review 8166177579) and within what the call was given (review 8167235565). Then that it is this run's,
        task's and version's, the records before it as they were, and the files the files."""
        try:
            records = [dict(one) for one in self._inner.records]
            added = records[len(self._seen):]
            keys = ("task", "version", "run_id", "ended", "group_gone", "cpu_us", "least_cpu_us", "wall_us")
            if len(added) != 1 or any(name not in added[0] for name in keys):
                return "unmeasured"
            one = added[0]
            if type(said) is Supervised and (one["ended"] != said.ended or one["group_gone"] is not said.group_gone
                                             or type(one["cpu_us"]) is not int or type(one["least_cpu_us"]) is not int
                                             or not one["cpu_us"] == one["least_cpu_us"] == said.cpu_us
                                             or type(one["wall_us"]) is not int or one["wall_us"] < 0
                                             or type(wall_left) is not int or one["wall_us"] > wall_left):
                return "unmeasured"
        except Exception:  # noqa: BLE001 - records that cannot be read at all
            return "unmeasured"
        try:
            letters, held = _to_the_letter(records), _pinned(self._inner)
            if held[0] != tuple(tuple(line.items()) for line in records):
                return False  # changed as it was read
            if tuple(one[name] for name in ("task", "version", "run_id")) != self._named or letters[:len(self._seen)] != self._seen \
                    or self._pinned is False or self._on_disk() != self._pinned:
                return False
        except Exception:  # noqa: BLE001 - files that cannot be told
            return False
        self._seen, self._held = letters, held
        if type(said) is Supervised:
            # What the next call can at most be given to last (review 8167931720): the calls of a run come one
            # after another, and the time one lasted is gone from what the run has.
            self._spare = wall_left - one["wall_us"]
        return True

    def _clock(self):
        """What the clock shows that the supervisor measures its calls by, or None where it has none to be read here: then the
        call is given what it was given, and the supervisor finds out for itself."""
        try:
            now = self._inner.system.clock_us()
        except Exception:  # noqa: BLE001
            return None
        return now if type(now) is int else None

    def _same(self, run):
        """Whether the supervisor is still the one of this run, task and version."""
        names = self._names()
        return names is not None and names == self._named and names[2] == run._run_id

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def call(self, step, args, cpu_left, wall_left):
        run, began = getattr(step, "__self__", None), self._clock()
        if self._run is None:
            self._run = run  # the one run this supervisor hands on: its receipts are that run's
        if run is None or run is not self._run or len(args) != 4 or not callable(args[3]):
            raise Unsupervisable("bad_call")
        if not self._same(run) or not self.intact():
            return Supervised("raised", None, True, 0)  # nothing was started under another name, or on other files
        try:
            files = self._bound(run)
        except Exception:  # noqa: BLE001 - a path that leads nowhere, a store that cannot say what file it is
            files = None
        if files is None or self._pinned not in (None, files):
            return Supervised("raised", None, True, 0)  # nothing was started: no group, no time, no permit
        if self._spare is not None and (type(wall_left) is not int or wall_left > self._spare):
            # Given more time than the calls before, as recorded, have left (review 8167931720): the supervisor's
            # clock and the guard's do not tell one time. Nothing is started; how long what was started ran, and
            # so whether it is done with, is not known - the guard stops the account on that.
            return Supervised("raised", None, False, 0)
        self._pinned = files
        try:
            kind, made = made_of(run)
            resume, receipts = self._needed(run)
            text = pack(Order(kind, made, run._run_id, run._trial_id, self._book_path, self._books, files,
                              receipts, args[0], tuple(args[1]), tuple(args[2]), resume))
            # What is sent is read back off the order as it was written (review 8191996874) - not off the run again,
            # which may hold something else by then - and held to what the entry laid, when the run has an entry's
            # note, and to the first order of this run's, to the letter: a plan whose accounts are others starts
            # nothing. What is read back of the books after is read against this, the order's own.
            sent = unpack(text)
            word = pack((sent.kind, sent.made))
            watch = getattr(run, "_watch", None)
            sends = getattr(watch, "sends", None)
            agreed = (watch is None or (callable(sends) and sends(sent.kind, sent.made) is True)) and self._made in (None, word)
        except Exception:  # noqa: BLE001 - nothing was started on an order that cannot be written
            raise Unsupervisable("bad_order") from None
        if not agreed:
            return Supervised("raised", None, True, 0)  # nothing was started: no group, no time, no permit
        self._made = word
        _SENT[run] = sent
        # Every permit is asked with the worker's word for what it read and what it has open, and given only when
        # that is the order as it was written here and the run's own files, table by table (review 8155082574).
        # A worker that stands on anything else, or says nothing, gets none - not the first - and its call is one
        # that failed, whatever it answers.
        word, differs, real = shown(text, files), [], args[3]

        try:
            before = self._counts(run)
        except Exception:  # noqa: BLE001 - a book that cannot be read is not handed on
            return Supervised("raised", None, True, 0)
        # What was confirmed is kept from call to call (review 8164055107): books that do not stand where the last
        # receipt held to them left them - a row more or less, or written to at all by anyone - start nothing.
        if self._stood is not None and before != self._stood:
            return Supervised("raised", None, True, 0)
        settled = run._confirmed[0]  # the tables settled before this call: no call of this run writes to them again

        def untouched():
            try:
                return self._marks(run, settled) == [None if one is None else one[2:] for one in before[:settled]]
            except Exception:  # noqa: BLE001
                return False

        def permit(said=None):
            if differs or type(said) is not str or said != word or not self._same(run) or not self.intact() or not untouched():
                differs.append(said)
                return False
            return real()

        def stands():
            """As the guard has it, and whose supervisor this is: from memory, for whoever lets a hand go or begins something
            for this call, once the clock was read for the last time (review of c274492)."""
            tied = getattr(real, "stands", None)
            return self._same(run) and (tied is None or tied() is True)

        unmade = []

        def unbegun(late, line=True):
            unmade.append(late)
            if (tell := getattr(real, "unbegun", None)) is not None:
                tell(late, line)

        permit.stands, permit.unbegun = stands, unbegun

        # The supervisor measures from when it is called. What it took to come to that - the files looked at, the order
        # written - is off what the call was given (review of f0d9629), by the supervisor's own clock and by what the guard
        # says is left when it is asked now, of the processor and of the clock; with nothing left there is no group.
        # What is left of the clock is one moment on the supervisor's own (`until`, review of c274492): what the call was
        # given from when this began, and no later than what the guard says is left from the reading taken just before its
        # own - so that what goes by between any two readings is never added to it. The supervisor hands it down to all that
        # makes the group, starts the worker and lets a hand go. Two clocks are never read at once: it may be earlier than
        # the guard's by what went by between those two readings, and is not later.
        left, base = None, []
        if (ask := getattr(real, "left", None)) is not None:
            left = ask(lambda: base.append(self._clock())) if began is not None else ask()
            if left is None or not self._same(run):
                return Supervised("raised", None, True, 0)
        if began is not None:
            now = self._clock()
            read = [began, *base, now]
            if any(type(one) is not int for one in (wall_left, *read)) or read != sorted(read):
                return Supervised("raised", None, True, 0)
            permit.until = min([began + wall_left, *(one + left[1] for one in base)])
            if now >= permit.until:
                unbegun(True, False)  # (and the supervisor was not asked: it has no line of it)
                return Supervised("raised", None, True, 0)
            wall_left = permit.until - now
        elif left is not None:
            wall_left = min(wall_left, left[1])
        if left is not None:
            cpu_left = min(cpu_left, left[0])
        said = self._inner.call(WORK, (text, permit), cpu_left, wall_left)
        if unmade:
            self._recorded(None, wall_left)  # it left its line all the same
            return said
        recorded = self._recorded(said, wall_left)  # its measure first: a supervisor under another name has still run it
        if recorded is True and not self._same(run):
            recorded = False
        if recorded is not True:
            differs.append(None)  # what comes back under another name, or to other files, is no receipt of this run's
        if recorded == "unmeasured" and type(said) is Supervised:
            # ... and is not known to have left nothing running: the guard stops the account on that, as on any
            # call whose group is not known gone.
            return dataclasses.replace(said, ended="raised", value=None, group_gone=False)
        if differs and type(said) is Supervised:
            return dataclasses.replace(said, ended="raised", value=None) if said.ended == "returned" else said
        if type(said) is not Supervised or said.ended != "returned" or said.group_gone is not True:
            return said  # the guard's to judge, as it was said
        try:
            receipt = unpack(said.value)
            after = self._counts(run)
            if type(receipt) is not Receipt or not self._written(run, receipt, before, after):
                raise BadWire("bad_text")
        except BadWire:
            return dataclasses.replace(said, value=None)  # no receipt: the run's relay fails the run on it
        except Exception:  # noqa: BLE001 - a receipt that cannot be held to the books is none
            return dataclasses.replace(said, value=None)
        self._last, self._stood = receipt, after
        return dataclasses.replace(said, value=receipt)

    def stands(self, run):
        """Whether, with every table settled and before the run is called settled, the files are still the run
        (review 8164055107): untouched since the last receipt was held to them, and read again whole - every
        table's store and ledger against the plan with the figures of its answer, and every hand in the store the
        hand the run dealt again when it took the receipt over."""
        try:
            if run is not self._run or self._counts(run) != self._stood or not self.intact():
                return False
            for number, (flow, pair, (plan, _)) in enumerate(zip(_flows_of(run), run._books, self._laid(run), strict=True)):
                if tuple(pair) == (None, None) or not hasattr(pair[0], "_db") or type(flow.result) is not Settled:
                    continue
                if not self._reads_back(run, number, flow.result):
                    return False
                with _Fresh((_path_of(pair[0]), _path_of(pair[1]))) as (store, _):  # what is committed now (review 8166177579)
                    if check_session(store, plan.session_id, list(flow.evidence[0])).status != MATCHED:
                        return False
            # What was read while the round went on is what stands when it is over (review 8165075743): a table
            # read first and changed while the others were read is seen here.
            return self._counts(run) == self._stood and self.intact()
        except Exception:  # noqa: BLE001
            return False

    def _needed(self, run):
        """((tables settled, their permits) to start from, the receipts from there on): what a worker must be told
        to stand where the run stands (CASH-05B). A table that is settled - its every receipt taken over by the run,
        its hands dealt again by the run and read back from its books - is not sent again, and not dealt again by
        the worker: only the receipts that reach a table not yet settled are, from the first of them."""
        done, count = run._confirmed
        permits = tuple(run._permits[:count])
        if len(permits) != count:
            raise BadWire("not_plain")
        if self._last is None or not self._last.tables:
            return (done, permits), ()
        # The one table that may be begun and not settled is the last the last receipt speaks of, and what that
        # says of it is the whole table so far (review 8164055107): its hands alone are sent, as one receipt that
        # starts where the settled tables end. The settled tables that came in the same receipts are not.
        entry = self._last.tables[-1]
        if type(run) is TableRun:  # one table, which is all there is: from its first hand
            return (0, ()), ((pack(Receipt(run._run_id, run._trial_id, (0, 0), permits, self._last.state, (entry,))),) if permits else ())
        begun = permits.count(done + 1)
        if not begun:
            return (done, permits), ()
        if entry[0] != done or permits[count - begun:] != (done + 1,) * begun:
            raise BadWire("not_plain")
        return (done, permits[:count - begun]), (pack(Receipt(run._run_id, run._trial_id, (done, count - begun), (done + 1,) * begun,
                                                              "open", (entry,))),)

    def _marks(self, run, upto):
        """The first `upto` tables' files as they are and hold now, and what the run's connections have themselves
        changed: what `_counts` says of them but the counts. Each file is read whole on a connection opened for it
        (`_raw`) - two a settled table, before every permit: for ninety tables of two hands, seven hands a call,
        15486 readings, where `_counts` makes 9720 and as many counts (review 8168442794; counted, not timed)."""
        found = []
        for (store, ledger), paths in list(zip(run._books, self._books, strict=True))[:upto]:
            if not hasattr(store, "_db") or not hasattr(ledger, "_db") or paths == (None, None):
                found.append(None)
            else:
                found.append((_raw(paths[0]), _raw(paths[1]), store._db.total_changes, ledger._db.total_changes))
        return found

    def _counts(self, run):
        """Where each table's books stand, as they are committed now - read on connections opened for the reading,
        not on the run's own, which may hold a view from before (review 8166177579): the hands in its store, and
        what its ledger holds that one call of an entry each leaves there (review 8156346681): a table, a hand, an
        event that is not a seat's share of a hand - a hand's six results come of the one call that booked the
        hand. None for a table with neither."""
        found = []
        for (store, ledger), paths in zip(run._books, self._books, strict=True):
            if not hasattr(store, "_db") or not hasattr(ledger, "_db") or paths == (None, None):
                found.append(None)
                continue
            # ... and each file as it is and holds (reviews 8156797047, 8166177579): a row changed where no row
            # was added is seen by that, whoever changed it and whatever any connection still sees
            found.append((_looked(paths[0], "SELECT count(*) FROM hands"), _looked(
                paths[1], "SELECT (SELECT count(*) FROM tables) + (SELECT count(*) FROM hands)"
                " + (SELECT count(*) FROM events WHERE type != 'HAND_RESULT')"), _raw(paths[0]), _raw(paths[1]),
                # ... and what the run's connections have themselves changed (review 8164316715)
                store._db.total_changes, ledger._db.total_changes))
        return found

    def _written(self, run, receipt, before, after):
        """Whether what the receipt says was written is what the books show was (reviews 8155082574, 8156346681): for
        every table it says it settled, as many hands newly stored as its store has more, and as many entries of
        the ledger called as the ledger has more of what a call leaves; for every other table, nothing. A table
        with books answers in the batch path's own record and in no other: what a receipt calls its answer does not
        decide what it is held to. Only an answer that says it succeeded is held to this - a call that failed may
        have sent what did not arrive."""
        said = {}
        for number, _, _, _, _, state, result in receipt.tables:
            if state == "settled" and result is not None and type(number) is int and 0 <= number < len(before) \
                    and before[number] is not None:
                if type(result) is not Settled:
                    return False
                said[number] = (result.stored, result.booked)
                if not self._reads_back(run, number, result):
                    return False
        for number, (was, now) in enumerate(zip(before, after, strict=True)):
            if was is None:
                continue
            stored, booked = said.get(number, (0, 0))
            if type(stored) is not int or type(booked) is not int or stored != now[0] - was[0] or booked != now[1] - was[1]:
                return False
            # Nothing is written through the connections held here - a worker writes on its own - so what these
            # have themselves changed is what it was (review 8165616073), written table or not: a change made on
            # them is not taken into where the books are held to stand.
            if now[4:] != was[4:]:
                return False
            # Books that this call was to leave alone were left alone: not a row more, and not written to at all.
            if (stored == 0 and now[2] != was[2]) or (booked == 0 and now[3] != was[3]):
                return False
        return True

    @staticmethod
    def _reads_back(run, number, result):
        """Whether a table just called settled is, in its own books as they now are, the table of the parent's plan
        (review 8157444699): the counts say how much was written and not what - a seat's result missing where
        another row stands, an amount a cent off, are in books this call was free to write. The cash-game chain's
        own reading of both files against the plan, which sends nothing, is done by the parent on its connections,
        and its figures are the answer's figures or the answer is not taken."""
        laid = Handing._laid(run)
        if not 0 <= number < len(laid) or len(laid) != len(run._books):
            return False
        (plan, funding), held, api = laid[number], run._books[number], run._api
        if not dataclasses.is_dataclass(plan):
            return False  # books with no plan of the chain's to be read against
        reconcile_left = importlib.import_module("database.cash_rebuy_reconcile").reconcile_left
        # Read on a store and a ledger opened for it (review 8166177579): what is committed now, whatever the
        # connections held since before still see.
        with _Fresh((_path_of(held[0]), _path_of(held[1]))) as (store, ledger):
            read = reconcile_left(store, ledger, plan, funding, api)
            if read.ok is not True and result.scores and type(plan.planned_hands) is int:
                # A session a seat's running out ended early is settled as the hands it had (CASH-03C): read as that.
                had = store._db.execute("SELECT count(*) FROM hands").fetchone()[0]
                if 0 < had < plan.planned_hands:
                    read = reconcile_left(store, ledger, dataclasses.replace(plan, planned_hands=had), funding, api)
        return read.ok is True and tuple(read.scores) == tuple(result.scores) and read.rake_cents == result.rake_cents

    @staticmethod
    def _laid(run):
        """The (plan, funding) of each table as the parent was given them - not as a worker made them: as the last
        order said them, once one was sent, and not as the run holds them now (review 8191996874)."""
        sent = _SENT.get(run)
        if sent is not None:
            return laid_of(sent.kind, sent.made)
        if type(run) is TableRun:
            return [(run._made["plan"], run._made["funding"])]
        if type(run) is ScenarioRun:
            return [(one.plan, one.funding) for one in run._scenarios]
        return [(one["plan"], one["funding"]) for one in tables(*run._given)]

    def _bound(self, run):
        """What each table's files are, when the paths given are the run's own books in the run's own order; else None."""
        mine = run._books
        if mine is None or len(mine) != len(self._books):
            return None
        # The files the run's books were when the run first told them, where it has (review 8165616073): a path
        # that is no longer that file is not the run's, though the store's own path, looked up again, says it is.
        kept = getattr(run, "_files", None)
        if kept is not None and (type(kept) is not tuple or len(kept) != len(mine)):
            return None
        found = []
        for number, (pair, held) in enumerate(zip(self._books, mine, strict=True)):
            if type(pair) is not tuple or len(pair) != 2 or type(held) is not tuple or len(held) != 2:
                return None
            if pair == (None, None) and held == (None, None):
                found.append((None, None))
                continue
            if any(type(path) is not str for path in pair) or None in held:
                return None
            files = (_on_disk(pair[0]), _on_disk(pair[1]))
            if files != (_file_of(held[0]), _file_of(held[1])) or (kept is not None and files != kept[number]):
                return None
            found.append(files)
        return tuple(found)
