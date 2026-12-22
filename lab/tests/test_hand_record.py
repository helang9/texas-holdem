"""D02-02A: single-hand audit record, JSON round trip and read-only replay.

Expected values are written out by hand from the task (Issue #1, comment
7966813798). Seats count from 0, button 0, blinds 100/200, no ante, rake 500
basis points capped at 600. Amounts are virtual cents.
"""

import copy
import json
from random import Random

import pytest

from database import hand_record as hr
from database.hand_record import Verdict, dumps, loads, record_hand, verify, verify_text
from engine.game_engine import Hand, Rules
from engine.hand_evaluator import DECK

RULES = Rules(100, 200, 0, 500, 600)
RULES_JSON = {"sb": 100, "bb": 200, "ante": 0, "rake_bps": 500, "cap": 600}
# the engine sources at main 22de4df
BASELINE_ENGINE = "sha256:89763e3ff19e081a51df13b75dacd25582acb4c1f6b4ba3ad72af8a8ef8457e2"


def shuffled(seed):
    deck = list(DECK)
    Random(seed).shuffle(deck)
    return deck


def step(street, seat, action, target, amount, street_total, pot):
    return {"street": street, "seat": seat, "action": action, "target": target,
            "amount": amount, "street_total": street_total, "pot": pot}


def rows(*values):
    return [dict(zip(("seat", "contributed", "refunded", "won", "stack_after"), (i, *v)))
            for i, v in enumerate(values)]


def play(stacks, seed, moves):
    hand = Hand(list(stacks), 0, seed, RULES)
    for move in moves:
        hand.act(*move)
    return hand


CASES = {
    # 0 raises to 1000, 1 and 2 fold: no flop, 800 back, 500 won, no rake
    "raise_and_folds": {
        "stacks": [1000, 1000, 1000], "seed": 1,
        "moves": [(0, "raise_to", 1000), (1, "fold"), (2, "fold")],
        "forced": [step(0, 1, "sb", None, 100, 100, 100), step(0, 2, "bb", None, 200, 200, 300)],
        "actions": [step(0, 0, "raise_to", 1000, 1000, 1000, 1300),
                 step(0, 1, "fold", None, 0, 100, 1300),
                 step(0, 2, "fold", None, 0, 200, 1300)],
        "board": [], "rake": 0,
        "seats": rows((1000, 800, 500, 1300), (100, 0, 0, 900), (200, 0, 0, 800)),
    },
    # 0 calls, 1 checks; on the flop 1 bets to 800 and 0 folds: pot 400, 800 back, rake 20
    "flop_bet_and_fold": {
        "stacks": [1000, 1000], "seed": 42,
        "moves": [(0, "call"), (1, "check"), (1, "raise_to", 800), (0, "fold")],
        "forced": [step(0, 0, "sb", None, 100, 100, 100), step(0, 1, "bb", None, 200, 200, 300)],
        "actions": [step(0, 0, "call", None, 100, 200, 400),
                 step(0, 1, "check", None, 0, 200, 400),
                 step(1, 1, "raise_to", 800, 800, 800, 1200),
                 step(1, 0, "fold", None, 0, 0, 1200)],
        "board": ["Jh", "6c", "Js"], "rake": 20,
        "seats": rows((200, 0, 0, 800), (1000, 800, 380, 1180)),
    },
    # only the two blinds; the big blind is all in for 50 and the board runs out
    "blinds_only_all_in": {
        "stacks": [500, 50], "seed": 9, "moves": [],
        "forced": [step(0, 0, "sb", None, 100, 100, 100), step(0, 1, "bb", None, 50, 50, 150)],
        "actions": [],
        "board": ["Ks", "6s", "5h", "9h", "Jd"], "rake": 5,
        "seats": rows((100, 50, 0, 450), (50, 0, 95, 95)),
    },
}


def expected(name):
    c = copy.deepcopy(CASES[name])
    return {
        "format": 1, "engine": BASELINE_ENGINE, "evaluator": hr.EVALUATOR,
        "table": "t1", "hand_no": 7, "stacks": c["stacks"], "button": 0, "rules": dict(RULES_JSON),
        "seed": c["seed"], "deck": shuffled(c["seed"]),
        "forced": c["forced"], "actions": c["actions"], "board": c["board"],
        "seats": c["seats"], "rake": c["rake"],
    }


