{{ config(materialized='table') }}

with open_days as (
    select
        club_id,
        calendar_date,
        generate_array(extract(hour from open_time), extract(hour from close_time) - 1) as slot_hours
    from {{ ref('int_club__calendar') }}
    where is_open
)

select
    open_days.club_id,
    open_days.calendar_date as slot_date,
    slot_hour,
    datetime(open_days.calendar_date, time(slot_hour, 0, 0)) as slot_start,
    club.max_safe_occupancy * 3600 as capacity_seconds
from open_days
cross join unnest(open_days.slot_hours) as slot_hour
inner join {{ ref('stg_club') }} as club
    on open_days.club_id = club.club_id
