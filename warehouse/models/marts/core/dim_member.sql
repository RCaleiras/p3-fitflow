-- Run-in members (first_join_date before the data period) have no observed history before 2023: they sit in the
-- 'pre-2023' cohort with a null cohort_month.
with members as (
    select
        *,
        first_join_date < date '{{ var("calendar_start") }}' as is_run_in
    from {{ ref('stg_member') }}
)

select  -- noqa: ST06
    member_id,
    home_club_id,
    age_band,
    gender,
    acquisition_channel,
    first_join_date,
    if(is_run_in, null, date_trunc(first_join_date, month)) as cohort_month,
    if(is_run_in, 'pre-2023', format_date('%Y-%m', first_join_date)) as cohort_label,
    is_run_in
from members
