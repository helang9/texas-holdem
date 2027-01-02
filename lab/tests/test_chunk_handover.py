"""CASH-04B: a run's calls handed over as text, through the control-group system on a made-up host.

Issue #1, comment 8153211340. No process is started: the host of these tests runs the worker in a thread of this
process, from the text it was handed and nothing else, and counts made-up microseconds for it.
"""

import importlib
import json
import queue
import sqlite3
import threading
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agents.seat_policy import VIEW_KEYS
from training.cgroup_system import CgroupSystem
from training.chunk_handover import (
    FORMAT,
    WORK,
    BadWire,
    Handing,
    Order,
    pack,
    unpack,
    work,
)
from training.group_supervisor import GroupSupervisor, Unsupervisable
from training.trial_guard import Roles

from .test_cash_trial import SHA, TASK, Made, first_mark, table_changed
from .test_cgroup_system import ROOT, Host, S

JOURNALS = pytest.mark.parametrize("journal", ["delete", "wal"])
pytestmark = pytest.mark.usefixtures("stand_in_books", "stand_in_calls")  # stand-in plans and settling; the real books: test_chunk_handover_store.py


class Worker:
    """The channel of one worker: the named entry, run from its text in a thread, asking through the channel."""

    def __init__(self, host, path, text):
        self.host, self.path, self.answers, self.out, self.back = host, path, [], queue.Queue(), queue.Queue()
        module, _, name = WORK.partition(":")
        entry = getattr(importlib.import_module(module), name)

        def permit(word=None):  # the worker's word for what it stands on goes with the question
            self.out.put(("ask",) if word is None else ("ask", word))
            said = self.back.get(timeout=30)
            if said is None:
                raise SystemExit
            return said

        def run():
            try:
                value = entry(text, permit)
            except BaseException as failed:  # noqa: BLE001 - whatever stops it: the host knows only that it failed
                host.failures.append(getattr(failed, "code", type(failed).__name__))
                self.out.put(("done", "raised", None))
            else:
                self.out.put(("done", "returned", value))

        threading.Thread(target=run, daemon=True).start()

    def poll(self, timeout_us):
        event = self.out.get(timeout=30)
        if event[0] == "done":
            self.host.members[self.path] = 0
            if event[1] == "returned":
                self.host.receipts.append(event[2])
                return self.host.back(event)
        return event

    def answer(self, yes):
        self.answers.append(yes)
        if yes is True:
            self.host.used[self.path] += self.host.cost
            self.host.now += self.host.cost
        self.back.put(yes)


