-- Returns clubs whose summed slot overlap seconds differ from the summed duration of their kept visits, so a visit
-- outside every slot is caught. The full outer join also catches a club present on only one side.
with slot_seconds as (
    select
        club_id,
        sum(overlap_seconds) as overlap_seconds
    from {{ ref('fct_club_hour_occupancy') }}
    group by club_id
),

visit_seconds as (
    select
        club_id,
        sum(duration_seconds) as duration_seconds
    from {{ ref('int_visits__durations') }}
    group by club_id
)

select
    slot_seconds.overlap_seconds,
    visit_seconds.duration_seconds,
    coalesce(slot_seconds.club_id, visit_seconds.club_id) as club_id
from slot_seconds
full outer join visit_seconds
    on slot_seconds.club_id = visit_seconds.club_id
where coalesce(slot_seconds.overlap_seconds, 0) != coalesce(visit_seconds.duration_seconds, 0)
