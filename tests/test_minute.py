"""Minute parsing + period derivation (SPEC §3.1)."""

import pytest

from wdp.claim import Minute


def test_spec_example_45_plus_2():
    # SPEC §3.1: "45+2" is {period: 1, minute: 45, added: 2}.
    m = Minute.parse("45+2")
    assert (m.period, m.minute, m.added) == (1, 45, 2)


@pytest.mark.parametrize(
    "raw, period, minute, added",
    [
        ("12'", 1, 12, 0),        # bbc-style, first half
        ("45'+5", 1, 45, 5),      # first-half stoppage stays period 1
        ("47'", 2, 47, 0),        # second half
        ("90'+7", 2, 90, 7),      # second-half stoppage
        ("63 min", 2, 63, 0),     # guardian-style prose minute
        ("105'+2", 3, 105, 2),    # extra-time first period
        ("120'+1", 4, 120, 1),    # extra-time second period
    ],
)
def test_period_derivation(raw, period, minute, added):
    m = Minute.parse(raw)
    assert (m.period, m.minute, m.added) == (period, minute, added)


def test_explicit_period_override():
    # A shootout entry: period 5 forced regardless of the minute digits.
    m = Minute.parse("3", period=5)
    assert m.period == 5 and m.minute == 3


def test_minuteless_string_is_rejected():
    with pytest.raises(ValueError):
        Minute.parse("half-time")
