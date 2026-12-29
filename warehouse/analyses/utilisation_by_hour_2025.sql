-- Question: which hours are full and which are empty, on weekdays and at the weekend?
-- Design section 7.3; feeds the Utilisation decision text and the executive report.
-- All clubs, calendar year 2025. Utilisation is summed overlap seconds over summed capacity seconds: the average share
-- of the maximum safe occupancy, estimated from check-ins and check-outs. Peaks within an hour are higher.
with params as (
    select
        date '2025-01-01' as period_start,
        date '2025-12-31' as period_end
)

select  -- noqa: ST06
    if(slots.iso_weekday >= 6, 'weekend', 'weekday') as day_type,
    slots.slot_hour,
    sum(slots.overlap_seconds) as overlap_seconds,
    sum(slots.capacity_seconds) as capacity_seconds,
    safe_divide(sum(slots.overlap_seconds), sum(slots.capacity_seconds)) as utilisation
from {{ ref('mart_club_hour_utilisation') }} as slots
cross join params
where slots.slot_date between params.period_start and params.period_end
group by day_type, slots.slot_hour
order by day_type asc, slots.slot_hour asc
