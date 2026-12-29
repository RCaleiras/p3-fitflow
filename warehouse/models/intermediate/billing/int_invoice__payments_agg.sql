select
    invoice_id,
    countif(payment_type = 'charge') as charge_attempts,
    max(if(payment_type = 'charge' and attempt_number = 1, status, null)) as first_attempt_status,
    max(if(payment_type = 'charge' and attempt_number = 1, payment_method, null)) as first_attempt_method,
    min(if(payment_type = 'charge' and status = 'failed', attempt_date, null)) as first_failure_date,
    coalesce(sum(if(payment_type = 'charge' and status = 'succeeded', amount, null)), 0) as collected_amount,
    max(if(payment_type = 'charge' and status = 'succeeded', attempt_date, null)) as collection_date,
    max(if(payment_type = 'charge' and status = 'succeeded', attempt_number, null)) as collecting_attempt_number,
    max(if(payment_type = 'charge' and status = 'failed', attempt_date, null)) as last_failed_attempt_date,
    -coalesce(sum(if(payment_type = 'refund', amount, null)), 0) as refunded_amount,
    max(if(payment_type = 'refund', attempt_date, null)) as refund_date
from {{ ref('stg_payment') }}
group by invoice_id
