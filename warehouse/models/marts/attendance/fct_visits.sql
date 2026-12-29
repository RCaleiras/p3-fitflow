with duplicates as (
    select
        kept_visit_id,
        count(*) as dropped_duplicate_scans
    from {{ ref('int_visits__deduplicated') }}
    where is_duplicate
    group by kept_visit_id
)

select
    durations.visit_id,
    scans.member_id,
    durations.club_id as visited_club_id,
    member.home_club_id,
    durations.check_in_at,
    durations.check_out_at_raw,
    durations.check_out_at_effective,
    durations.duration_seconds,
    durations.is_checkout_imputed,
    date(durations.check_in_at) as check_in_date,
    coalesce(duplicates.dropped_duplicate_scans, 0) as dropped_duplicate_scans
from {{ ref('int_visits__durations') }} as durations
inner join {{ ref('int_visits__deduplicated') }} as scans
    on durations.visit_id = scans.visit_id
left join {{ ref('stg_member') }} as member
    on scans.member_id = member.member_id
left join duplicates
    on durations.visit_id = duplicates.kept_visit_id
