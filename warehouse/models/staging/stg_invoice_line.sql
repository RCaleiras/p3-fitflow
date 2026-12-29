select
    cast(invoice_line_id as string) as invoice_line_id,
    cast(invoice_id as string) as invoice_id,
    cast(product_type as string) as product_type,
    cast(amount as numeric) as amount,
    cast(period_start as date) as period_start,
    cast(period_end as date) as period_end
from {{ source('raw', 'invoice_line') }}
