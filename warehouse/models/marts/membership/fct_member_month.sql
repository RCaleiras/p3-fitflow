-- One row per member and month, from max(month of the first membership start, 2023-01) to the data end month.
-- Churn and retention follow the relationship (gaps of 30 days or less continue it); active member-days and
-- is_active_month_end follow the membership intervals only (a gap is not activity).
{% set leaving = "('voluntary', 'payment_failure')" %}
{% set active_previous %}
    memberships.start_date <= date_sub(spine.month_start, interval 1 day)
    and (memberships.end_date is null or memberships.end_date >= date_sub(spine.month_start, interval 1 day))
{% endset %}

-- Run-in members: only memberships active on or after 2023-01-01 are observed (business_rules.md section 2), so the
-- predecessor of a run-in member's first observed start ended on 2022-12-31 at the latest. The gap to that start is
-- then at least start_date - 2022-12-31 days, and a reactivation needs a gap of MORE than 30 days
-- (metric_definitions.md section 2): the start is provably a reactivation when start_date - 2022-12-31 > 30, that
-- is from 2023-01-31 on (2023-01-30 could still follow a gap of exactly 30 days, a continuation). Earlier starts
-- stay unclassified.
{% set run_in_first_start = "memberships.membership_position = 1 and members.is_run_in" %}
{% set gap_provably_over_30 = (
    "date_diff(memberships.start_date, date_sub(params.data_start, interval 1 day), day) > 30"
) %}

with params as (
    select
        date '{{ var("calendar_start") }}' as data_start,
        date '{{ var("calendar_end") }}' as data_end
),

ordered as (
    select
        memberships.member_id,
        memberships.start_date,
        memberships.end_date,
        memberships.end_reason,
        memberships.cancel_requested_date,
        relationships.relationship_end,
        relationships.relationship_end_reason,
        relationships.next_start_gap_days,
        row_number() over member_order as membership_position,
        lag(memberships.end_date) over member_order as previous_end_date,
        lead(memberships.start_date) over member_order as next_start_date
    from {{ ref('stg_membership') }} as memberships
    inner join {{ ref('int_membership__relationships') }} as relationships
        on memberships.membership_id = relationships.membership_id
    window member_order as (
        partition by memberships.member_id order by memberships.start_date, memberships.membership_id
    )
),

-- G3 reference (validate_dataset.py check_members): follow plan changes forward to the membership that really ends.
chained as (
    select
        *,
        min(if(end_reason is distinct from 'plan_change', membership_position, null)) over (
            partition by member_id order by membership_position
            rows between current row and unbounded following
        ) as terminal_position
    from ordered
),

memberships as (
    select
        chained.*,
        terminal.end_date as terminal_end_date,
        terminal.end_reason as terminal_end_reason,
        terminal.next_start_date as terminal_next_start_date
    from chained
    left join chained as terminal
        on
            chained.member_id = terminal.member_id
            and chained.terminal_position = terminal.membership_position
),

first_memberships as (
    select
        member_id,
        min(start_date) as first_start_date
    from memberships
    group by member_id
),

spine as (
    select
        first_memberships.member_id,
        dim_date.month_start,
        dim_date.month_end
    from first_memberships
    cross join params
    inner join {{ ref('dim_date') }} as dim_date
        on
            dim_date.date_day = dim_date.month_start
            and dim_date.month_start >= greatest(
                date_trunc(first_memberships.first_start_date, month), params.data_start
            )
            and dim_date.month_start <= date_trunc(params.data_end, month)
),

flags as (
    select
        spine.member_id,
        spine.month_start,
        spine.month_end,
        members.home_club_id,
        members.cohort_label,
        members.cohort_month,
        members.first_join_date,
        coalesce(logical_or(
            memberships.start_date <= spine.month_end
            and (memberships.end_date is null or memberships.end_date >= spine.month_end)
        ), false) as is_active_month_end,
        coalesce(sum(greatest(0, date_diff(
            least(coalesce(memberships.end_date, params.data_end), spine.month_end, params.data_end),
            greatest(memberships.start_date, spine.month_start, params.data_start),
            day
        ) + 1)), 0) as active_member_days,
        coalesce(logical_or({{ active_previous }}), false) as is_eligible,
        max(if({{ active_previous }}, memberships.relationship_end, null)) as eligible_relationship_end,
        max(if({{ active_previous }}, memberships.relationship_end_reason, null)) as eligible_relationship_end_reason,
        coalesce(logical_or(
            ({{ active_previous }})
            and memberships.terminal_end_reason in {{ leaving }}
            and memberships.terminal_end_date between spine.month_start and spine.month_end
            and not coalesce(
                date_diff(memberships.terminal_next_start_date, memberships.terminal_end_date, day) <= 30, false
            )
        ), false) as is_churned_g3_algorithm,
        coalesce(logical_or(
            memberships.start_date between spine.month_start and spine.month_end
            and (
                date_diff(memberships.start_date, memberships.previous_end_date, day) > 30
                or ({{ run_in_first_start }} and {{ gap_provably_over_30 }})
            )
        ), false) as is_reactivation,
        coalesce(logical_or(
            memberships.start_date between spine.month_start and spine.month_end
            and memberships.membership_position = 1
            and members.first_join_date < memberships.start_date
            and not ({{ run_in_first_start }} and {{ gap_provably_over_30 }})
        ), false) as is_start_unclassified,
        countif(
            memberships.cancel_requested_date between spine.month_start and spine.month_end
        ) as cancellation_requests,
        coalesce(logical_or(
            memberships.end_date < spine.month_end
            and memberships.next_start_gap_days <= 30
            and date_add(memberships.end_date, interval memberships.next_start_gap_days day) > spine.month_end
        ), false) as is_in_gap,
        coalesce(logical_or(
            memberships.end_date < spine.month_end
            and memberships.next_start_gap_days is null
            and date_add(memberships.end_date, interval 30 day) > params.data_end
        ), false) as is_retention_unresolved
    from spine
    cross join params
    inner join {{ ref('dim_member') }} as members
        on spine.member_id = members.member_id
    inner join memberships
        on spine.member_id = memberships.member_id
    group by
        spine.member_id,
        spine.month_start,
        spine.month_end,
        members.home_club_id,
        members.cohort_label,
        members.cohort_month,
        members.first_join_date
),

scored as (
    select
        *,
        coalesce(
            is_eligible
            and eligible_relationship_end between month_start and month_end
            and eligible_relationship_end_reason in {{ leaving }},
            false
        ) as is_churned
    from flags
)

select
    scored.member_id,
    scored.home_club_id,
    scored.month_start,
    scored.is_active_month_end,
    cast(scored.active_member_days as int64) as active_member_days,
    scored.is_eligible,
    scored.is_churned,
    if(scored.is_churned, scored.eligible_relationship_end_reason, null) as churn_type,
    scored.is_churned_g3_algorithm,
    date_trunc(scored.first_join_date, month) = scored.month_start as is_new,
    scored.is_reactivation,
    scored.is_start_unclassified,
    cast(scored.cancellation_requests as int64) as cancellation_requests,
    scored.cohort_label,
    date_diff(scored.month_start, scored.cohort_month, month) as cohort_age,
    (scored.is_active_month_end or scored.is_in_gap) as is_retained,
    (
        scored.month_start = date_trunc(date '{{ var("calendar_end") }}', month)
        or scored.is_retention_unresolved
    ) as is_provisional
from scored
