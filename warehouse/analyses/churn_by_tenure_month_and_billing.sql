-- Question: when do new members decide to leave, and when do they actually leave?
-- Design section 6; feeds the decision text of the Churn page. The tenure bands hide this: a monthly cancellation
-- takes effect after 30 days of notice, at the end of the billing period (business_rules.md section 6), so many exits
-- decided in tenure months 1-3 fall in the band 4-12. Annual members leave at the renewal, in tenure month 12.
-- One row per billing period and tenure month (metric_definitions.md section 5a), over eligible member-months: the
-- share that requested a cancellation in the month and the shares that left in it. Months 16 and later are grouped.
-- Run-in members are left out (their tenure is a lower bound), and so is December 2025 (provisional). Requests made in
-- the calendar month of joining are not counted, because a member is first eligible in the month after.
with params as (
    select
        date '2023-01-01' as period_start,
        date '2025-11-01' as period_end
),

member_months as (
    select  -- noqa: ST06
        plans.billing_period,
        least(drivers.tenure_month, 16) as tenure_month_capped,
        drivers.churn_type,
        coalesce(date_trunc(memberships.cancel_requested_date, month) = drivers.month_start, false) as has_request
    from {{ ref('int_member_month__drivers') }} as drivers
    cross join params
    inner join {{ ref('stg_membership') }} as memberships
        on
            drivers.member_id = memberships.member_id
            and drivers.measurement_date >= memberships.start_date
            and (memberships.end_date is null or drivers.measurement_date <= memberships.end_date)
    inner join {{ ref('dim_plan') }} as plans
        on drivers.plan_id = plans.plan_id
    where
        not drivers.is_run_in
        and drivers.month_start between params.period_start and params.period_end
)

select
    billing_period,
    if(tenure_month_capped = 16, '16+', cast(tenure_month_capped as string)) as tenure_month,
    count(*) as eligible_members,
    countif(has_request) as cancellation_requests,
    countif(churn_type = 'voluntary') as churned_voluntary,
    countif(churn_type = 'payment_failure') as churned_payment_failure,
    safe_divide(countif(has_request), count(*)) as request_rate,
    safe_divide(countif(churn_type = 'voluntary'), count(*)) as voluntary_churn_rate,
    safe_divide(countif(churn_type = 'payment_failure'), count(*)) as payment_failure_churn_rate
from member_months
group by billing_period, tenure_month_capped
order by billing_period desc, tenure_month_capped asc
