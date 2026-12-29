-- Home-club membership counts per club and month over the FULL data calendar (every club, every month, zeros
-- included), plus the trailing-12-month churn window. The window is a 12-row frame over that calendar, so a club that
-- opened late (C04) still divides by 12 months: missing months count as 0 eligible and 0 churned.
with months as (
    select distinct month_start
    from {{ ref('dim_date') }}
    where is_in_data_period
),

spine as (
    select
        clubs.club_id,
        months.month_start
    from {{ ref('dim_club') }} as clubs
    cross join months
),

monthly as (
    select
        home_club_id as club_id,
        month_start,
        countif(is_active_month_end) as active_members_month_end,
        countif(is_new) as new_members,
        countif(is_reactivation) as reactivations,
        countif(is_start_unclassified) as unclassified_starts,
        sum(cancellation_requests) as cancellation_requests,
        countif(is_eligible) as eligible_members,
        countif(is_churned) as churned_members,
        countif(is_churned and churn_type = 'voluntary') as churned_voluntary,
        countif(is_churned and churn_type = 'payment_failure') as churned_payment_failure,
        sum(active_member_days) as home_club_active_member_days
    from {{ ref('fct_member_month') }}
    group by home_club_id, month_start
),

filled as (
    select
        spine.club_id,
        spine.month_start,
        coalesce(monthly.active_members_month_end, 0) as active_members_month_end,
        coalesce(monthly.new_members, 0) as new_members,
        coalesce(monthly.reactivations, 0) as reactivations,
        coalesce(monthly.unclassified_starts, 0) as unclassified_starts,
        coalesce(monthly.cancellation_requests, 0) as cancellation_requests,
        coalesce(monthly.eligible_members, 0) as eligible_members,
        coalesce(monthly.churned_members, 0) as churned_members,
        coalesce(monthly.churned_voluntary, 0) as churned_voluntary,
        coalesce(monthly.churned_payment_failure, 0) as churned_payment_failure,
        coalesce(monthly.home_club_active_member_days, 0) as home_club_active_member_days
    from spine
    left join monthly
        on
            spine.club_id = monthly.club_id
            and spine.month_start = monthly.month_start
),

windowed as (
    select
        *,
        count(*) over twelve_months as months_in_window,
        sum(churned_members) over twelve_months as churned_in_window,
        avg(cast(eligible_members as numeric)) over twelve_months as eligible_avg_in_window
    from filled
    window twelve_months as (
        partition by club_id order by month_start rows between 11 preceding and current row
    )
)

select
    club_id,
    month_start,
    active_members_month_end,
    new_members,
    reactivations,
    unclassified_starts,
    cancellation_requests,
    eligible_members,
    churned_members,
    churned_voluntary,
    churned_payment_failure,
    home_club_active_member_days,
    if(months_in_window = 12, churned_in_window, null) as churned_t12m,
    if(months_in_window = 12, eligible_avg_in_window, null) as eligible_avg_t12m
from windowed
