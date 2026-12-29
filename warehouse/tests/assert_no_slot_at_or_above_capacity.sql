-- Returns slots whose overlap seconds reach or exceed capacity (max safe occupancy x 3600), a breach of the G3 rule.
select
    club_id,
    slot_start,
    overlap_seconds,
    capacity_seconds
from {{ ref('fct_club_hour_occupancy') }}
where overlap_seconds >= capacity_seconds
