"""D02-02J: the ledger events of a whole session with full rebuys, tried on a fresh ledger.

Scope (Issue #1, comment 8011622729): offline virtual chips, one writer, fixed
seats. Nothing outside is written. `rebuy_events` reads a stored session,
has `check_rebuys` (D02-02H) pass all of it, and then lists what a cash
ledger would be sent, in order:

- the table registration;
- for each seat in seat order: OPEN (sequence 0) and the first BUYIN
  (sequence 1, unit 1);
- for each hand: a BUYIN for each seat that rebuys before it, in seat order,
  with the hand about to start as its unit, and then the hand for the whole
  table, settled independently as in D02-02D.

Sequence numbers are per seat: a rebuy uses one, so after it that seat's hands
are numbered one higher than those of a seat that did not rebuy. No TOPUP,
STOP or CLOSE is listed and no score is given. A seat with nothing left after
the last planned hand buys nothing.

The list is returned only after a ledger opened in memory has accepted every
item and, seat by seat and sequence number by sequence number, its journal is
the expected one in full: figures, the stored detail of each hand, and every
posting's accounts, direction and amount, with whole numbers only. Each seat's
balance rows must be exactly its four accounts as those postings leave them.
Equity samples and total rake (what the seats between them paid away at the table) must agree with what
`check_rebuys` worked out. A trial ledger that cannot be read back gives
`trial_unverifiable`; that ledger is closed on every way out. Otherwise
the answer is a code and a place and no events at all: part of a session
cannot be booked from it. An equity above the 64-bit range is refused here by
seat and hand, before the ledger is asked to store it.

Only `plan.first_hand_seq == 2` is taken. Results carry codes, places and
amounts; no cards, seeds or stored text.
"""

import sqlite3
from dataclasses import dataclass

from .cash_feed import FeedPlan
from .cash_rebuy import _INT64, _input_error, check_rebuys
from .db_identity import source_unverifiable
from .hand_settlement import settle_record
from .hand_store import HandStore


@dataclass(frozen=True)
class RebuyEvents:
    """With `ok` false there are no steps and no figures."""

    ok: bool
    code: str = "ok"
    path: str = ""
    steps: tuple = ()  # the ledger's own TableSpec, then Event and TableHand objects, in the order to send
    bank_cents: tuple[int, ...] | None = None
    table_cents: tuple[int, ...] | None = None
    net_cents: tuple[int, ...] | None = None
    rake_cents: int | None = None


def _build(records, plan, funding, check, api):
    """(steps with their places, what each seat's journal and equity samples should be), or a refusal."""
    rules = dict(plan.rules)
    owners = [t for _, t in plan.seats]
    steps = [("table", api.TableSpec(plan.table_id, plan.seats, rules["rake_bps"], rules["cap"]))]
    journal = [[] for _ in owners]
    samples = [[] for _ in owners]
    bank = []
    for seat, (owner, (start, buyin)) in enumerate(zip(owners, funding)):
        steps.append((f"seats[{seat}].open",
                      api.open_event(owner, start, plan.planned_hands, rules["bb"], buyin)))
        steps.append((f"seats[{seat}].buyin", api.buyin_event(owner, 1, 1, buyin, start - buyin, buyin)))
        journal[seat] += [(0, 0, "OPEN", start, 0, {}, (("SEED", "BANK", start),)),
                          (1, 1, "BUYIN", start - buyin, buyin, {}, (("BANK", "TABLE", buyin),))]
        samples[seat].append((0, start))
        bank.append(start - buyin)
    seq = [2] * len(owners)
    rebuys = {(r.hand_no, r.seat): r for r in check.rebuys}

    for record in records:
        n = record["hand_no"]
        for seat, owner in enumerate(owners):
            if rebuy := rebuys.get((n, seat)):
                bank[seat] = rebuy.bank_after_cents
                steps.append((f"hand[{n}].stacks[{seat}]", api.buyin_event(
                    owner, seq[seat], n, rebuy.amount_cents, bank[seat], rebuy.amount_cents)))
                journal[seat].append((seq[seat], n, "BUYIN", bank[seat], rebuy.amount_cents, {},
                                      (("BANK", "TABLE", rebuy.amount_cents),)))
                seq[seat] += 1
        for seat, row in enumerate(record["seats"]):
            if bank[seat] + row["stack_after"] > _INT64:
                return "equity_out_of_range", f"hand[{n}].seats[{seat}]"
        settlement = settle_record(record)
        rows = tuple(
            api.SeatResult(seat, record["stacks"][seat], row["contributed"], row["refunded"], row["won"],
                           row["stack_after"], owners[seat], seq[seat])
            for seat, row in enumerate(record["seats"])
        )
        steps.append((f"hand[{n}]", api.TableHand(
            plan.table_id, n, rows, len(record["board"]) >= 3, record["rake"],
            tuple(enumerate(settlement.expected_after_cents)), rules["rake_bps"], rules["cap"])))
        for seat, row in enumerate(record["seats"]):
            before, after = record["stacks"][seat], row["stack_after"]
            detail = {
                "table_id": plan.table_id, "hand_no": n, "seat": seat, "stack_before_cents": before,
                "contributed_cents": row["contributed"], "refunded_uncalled_cents": row["refunded"],
                "won_net_of_rake_cents": row["won"], "stack_after_cents": after, "rake_info_cents": record["rake"],
            }
            moved = ((("OTHERS", "TABLE", after - before),) if after > before
                     else (("TABLE", "OTHERS", before - after),) if after < before else ())
            journal[seat].append((seq[seat], n, "HAND_RESULT", bank[seat], after, detail, moved))
            samples[seat].append((seq[seat], bank[seat] + row["stack_after"]))
            seq[seat] += 1
    return steps, journal, samples


