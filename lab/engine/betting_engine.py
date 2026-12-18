from dataclasses import dataclass


@dataclass(frozen=True)
class Options:
    call: int
    minimum: int | None
    maximum: int | None

    def validate(self, action: str, target: int | None):
        if action in ("fold", "call" if self.call else "check") and target is None:
            return
        if (
            action == "raise_to"
            and type(target) is int
            and self.minimum is not None
            and self.minimum <= target <= self.maximum
        ):
            return
        raise ValueError("illegal action or street total")


def options(
    seat: int,
    bets: list[int],
    stacks: list[int],
    live: set[int],
    price: int,
    increment: int,
    acted: dict[int, int],
) -> Options:
    other = any(stacks[i] for i in live - {seat})
    if not other:
        price = max(bets[i] for i in live)
    call = min(stacks[seat], price - bets[seat])
    maximum = bets[seat] + stacks[seat]
    # Several incomplete all-ins can cumulatively reopen betting.
    reopened = seat not in acted or price - acted[seat] >= increment
    if not other or maximum <= price or not reopened:
        return Options(call, None, None)
    return Options(call, min(maximum, price + increment), maximum)
