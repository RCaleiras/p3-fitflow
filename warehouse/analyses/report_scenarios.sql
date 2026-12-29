-- Question: what would each decision of the executive report be worth, under one stated assumption each?
-- Design section 7.5. These are projections, not observations: every assumption is a parameter below, chosen for
-- illustration and not estimated from the data. The base is calendar year 2025, all clubs (December provisional).
-- The scenarios must not be added together: the early exits of the second are part of the exits of the first.
with params as (
    select
        date '2025-01-01' as period_start,
        date '2025-12-01' as period_end,
        0.10 as monthly_plan_voluntary_exit_reduction,
        0.25 as early_exit_reduction,
        0.10 as recovery_rate_points_gained,
        0.10 as member_growth
),

exits as (
    select
        count(*) as eligible_members,
        countif(drivers.is_churned) as churned_members,
        countif(drivers.churn_type = 'voluntary' and plans.billing_period = 'monthly') as monthly_voluntary_exits,
        countif(
            drivers.churn_type = 'voluntary'
            and plans.billing_period = 'monthly'
            and drivers.tenure_month between 2 and 4
        ) as early_voluntary_exits
    from {{ ref('int_member_month__drivers') }} as drivers
    cross join params
    inner join {{ ref('dim_plan') }} as plans
        on drivers.plan_id = plans.plan_id
    where drivers.month_start between params.period_start and params.period_end
),

payments as (
    select
        sum(kpis.first_attempt_failures) - sum(kpis.provisional_failed_invoices) as resolved_failures,
        sum(kpis.recovered_invoices) as recovered_invoices,
        sum(kpis.written_off_amount) as written_off_amount
    from {{ ref('mart_club_month_kpis') }} as kpis
    cross join params
    where kpis.month_start between params.period_start and params.period_end
),

weekday_hours as (
    select safe_divide(sum(slots.overlap_seconds), sum(slots.capacity_seconds)) as utilisation
    from {{ ref('mart_club_hour_utilisation') }} as slots
    cross join params
    where slots.month_start between params.period_start and params.period_end
    group by slots.iso_weekday, slots.slot_hour
),

busiest as (
    select max(utilisation) as utilisation
    from weekday_hours
)

select
    1 as scenario,
    'Monthly churn rate if voluntary exits on monthly plans fall' as measure,
    params.monthly_plan_voluntary_exit_reduction as assumption,
    safe_divide(exits.churned_members, exits.eligible_members) as base_figure,
    safe_divide(
        exits.churned_members - exits.monthly_voluntary_exits * params.monthly_plan_voluntary_exit_reduction,
        exits.eligible_members
    ) as projected_figure,
    exits.monthly_voluntary_exits * params.monthly_plan_voluntary_exit_reduction as units_changed
from exits
cross join params
union all
select
    2 as scenario,
    'Voluntary exits in tenure months 2 to 4 on monthly plans, if onboarding reduces them' as measure,
    params.early_exit_reduction as assumption,
    exits.early_voluntary_exits as base_figure,
    exits.early_voluntary_exits * (1 - params.early_exit_reduction) as projected_figure,
    exits.early_voluntary_exits * params.early_exit_reduction as units_changed
from exits
cross join params
union all
select
    3 as scenario,
    'Amount written off (EUR) if the recovery rate rises, same average invoice' as measure,
    params.recovery_rate_points_gained as assumption,
    cast(payments.written_off_amount as float64) as base_figure,
    cast(payments.written_off_amount as float64) * (1 - safe_divide(
        params.recovery_rate_points_gained * payments.resolved_failures,
        payments.resolved_failures - payments.recovered_invoices
    )) as projected_figure,
    params.recovery_rate_points_gained * payments.resolved_failures as units_changed
from payments
cross join params
union all
select
    4 as scenario,
    'Utilisation of the busiest weekday and hour, if visits grow with members' as measure,
    params.member_growth as assumption,
    busiest.utilisation as base_figure,
    busiest.utilisation * (1 + params.member_growth) as projected_figure,
    busiest.utilisation * params.member_growth as units_changed
from busiest
cross join params
order by scenario
