-- A visit touches the hours from its check-in hour to the hour holding its last second. Stepping back one
-- microsecond from the check-out keeps a visit that ends exactly on the hour out of the next slot.
with visit_hours as (
    select
        club_id,
        check_in_at,
        check_out_at_effective,
        datetime_add(datetime_trunc(check_in_at, hour), interval hour_offset hour) as slot_start
    from {{ ref('int_visits__durations') }}
    cross join unnest(
        generate_array(
            0,
            datetime_diff(
                datetime_trunc(datetime_sub(check_out_at_effective, interval 1 microsecond), hour),
                datetime_trunc(check_in_at, hour),
                hour
            )
        )
    ) as hour_offset
),

overlaps as (
    select
        club_id,
        slot_start,
        datetime_diff(
            least(check_out_at_effective, datetime_add(slot_start, interval 1 hour)),
            greatest(check_in_at, slot_start),
            second
        ) as overlap_seconds
    from visit_hours
),

slot_overlaps as (
    select
        club_id,
        slot_start,
        sum(overlap_seconds) as overlap_seconds
    from overlaps
    where overlap_seconds > 0
    group by club_id, slot_start
),

slot_starts as (
    select
        club_id,
        datetime_trunc(check_in_at, hour) as slot_start,
        count(*) as visits_started
    from {{ ref('int_visits__durations') }}
    group by club_id, slot_start
)

select
    slots.club_id,
    slots.slot_start,
    slots.slot_date,
    slots.slot_hour,
    slots.capacity_seconds,
    coalesce(slot_overlaps.overlap_seconds, 0) as overlap_seconds,
    coalesce(slot_starts.visits_started, 0) as visits_started
from {{ ref('int_club__hour_slots') }} as slots
left join slot_overlaps
    on
        slots.club_id = slot_overlaps.club_id
        and slots.slot_start = slot_overlaps.slot_start
left join slot_starts
    on
        slots.club_id = slot_starts.club_id
        and slots.slot_start = slot_starts.slot_start
