-- Question: which hours of the week are busiest at each club, relative to capacity?
-- Utilisation is recomputed per club, weekday and hour as summed overlap seconds over summed capacity seconds.
select
    club_id,
    iso_weekday,
    slot_hour,
    sum(overlap_seconds) / 3600 as occupancy_hours,
    safe_divide(sum(overlap_seconds), sum(capacity_seconds)) as utilisation
from {{ ref('mart_club_hour_utilisation') }}
group by club_id, iso_weekday, slot_hour
qualify
    row_number() over (
        partition by club_id order by safe_divide(sum(overlap_seconds), sum(capacity_seconds)) desc
    ) <= 5
order by club_id asc, utilisation desc
