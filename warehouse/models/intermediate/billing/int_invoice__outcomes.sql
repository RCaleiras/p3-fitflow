-- Lines and payments are aggregated separately per invoice and only then joined, so no amount is multiplied.
with joined as (
    select
        invoices.invoice_id,
        invoices.member_id,
        invoices.membership_id,
        invoices.invoice_date,
        lines.billed_amount,
        payments.charge_attempts,
        payments.first_attempt_status,
        payments.first_attempt_method,
        payments.first_failure_date,
        payments.collection_date,
        payments.collecting_attempt_number,
        payments.last_failed_attempt_date,
        payments.refunded_amount,
        payments.refund_date,
        memberships.end_reason as membership_end_reason
    from {{ ref('stg_invoice') }} as invoices
    left join {{ ref('int_invoice__lines_agg') }} as lines
        on invoices.invoice_id = lines.invoice_id
    left join {{ ref('int_invoice__payments_agg') }} as payments
        on invoices.invoice_id = payments.invoice_id
    left join {{ ref('stg_membership') }} as memberships
        on invoices.membership_id = memberships.membership_id
),

classified as (
    select
        *,
        case
            when collection_date is not null then 'collected'
            when charge_attempts = 3 and membership_end_reason = 'payment_failure' then 'written_off'
            else 'provisional'
        end as collection_outcome,
        coalesce(first_attempt_status = 'failed', false) as is_first_attempt_failed
    from joined
),

derived as (
    select
        *,
        collection_outcome = 'collected' and is_first_attempt_failed as is_recovered,
        if(collection_outcome = 'written_off', last_failed_attempt_date, null) as written_off_date
    from classified
)

select  -- noqa: ST06
    invoice_id,
    member_id,
    membership_id,
    invoice_date,
    billed_amount,
    collection_outcome,
    is_first_attempt_failed,
    is_recovered,
    if(is_recovered, collecting_attempt_number, null) as recovered_on_attempt,
    first_attempt_method as payment_method,
    first_failure_date,
    collection_date,
    written_off_date,
    coalesce(refunded_amount, 0) as refunded_amount,
    refund_date
from derived
