-- One row per published G3 value (seed g3_expected) with the value the warehouse reproduces. The seed drives the
-- result: a published row without a computed value gets a null dbt_value and fails. dbt_value is never rounded.
with expected as (
    select
        *,
        safe.parse_date('%Y-%m-%d', concat(substr(period, 1, 7), '-01')) as period_start_month,
        safe.parse_date('%Y-%m-%d', concat(substr(period, 10, 7), '-01')) as period_end_month,
        safe.parse_datetime('%Y-%m-%d %H:%M', period) as slot_start
    from {{ ref('g3_expected') }}
),

raw_counts as (
    select
        'row_count_club' as metric,
        'chain' as scope,
        cast(count(*) as numeric) as dbt_value
    from {{ source('raw', 'club') }}
    union all
    select
        'row_count_plan' as metric,
        'chain' as scope,
        cast(count(*) as numeric) as dbt_value
    from {{ source('raw', 'plan') }}
    union all
    select
        'row_count_plan_price' as metric,
        'chain' as scope,
        cast(count(*) as numeric) as dbt_value
    from {{ source('raw', 'plan_price') }}
    union all
    select
        'row_count_member' as metric,
        'chain' as scope,
        cast(count(*) as numeric) as dbt_value
    from {{ source('raw', 'member') }}
    union all
    select
        'row_count_membership' as metric,
        'chain' as scope,
        cast(count(*) as numeric) as dbt_value
    from {{ source('raw', 'membership') }}
    union all
    select
        'row_count_invoice' as metric,
        'chain' as scope,
        cast(count(*) as numeric) as dbt_value
    from {{ source('raw', 'invoice') }}
    union all
    select
        'row_count_invoice_line' as metric,
        'chain' as scope,
        cast(count(*) as numeric) as dbt_value
    from {{ source('raw', 'invoice_line') }}
    union all
    select
        'row_count_payment' as metric,
        'chain' as scope,
        cast(count(*) as numeric) as dbt_value
    from {{ source('raw', 'payment') }}
    union all
    select
        'row_count_visit' as metric,
        'chain' as scope,
        cast(count(*) as numeric) as dbt_value
    from {{ source('raw', 'visit') }}
),

scan_counts as (
    select
        count(*) as scans,
        countif(is_duplicate) as duplicate_scans
    from {{ ref('int_visits__deduplicated') }}
),

kept_counts as (
    select
        count(*) as kept_visits,
        countif(check_out_at_raw is null) as missing_checkouts,
        countif(is_checkout_imputed) as imputed_checkouts
    from {{ ref('fct_visits') }}
),

visit_metrics as (
    select
        'scans' as metric,
        'chain' as scope,
        cast(scans as numeric) as dbt_value
    from scan_counts
    union all
    select
        'duplicate_scans' as metric,
        'chain' as scope,
        cast(duplicate_scans as numeric) as dbt_value
    from scan_counts
    union all
    select
        'kept_visits' as metric,
        'chain' as scope,
        cast(kept_visits as numeric) as dbt_value
    from kept_counts
    union all
    select
        'missing_checkouts' as metric,
        'chain' as scope,
        cast(missing_checkouts as numeric) as dbt_value
    from kept_counts
    union all
    select
        'imputed_checkouts' as metric,
        'chain' as scope,
        cast(imputed_checkouts as numeric) as dbt_value
    from kept_counts
),

medians as (
    select distinct
        'median_duration_seconds' as metric,
        club_id as scope,
        cast(club_median_seconds as numeric) as dbt_value
    from {{ ref('int_visits__durations') }}
),

member_month_totals as (
    select
        expected.metric,
        expected.scope,
        sum(members.active_member_days) as member_days,
        countif(members.is_churned_g3_algorithm) as churned,
        countif(members.is_eligible) as eligible
    from expected
    inner join {{ ref('fct_member_month') }} as members
        on
            members.month_start between expected.period_start_month and expected.period_end_month
            and (expected.scope = 'chain' or expected.scope = members.home_club_id)
    where
        expected.metric in (
            'active_member_days', 'weekly_frequency', 'churned_member_months', 'eligible_member_months', 'churn_rate'
        )
    group by expected.metric, expected.scope
),

