"""Fixtures shared by the lab's tests."""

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
