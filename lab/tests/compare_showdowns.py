"""Optional offline comparison. From lab/ run python -m tests.compare_showdowns."""

import json
import subprocess
from pathlib import Path
from random import Random

from engine.hand_evaluator import DECK, rank

NODE = """
import fs from 'node:fs';
import {determineWinners} from './src/index.js';

const cases = JSON.parse(fs.readFileSync(0, 'utf8'));
const results = cases.map(([board, hands]) => {
    const players = hands.map((hole, id) => ({id, hole}));
    return determineWinners(players, board).winners;
});
console.log(JSON.stringify(results));
"""


def deals():
    rng = Random(73021)
    for n in range(2, 10):
        for _ in range(125):
            cards = rng.sample(DECK, 5 + 2 * n)
            yield cards[:5], [cards[i : i + 2] for i in range(5, len(cards), 2)]
    yield ["Ah", "Kd", "Qc", "Js", "Td"], [["2c", "3c"], ["4h", "5h"]]
    yield ["Ah", "2d", "3d", "4s", "Td"], [["5h", "7s"], ["5c", "6h"]]


def main() -> None:
    cases = list(deals())
    output = subprocess.check_output(
        ["node", "--input-type=module", "-e", NODE],
        input=json.dumps(cases),
        text=True,
        cwd=Path(__file__).resolve().parents[2],
    )
    winners = json.loads(output)
    for (board, hands), actual in zip(cases, winners, strict=True):
        scores = [rank(tuple(hand), tuple(board)) for hand in hands]
        expected = [i for i, score in enumerate(scores) if score == max(scores)]
        if sorted(actual) != expected:
            raise AssertionError((board, hands, expected, actual))
    print(f"{len(cases)} matched, {sum(len(ids) > 1 for ids in winners)} split pots")


if __name__ == "__main__":
    main()
