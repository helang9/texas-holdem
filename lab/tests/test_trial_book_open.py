"""CASH-01 step 4: nothing is started unless the trial is known to be in the book. Temporary files and made-up groups.

Issue #1, comment 8131422690. The faults are SQLite's own: an authorizer that answers IGNORE for one
kind of statement, which then does nothing and says nothing.
"""

import sqlite3

import pytest

from training.trial_guard import (
    FIRST_TRIAL,
    Allowance,
    Budget,
    Outcome,
    TrialBook,
    run_first_trial,
    run_trial,
)

from .test_group_supervisor import ROLES, Sim, hand, supervisor

SMALL, TWICE, SHA = Budget(2, 1), Allowance(4, 2), "0" * 40
JOURNALS = pytest.mark.parametrize("journal", ["delete", "wal"])
FAILING = [("ask",), ("spend", 0.5, 0.5), ("raise",)]


def made(path, journal):
    db = sqlite3.connect(path)
    assert db.execute(f"PRAGMA journal_mode={journal}").fetchone()[0] == journal
    db.close()
    return TrialBook(path)


def counts(path):
    db = sqlite3.connect(path)
    try:
        return db.execute("SELECT count(*) FROM trial").fetchone()[0], db.execute("SELECT count(*) FROM once").fetchone()[0]
    finally:
        db.close()


def ignoring(book, wanted, nth=1):
    """From now on the `nth` statement of this kind on the book's connection is ignored, and only that one."""
    seen = []

    def authorizer(action, one, two, database, source):
        if wanted(action, one, two):
            seen.append(1)
            if len(seen) == nth:
                return sqlite3.SQLITE_IGNORE
        return sqlite3.SQLITE_OK

    book._db.set_authorizer(authorizer)
    return seen


FAULTS = {
    "insert once": lambda action, one, two: action == sqlite3.SQLITE_INSERT and one == "once",
    "insert trial": lambda action, one, two: action == sqlite3.SQLITE_INSERT and one == "trial",
    "commit": lambda action, one, two: action == sqlite3.SQLITE_TRANSACTION and one == "COMMIT",
    "begin": lambda action, one, two: action == sqlite3.SQLITE_TRANSACTION and one == "BEGIN",
    "read of a state": lambda action, one, two: action == sqlite3.SQLITE_READ and (one, two) == ("trial", "state"),
    "read of a name": lambda action, one, two: action == sqlite3.SQLITE_READ and (one, two) == ("once", "name"),
}


def first(book, sim, trial_id="A", path=None):
    watcher = supervisor(sim, version=SHA)
    real, seen = sim.spawn, []

    def spawn(step, args):
        seen.append(counts(path))  # what another connection finds in the file when the first group is made
        return real(step, args)

    sim.spawn = spawn
    found = run_first_trial(book, trial_id, SMALL, ROLES, TWICE, lambda *args: 0, supervisor=watcher, meter=sim.meter, clock=sim.clock,
                            cores=lambda: 1)
    return found, seen


@JOURNALS
@pytest.mark.parametrize("fault", list(FAULTS))
def test_one_statement_of_the_opening_that_does_nothing_starts_nothing_and_leaves_no_half_of_a_trial(tmp_path, journal, fault):
    path = str(tmp_path / "trials.db")
    book = made(path, journal)
    hit = ignoring(book, FAULTS[fault])
    sim = Sim(FAILING)
    found, seen = first(book, sim, path=path)
    assert hit, "the fault was not reached"
    assert found.status == "refused" and found.code in ("book_unverifiable", "open_unconfirmed")
    assert sim.groups == [] and seen == []  # no group, so no permit
    book._db.set_authorizer(None)
    book.close()
    assert counts(path) == (0, 0)  # not a row of a trial that was not started
    book = made(path, journal)  # a new process, the book sound again: the first start is still to come
    late = Sim(hand(0.5))
    found, seen = first(book, late, "B", path)
    assert found == Outcome("stopped", "hand_limit", 1, 500) and seen == [(1, 1)]  # both rows are in the file before the group is
    assert book.started_once() == [(FIRST_TRIAL, "B", "CASH-01 guard test", SHA, "run-1")]
    book.close()


