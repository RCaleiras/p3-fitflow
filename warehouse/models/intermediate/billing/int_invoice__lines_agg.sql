select
    invoice_id,
    sum(amount) as billed_amount,
    sum(if(product_type = 'subscription', amount, 0)) as subscription_amount,
    sum(if(product_type = 'joining_fee', amount, 0)) as joining_fee_amount
from {{ ref('stg_invoice_line') }}
group by invoice_id