def made(name):
    c = CASES[name]
    return record_hand(play(c["stacks"], c["seed"], c["moves"]), "t1", 7)


def refused(record, code, path):
    before = copy.deepcopy(record)
    for _ in range(2):
        assert verify(record) == Verdict(False, code, path)
    assert record == before  # the record is only read
    assert verify_text(dumps(record)) == Verdict(False, code, path)


def test_engine_is_the_reviewed_baseline():
    assert hr.ENGINE == BASELINE_ENGINE and hr.FORMAT == 1


@pytest.mark.parametrize("name", CASES)
def test_record_matches_the_hand_written_expectation(name):
    assert made(name) == expected(name)


@pytest.mark.parametrize("name", CASES)
def test_round_trip_and_two_independent_replays(name):
    text = dumps(expected(name))  # the hand-written record, not the module's output
    assert dumps(loads(text)) == text and loads(text) == expected(name)
    assert json.loads(text) == expected(name)
    first, second = loads(text), loads(text)
    assert verify(first) == Verdict(True, "ok", "")
    assert verify(second) == Verdict(True, "ok", "")
    assert first == second == expected(name)
    assert verify_text(text) == Verdict(True)


def test_chips_add_up_in_the_expectations():
    for c in CASES.values():
        assert sum(r["stack_after"] for r in c["seats"]) + c["rake"] == sum(c["stacks"])
        for r, start in zip(c["seats"], c["stacks"]):
            assert start - r["contributed"] + r["refunded"] + r["won"] == r["stack_after"]


def test_mispaid_result_that_still_balances():
    r = expected("flop_bet_and_fold")
    r["seats"][0]["stack_after"], r["seats"][1]["stack_after"] = 801, 1179
    assert 801 + 1179 + r["rake"] == 2000
    refused(r, "result_mismatch", "seats[0].stack_after")
    r = expected("flop_bet_and_fold")
    r["seats"][1]["won"], r["rake"] = 381, 19
    refused(r, "result_mismatch", "seats[1].won")
    r = expected("flop_bet_and_fold")
    r["rake"] = 19
    refused(r, "result_mismatch", "rake")


def test_undealt_cards_reordered():
    r = expected("raise_and_folds")
    r["deck"][50], r["deck"][51] = r["deck"][51], r["deck"][50]  # never dealt in this hand
    refused(r, "deck_mismatch", "deck[50]")


def test_seed_does_not_match_the_deck():
    r = expected("raise_and_folds")
    r["seed"] = 2
    code = verify(r)
    assert (code.ok, code.code) == (False, "deck_mismatch") and code.path.startswith("deck[")
    assert r["seed"] == 2 and r["deck"] == shuffled(1)  # no other seed tried, nothing rewritten


def test_missing_and_unknown_fields():
    for name in hr._TOP_FIELDS:
        r = expected("flop_bet_and_fold")
        del r[name]
        refused(r, "missing_field", name)
    r = expected("flop_bet_and_fold")
    del r["actions"][2]["target"]
    refused(r, "missing_field", "actions[2].target")
    r = expected("flop_bet_and_fold")
    del r["seats"][1]["refunded"]
    refused(r, "missing_field", "seats[1].refunded")
    r = expected("flop_bet_and_fold")
    del r["rules"]["cap"]
    refused(r, "missing_field", "rules.cap")
    r = expected("flop_bet_and_fold")
    r["note"] = "x"
    refused(r, "unknown_field", "")
    r = expected("flop_bet_and_fold")
    r["seats"][0]["bonus"] = 1
    refused(r, "unknown_field", "seats[0]")


