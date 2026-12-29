-- One row per member-month in the symmetric difference between is_churned and is_churned_g3_algorithm over
-- 2023-01..2025-11. is_documented_case recomputes the single permitted difference from the membership spells alone,
-- not from either flag: a member eligible in M leaves in M (voluntary or payment_failure), starts again within 30
-- days, and that rejoin also ends in M (voluntary or payment_failure) with no start within 30 days after it.
{% set leaving = "('voluntary', 'payment_failure')" %}
with ordered as (
    select
        member_id,
        start_date,
        end_date,
        end_reason,
        lead(start_date) over member_order as rejoin_start_date,
        lead(end_date) over member_order as rejoin_end_date,
        lead(end_reason) over member_order as rejoin_end_reason,
        lead(start_date, 2) over member_order as after_rejoin_start_date
    from {{ ref('stg_membership') }}
    window member_order as (partition by member_id order by start_date, membership_id)
),

documented as (
    select distinct
        member_id,
        date_trunc(end_date, month) as month_start
    from ordered
    where
        -- A starts before the month, so it is active on the last day of the previous month: eligible in M.
        start_date < date_trunc(end_date, month)
        and end_reason in {{ leaving }}
        and date_diff(rejoin_start_date, end_date, day) <= 30
        and rejoin_end_reason in {{ leaving }}
        and date_trunc(rejoin_end_date, month) = date_trunc(end_date, month)
        and not coalesce(date_diff(after_rejoin_start_date, rejoin_end_date, day) <= 30, false)
),

differences as (
    select
        member_id,
        month_start,
        is_churned,
        is_churned_g3_algorithm
    from {{ ref('fct_member_month') }}
    where
        month_start between date '2023-01-01' and date '2025-11-01'
        and is_churned != is_churned_g3_algorithm
)

select
    differences.member_id,
    differences.month_start,
    differences.is_churned,
    differences.is_churned_g3_algorithm,
    (
        documented.member_id is not null
        and differences.is_churned
        and not differences.is_churned_g3_algorithm
    ) as is_documented_case
from differences
left join documented
    on
        differences.member_id = documented.member_id
        and differences.month_start = documented.month_start
