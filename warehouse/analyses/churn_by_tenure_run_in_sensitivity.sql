-- Question: does banding run-in members on a lower-bound tenure hide the churn of the first three months?
-- Design section 6 (Correction 5); feeds the note next to the tenure view on the Churn page.
-- Churn rate by tenure band (metric_definitions.md section 5a) for all members, without run-in members and for run-in
-- members only. December 2025 (provisional) is left out, and the period starts in 2023-02 like the attendance views.
with params as (
    select
        date '2023-02-01' as period_start,
        date '2025-11-01' as period_end
),

bands as (
    select
        drivers.tenure_band,
        sum(drivers.eligible_members) as eligible_all,
        sum(drivers.churned_members) as churned_all,
        sum(if(drivers.is_run_in, 0, drivers.eligible_members)) as eligible_without_run_in,
        sum(if(drivers.is_run_in, 0, drivers.churned_members)) as churned_without_run_in,
        sum(if(drivers.is_run_in, drivers.eligible_members, 0)) as eligible_run_in,
        sum(if(drivers.is_run_in, drivers.churned_members, 0)) as churned_run_in
    from {{ ref('mart_churn_drivers') }} as drivers
    cross join params
    where drivers.month_start between params.period_start and params.period_end
    group by drivers.tenure_band
)

select
    *,
    safe_divide(churned_all, eligible_all) as churn_rate_all,
    safe_divide(churned_without_run_in, eligible_without_run_in) as churn_rate_without_run_in,
    safe_divide(churned_run_in, eligible_run_in) as churn_rate_run_in
from bands
order by case tenure_band when '1-3' then 1 when '4-12' then 2 else 3 end
