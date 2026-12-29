"""Acceptance bound for the realised duplicate-scan count (S10 Stage 2; G1, S8).

`generate_duplicate_scans` selects each of the N_eligible originals with probability
p = 0.01 x N_all / N_eligible, so the duplicate count D is Binomial(N_eligible, p) with mean
0.01 x N_all. Acceptance: |D - 0.01 x N_all| <= 4 sqrt(N_eligible p (1 - p)), unrounded and
inclusive. N_all is `DuplicateScans.admitted_count` and N_eligible is `eligible_count`.
Zero eligible originals is invalid input, even with nothing admitted (the specification does not
permit an exception, whatever `generate_duplicate_scans` does for an empty population).
The helper lives in the tests: production code is unchanged (it is the sibling of
`missing_checkout_within_bound`, which does live in `defects.py`).
"""

import math

import pytest

from fitflow_gen.defects import DUPLICATE_SHARE

DUPLICATE_BOUND_SDS = 4


def duplicates_within_bound(n_all: int, n_eligible: int, count: int, share: float = DUPLICATE_SHARE) -> bool:
    """|count - share N_all| <= 4 sqrt(N_eligible p (1 - p)) with p = share N_all / N_eligible."""
    if n_all < 0 or n_eligible < 0 or n_eligible > n_all:
        raise ValueError(f"invalid populations: {n_eligible} eligible of {n_all} admitted")
    if n_eligible == 0:
        raise ValueError(f"no eligible originals among the {n_all} admitted visits")
    if not 0 <= count <= n_eligible:
        raise ValueError(f"invalid count: {count} duplicates of {n_eligible} eligible originals")
    p = share * n_all / n_eligible
    if p > 1:
        raise ValueError(f"duplicate probability {p:.4g} exceeds 1")
    return abs(count - share * n_all) <= DUPLICATE_BOUND_SDS * math.sqrt(n_eligible * p * (1 - p))


# N_all = 200,000 and N_eligible = 10,000 give p = 0.2 exactly: mean 2,000, sd 40, bound 160.


def test_bound_at_round_numbers_includes_both_edges_and_excludes_the_next_count():
    assert duplicates_within_bound(200_000, 10_000, 2160)
    assert not duplicates_within_bound(200_000, 10_000, 2161)
    assert duplicates_within_bound(200_000, 10_000, 1840)
    assert not duplicates_within_bound(200_000, 10_000, 1839)


def test_bound_uses_the_target_of_all_admitted_visits_not_of_the_eligible_ones():
    # 1% of the 400 admitted is 4; 1% of the 300 eligible would be 3. p = 4/300, sd = sqrt(300 p (1 - p)).
    sd = math.sqrt(300 * (4 / 300) * (1 - 4 / 300))

    assert duplicates_within_bound(400, 300, 4 + int(4 * sd))
    assert not duplicates_within_bound(400, 300, 4 + int(4 * sd) + 1)


def test_bound_is_evaluated_without_rounding():
    # N_all = 1,000 and N_eligible = 1,000: mean 10, sd = sqrt(9.9) = 3.1464, bound 12.586.
    assert duplicates_within_bound(1000, 1000, 22)  # |22 - 10| = 12 <= 12.586
    assert not duplicates_within_bound(1000, 1000, 23)  # 13 > 12.586 (rounding the bound up to 13 would pass)
    assert duplicates_within_bound(1000, 1000, 0)  # |0 - 10| = 10


def test_ordinary_valid_populations_are_accepted_or_rejected_by_the_bound():
    # N_all = 400, N_eligible = 300: mean 4, p = 4/300, sd = sqrt(300 p (1 - p)) = 1.987, bound 7.95.
    assert duplicates_within_bound(400, 300, 4)
    assert duplicates_within_bound(400, 300, 11)  # |11 - 4| = 7 <= 7.95
    assert not duplicates_within_bound(400, 300, 12)  # 8 > 7.95
    assert duplicates_within_bound(400, 300, 0)  # |0 - 4| = 4
    assert duplicates_within_bound(50_000, 50_000, 500)  # everyone eligible: p = 0.01 exactly


@pytest.mark.parametrize(
    "n_all, n_eligible, count, message",
    [
        (100, 0, 0, "no eligible"),  # admitted visits but none eligible
        (0, 0, 0, "no eligible"),  # nothing admitted: zero eligible originals is invalid input too
        (0, 0, 1, "no eligible"),
        (100, 101, 0, "invalid populations"),  # more eligible than admitted
        (-1, 0, 0, "invalid populations"),
        (100, -1, 0, "invalid populations"),
        (100, 50, -1, "invalid count"),
        (100, 50, 51, "invalid count"),  # more duplicates than eligible originals
        (10_000, 99, 0, "exceeds 1"),  # p = 100 / 99
    ],
)
def test_invalid_inputs_are_errors(n_all, n_eligible, count, message):
    with pytest.raises(ValueError, match=message):
        duplicates_within_bound(n_all, n_eligible, count)
