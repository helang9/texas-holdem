from pokerkit import Deck, StandardHighHand

DECK = tuple(map(repr, Deck.STANDARD))


def rank(hole: tuple[str, ...], board: tuple[str, ...]) -> int:
    cards = (*hole, *board)
    if (
        len(hole) != 2
        or len(board) != 5
        or len(set(cards)) != 7
        or not set(cards).issubset(DECK)
    ):
        raise ValueError("expected seven distinct standard cards")
    return StandardHighHand.from_game("".join(hole), "".join(board)).entry.index
