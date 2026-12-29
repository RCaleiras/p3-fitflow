-- One row per cohort label, home club and cohort age, counted from fct_member_month rows only: a cell exists exactly
-- where member-month rows exist, so nothing appears after the data end. The pre-2023 run-in bucket has no real cohort
-- age; its age counts months from the first observed month (data start) and is flagged for filtering.
with members as (
    select
        member_id,
        home_club_id,
        month_start,
        cohort_label,
        is_retained,
        is_provisional,
        cohort_label = 'pre-2023' as is_pre_2023_bucket,
        if(cohort_label = 'pre-2023', null, parse_date('%Y-%m', cohort_label)) as cohort_month,
        if(
            cohort_label = 'pre-2023',
            date_diff(month_start, date '{{ var("calendar_start") }}', month),
            cohort_age
        ) as cohort_age
    from {{ ref('fct_member_month') }}
),

cohort_sizes as (
    select
        cohort_label,
        home_club_id,
        count(distinct member_id) as cohort_size
    from members
    group by cohort_label, home_club_id
),

cells as (
    select
        cohort_label,
        cohort_month,
        home_club_id,
        cohort_age,
        logical_or(is_pre_2023_bucket) as is_pre_2023_bucket,
        countif(is_retained) as retained_members,
        logical_or(is_provisional) as is_provisional
    from members
    group by cohort_label, cohort_month, home_club_id, cohort_age
)

select
    cells.cohort_label,
    cells.cohort_month,
    cells.cohort_age,
    cells.home_club_id,
    cohort_sizes.cohort_size,
    cells.retained_members,
    cells.is_provisional,
    cells.is_pre_2023_bucket
from cells
inner join cohort_sizes
    on
        cells.cohort_label = cohort_sizes.cohort_label
        and cells.home_club_id = cohort_sizes.home_club_id
