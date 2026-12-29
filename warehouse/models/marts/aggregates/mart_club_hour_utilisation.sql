select
    occupancy.club_id,
    occupancy.slot_start,
    occupancy.slot_date,
    occupancy.slot_hour,
    dates.month_start,
    dates.iso_weekday,
    occupancy.overlap_seconds,
    occupancy.capacity_seconds,
    occupancy.visits_started
from {{ ref('fct_club_hour_occupancy') }} as occupancy
left join {{ ref('dim_date') }} as dates
    on occupancy.slot_date = dates.date_day
