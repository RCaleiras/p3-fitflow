-- Returns every kept visit whose check-in date is covered by no membership of the member. A membership covers
-- start_date to end_date inclusive (a null end_date is open-ended); a gap between memberships is not covered.
select
    visits.visit_id,
    visits.member_id,
    visits.check_in_date
from {{ ref('fct_visits') }} as visits
where not exists (
    select 1
    from {{ ref('stg_membership') }} as memberships
    where
        memberships.member_id = visits.member_id
        and memberships.start_date <= visits.check_in_date
        and (memberships.end_date is null or memberships.end_date >= visits.check_in_date)
)
