-- One row per eligible member-month, with the churn drivers of metric_definitions.md section 5a. Every band is
-- measured on measurement_date, the last day of the previous month. Memberships of one member never overlap (G3
-- guarantee), so exactly one is active that day.
{% set attendance_window_days = 30 %}
{% set regular_min_visits = 3 %}

with eligible as (
    select
        member_id,
        home_club_id,
        month_start,
        is_churned,
        churn_type,
        is_provisional,
        date_sub(month_start, interval 1 day) as measurement_date
    from {{ ref('fct_member_month') }}
    where is_eligible
),

visits as (
    select
        eligible.member_id,
        eligible.month_start,
        count(*) as visits_30d
    from eligible
    inner join {{ ref('fct_visits') }} as fct_visits
        on
            eligible.member_id = fct_visits.member_id
            and fct_visits.check_in_date
            between date_sub(eligible.measurement_date, interval {{ attendance_window_days - 1 }} day)
            and eligible.measurement_date
    group by eligible.member_id, eligible.month_start
),

measured as (
    select
        eligible.*,
        memberships.plan_id,
        members.is_run_in,
        date_diff(eligible.month_start, relationships.relationship_start, month) as tenure_month,
        -- The window of January 2023 is before the first published visit: unknown, not zero visits.
        if(
            eligible.measurement_date < date '{{ var("calendar_start") }}',
            null,
            coalesce(visits.visits_30d, 0)
        ) as visits_30d
    from eligible
    inner join {{ ref('stg_membership') }} as memberships
        on
            eligible.member_id = memberships.member_id
            and eligible.measurement_date >= memberships.start_date
            and (memberships.end_date is null or eligible.measurement_date <= memberships.end_date)
    inner join {{ ref('int_membership__relationships') }} as relationships
        on memberships.membership_id = relationships.membership_id
    inner join {{ ref('dim_member') }} as members
        on eligible.member_id = members.member_id
    left join visits
        on
            eligible.member_id = visits.member_id
            and eligible.month_start = visits.month_start
)

select
    member_id,
    home_club_id,
    month_start,
    measurement_date,
    tenure_month,
    case
        when tenure_month <= 3 then '1-3'
        when tenure_month <= 12 then '4-12'
        else '13+'
    end as tenure_band,
    plan_id,
    visits_30d,
    case
        when visits_30d is null then 'unknown'
        when visits_30d < {{ regular_min_visits }} then 'low'
        else 'regular'
    end as attendance_band,
    is_run_in,
    is_churned,
    churn_type,
    is_provisional
from measured
