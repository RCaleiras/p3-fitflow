-- Recognition rules of metric_definitions.md section 7.1, refunds netting to zero included, before any period filter.
-- Amounts are handled in integer cents so the floor is exact; the last service month takes the remainder.
with eligible_lines as (
    select
        lines.invoice_line_id,
        lines.invoice_id,
        invoices.member_id,
        members.home_club_id,
        lines.product_type,
        lines.amount,
        lines.period_start,
        lines.period_end,
        memberships.start_date as membership_start_date,
        outcomes.refund_date
    from {{ ref('stg_invoice_line') }} as lines
    inner join {{ ref('stg_invoice') }} as invoices
        on lines.invoice_id = invoices.invoice_id
    inner join {{ ref('int_invoice__outcomes') }} as outcomes
        on lines.invoice_id = outcomes.invoice_id
    inner join {{ ref('stg_member') }} as members
        on invoices.member_id = members.member_id
    inner join {{ ref('stg_membership') }} as memberships
        on invoices.membership_id = memberships.membership_id
    where outcomes.collection_outcome = 'collected'
),

refunded_lines as (
    select distinct invoice_line_id
    from {{ ref('stg_payment') }}
    where
        payment_type = 'refund'
        and invoice_line_id is not null
),

subscription_months as (
    select
        eligible_lines.*,
        service_month,
        date_diff(
            least(eligible_lines.period_end, last_day(service_month, month)),
            greatest(eligible_lines.period_start, service_month),
            day
        ) + 1 as days_in_month,
        date_diff(eligible_lines.period_end, eligible_lines.period_start, day) + 1 as total_days
    from eligible_lines
    cross join
        unnest(generate_date_array(
            date_trunc(eligible_lines.period_start, month), eligible_lines.period_end, interval 1 month
        )) as service_month
    where eligible_lines.product_type = 'subscription'
),

floored as (
    select
        *,
        cast(
            div(cast(round(amount * 100) as int64) * days_in_month, total_days) as numeric
        ) / 100 as floored_share,
        service_month = max(service_month) over (partition by invoice_line_id) as is_last_month
    from subscription_months
),

subscription_schedule as (
    select
        *,
        if(
            is_last_month,
            amount - coalesce(sum(floored_share) over (
                partition by invoice_line_id
                order by service_month
                rows between unbounded preceding and 1 preceding
            ), 0),
            floored_share
        ) as scheduled_amount
    from floored
),

joining_fees as (
    select
        *,
        amount as scheduled_amount,
        date_trunc(membership_start_date, month) as service_month
    from eligible_lines
    where product_type = 'joining_fee'
),

scheduled as (
    select
        invoice_line_id,
        invoice_id,
        member_id,
        home_club_id,
        product_type,
        service_month,
        scheduled_amount,
        refund_date
    from subscription_schedule
    union all
    select
        invoice_line_id,
        invoice_id,
        member_id,
        home_club_id,
        product_type,
        service_month,
        scheduled_amount,
        refund_date
    from joining_fees
),

-- A refunded subscription line keeps the months before the refund month and is reversed in the refund month.
tagged as (
    select
        scheduled.*,
        refunded_lines.invoice_line_id is not null as is_refunded,
        date_trunc(scheduled.refund_date, month) as refund_month
    from scheduled
    left join refunded_lines
        on scheduled.invoice_line_id = refunded_lines.invoice_line_id
),

kept as (
    select
        invoice_line_id,
        invoice_id,
        member_id,
        home_club_id,
        product_type,
        service_month,
        scheduled_amount as recognised_amount,
        'schedule' as recognition_kind
    from tagged
    where not is_refunded or service_month < refund_month
),

reversals as (
    select  -- noqa: ST06
        invoice_line_id,
        invoice_id,
        member_id,
        home_club_id,
        product_type,
        refund_month as service_month,
        -sum(if(service_month < refund_month, scheduled_amount, 0)) as recognised_amount,
        'refund_reversal' as recognition_kind
    from tagged
    where is_refunded
    group by
        invoice_line_id,
        invoice_id,
        member_id,
        home_club_id,
        product_type,
        refund_month
)

select
    invoice_line_id,
    invoice_id,
    member_id,
    home_club_id,
    product_type,
    service_month,
    recognised_amount,
    recognition_kind
from kept
union all
select
    invoice_line_id,
    invoice_id,
    member_id,
    home_club_id,
    product_type,
    service_month,
    recognised_amount,
    recognition_kind
from reversals
