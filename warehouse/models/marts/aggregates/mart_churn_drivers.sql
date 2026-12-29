-- Eligible and churned members per home club, month and churn driver (metric_definitions.md section 5a). Counts only:
-- the churn rate is churned_members / eligible_members over the summed cells.
select
    home_club_id as club_id,
    month_start,
    tenure_band,
    plan_id,
    attendance_band,
    is_run_in,
    count(*) as eligible_members,
    countif(is_churned) as churned_members,
    countif(is_churned and churn_type = 'voluntary') as churned_voluntary,
    countif(is_churned and churn_type = 'payment_failure') as churned_payment_failure,
    month_start = date_trunc(date '{{ var("calendar_end") }}', month) as is_churn_provisional
from {{ ref('int_member_month__drivers') }}
group by home_club_id, month_start, tenure_band, plan_id, attendance_band, is_run_in
