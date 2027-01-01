"""CASH-10D: what 10D reads of a book the entries have stopped, on the joint copy (Issue #1, plan 8214497449). Made-up machine and clock."""

import sqlite3
from types import SimpleNamespace

import pytest

pytest.importorskip("training.linux_ops", reason="this branch alone is not the joint copy")

from training import run_material

from . import test_last_reading_store as last

_the_project_s_group = last._the_project_s_group  # a fixture


@pytest.mark.parametrize("journal", ["DELETE", "WAL"])
@pytest.mark.parametrize("entry", ["the timing", "the trial"])
def test_a_book_whose_highest_reading_was_lost_is_read_here_as_the_entries_read_it(tmp_path, monkeypatch, entry, journal):
    """Review 8280583570: the one row gone by the entry's own raising, and neither a mark nor a note taken. The entry turns everyone
    away, the account says a run is not settled, and here the last run's reading is not its own: none of the three goes on with it."""
    base, run_id = last.BASE[entry], last.LAST[entry]
    last.made_before(monkeypatch, tmp_path, entry, journal, ("CREATE TRIGGER lost " + last.LOST["the row gone"].format(when=f"NEW.children > {base + 0.05}"),), last.NO_MARK, last.NO_NOTE)
    last.shown_last(monkeypatch, 0.0, 0.125)
    host, paths = last.machine() if entry == "the timing" else last.OnLinux(piece=4096), last.opened(monkeypatch)
    found, *_ = (last.timing if entry == "the timing" else last.trial)(tmp_path, host, journal=journal)
    path = str(tmp_path / "t0.db") if entry == "the timing" else paths[0]
    assert last.no_result(found, entry) and last.said_of(path)[0] != ()
    db = sqlite3.connect(path)
    (tails, left, _, begun, top), runs = run_material._after(db), {row[0]: row for row in db.execute("SELECT * FROM run ORDER BY rowid").fetchall()}
    db.close()
    assert tails[run_id][1] == 1 and top == pytest.approx((1.0, base)) and left[run_id][0] == pytest.approx((1.0, base + 0.125))
    assert run_material._taken_over(SimpleNamespace(runs=runs, begun=begun, left=left, top=top)) == [(run_id, "not_its_reading")]
    for reading in (1.0, 2.0, 90.0):
        assert last.later(path, reading, reading, ("mtt", "run-9", "z", False))[:2] == ("refused", 0)