@JOURNALS
def test_the_sound_book_has_both_rows_in_the_file_before_the_first_group_and_refuses_the_second_start(tmp_path, journal):
    path = str(tmp_path / "trials.db")
    book = made(path, journal)
    found, seen = first(book, Sim(FAILING), path=path)
    assert found == Outcome("failed", "step_failed", 1, 500) and seen == [(1, 1)]
    book.close()
    book = made(path, journal)
    late = Sim(hand(0.5))
    assert first(book, late, "B", path) == (Outcome("refused", "started_before"), []) and late.groups == []
    assert book.trials() == [("A", "failed", "step_failed", 2, 1, 1, 500)]
    book.close()


SEALED_FAULTS = {
    "read of a state": (FAULTS["read of a state"], 1),
    "third select": (lambda action, one, two: action == sqlite3.SQLITE_SELECT, 3),
    "first select": (lambda action, one, two: action == sqlite3.SQLITE_SELECT, 1),
    "second select": (lambda action, one, two: action == sqlite3.SQLITE_SELECT, 2),
    "read of a budget": (lambda action, one, two: action == sqlite3.SQLITE_READ and (one, two) == ("trial", "budget_hands"), 1),
    "read of an id": (lambda action, one, two: action == sqlite3.SQLITE_READ and (one, two) == ("trial", "trial_id"), 1),
    "none": (lambda action, one, two: False, 1),
}


@JOURNALS
@pytest.mark.parametrize("entry", ["first", "ordinary"])
@pytest.mark.parametrize("fault", list(SEALED_FAULTS))
def test_a_stopped_book_stays_stopped_though_a_reading_of_it_comes_back_empty(tmp_path, journal, entry, fault):
    path = str(tmp_path / "trials.db")
    book = made(path, journal)
    sim = Sim([("ask",), ("child", True), ("spend", 9.0, 9.0)])
    assert run_trial(book, "earlier", SMALL, ROLES, Allowance(40, 20), lambda *args: 0, supervisor=supervisor(sim), meter=sim.meter,
                     clock=sim.clock, cores=lambda: 1).code == "group_not_stopped"
    kept = book.trials()
    book.close()
    book = made(path, journal)
    wanted, nth = SEALED_FAULTS[fault]
    ignoring(book, wanted, nth)
    late = Sim(hand(0.5))
    if entry == "first":
        found = run_first_trial(book, "B", SMALL, ROLES, Allowance(40, 20), lambda *args: 0, supervisor=supervisor(late, version=SHA),
                                meter=late.meter, clock=late.clock, cores=lambda: 1)
    else:
        found = run_trial(book, "B", SMALL, ROLES, Allowance(40, 20), lambda *args: 0, supervisor=supervisor(late), meter=late.meter,
                          clock=late.clock, cores=lambda: 1)
    assert found.status == "refused" and found.code in ("quota_unknown", "book_unverifiable") and late.groups == []
    if fault == "none":
        assert found.code == "quota_unknown"
    book.close()
    book = TrialBook(path)  # read afresh: a statement prepared under the fault keeps it
    assert book.trials() == kept and book.started_once() == []
    book.close()


@JOURNALS
def test_ordinary_trials_open_one_after_the_other_and_a_commit_that_raises_starts_nothing(tmp_path, journal):
    path = str(tmp_path / "trials.db")
    book = made(path, journal)
    for n in range(3):
        sim = Sim(hand(0.5))
        assert run_trial(book, f"T{n}", SMALL, ROLES, Allowance(40, 20), lambda *args: 0, supervisor=supervisor(sim), meter=sim.meter,
                         clock=sim.clock, cores=lambda: 1) == Outcome("stopped", "hand_limit", 1, 500)
    book._db.set_authorizer(lambda action, one, *rest: sqlite3.SQLITE_DENY if (action, one) == (sqlite3.SQLITE_TRANSACTION, "COMMIT")
                            else sqlite3.SQLITE_OK)
    sim = Sim(hand(0.5))
    found = run_trial(book, "T9", SMALL, ROLES, Allowance(40, 20), lambda *args: 0, supervisor=supervisor(sim), meter=sim.meter,
                      clock=sim.clock, cores=lambda: 1)
    assert found == Outcome("refused", "book_unverifiable") and sim.groups == []
    book.close()
    assert counts(path) == (3, 0)


