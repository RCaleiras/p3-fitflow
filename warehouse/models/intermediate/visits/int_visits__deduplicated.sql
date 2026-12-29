{{ config(materialized='table') }}

{% set duplicate_window_seconds = 120 %}

with scans as (
    select
        visit_id,
        member_id,
        club_id,
        check_in_at,
        check_out_at,
        datetime_diff(
            check_in_at,
            lag(check_in_at) over (partition by member_id, club_id order by check_in_at, visit_id),
            second
        ) as previous_scan_gap_seconds
    from {{ ref('stg_visit') }}
),

flagged as (
    select
        *,
        coalesce(previous_scan_gap_seconds <= {{ duplicate_window_seconds }}, false) as is_duplicate
    from scans
),

grouped as (
    select
        *,
        last_value(if(is_duplicate, null, visit_id) ignore nulls) over (
            partition by member_id, club_id
            order by check_in_at, visit_id
            rows between unbounded preceding and current row
        ) as duplicate_group_id
    from flagged
)

select
    visit_id,
    member_id,
    club_id,
    check_in_at,
    check_out_at,
    previous_scan_gap_seconds,
    is_duplicate,
    duplicate_group_id,
    if(is_duplicate, duplicate_group_id, null) as kept_visit_id
from grouped