class Working(Host):
    """The made-up host, with workers that really do the order they are started with."""

    def __init__(self, cost=S // 100, **more):
        super().__init__(**more)
        self.cost, self.orders, self.receipts, self.failures = cost, [], [], []
        self.back = lambda event: event  # what the supervisor hears of a worker that returned
        self.sent = lambda text: text  # what the worker is started with

    def start(self, path, step, args):
        self.calls.append(("start", path))
        assert step == WORK and type(args) is tuple and len(args) == 1 and type(args[0]) is str  # a name and a text
        self.members[path] = 1
        self.orders.append(args[0])
        self.channels.append(Worker(self, path, self.sent(args[0])))
        return self.channels[-1]

    def shared(self, path):
        """One worker was made for a group and no other child: what all of them come to is the one's (CASH-11A). Without this
        answer the record of every call says `wait_unknown`, and no entry begins on a book that has such a call."""
        return self.waited(path)


def handed(tmp_path, journal="delete", host=None, **more):
    """A trial whose two runs are each handed to workers through the chain, on one made-up host."""
    made = Made(tmp_path, **more)
    db = sqlite3.connect(made.path)
    db.execute(f"PRAGMA journal_mode = {journal}")
    db.close()
    host = host or Working()
    made.host, host.shown = host, True  # the meter below counts the groups that are gone

    def chain(run_id, tables):
        system = CgroupSystem(host, root=ROOT, run_id=run_id, enabled=True)
        return Handing(GroupSupervisor(system, TASK, SHA, run_id), made.path, [(None, None)] * tables)

    made.watch = (chain("run-t", len(made.scenarios)), chain("run-e", 90))

    def meter():  # this process, and the groups that are gone
        return 1.0, sum(used for folder, used in host.used.items() if not host.members[folder]) / S

    made.measures = lambda chunk: {"meter": meter, "outer_meter": meter, "clock": lambda: host.now / S, "cores": lambda: 1,
                                   "chunk": chunk}
    return made


def groups(host, run_id):
    return [call[1] for call in host.calls if call[0] == "mkdir" and f"/{run_id}-" in call[1]]


@pytest.fixture(scope="module")
def plain(tmp_path_factory):
    made = Made(tmp_path_factory.mktemp("plain"))
    return made, *made.run(chunk=(4, 180))


# ------------------------------------------------------------------------------------------------- the text


def test_an_order_and_a_receipt_cross_as_text_and_come_out_equal_and_new(tmp_path):
    made = handed(tmp_path)
    found, _ = made.run(chunk=(4, 180))
    assert found.valid is True
    for text in (*made.host.orders, *made.host.receipts):
        assert type(text) is str and json.loads(text)["format"] == FORMAT
        again = unpack(text)
        assert pack(again) == text and unpack(text) == again and unpack(text) is not again
    order = unpack(made.host.orders[0])
    assert type(order) is Order and order.made["scenarios"] == made.training.scenarios and order.receipts == ()
    assert order.made["scenarios"][0] is not made.training._scenarios[0] and order.book_path == made.path
    assert order.books == order.files == ((None, None),) * len(made.scenarios)


@pytest.mark.parametrize("value", [lambda: 1, print, 1.5, float("nan"), object(), {1, 2}, b"x", sqlite3.connect(":memory:"),
                                   SimpleNamespace(permit=lambda: True), (1, [2, {"a": open}]), Made, threading.Lock(),
                                   type("Roles", (), {})(), {"a": {"b": iter(())}}],
                         ids=lambda value: type(value).__name__)
def test_nothing_that_is_not_plain_is_written(value):
    with pytest.raises(BadWire):
        pack(value)


@pytest.mark.parametrize("text", [
    None, b"{}", "", "not json", "[]", '{"format":"cash-chunk/1"}', '{"format":"cash-chunk/2","value":1}',
    '{"format":"cash-chunk/1","value":1.5}', '{"format":"cash-chunk/1","value":NaN}',
    '{"format":"cash-chunk/1","value":{"#":"Plan","v":{}}}', '{"format":"cash-chunk/1","value":{"#":"Roles","v":{"train_seeds":1}}}',
    '{"format":"cash-chunk/1","value":{"#":"names","v":{"__class__":1}}}', '{"format":"cash-chunk/1","value":{"a":1}}',
    '{"format":"cash-chunk/1","value":{"#":"dict","v":[[1,2],[1,3]]}}', '{"format":"cash-chunk/1","value":{"#":"dict","v":[[[1],2]]}}',
    '{"format":"cash-chunk/1","value":{"#":"tuple","v":1}}', '{"format":"cash-chunk/1","value":1,"more":2}',
    # one name with two values, at any depth: neither is taken (review 8154514861)
    '{"format":"cash-chunk/1","value":1,"value":2}', '{"format":"cash-chunk/0","format":"cash-chunk/1","value":1}',
    '{"format":"cash-chunk/1","value":{"#":"names","v":{"a":1,"a":1}}}', '{"format":"cash-chunk/1","value":{"#":"tuple","#":"tuple","v":[]}}',
    '{"format":"cash-chunk/1","value":[{"#":"Roles","v":{"train_seeds":1,"eval_seeds":2,"train_opponents":3,"eval_opponents":4,"eval_seeds":5}}]}',
    # a fraction is two whole numbers in lowest terms, the second above nothing
    '{"format":"cash-chunk/1","value":{"#":"fraction","v":[2,4]}}', '{"format":"cash-chunk/1","value":{"#":"fraction","v":[1,0]}}',
    '{"format":"cash-chunk/1","value":{"#":"fraction","v":[1,-2]}}', '{"format":"cash-chunk/1","value":{"#":"fraction","v":[1]}}',
    '{"format":"cash-chunk/1","value":{"#":"fraction","v":[true,1]}}', '{"format":"cash-chunk/1","value":{"#":"fraction","v":"1/2"}}',
])
def test_a_text_this_module_did_not_write_is_no_value(text):
    with pytest.raises(BadWire):
        unpack(text)


def test_plain_values_keep_their_kinds():
    from fractions import Fraction

    from database.referee_rebuy_ledger import Settled

    value = {"a": (1, [2, (3,)], None, True), 2: SimpleNamespace(x=(), y={}), "roles": Roles((1,), (2,), ("a",), ("b",)),
             "exact": (Fraction(-45, 7), Fraction(3), Fraction(10**40 + 1, 10**40)),
             "settled": Settled(True, "complete", "/x", 2, 2, 3, (SimpleNamespace(seat=0, net_cents=-45),), 45)}
    again = unpack(pack(value))
    assert type(again["exact"][0]) is Fraction and again["exact"] == value["exact"] and type(again["settled"]) is Settled
    assert again == value and type(again["a"]) is tuple and type(again["a"][1]) is list and type(again["a"][1][1]) is tuple
    assert again["a"][3] is True and type(again[2]) is SimpleNamespace and type(again["roles"]) is Roles


# ------------------------------------------------------------------------------------------------- the chain


@JOURNALS
@pytest.mark.parametrize("chunk", [(1, 7), (4, 7), (4, 180)], ids=["a hand a call", "as before", "whole"])
def test_the_trial_through_the_chain_is_the_trial_called_here(tmp_path, plain, journal, chunk):
    """Every call a worker of its own, made from text: the same hands, nets, snapshot and report as calls made on
    the run itself; one group a call, one permit a hand, each asked of this side."""
    there, wanted, booked = plain
    made = handed(tmp_path, journal)
    found, trials = made.run(chunk=chunk)
    host = made.host
    assert found.valid is True and found.reason is None and host.failures == []
    assert (found.candidate, found.update_text, found.report) == (wanted.candidate, wanted.update_text, wanted.report)
    assert made.training.result == there.training.result and made.evaluation.result == there.evaluation.result
    assert [flow.evidence for flow in made.training.flows] == [flow.evidence for flow in there.training.flows]
    assert [row[:6] for row in trials] == [row[:6] for row in booked] and [row[5] for row in trials] == [4, 180]
    # one worker a call, each in a group of its run's own; every hand asked for, and answered, once
    assert len(host.orders) == len(host.channels) == len(groups(host, "run-t")) + len(groups(host, "run-e"))
    assert sum(channel.answers.count(True) for channel in host.channels) == 184
    assert all(set(channel.answers) <= {True, False} for channel in host.channels)
    # CASH-05B: an order carries the receipts that reach a table not yet settled, and where they start from - no
    # more. The four training tables are a hand each: every order starts after the tables settled before it.
    training = [unpack(text) for text in host.orders if unpack(text).kind == "training"]
    assert [len(order.receipts) for order in training] == [0] * len(training)
    assert [order.resume for order in training] == [(n, tuple(range(1, n + 1))) for n in range(0, 4, 4 // len(training))]
    assert [row[6] for row in trials] == [found.training.outcome.cpu_ms, found.evaluation.outcome.cpu_ms]
    assert found.training.outcome.cpu_ms >= 4 * 10 and found.evaluation.outcome.cpu_ms >= 180 * 10


def test_a_worker_takes_no_hand_it_is_not_permitted_and_has_no_permit_of_its_own(tmp_path):
    made = handed(tmp_path)
    made.run(chunk=(1, 7))
    order = made.host.orders[0]
    asked = []

    def no():
        asked.append(1)
        return False

    # the first order again, outside any run: the book says the run is over, and nothing is dealt
    with pytest.raises(Exception) as failed:
        work(order, no)
    assert getattr(failed.value, "code", None) == "run_not_live" and asked == []
    for bad in ("{}", pack((1, 2)), pack(replace(unpack(order), kind="other")), pack(replace(unpack(order), receipts=("x",)))):
        with pytest.raises(Exception) as failed:
            work(bad, no)
        assert getattr(failed.value, "code", None) == "bad_order" and asked == []
    with pytest.raises(Exception) as failed:
        work(order, None)
    assert getattr(failed.value, "code", None) == "bad_order"


def test_a_permit_refused_on_this_side_stops_the_worker_before_the_hand(tmp_path):
    """The fourth permit is refused here: no worker deals a fourth hand, and three are booked."""
    made = handed(tmp_path)
    asked = []

    class Refusing(Handing):
        def call(self, step, args, cpu_left, wall_left):
            def permit():
                asked.append(1)
                return args[3]() if len(asked) <= 3 else False

            return super().call(step, (*args[:3], permit), cpu_left, wall_left)

    inner = made.watch[0]
    made.watch = (Refusing(inner._inner, made.path, inner._books), made.watch[1])
    found, trials = made.run(chunk=(4, 7))
    assert found.valid is False and made.training.permits == (1, 2, 3) and trials[0][5] == 3
    assert sum(channel.answers.count(True) for channel in made.host.channels) == 3
    assert len(made.training.flows[3].evidence[0]) == 0 and groups(made.host, "run-e") == []


def test_every_seat_is_shown_its_own_view_and_no_other_seat_s_cards(tmp_path):
    made = handed(tmp_path)
    found, _ = made.run(chunk=(4, 180))
    assert found.valid is True
    seen = 0
    for text in made.host.receipts:
        for _, hands, talks, *_ in unpack(text).tables:
            for talk in talks:
                views = [json.loads(asked) for asked, _ in talk]
                holes = {view["seat"]: tuple(view["hole"]) for view in views}
                for (asked, _), view in zip(talk, views, strict=True):
                    assert tuple(view) == VIEW_KEYS and len(view["hole"]) == 2
                    others = {card for seat, hole in holes.items() if seat != view["seat"] for card in hole}
                    assert not any(f'"{card}"' in asked for card in others)  # nowhere in what it was shown
                    seen += 1
    assert seen > 184


# ------------------------------------------------------------------------------------------------- what goes wrong


def other_run(receipt):
    return replace(receipt, run_id="run-x")


def other_table(receipt):
    return table_changed(receipt, 0, number=lambda number: number + 1)


def row_missing(receipt):
    return replace(receipt, tables=receipt.tables[1:])


def seat_changed(receipt):
    def one_answer(talks):
        talk = list(talks[0])
        talk[0] = (talk[0][0], talk[0][1].replace("fold", "call") if "fold" in talk[0][1] else talk[0][1] + " ")
        return (tuple(talk), *talks[1:])

    return table_changed(receipt, 0, talks=one_answer)


FORGED = {"another run": other_run, "another table": other_table, "a row missing": row_missing, "one seat changed": seat_changed}


def stopped_there(made, found, trials, tmp_path, hands):
    """The permits given stay booked, nothing is scored, and nothing is done again - not now, not on reopening."""
    host = made.host
    assert (found.valid, found.report) == (False, None) and found.reason == "training:step_failed"
    assert trials[0][:3] == ("cash:a", "failed", "step_failed") and trials[0][5] == hands and len(trials) == 1
    assert sum(channel.answers.count(True) for channel in host.channels) == hands
    assert groups(host, "run-e") == [] and made.training.state == "failed" and made.training.result is None
    started = len(host.channels)
    again = handed(tmp_path, host=host)
    found, trials = again.run(chunk=(1, 7))
    assert found.valid is False and len(host.channels) == started and len(trials) == 1 and first_mark(made.path)


@JOURNALS
@pytest.mark.parametrize("fault", list(FORGED))
@pytest.mark.parametrize("at", [1, 2])
def test_a_receipt_that_is_not_what_this_run_finds_stops_the_run(tmp_path, journal, fault, at):
    made = handed(tmp_path, journal)
    host = made.host

    def back(event):
        if len(host.receipts) == at:
            return ("done", "returned", pack(FORGED[fault](unpack(event[2]))))
        return event

    host.back = back
    found, trials = made.run(chunk=(1, 7))
    stopped_there(made, found, trials, tmp_path, at)


@JOURNALS
@pytest.mark.parametrize("how", ["the receipt before, again", "lost after the worker was done", "no text", "another text",
                                 "the order before, again"])
def test_a_receipt_replayed_or_lost_stops_the_run_and_is_not_asked_for_again(tmp_path, journal, how):
    made = handed(tmp_path, journal)
    host = made.host

    def back(event):
        if len(host.receipts) != 2:
            return event
        if how == "the receipt before, again":
            return ("done", "returned", host.receipts[0])
        if how == "lost after the worker was done":
            return ("lost",)  # the worker did its hand and wrote what it writes; what it said never arrived
        if how == "no text":
            return ("done", "returned", unpack(event[2]))  # an object where a text is due
        if how == "another text":
            return ("done", "returned", pack({"tables": 1}))
        return event

    host.back = back
    if how == "the order before, again":
        host.sent = lambda text: host.orders[0] if len(host.orders) == 2 else text
    found, trials = made.run(chunk=(1, 7))
    # An order that is not the one written for this call is seen at its first question (review 8155082574): the
    # second worker gets no permit at all, where before it was given one and its receipt then refused.
    stopped_there(made, found, trials, tmp_path, 1 if how == "the order before, again" else 2)


def test_a_worker_that_fails_is_a_call_that_failed(tmp_path):
    made = handed(tmp_path)
    host = made.host
    host.sent = lambda text: text if len(host.orders) == 1 else pack(replace(unpack(text), run_id="run-x"))
    found, trials = made.run(chunk=(1, 7))
    # The second worker. (CASH-05B: it is no longer sent the receipt of the table that was settled, which it found to
    # be another run's - `order_differs`. It stands after that table and finds, before any permit, that the run it
    # was made for is none in progress.)
    assert host.failures == ["run_not_live"]
    stopped_there(made, found, trials, tmp_path, 1)


# ------------------------------------------------------------------------------------------------- review 8154514861


@pytest.mark.parametrize("first", ["run-x", "run-t"], ids=["the other one first", "the other one last"])
@pytest.mark.parametrize("where", ["receipt", "order"])
def test_a_text_that_names_its_run_twice_is_no_receipt_and_no_order(tmp_path, where, first):
    """P1: the first receipt of (4, 180) with `"run_id":"run-x"` put before its own `"run_id":"run-t"`: the last one
    was taken, the trial was valid, 184 permits and a report."""
    made = handed(tmp_path)
    host = made.host
    second = "run-t" if first == "run-x" else "run-x"

    def twice(text):
        assert text.count('"run_id":"run-t"') == 1
        return text.replace('"run_id":"run-t"', f'"run_id":"{first}","run_id":"{second}"')

    if where == "receipt":
        host.back = lambda event: ("done", "returned", twice(event[2])) if len(host.receipts) == 1 else event
    else:
        host.sent = lambda text: twice(text) if len(host.orders) == 1 else text
    found, trials = made.run(chunk=(4, 180))
    assert (found.valid, found.reason, found.report) == (False, "training:step_failed", None)
    given = sum(channel.answers.count(True) for channel in host.channels)
    assert given == trials[0][5] == (4 if where == "receipt" else 0) and groups(host, "run-e") == [] and len(trials) == 1
    assert host.failures == ([] if where == "receipt" else ["bad_order"])


# ------------------------------------------------------------------------------------------------- review 8155082574


@JOURNALS
@pytest.mark.parametrize("at", [1, 2])
@pytest.mark.parametrize("how", ["one letter of the order", "nothing said with the question", "another word"])
def test_a_worker_that_does_not_stand_on_the_order_as_written_gets_no_permit(tmp_path, journal, at, how, monkeypatch):
    """The worker says, with every question, what it read and what it has open; the caller gives a permit only to its
    own order and its own files. The first call so: nothing permitted. The second: the first stays, and no more."""
    made = handed(tmp_path, journal)
    host = made.host
    if how == "one letter of the order":
        host.sent = lambda text: text if len(host.orders) != at else pack(replace(unpack(text), book_path=unpack(text).book_path + " "))
    else:
        import training.chunk_handover as handover

        real = handover.shown
        said = {"nothing said with the question": None, "another word": "0" * 64}[how]

        def shown(text, files):
            caller = threading.current_thread() is threading.main_thread()
            return real(text, files) if caller or len(host.orders) != at else said

        monkeypatch.setattr(handover, "shown", shown)
    found, trials = made.run(chunk=(1, 7))
    stopped_there(made, found, trials, tmp_path, at - 1)
    assert sum(channel.answers.count(True) for channel in host.channels) == at - 1


def test_a_plain_permit_is_not_asked_with_a_word(tmp_path):
    """The supervisor passes a worker's word on as it came; a permit that takes none is not a permit for it."""
    from .test_group_supervisor import Sim, supervisor, yes

    sim = Sim([("ask", "word"), ("return", 1)])
    asked = []
    found = supervisor(sim).call(None, (1, (1,), ("a",), lambda word: asked.append(word) or True), S, S)
    assert asked == ["word"] and found.ended == "returned" and sim.groups[0].answers == [True]
    sim = Sim([("ask", "word"), ("return", 1)])
    with pytest.raises(TypeError):
        supervisor(sim).call(None, (1, (1,), ("a",), yes), S, S)
    assert sim.groups[0].answers == [] and sim.groups[0].kills == 1
    for event in (("ask", 5), ("ask", "a", "b"), ("ask", None)):
        sim = Sim([event, ("return", 1)])
        with pytest.raises(Unsupervisable):
            supervisor(sim).call(None, (1, (1,), ("a",), yes), S, S)
        assert sim.groups[0].answers == []
