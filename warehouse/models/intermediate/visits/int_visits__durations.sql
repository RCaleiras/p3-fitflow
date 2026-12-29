{{ config(materialized='table') }}

with kept as (
    select
        visit_id,
        club_id,
        check_in_at,
        check_out_at as check_out_at_raw
    from {{ ref('int_visits__deduplicated') }}
    where not is_duplicate
),

medians as (
    select distinct
        club_id,
        cast(
            floor(
                percentile_cont(datetime_diff(check_out_at_raw, check_in_at, second), 0.5) over (partition by club_id)
            ) as int64
        ) as club_median_seconds
    from kept
    where check_out_at_raw is not null
),

with_closing as (
    select
        kept.visit_id,
        kept.club_id,
        kept.check_in_at,
        kept.check_out_at_raw,
        medians.club_median_seconds,
        datetime(calendar.calendar_date, calendar.close_time) as closing_at
    from kept
    left join medians
        on kept.club_id = medians.club_id
    left join {{ ref('int_club__calendar') }} as calendar
        on
            kept.club_id = calendar.club_id
            and date(kept.check_in_at) = calendar.calendar_date
),

effective as (
    select
        *,
        coalesce(
            check_out_at_raw,
            least(datetime_add(check_in_at, interval club_median_seconds second), closing_at)
        ) as check_out_at_effective
    from with_closing
)

select
    visit_id,
    club_id,
    check_in_at,
    check_out_at_raw,
    check_out_at_effective,
    club_median_seconds,
    datetime_diff(check_out_at_effective, check_in_at, second) as duration_seconds,
    check_out_at_raw is null as is_checkout_imputed
from effective
