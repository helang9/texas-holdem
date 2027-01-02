"""Fixtures shared by the lab's tests."""

import contextlib

import pytest


@pytest.fixture(scope="module")
def stand_in_books():
    """For the modules whose settling is a stand-in (review 8144699584).

    `cash_flow` asks the batch path's own question of the feed plan before the first permit. These modules replace
    the batch path with a stand-in and hand it stand-in plans, so here that question has nobody to be asked of:
    the chain is absent, as it is where #20 is not installed. The real question is asked of real feed plans in
    test_cash_flow_store.py and test_cash_scenarios_store.py."""
    from training import cash_flow

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(cash_flow, "_chain", lambda: None)
        yield


@contextlib.contextmanager
def _without_their_words():
    from training import book_judgment

    real = book_judgment.doubts

    def asked(seen):
        return [one for one in real(seen) if one[2] != "not_its_budget" and (one[2] not in ("no_line", "not_its_charge") or seen.calls.get(one[0]))]

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(book_judgment, "doubts", asked)
        yield


@pytest.fixture(scope="module")
def stand_in_calls():
    """For the modules whose supervisors are stand-ins that hand out no record of a call, or whose books are written by
    hand (CASH-11A).

    An entry asks `book_judgment` of every run in the book before it begins one, and a run with no line of any call
    (`no_line`, and a charge that no call accounts for, `not_its_charge`), or a trial of a limit no entry gives with that
    charge (`not_its_budget`), stops it: rightly. Here these words alone are left out, the first two only of a run that
    has no line at all; every other is asked as it is. That they do
    stop an entry, and the audit with it, is held in test_book_judgment.py, of books the guard and the entry wrote."""
    with _without_their_words():
        yield


@pytest.fixture
def stand_in_calls_here():
    """The same for one test, in a module whose other tests are held to all of it."""
    with _without_their_words():
        yield
