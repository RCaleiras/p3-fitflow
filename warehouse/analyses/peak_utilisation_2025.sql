-- Question: how full is each club, and the chain, at its busy hours of the week?
-- Design section 7.1 (Correction 2); feeds the peak utilisation tile on the Summary page.
-- Peak utilisation (metric_definitions.md section 9) is the nearest-rank 90th percentile of the weekday x hour cell
-- utilisations: the cell at rank ceil(0.9 * N) in ascending order. It is a real cell, shown with its weekday, hour,
-- seconds and N. For the chain (club_id = 'ALL'), each cell first sums the clubs.
with params as (
    select
        date '2025-01-01' as period_start,
        date '2025-12-01' as period_end
),

cells as (
    select
        scope as club_id,
        utilisation.iso_weekday,
        utilisation.slot_hour,
        sum(utilisation.overlap_seconds) as overlap_seconds,
        sum(utilisation.capacity_seconds) as capacity_seconds
    from {{ ref('mart_club_hour_utilisation') }} as utilisation
    cross join params
    cross join unnest([utilisation.club_id, 'ALL']) as scope
    where utilisation.month_start between params.period_start and params.period_end
    group by scope, utilisation.iso_weekday, utilisation.slot_hour
),

ranked as (
    select
        *,
        safe_divide(overlap_seconds, capacity_seconds) as cell_utilisation,
        count(*) over (partition by club_id) as cell_count,
        row_number() over (
            partition by club_id
            order by safe_divide(overlap_seconds, capacity_seconds), iso_weekday, slot_hour
        ) as cell_rank
    from cells
)

select
    club_id,
    iso_weekday,
    slot_hour,
    overlap_seconds,
    capacity_seconds,
    cell_utilisation as peak_utilisation,
    cell_rank,
    cell_count
from ranked
-- ceil(0.9 * N) in integer arithmetic, so no floating-point error can move the rank.
where cell_rank = div(9 * cell_count + 9, 10)
order by club_id
