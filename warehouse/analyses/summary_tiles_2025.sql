-- Question: what do the 2025 tiles of the Summary page show, per club and for the chain (club_id = 'ALL')?
-- Design section 7.1; the peak utilisation tile comes from peak_utilisation_2025.sql.
-- Active members are a stock: only the last month is read, never a sum over months. The churn rate is recomputed from
-- the summed counts of January to December; December 2025 is provisional.
with params as (
    select
        date '2025-01-01' as period_start,
        date '2025-12-01' as period_end
),

tiles as (
    select
        coalesce(kpis.club_id, 'ALL') as club_id,
        sum(if(kpis.month_start = params.period_end, kpis.active_members_month_end, 0)) as active_members_at_period_end,
        sum(kpis.churned_members) as churned_members,
        sum(kpis.eligible_members) as eligible_members,
        sum(kpis.recognised_revenue) as recognised_revenue,
        logical_or(kpis.is_churn_provisional) as includes_provisional_month
    from {{ ref('mart_club_month_kpis') }} as kpis
    cross join params
    where kpis.month_start between params.period_start and params.period_end
    group by rollup (kpis.club_id)
)

select
    *,
    safe_divide(churned_members, eligible_members) as churn_rate
from tiles
order by club_id
