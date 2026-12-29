-- One row per billing identity; difference is left_value - right_value and must be 0. The refunded subscription
-- amount comes from the refunded invoice lines in staging, not from fct_invoices, so the check does not depend on
-- the invoice aggregation it verifies.
with invoices as (
    select
        count(*) as invoice_count,
        countif(collection_outcome = 'collected') as collected_count,
        countif(collection_outcome = 'written_off') as written_off_count,
        countif(collection_outcome = 'provisional') as provisional_count,
        countif(collection_outcome is null or collection_outcome not in ('collected', 'written_off', 'provisional'))
            as unclassified_count,
        sum(billed_amount) as billed,
        coalesce(sum(if(collection_outcome = 'written_off', billed_amount, null)), 0) as written_off_billed,
        coalesce(sum(if(collection_outcome = 'provisional', billed_amount, null)), 0) as provisional_billed,
        coalesce(sum(if(collection_outcome = 'collected', billed_amount, null)), 0) as collected_billed
    from {{ ref('fct_invoices') }}
),

refunded_subscription_lines as (
    select coalesce(sum(lines.amount), 0) as refunded_subscription_amount
    from {{ ref('stg_invoice_line') }} as lines
    where
        lines.product_type = 'subscription'
        and lines.invoice_line_id in (
            select refunds.invoice_line_id
            from {{ ref('stg_payment') }} as refunds
            where refunds.payment_type = 'refund'
        )
),

payments as (
    select
        coalesce(sum(if(payment_type = 'charge' and status = 'succeeded', amount, null)), 0) as charged,
        coalesce(sum(if(payment_type = 'refund', amount, null)), 0) as refunds
    from {{ ref('fct_payments') }}
),

recognised as (
    select coalesce(sum(recognised_amount), 0) as recognised
    from {{ ref('fct_revenue_recognised') }}
),

identities as (
    select
        'recognised_conserves' as check_name,
        recognised.recognised as left_value,
        invoices.billed - invoices.written_off_billed - invoices.provisional_billed
        - refunded_subscription_lines.refunded_subscription_amount as right_value
    from recognised
    cross join invoices
    cross join refunded_subscription_lines

    union all

    select
        'collected_conserves' as check_name,
        payments.charged + payments.refunds as left_value,
        invoices.collected_billed - abs(payments.refunds) as right_value
    from payments
    cross join invoices

    union all

    select
        'outcomes_partition' as check_name,
        cast(invoices.invoice_count as numeric) as left_value,
        cast(invoices.collected_count + invoices.written_off_count + invoices.provisional_count as numeric)
            as right_value
    from invoices

    union all

    select
        'outcomes_unclassified' as check_name,
        cast(invoices.unclassified_count as numeric) as left_value,
        cast(0 as numeric) as right_value
    from invoices
)

select
    check_name,
    left_value,
    right_value,
    left_value - right_value as difference
from identities
