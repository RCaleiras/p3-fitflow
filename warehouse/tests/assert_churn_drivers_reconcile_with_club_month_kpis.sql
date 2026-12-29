-- For every home club and month, the driver cells must add up to the churn counts of mart_club_month_kpis. A club and
-- month present on one side only counts as 0 on the other, so it is returned unless every count is 0: a club's
-- opening month (C04 in 2024-09) has a KPI row with 0 eligible members and therefore no driver cell.
with drivers as (
    select
        club_id,
        month_start,
        sum(eligible_members) as eligible_members,
        sum(churned_members) as churned_members,
        sum(churned_voluntary) as churned_voluntary,
        sum(churned_payment_failure) as churned_payment_failure
    from {{ ref('mart_churn_drivers') }}
    group by club_id, month_start
)

select  -- noqa: ST06
    coalesce(kpis.club_id, drivers.club_id) as club_id,
    coalesce(kpis.month_start, drivers.month_start) as month_start,
    kpis.eligible_members as kpi_eligible_members,
    drivers.eligible_members as driver_eligible_members,
    kpis.churned_members as kpi_churned_members,
    drivers.churned_members as driver_churned_members,
    kpis.churned_voluntary as kpi_churned_voluntary,
    drivers.churned_voluntary as driver_churned_voluntary,
    kpis.churned_payment_failure as kpi_churned_payment_failure,
    drivers.churned_payment_failure as driver_churned_payment_failure
from {{ ref('mart_club_month_kpis') }} as kpis
full outer join drivers
    on
        kpis.club_id = drivers.club_id
        and kpis.month_start = drivers.month_start
where
    coalesce(kpis.eligible_members, 0) != coalesce(drivers.eligible_members, 0)
    or coalesce(kpis.churned_members, 0) != coalesce(drivers.churned_members, 0)
    or coalesce(kpis.churned_voluntary, 0) != coalesce(drivers.churned_voluntary, 0)
    or coalesce(kpis.churned_payment_failure, 0) != coalesce(drivers.churned_payment_failure, 0)