member_metrics as (
    select
        totals.metric,
        totals.scope,
        case totals.metric
            when 'active_member_days' then cast(totals.member_days as numeric)
            when 'churned_member_months' then cast(totals.churned as numeric)
            when 'eligible_member_months' then cast(totals.eligible as numeric)
            when 'churn_rate' then 100 * safe_divide(cast(totals.churned as numeric), cast(totals.eligible as numeric))
            when 'weekly_frequency'
                then 7 * safe_divide(cast(kept_counts.kept_visits as numeric), cast(totals.member_days as numeric))
        end as dbt_value
    from member_month_totals as totals
    cross join kept_counts
),

month_end_actives as (
    select
        home_club_id,
        month_start,
        countif(is_active_month_end) as active_members
    from {{ ref('fct_member_month') }}
    group by home_club_id, month_start
),

active_averages as (
    select
        expected.metric,
        expected.scope,
        avg(cast(actives.active_members as numeric)) as dbt_value
    from expected
    inner join month_end_actives as actives
        on
            expected.scope = actives.home_club_id
            and actives.month_start between expected.period_start_month and expected.period_end_month
    where expected.metric = 'active_members_month_end_average'
    group by expected.metric, expected.scope
),

club_peaks as (
    select
        club_id,
        max(overlap_seconds) as peak_overlap_seconds
    from {{ ref('fct_club_hour_occupancy') }}
    group by club_id
),

peak_values as (
    select
        'peak_occupancy' as metric,
        occupancy.club_id as scope,
        max(100 * safe_divide(cast(occupancy.overlap_seconds as numeric), cast(occupancy.capacity_seconds as numeric)))
            as dbt_value
    from {{ ref('fct_club_hour_occupancy') }} as occupancy
    inner join club_peaks
        on
            occupancy.club_id = club_peaks.club_id
            and occupancy.overlap_seconds = club_peaks.peak_overlap_seconds
    group by occupancy.club_id
),

peak_slots as (
    select
        expected.metric,
        expected.scope,
        cast(countif(occupancy.slot_start is not null) > 0 as int64) as hit
    from expected
    left join club_peaks
        on expected.scope = club_peaks.club_id
    left join {{ ref('fct_club_hour_occupancy') }} as occupancy
        on
            club_peaks.club_id = occupancy.club_id
            and club_peaks.peak_overlap_seconds = occupancy.overlap_seconds
            and expected.slot_start = occupancy.slot_start
    where expected.metric = 'peak_slot'
    group by expected.metric, expected.scope
),

capacity as (
    select
        'slots_at_or_above_capacity' as metric,
        'chain' as scope,
        cast(countif(overlap_seconds >= capacity_seconds) as numeric) as dbt_value
    from {{ ref('fct_club_hour_occupancy') }}
),

computed as (
    select * from raw_counts
    union all
    select * from visit_metrics
    union all
    select * from medians
    union all
    select * from member_metrics
    union all
    select * from active_averages
    union all
    select * from peak_values
    union all
    select
        metric,
        scope,
        cast(hit as numeric) as dbt_value
    from peak_slots
    union all
    select * from capacity
),

compared as (
    select
        expected.metric,
        expected.scope,
        expected.period,
        expected.published_value,
        computed.dbt_value,
        expected.comparison,
        expected.published_decimals,
        case expected.comparison
            when 'exact' then computed.dbt_value = expected.published_value
            when 'half_unit'
                then
                    abs(computed.dbt_value - expected.published_value)
                    <= cast(0.5 as numeric) / power(cast(10 as numeric), cast(expected.published_decimals as numeric))
        end as is_match
    from expected
    left join computed
        on
            expected.metric = computed.metric
            and expected.scope = computed.scope
)

select
    metric,
    scope,
    period,
    published_value,
    dbt_value,
    comparison,
    published_decimals,
    coalesce(is_match, false) as passed
from compared
