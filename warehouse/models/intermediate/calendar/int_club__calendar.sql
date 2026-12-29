{{ config(materialized='table') }}

with days as (
    select calendar_date
    from unnest(generate_date_array(date('{{ var("calendar_start") }}'), date('{{ var("calendar_end") }}')))
        as calendar_date
),

club_days as (
    select
        club.club_id,
        club.club_format,
        club.open_date,
        days.calendar_date,
        closed_days.day is not null as is_closed_day,
        holidays.holiday_date is not null
        or extract(dayofweek from days.calendar_date) in (1, 7) as is_weekend_hours
    from {{ ref('stg_club') }} as club
    cross join days
    left join {{ ref('calendar_closed_days') }} as closed_days
        on
            extract(month from days.calendar_date) = closed_days.month
            and extract(day from days.calendar_date) = closed_days.day
    left join {{ ref('calendar_public_holidays') }} as holidays
        on days.calendar_date = holidays.holiday_date
),

classified as (
    select
        club_id,
        club_format,
        calendar_date,
        calendar_date >= open_date and not is_closed_day as is_open,
        if(is_weekend_hours, 'weekend', 'weekday') as day_type
    from club_days
)

select
    classified.club_id,
    classified.calendar_date,
    classified.is_open,
    classified.day_type,
    if(classified.is_open, hours.open_time, null) as open_time,
    if(classified.is_open, hours.close_time, null) as close_time
from classified
inner join {{ ref('calendar_opening_hours') }} as hours
    on
        classified.club_format = hours.club_format
        and classified.day_type = hours.day_type
