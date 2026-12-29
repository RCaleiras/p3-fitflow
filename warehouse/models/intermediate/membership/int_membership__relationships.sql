-- A start more than 30 days after the previous end opens a new relationship; a plan change (1 day) or a gap of
-- 30 days or less continues it. Memberships of one member never overlap (G3 guarantee).
with ordered as (
    select
        membership_id,
        member_id,
        start_date,
        end_date,
        end_reason,
        date_diff(start_date, lag(end_date) over (member_order), day) as previous_gap_days,
        date_diff(lead(start_date) over (member_order), end_date, day) as next_start_gap_days,
        lag(membership_id) over (member_order) is null as is_first_membership
    from {{ ref('stg_membership') }}
    window member_order as (partition by member_id order by start_date, membership_id)
),

numbered as (
    select
        *,
        sum(cast(is_first_membership or previous_gap_days > 30 as int64)) over (
            partition by member_id order by start_date, membership_id
        ) as relationship_number
    from ordered
),

with_end as (
    select
        *,
        concat(member_id, '-R', cast(relationship_number as string)) as relationship_id,
        coalesce(next_start_gap_days is null or next_start_gap_days > 30, true) as is_relationship_end
    from numbered
)

select  -- noqa: ST06
    membership_id,
    member_id,
    relationship_id,
    min(start_date) over (relationship_window) as relationship_start,
    max(if(is_relationship_end, end_date, null)) over (relationship_window) as relationship_end,
    max(if(is_relationship_end, end_reason, null)) over (relationship_window) as relationship_end_reason,
    next_start_gap_days,
    is_relationship_end
from with_end
window relationship_window as (partition by member_id, relationship_id)
