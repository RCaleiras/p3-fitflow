select
    payment_id,
    invoice_id,
    invoice_line_id,
    attempt_number,
    attempt_date,
    payment_method,
    payment_type,
    status,
    amount,
    date_trunc(attempt_date, month) as payment_month
from {{ ref('stg_payment') }}