def test_wrong_types_are_not_coerced():
    for path, value in (("hand_no", True), ("rake", 20.0), ("seed", "42"), ("button", None)):
        r = expected("flop_bet_and_fold")
        r[path] = value
        assert verify(r) == Verdict(False, "bad_type", path)
    r = expected("flop_bet_and_fold")
    r["stacks"][1] = 1000.0
    assert verify(r) == Verdict(False, "bad_type", "stacks[1]")
    r = expected("flop_bet_and_fold")
    r["deck"][3] = "1x"
    assert verify(r) == Verdict(False, "bad_value", "deck[3]")
    r = expected("flop_bet_and_fold")
    r["deck"][3] = r["deck"][4]
    assert verify(r) == Verdict(False, "bad_value", "deck")
    r = expected("flop_bet_and_fold")
    r["actions"][0]["action"] = "bb"
    assert verify(r) == Verdict(False, "bad_value", "actions[0].action")


def test_actions_out_of_order():
    r = expected("raise_and_folds")
    r["actions"][1], r["actions"][2] = r["actions"][2], r["actions"][1]
    refused(r, "wrong_actor", "actions[1].seat")
    r = expected("flop_bet_and_fold")
    r["actions"][0], r["actions"][1] = r["actions"][1], r["actions"][0]
    refused(r, "wrong_actor", "actions[0].seat")
    r = expected("flop_bet_and_fold")
    r["actions"][2]["street"] = 0
    refused(r, "wrong_street", "actions[2].street")


def test_illegal_actions():
    r = expected("raise_and_folds")
    r["actions"][0].update(target=300, amount=300, street_total=300, pot=600)  # minimum is 400
    refused(r, "illegal_action", "actions[0]")
    r = expected("raise_and_folds")
    r["actions"][0].update(target=1001)  # more than the stack
    refused(r, "illegal_action", "actions[0]")
    r = expected("flop_bet_and_fold")
    r["actions"][1]["action"] = "call"  # nothing to call
    refused(r, "illegal_action", "actions[1]")
    r = expected("flop_bet_and_fold")
    r["actions"][0]["target"] = 200  # a call takes no target
    refused(r, "illegal_action", "actions[0]")


def test_recorded_amounts_differ_from_the_engine():
    r = expected("flop_bet_and_fold")
    r["actions"][0]["amount"] = 99
    refused(r, "history_mismatch", "actions[0].amount")
    r = expected("flop_bet_and_fold")
    r["actions"][3]["pot"] = 1201
    refused(r, "history_mismatch", "actions[3].pot")


def test_unfinished_and_overlong_records():
    r = expected("flop_bet_and_fold")
    r["actions"].pop()
    refused(r, "not_finished", "actions[3]")
    r = expected("raise_and_folds")
    r["actions"] = []
    refused(r, "not_finished", "actions[0]")
    r = expected("flop_bet_and_fold")
    r["actions"].append(step(1, 1, "check", None, 0, 800, 1200))
    refused(r, "action_after_end", "actions[4]")
    r = expected("blinds_only_all_in")
    r["actions"].append(step(0, 0, "call", None, 0, 100, 150))
    refused(r, "action_after_end", "actions[0]")
    with pytest.raises(ValueError, match="hand not finished"):
        record_hand(Hand([1000, 1000], 0, 42, RULES), "t1", 7)


def test_forced_bets_are_the_engines():
    r = expected("blinds_only_all_in")
    r["forced"][1].update(amount=200, street_total=200, pot=300)  # the blind is capped at 50
    refused(r, "forced_mismatch", "forced[1].amount")
    r = expected("flop_bet_and_fold")
    r["forced"].pop()
    refused(r, "forced_mismatch", "forced[1]")
    r = expected("flop_bet_and_fold")
    r["forced"].append(step(0, 0, "ante", None, 0, 100, 300))
    refused(r, "forced_mismatch", "forced[2]")
    r = expected("flop_bet_and_fold")
    r["forced"][0], r["forced"][1] = r["forced"][1], r["forced"][0]
    refused(r, "forced_mismatch", "forced[0].seat")


def test_unsupported_versions():
    r = expected("flop_bet_and_fold")
    r["format"] = 2
    refused(r, "unsupported_format", "format")
    r = expected("flop_bet_and_fold")
    r["engine"] = "sha256:" + "0" * 64
    refused(r, "unsupported_engine", "engine")
    r = expected("flop_bet_and_fold")
    r["evaluator"] = "pokerkit 0.0.1"
    refused(r, "unsupported_engine", "evaluator")


