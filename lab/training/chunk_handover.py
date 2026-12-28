"""CASH-04B: one call of a run's step handed to a worker that shares nothing with the caller but text.

Issue #1, comment 8153211340. NOT RELEASED: there is no host here, and nothing in this module starts a process.
The tests hand `CgroupSystem` a made-up host that runs the worker in this process, from the text alone.

A run's step was handed to the supervisor as a bound method - the run itself, with its tables, its agents and its
connections. A process of its own can be handed none of that. What goes across here, both ways, is one text:

  out   an `Order`: what the run was made with (its plan, in plain values), the path of the book, the paths of each
        table's store and ledger, every receipt taken over so far, and what this call is asked for;
  back  the `Receipt` of what the call did (`cash_scenarios.Receipt`).

`pack` writes plain values and nothing else: None, True, False, whole numbers, text, lists, tuples, dicts, a
namespace of such, and the few fixed record types named in `_RECORDS`. A callable, a connection, a file, a number
that is not whole, a type that is not named: `BadWire`. `unpack` builds new objects from the text; nothing it makes
is the caller's.

`work(text, permit)` is the worker: it makes a run of its own from the order - new tables, new agents, a
connection of its own to the book and to every store - takes over the receipts in order (each hand of them dealt
again and found the same, none of them written again), does the one call, and gives the receipt back as text. It
has no permit of its own: every hand is asked of `permit`, which is the caller's, one hand at a time.

`Handing` is the supervisor a run is given in its supervisor's place (inside the run's own relay): it writes the
order, has the inner supervisor start the worker by its fixed name `WORK` - a name, not a function - with that
text, and reads the receipt. What it cannot read as a receipt is handed on as no receipt: the run's relay fails the
run, the permits given stay booked, and no other call is made. Nothing is done again on its own account.
"""

import dataclasses
import json
import types

from agents.seat_policy import Snapshot
from engine.game_engine import Rules

from .cash_flow import FlowError
from .cash_scenarios import Receipt, Scenario, ScenarioRun
from .evaluation_run import EvaluationRun
from .group_supervisor import Unsupervisable
from .t0_entry import run_in_progress
from .trial_guard import Roles, Supervised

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
    receipts: tuple  # the text of every receipt taken over so far, in order
    request: int
    train_seeds: tuple
    train_opponents: tuple


_RECORDS = {one.__name__: one for one in (Rules, Snapshot, Scenario, Roles, Receipt, Order)}
_MADE = {"training": ("root", "scenarios", "roles", "groups", "evaluation_hands"),
         "evaluation": ("manifest", "snapshots", "rules", "plans", "roles")}


def _records():
    """The record types that may cross; with the feed plan of the cash-game chain where that is part of the checkout."""
    try:
        from database.cash_feed import FeedPlan
    except ImportError:
        return _RECORDS
    return {**_RECORDS, "FeedPlan": FeedPlan}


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


def unpack(text):
    """The value a text of `pack` holds, made anew. BadWire for any other text."""
    if type(text) is not str or len(text) > _LIMIT:
        raise BadWire("bad_text")
    try:
        held = json.loads(text, parse_float=_no_floats, parse_constant=_no_floats)
        if type(held) is not dict or set(held) != {"format", "value"} or held["format"] != FORMAT:
            raise BadWire("bad_text")
        return _made(held["value"], _records())
    except BadWire:
        raise
    except Exception:  # noqa: BLE001 - not JSON, a record its type refuses, a key that cannot be one
        raise BadWire("bad_text") from None


def _opened(pair):
    """A table's store and ledger, opened anew from their paths. A table with neither has none (the stand-in path)."""
    if type(pair) is not tuple or len(pair) != 2:
        raise FlowError("bad_order")
    if pair == (None, None):
        return (None, None), None
    if any(type(path) is not str for path in pair):
        raise FlowError("bad_order")
    try:
        from database.hand_store import HandStore

        from database import cash_ledger
    except ImportError:
        raise FlowError("stores_missing") from None  # the cash-game chain is not part of this checkout
    return (HandStore(pair[0]), cash_ledger.CashLedger(pair[1])), cash_ledger


