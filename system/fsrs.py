"""FSRS-6: when will he forget this card? (the open scheduler that Anki uses, with its default numbers)

Every card has a strength S (after S days he remembers it with 90 %) and a hardness D (1 easy … 10 hard).
An answer is 1 forgot · 2 hard · 3 good · 4 easy. Formulas: github.com/open-spaced-repetition (awesome-fsrs wiki, py-fsrs);
test_memory.py compares this file with the values from the tests of py-fsrs.
"""

from math import exp

W = (0.212, 1.2931, 2.3065, 8.2956, 6.4133, 0.8334, 3.0194, 0.001, 1.8722, 0.1666, 0.796, 1.4835, 0.0614, 0.2629,
     1.6483, 0.6014, 1.8729, 0.5425, 0.0912, 0.0658, 0.1542)
DECAY = -W[20]
FACTOR = 0.9 ** (1 / DECAY) - 1
LONGEST = 36500


def recall(days, s):
    """The chance that he still knows it after so many days."""
    return (1 + FACTOR * max(0, days) / s) ** DECAY


def interval(s, retention=0.9):
    """Days until the chance has fallen to the wanted value."""
    return min(max(1, round(s / FACTOR * (retention ** (1 / DECAY) - 1))), LONGEST)


def _first_d(g):
    return W[4] - exp(W[5] * (g - 1)) + 1


def _clamp(d):
    return min(max(d, 1.0), 10.0)


def first(g):
    """(S, D) after the first answer."""
    return W[g - 1], _clamp(_first_d(g))


def review(s, d, g, days):
    """(S, D) after another answer, so many days after the last one (0 = the same day)."""
    if days < 1:
        grow = exp(W[17] * (g - 3 + W[18])) * s ** -W[19]
        new = s * (max(grow, 1.0) if g > 1 else grow)
    else:
        r = recall(days, s)
        if g == 1:
            new = min(W[11] * d ** -W[12] * ((s + 1) ** W[13] - 1) * exp((1 - r) * W[14]), s / exp(W[17] * W[18]))
        else:
            new = s * (1 + exp(W[8]) * (11 - d) * s ** -W[9] * (exp((1 - r) * W[10]) - 1)
                       * (W[15] if g == 2 else 1) * (W[16] if g == 4 else 1))
    harder = d - W[6] * (g - 3) * (10 - d) / 9
    return max(new, 0.001), _clamp(W[7] * _first_d(4) + (1 - W[7]) * harder)
