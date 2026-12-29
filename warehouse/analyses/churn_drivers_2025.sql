-- Question: which member groups had the highest churn in 2025, by tenure, plan and recent attendance?
-- Design section 6; feeds the driver views and the decision text of the Churn page.
-- Churn rate by driver (metric_definitions.md section 5a), recomputed from summed counts. December 2025 is
-- provisional. The three cuts describe the same members one driver at a time; they are not independent effects.
with params as (
    select
        date '2025-01-01' as period_start,
        date '2025-12-01' as period_end
),

drivers as (
    select mart.*
    from {{ ref('mart_churn_drivers') }} as mart
    cross join params
    where mart.month_start between params.period_start and params.period_end
),

cuts as (
    select
        'tenure' as driver,
        tenure_band as band,
        eligible_members,
        churned_members,
        churned_voluntary,
        churned_payment_failure,
        is_churn_provisional
    from drivers
    union all
    select
        'plan' as driver,
        plan_id as band,
        eligible_members,
        churned_members,
        churned_voluntary,
        churned_payment_failure,
        is_churn_provisional
    from drivers
    union all
    select
        'attendance' as driver,
        attendance_band as band,
        eligible_members,
        churned_members,
        churned_voluntary,
        churned_payment_failure,
        is_churn_provisional
    from drivers
    -- Redundant inside 2025; it keeps the cut correct if the period is widened (attendance starts in 2023-02).
    where
        month_start >= date '2023-02-01'
        and attendance_band != 'unknown'
)

select
    driver,
    band,
    sum(eligible_members) as eligible_members,
    sum(churned_members) as churned_members,
    sum(churned_voluntary) as churned_voluntary,
    sum(churned_payment_failure) as churned_payment_failure,
    safe_divide(sum(churned_members), sum(eligible_members)) as churn_rate,
    logical_or(is_churn_provisional) as includes_provisional_month
from cuts
group by driver, band
order by driver, band
