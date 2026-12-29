-- 2022-01-01 covers run-in invoice periods; 2026-12-31 covers annual revenue schedules.
with days as (
    select date_day
    from unnest(generate_date_array(date '2022-01-01', date '2026-12-31')) as date_day
)

select
    days.date_day,
    date_trunc(days.date_day, month) as month_start,
    last_day(days.date_day, month) as month_end,
    extract(year from days.date_day) as year,
    mod(extract(dayofweek from days.date_day) + 5, 7) + 1 as iso_weekday,
    holidays.holiday_date is not null as is_public_holiday,
    closed_days.day is not null as is_closed_day,
    days.date_day between date '2023-01-01' and date '2025-12-31' as is_in_data_period
from days
left join {{ ref('calendar_public_holidays') }} as holidays
    on days.date_day = holidays.holiday_date
left join {{ ref('calendar_closed_days') }} as closed_days
    on
        extract(month from days.date_day) = closed_days.month
        and extract(day from days.date_day) = closed_days.day
