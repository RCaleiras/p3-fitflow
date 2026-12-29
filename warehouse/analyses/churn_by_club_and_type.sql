-- Question: how many members left each club in 2025, and how much of that is voluntary versus payment failure?
-- The monthly churn rate is recomputed from the summed numerator and denominator, never averaged across months.
select
    club_id,
    sum(churned_members) as churned_members,
    sum(churned_voluntary) as churned_voluntary,
    sum(churned_payment_failure) as churned_payment_failure,
    sum(eligible_members) as eligible_member_months,
    safe_divide(sum(churned_members), sum(eligible_members)) as monthly_churn_rate,
    safe_divide(sum(churned_payment_failure), sum(churned_members)) as payment_failure_share_of_churn,
    logical_or(is_churn_provisional) as includes_provisional_month
from {{ ref('mart_club_month_kpis') }}
where month_start between date '2025-01-01' and date '2025-12-01'
group by club_id
order by club_id