def _run_of(order):
    """A run of the worker's own, made from the order and standing where its receipts leave it."""
    if type(order) is not Order or order.kind not in _MADE or type(order.made) is not dict \
            or tuple(order.made) != _MADE[order.kind] or type(order.books) is not tuple or type(order.receipts) is not tuple \
            or any(type(x) is not str or not x for x in (order.run_id, order.trial_id, order.book_path)):
        raise FlowError("bad_order")
    opened = [_opened(pair) for pair in order.books]
    api = next((api for _, api in opened if api is not None), None)
    books, path = [pair for pair, _ in opened], order.book_path
    live = lambda run_id, trial_id: run_in_progress(path, run_id, trial_id)
    made = order.made
    if order.kind == "training":
        run = ScenarioRun(made["root"], made["scenarios"], made["roles"], made["groups"], books, api, run_id=order.run_id,
                          trial_id=order.trial_id, live=live, evaluation_hands=made["evaluation_hands"])
    else:
        run = EvaluationRun(made["manifest"], made["snapshots"], made["rules"], made["plans"], made["roles"], books, api,
                            run_id=order.run_id, trial_id=order.trial_id, live=live)
    if code := run.prepared():
        raise FlowError(code)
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
    its receipts say, or when the call fails; the host says of that only that the worker failed."""
    try:
        order = unpack(text)
    except BadWire:
        raise FlowError("bad_order") from None
    if not callable(permit):
        raise FlowError("bad_order")
    run = _run_of(order)
    try:
        receipt = run._chunk(order.request, order.train_seeds, order.train_opponents, permit)
        return pack(receipt)
    except BadWire:
        raise FlowError("bad_receipt") from None
    finally:
        for pair in run._books or ():
            for held in pair:
                try:
                    held.close()
                except Exception:  # noqa: BLE001, S110 - a stand-in with nothing to close
                    pass


def made_of(run):
    """(kind, what `run` was made with), in plain values - what `Order.made` carries."""
    if type(run) is ScenarioRun:
        return "training", {"root": run._root, "scenarios": run._scenarios, "roles": run._roles, "groups": run._groups,
                            "evaluation_hands": run._evaluation_hands}
    if type(run) is EvaluationRun and run._given is not None:
        manifest, snapshots, rules, plans = run._given
        return "evaluation", {"manifest": manifest, "snapshots": snapshots, "rules": rules, "plans": plans, "roles": run._roles}
    raise BadWire("not_plain")


class Handing:
    """The supervisor a run is given: each call of its step is an order to a worker started by name.

    `inner` is the supervisor that really starts and measures (`GroupSupervisor`); `book_path` the trial book;
    `books` the path of each table's store and ledger - `(None, None)` for a table with neither. The run still
    takes every receipt over itself (its own relay does), dealing its hands again from what it had confirmed."""

    def __init__(self, inner, book_path, books):
        self._inner, self._run, self._book_path, self._books = inner, None, book_path, tuple(books)
        self._receipts = []

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def call(self, step, args, cpu_left, wall_left):
        run = getattr(step, "__self__", None)
        if self._run is None:
            self._run = run  # the one run this supervisor hands on: its receipts are that run's
        if run is None or run is not self._run or len(args) != 4 or not callable(args[3]):
            raise Unsupervisable("bad_call")
        try:
            kind, made = made_of(run)
            text = pack(Order(kind, made, run._run_id, run._trial_id, self._book_path, self._books, tuple(self._receipts),
                              args[0], tuple(args[1]), tuple(args[2])))
        except Exception:  # noqa: BLE001 - nothing was started on an order that cannot be written
            raise Unsupervisable("bad_order") from None
        said = self._inner.call(WORK, (text, args[3]), cpu_left, wall_left)
        if type(said) is not Supervised or said.ended != "returned" or said.group_gone is not True:
            return said  # the guard's to judge, as it was said
        try:
            receipt = unpack(said.value)
            if type(receipt) is not Receipt:
                raise BadWire("bad_text")
        except BadWire:
            return dataclasses.replace(said, value=None)  # no receipt: the run's relay fails the run on it
        self._receipts.append(said.value)
        return dataclasses.replace(said, value=receipt)
