select
    invoice_id,
    member_id,
    membership_id,
    invoice_date,
    billed_amount,
    collection_outcome,
    is_first_attempt_failed,
    is_recovered,
    recovered_on_attempt,
    payment_method,
    first_failure_date,
    collection_date,
    written_off_date,
    refunded_amount,
    refund_date
from {{ ref('int_invoice__outcomes') }}
