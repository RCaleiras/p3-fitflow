from datetime import date

import pytest

from fitflow_gen.dates import anniversary


# --- billing-date calendar (business_rules.md §7: anniversary-day fallback) ---


@pytest.mark.parametrize(
    "start, months, expected",
    [
        (date(2024, 3, 15), 0, date(2024, 3, 15)),
        (date(2024, 3, 15), 1, date(2024, 4, 15)),
        (date(2024, 11, 15), 2, date(2025, 1, 15)),
        # Day missing in the month -> last day of that month.
        (date(2023, 1, 31), 1, date(2023, 2, 28)),
        (date(2024, 1, 31), 1, date(2024, 2, 29)),
        (date(2024, 1, 30), 3, date(2024, 4, 30)),
        (date(2024, 3, 31), 1, date(2024, 4, 30)),
        # The original day returns in later months.
        (date(2023, 1, 31), 2, date(2023, 3, 31)),
        # Annual terms use the same fallback.
        (date(2024, 2, 29), 12, date(2025, 2, 28)),
        (date(2024, 2, 29), 48, date(2028, 2, 29)),
    ],
)
def test_anniversary_falls_back_to_month_end_and_keeps_original_day(start, months, expected):
    assert anniversary(start, months) == expected