def _same(a, b) -> bool:
    """Equal and of the same kinds all the way down: 1, True and 1.0 are three different things."""
    if type(a) is not type(b):
        return False
    if type(a) is dict:
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if type(a) is tuple:
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    return a == b


def _accounts(rows) -> dict:
    """Every account of one seat after the expected postings; each seat's accounts sum to zero."""
    cents = {"SEED": 0, "BANK": 0, "TABLE": 0, "OTHERS": 0}
    for row in rows:
        for payer, payee, amount in row[6]:
            cents[payer] -= amount
            cents[payee] += amount
    return cents


def _row_difference(booked, expected):
    """Which part of one journal row is not as expected: "" for its figures, else the part's name."""
    if type(booked) is not tuple or len(booked) != 7 or not _same(tuple(booked[:5]), expected[:5]):
        return ""
    if not _same(booked[5], expected[5]):  # field by field, whole numbers only
        return ".detail"
    lines = booked[6]
    if type(lines) is not tuple or not _same(tuple(tuple(line) for line in lines), expected[6]):
        return ".postings"  # which accounts, which way, how much, how many lines
    return None


class _Unreadable(Exception):
    """The trial ledger could not be read back."""


def _read(call, *args):
    """A read of the trial ledger: a refused read, or stored detail that is absent, not text or not JSON."""
    try:
        return call(*args)
    except (sqlite3.Error, ValueError, TypeError):  # what was said or stored is not passed on
        raise _Unreadable from None


def _samples(db, owner):
    return db.execute("SELECT seq, equity_cents FROM equity_samples WHERE trajectory_id = ? ORDER BY seq",
                      (owner,)).fetchall()


def _trial(ledger, steps, journal, samples, plan, check):
    """None when a fresh ledger takes every step and ends where the check said it would."""
    for place, step in steps:
        if place == "table":
            answer = ledger.register_table(step)
        elif place.startswith("hand[") and "." not in place:
            answer = ledger.submit_hand(step)
        else:
            answer = ledger.submit(step)
        if answer.code != "accepted":
            return answer.code, place
    db = getattr(ledger, "_db", None)
    if type(db) is not sqlite3.Connection:
        return "trial_unverifiable", "trial"
    lost = 0  # what the seats together paid to the rest of the table and did not get back: the rake
    for seat, owner in plan.seats:
        # the balance rows are kept apart from the postings: all of them, no more, to the cent
        expected_cents = _accounts(journal[seat])
        if (not _same(_read(ledger.balances, owner), expected_cents)
                or (expected_cents["BANK"], expected_cents["TABLE"])
                != (check.bank_cents[seat], check.table_cents[seat])):
            return "trial_mismatch", f"balances[seat={seat}]"
        rows = _read(ledger.journal, owner)
        if len(rows) != len(journal[seat]):
            return "trial_mismatch", f"journal[seat={seat}]"
        for booked, expected in zip(rows, journal[seat]):
            part = _row_difference(booked, expected)
            if part is not None:
                return "trial_mismatch", f"journal[seat={seat},seq={expected[0]}]{part}"
            for payer, payee, amount in expected[6]:  # now known to be what is booked
                lost += amount * ((payee == "OTHERS") - (payer == "OTHERS"))
        taken = _read(_samples, db, owner)
        if taken != samples[seat]:
            return "trial_mismatch", f"equity_samples[seat={seat}]"
    if lost != check.rake_cents:
        return "trial_mismatch", "rake"
    return None


def rebuy_events(store: HandStore, plan: FeedPlan, funding, api) -> RebuyEvents:
    """`funding` as for `check_rebuys`; `api` is the cash ledger module, used only for an in-memory ledger."""
    if found := _input_error(plan, funding):
        return RebuyEvents(False, *found)
    if plan.first_hand_seq != 2:
        return RebuyEvents(False, "bad_plan", "plan.first_hand_seq")
    check = check_rebuys(store, plan, funding)
    if not check.ok:
        return RebuyEvents(False, check.code, check.path)
    if source_unverifiable(store):
        return RebuyEvents(False, "source_unverifiable", "source")
    try:
        records = store.records(plan.session_id)[:plan.planned_hands]
    except sqlite3.Error:  # what the driver said is not passed on
        return RebuyEvents(False, "source_unverifiable", "source")
    built = _build(records, plan, funding, check, api)
    if len(built) == 2:
        return RebuyEvents(False, *built)
    steps, journal, samples = built
    ledger = api.CashLedger(":memory:")
    try:
        try:
            found = _trial(ledger, steps, journal, samples, plan, check)
        except (_Unreadable, sqlite3.Error):  # read back, or a step the driver failed on
            return RebuyEvents(False, "trial_unverifiable", "trial")
        if found:
            return RebuyEvents(False, *found)
    finally:
        ledger.close()
    return RebuyEvents(True, "ok", "", tuple(step for _, step in steps),
                       check.bank_cents, check.table_cents, check.net_cents, check.rake_cents)