def test_opening_inputs_changed():
    r = expected("flop_bet_and_fold")
    r["rules"]["rake_bps"] = 0  # the recorded rake of 20 no longer follows
    refused(r, "result_mismatch", "seats[1].won")
    r = expected("flop_bet_and_fold")
    r["rules"]["sb"] = 300  # small blind above big blind
    refused(r, "invalid_rules", "rules")
    r = expected("flop_bet_and_fold")
    r["stacks"] = [1000]
    refused(r, "bad_value", "seats")
    r = expected("flop_bet_and_fold")
    r["stacks"][0] = 0
    refused(r, "invalid_table", "stacks")
    r = expected("flop_bet_and_fold")
    r["button"] = 1
    assert verify(r).ok is False
    r = expected("flop_bet_and_fold")
    r["stacks"][0] = 900
    refused(r, "result_mismatch", "seats[0].stack_after")


def test_board_changed():
    r = expected("flop_bet_and_fold")
    r["board"][2] = "Jd"
    refused(r, "result_mismatch", "board[2]")
    r = expected("flop_bet_and_fold")
    r["board"].append("2c")
    refused(r, "result_mismatch", "board[3]")
    r = expected("raise_and_folds")
    r["board"] = shuffled(1)[7:10]  # no flop was dealt
    refused(r, "result_mismatch", "board[0]")
    r = expected("blinds_only_all_in")
    r["board"].pop()
    refused(r, "result_mismatch", "board[4]")


def test_text_that_is_not_a_record():
    good = dumps(expected("flop_bet_and_fold"))
    for text in ("", "[]", "nope", good[:-1], good[:-1] + ',"rake":19}', '{"rake":NaN}'):
        assert verify_text(text) == Verdict(False, "bad_text", "")
        with pytest.raises(ValueError, match="^not a valid record text$"):
            loads(text)


def test_verdicts_and_errors_quote_no_hidden_value():
    seed = 918273645
    hand = Hand([1000, 1000], 0, seed, RULES)
    hand.act(0, "fold")
    good = record_hand(hand, "t1", 7)
    assert verify(good).ok
    secrets = [str(seed), *good["deck"]]

    def clean(text):
        return not any(s in text for s in secrets)

    tampered = []
    for edit in (
        lambda r: r["deck"].reverse(),
        lambda r: r.update(seed=seed + 1),
        lambda r: r["deck"].__setitem__(0, "zz"),
        lambda r: r.update(seed=str(seed)),
        lambda r: r.update(board=r["deck"][:3]),
        lambda r: r.update({good["deck"][0]: 1}),
        lambda r: r["actions"][0].update(action="call", amount=1),
        lambda r: r.pop("deck"),
    ):
        r = copy.deepcopy(good)
        edit(r)
        tampered.append(r)
    for r in tampered:
        verdict = verify(r)
        assert not verdict.ok and clean(repr(verdict)), verdict
    with pytest.raises(ValueError) as caught:
        loads(dumps(good)[:-1])
    assert clean(str(caught.value)) and caught.value.__cause__ is None


def test_randomly_played_hands_replay():
    """Not an expectation test: every finished hand the engine can produce must replay."""
    rng = Random(2026)
    showdowns = 0
    for seed in range(300):
        n = rng.randint(2, 6)
        rules = Rules(100, 200, rng.choice((0, 25)), 500, 600)
        hand = Hand([rng.choice((150, 1000, 5000)) for _ in range(n)], rng.randrange(n), seed, rules)
        while hand.actor is not None:
            menu = hand.legal()
            choice = rng.random()
            if menu.minimum is not None and choice < 0.3:
                hand.act(hand.actor, "raise_to", rng.randint(menu.minimum, menu.maximum))
            elif choice < 0.4:
                hand.act(hand.actor, "fold")
            else:
                hand.act(hand.actor, "call" if menu.call else "check")
        showdowns += len(hand.live) > 1
        text = dumps(record_hand(hand, "fuzz", seed))
        assert verify_text(text) == Verdict(True), seed
    assert showdowns > 50
