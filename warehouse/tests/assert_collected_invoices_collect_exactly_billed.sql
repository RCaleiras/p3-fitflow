-- Returns every collected invoice whose succeeded charges do not add up to the billed amount. Refunds are not
-- netted: the outcome 'collected' is defined before any refund (refunded_amount is a separate column).
select
    invoices.invoice_id,
    invoices.billed_amount,
    sum(payments.amount) as charged_amount
from {{ ref('fct_invoices') }} as invoices
left join {{ ref('fct_payments') }} as payments
    on
        invoices.invoice_id = payments.invoice_id
        and payments.payment_type = 'charge'
        and payments.status = 'succeeded'
where invoices.collection_outcome = 'collected'
group by invoices.invoice_id, invoices.billed_amount
having coalesce(sum(payments.amount), 0) != invoices.billed_amount
