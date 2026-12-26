"""How the cost of something grows, measured so that a busy machine does not matter."""

from collections.abc import Callable


def assert_growth(
    cost: Callable[[int], float], small: int, large: int, factor: float, slack: float
) -> None:
    """The large case costs at most `factor` times the small one, plus `slack` seconds.

    Other work on the machine only ever adds time, so the best of a few runs is the
    nearest to the true cost. Both cases are run equally often, in turns.
    """
    best = [float("inf"), float("inf")]
    for _ in range(5):
        best = [min(best[0], cost(small)), min(best[1], cost(large))]
        if best[1] < factor * best[0] + slack:
            return
    raise AssertionError(
        f"{large} cost {best[1]:.2f} s and {small} cost {best[0]:.2f} s, "
        f"more than {factor} times and {slack} s"
    )
