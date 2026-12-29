select
    cast(payment_id as string) as payment_id,
    cast(invoice_id as string) as invoice_id,
    cast(invoice_line_id as string) as invoice_line_id,
    cast(attempt_number as int64) as attempt_number,
    cast(attempt_date as date) as attempt_date,
    cast(payment_method as string) as payment_method,
    cast(payment_type as string) as payment_type,
    cast(status as string) as status,
    cast(amount as numeric) as amount
from {{ source('raw', 'payment') }}
