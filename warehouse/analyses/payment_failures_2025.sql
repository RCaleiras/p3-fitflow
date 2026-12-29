-- Question: what do failed payments cost, and how much churn do they cause next to members who choose to leave?
-- Design section 7.3; feeds the Churn and Revenue decision texts and the executive report.
-- Home club, calendar year 2025, all clubs. December 2025 churn and recovery are provisional. The recovery rate follows
-- metric_definitions.md section 7.4. The written-off amount is dated by the month of the final failed attempt.
with params as (
    select
        date '2025-01-01' as period_start,
        date '2025-12-01' as period_end
),

totals as (
    select
        sum(kpis.churned_members) as churned_members,
        sum(kpis.churned_voluntary) as churned_voluntary,
        sum(kpis.churned_payment_failure) as churned_payment_failure,
        sum(kpis.first_attempt_failures) as first_attempt_failures,
        sum(kpis.recovered_invoices) as recovered_invoices,
        sum(kpis.provisional_failed_invoices) as provisional_failed_invoices,
        sum(kpis.written_off_amount) as written_off_amount,
        sum(kpis.recognised_revenue) as recognised_revenue
    from {{ ref('mart_club_month_kpis') }} as kpis
    cross join params
    where kpis.month_start between params.period_start and params.period_end
)

select
    *,
    safe_divide(churned_voluntary, churned_members) as voluntary_share_of_churn,
    safe_divide(recovered_invoices, first_attempt_failures - provisional_failed_invoices) as recovery_rate,
    safe_divide(written_off_amount, recognised_revenue) as written_off_share_of_recognised
from totals
