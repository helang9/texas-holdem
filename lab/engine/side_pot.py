from dataclasses import dataclass


@dataclass(frozen=True)
class Pot:
    gross: int
    rake: int
    eligible: tuple[int, ...]
    winners: tuple[int, ...]


def settle(paid: list[int], scores: dict[int, int], button: int, bps: int, cap: int):
    """Scores contain only live seats. Return unmatched chips before taking rake."""
    awards = [0] * len(paid)
    refunds = awards.copy()
    pots = []
    prev = gross = fee = 0
    for level in sorted(set(paid) - {0}):
        members = [i for i, x in enumerate(paid) if x >= level]
        amount = (level - prev) * len(members)
        prev = level
        if len(members) == 1:
            refunds[members[0]] = amount
            continue
        eligible = tuple(i for i in members if i in scores)
        best = max(scores[i] for i in eligible)
        winners = tuple(
            sorted(
                (i for i in eligible if scores[i] == best),
                key=lambda i: (i - button - 1) % len(paid),
            )
        )
        gross += amount
        rake = min(cap, gross * bps // 10000) - fee
        fee += rake
        share, extra = divmod(amount - rake, len(winners))
        for j, i in enumerate(winners):
            awards[i] += share + (j < extra)
        pots.append(Pot(amount, rake, eligible, winners))
    if sum(awards) + sum(refunds) + fee != sum(paid):
        raise RuntimeError("unbalanced pots")
    return awards, refunds, pots