def test_a_trial_that_another_connection_cannot_find_is_not_started(tmp_path):
    path = str(tmp_path / "trials.db")
    book = TrialBook(path)
    book._path = str(tmp_path / "elsewhere.db")  # the file a second connection opens is not the one that was written
    sim = Sim(hand(0.5))
    found, seen = first(book, sim, path=path)
    assert found == Outcome("refused", "open_unconfirmed") and sim.groups == [] and seen == []
    book.close()
    # the outcome of that commit is not known to the book: it is not tried again, and the row is there for a person to see
    assert counts(path) == (1, 1)
    book = TrialBook(path)
    late = Sim(hand(0.5))
    assert first(book, late, "B", path)[0] == Outcome("refused", "started_before") and late.groups == []
    book.close()


# ----------------------------------------------------- review 8131790934: closing a trial


def ordinary(book, sim, trial_id, allowance):
    return run_trial(book, trial_id, SMALL, ROLES, allowance, lambda *args: 0, supervisor=supervisor(sim), meter=sim.meter,
                     clock=sim.clock, cores=lambda: 1)


def firstly(book, sim, trial_id, allowance):
    return run_first_trial(book, trial_id, SMALL, ROLES, allowance, lambda *args: 0, supervisor=supervisor(sim, version=SHA),
                           meter=sim.meter, clock=sim.clock, cores=lambda: 1)


ENDS = {  # how A ends: its script, and its outcome when the book takes the closing
    "failed": (FAILING, Outcome("failed", "step_failed", 1, 500)),
    "stopped": (hand(0.5), Outcome("stopped", "hand_limit", 1, 500)),
    "use not known": ([("ask",), ("child", True), ("spend", 9.0, 9.0)], Outcome("failed", "group_not_stopped", 0, 2000)),
}
CLOSING = {
    **{column: (lambda action, one, two, column=column: action == sqlite3.SQLITE_UPDATE and (one, two) == ("trial", column))
       for column in ("cpu_ms", "hands", "state", "code")},
    "commit": lambda action, one, two: action == sqlite3.SQLITE_TRANSACTION and one == "COMMIT",
    "begin": lambda action, one, two: action == sqlite3.SQLITE_TRANSACTION and one == "BEGIN",
}


@JOURNALS
@pytest.mark.parametrize("order", ["ordinary then first", "first then ordinary"])
@pytest.mark.parametrize("end", list(ENDS))
@pytest.mark.parametrize("fault", list(CLOSING))
@pytest.mark.parametrize("allowance", [Allowance(2, 2), Allowance(4, 1), Allowance(40, 20)], ids=["2 s 2 hands", "4 s 1 hand", "plenty"])
def test_a_closing_that_is_not_all_in_the_file_leaves_the_trial_open_and_lets_nothing_start(tmp_path, journal, order, end, fault,
                                                                                         allowance):
    path = str(tmp_path / "trials.db")
    one, two = (ordinary, firstly) if order == "ordinary then first" else (firstly, ordinary)
    script, _ = ENDS[end]
    book = made(path, journal)
    sim = Sim(script)
    real = book.settle

    def settle(*args):
        hit.extend(ignoring(book, CLOSING[fault]) for _ in [0])  # the fault starts with the closing, not before
        return real(*args)

    hit = []
    book.settle = settle
    found = one(book, sim, "A", Allowance(40, 20))
    assert hit and hit[0], "the fault was not reached"
    assert found.status == "failed" and found.code == "settle_unconfirmed"  # said plainly; the measure is still given
    assert (found.hands, found.cpu_ms) in ((1, 500), (0, 2000))
    book.close()
    book = made(path, journal)  # a new process
    marks = book.started_once()
    assert book.trials() == [("A", "open", "open", 2, 1, 0, 0)] and len(marks) == (one is firstly)  # as opened, whole
    assert book.charged() == (2000, 1)  # not a part of a closing taken for what is left
    late = Sim(hand(1.75))
    found = two(book, late, "B", allowance)
    assert found.status == "refused" and found.code in ("trial_open", "started_before") and late.groups == []
    assert book.trials() == [("A", "open", "open", 2, 1, 0, 0)] and book.started_once() == marks
    book.close()


