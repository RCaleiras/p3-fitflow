-- Visits attributed to the home club and visits attributed to the visited club are two splits of the same kept
-- visits, so over the whole chain and period they must add up to the same total; the active member-days must equal
-- the G3 report total. Returns one row when either check fails.
-- 13103952 = chain active member-days in docs/validation/g3_report.md (Task 13 adds the seed-based reconciliation).
with totals as (
    select
        sum(home_club_visits) as home_club_visits,
        sum(visited_club_visits) as visited_club_visits,
        sum(home_club_active_member_days) as home_club_active_member_days
    from {{ ref('mart_club_month_kpis') }}
)

select *
from totals
where
    home_club_visits != visited_club_visits
    or home_club_active_member_days != 13103952
