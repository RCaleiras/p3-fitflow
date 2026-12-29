-- Returns clubs whose hour-slot count differs from the sum of opening hours over their open days.
with expected as (
    select
        club_id,
        sum(time_diff(close_time, open_time, hour)) as expected_slots
    from {{ ref('int_club__calendar') }}
    where is_open
    group by club_id
),

actual as (
    select
        club_id,
        count(*) as actual_slots
    from {{ ref('int_club__hour_slots') }}
    group by club_id
)

select
    expected.club_id,
    expected.expected_slots,
    coalesce(actual.actual_slots, 0) as actual_slots
from expected
left join actual
    on expected.club_id = actual.club_id
where expected.expected_slots != coalesce(actual.actual_slots, 0)