@JOURNALS
@pytest.mark.parametrize("order", ["ordinary then first", "first then ordinary"])
@pytest.mark.parametrize("allowance, code", [(Allowance(2, 2), "allowance_exhausted"), (Allowance(4, 1), "allowance_exhausted"),
                                             (Allowance(4, 2), None)], ids=["2 s 2 hands", "4 s 1 hand", "room for both"])
def test_a_closing_that_is_in_the_file_counts_as_it_was_measured(tmp_path, journal, order, allowance, code):
    path = str(tmp_path / "trials.db")
    one, two = (ordinary, firstly) if order == "ordinary then first" else (firstly, ordinary)
    book = made(path, journal)
    assert one(book, Sim(FAILING), "A", Allowance(40, 20)) == Outcome("failed", "step_failed", 1, 500)
    book.close()
    book = made(path, journal)
    assert book.charged() == (500, 1)
    late = Sim(hand(1.75))
    found = two(book, late, "B", allowance)
    if code:
        assert found == Outcome("refused", code) and late.groups == []
    else:
        assert (found.status, found.hands, found.cpu_ms) == ("stopped", 1, 1750) and book.charged() == (2250, 2)
    book.close()


@JOURNALS
@pytest.mark.parametrize("how", ["another file", "the reading fails"])
@pytest.mark.parametrize("order", ["ordinary then first", "first then ordinary", "ordinary then ordinary", "first then first"])
def test_a_closing_that_was_committed_and_not_confirmed_is_known_after_reopening_and_lets_nothing_start(tmp_path, journal, how, order):
    """Review 8131947869: the closed row alone looked like any other, and B was started before anyone had looked."""
    path = str(tmp_path / "trials.db")
    one, two = ((ordinary if name == "ordinary" else firstly) for name in order.split(" then "))
    book = made(path, journal)
    real, read = book.settle, book._history

    def settle(*args):  # the fault starts with the closing: the opening was confirmed as it should be
        if how == "another file":
            book._path = str(tmp_path / "elsewhere.db")
        else:
            book._history = lambda db=None: read(db) if db is None else None
        return real(*args)

    book.settle = settle
    assert one(book, Sim(FAILING), "A", Allowance(40, 20)) == Outcome("failed", "settle_unconfirmed", 1, 500)
    book.close()
    book = made(path, journal)  # a new process, nothing wrong with it
    marks = book.started_once()
    kept = [("A", "failed", "step_failed", 2, 1, 1, 500)]
    assert book.trials() == kept and book.unconfirmed() == ["A"] and len(marks) == (one is firstly)  # what A used is kept
    late = Sim(hand(1.75))
    found = two(book, late, "B", Allowance(40, 20))
    wanted = "started_before" if (one is firstly and two is firstly) else "settle_unconfirmed"
    assert found == Outcome("refused", wanted) and late.groups == []  # no group, so no permit
    assert book.trials() == kept and book.unconfirmed() == ["A"] and book.started_once() == marks
    book.close()


@JOURNALS
def test_a_list_of_unconfirmed_closings_that_cannot_be_read_lets_nothing_start(tmp_path, journal):
    path = str(tmp_path / "trials.db")
    book = made(path, journal)
    assert ordinary(book, Sim(FAILING), "A", Allowance(40, 20)) == Outcome("failed", "step_failed", 1, 500)
    assert book.unconfirmed() == []  # confirmed, and taken off the list
    db = sqlite3.connect(path)
    db.execute("INSERT INTO unconfirmed VALUES ('A')")
    db.commit()
    db.close()
    for wanted in (lambda action, one, two: action == sqlite3.SQLITE_READ and one == "unconfirmed",
                   lambda action, one, two: False):
        book.close()
        book = made(path, journal)
        ignoring(book, wanted)
        late = Sim(hand(0.5))
        found = ordinary(book, late, "B", Allowance(40, 20))
        assert found.status == "refused" and found.code in ("settle_unconfirmed", "book_unverifiable") and late.groups == []
    book.close()


def test_a_closing_another_connection_cannot_find_is_not_taken_as_done(tmp_path):
    path = str(tmp_path / "trials.db")
    book = TrialBook(path)
    real = book.settle

    def settle(*args):
        book._path = str(tmp_path / "elsewhere.db")
        return real(*args)

    book.settle = settle
    assert ordinary(book, Sim(FAILING), "A", Allowance(40, 20)) == Outcome("failed", "settle_unconfirmed", 1, 500)
    book.close()
