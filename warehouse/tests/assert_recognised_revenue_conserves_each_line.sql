-- Returns invoice lines whose recognised total over the whole history differs from the expected one: the line amount
-- for lines of collected invoices, except 0 for refunded subscription lines; 0 for every line of a written-off or
-- provisional invoice. Expected values come from staging and fct_invoices, the actual ones from the fact. The full
-- outer join also catches a line present on one side only.
with refunded_lines as (
    select distinct invoice_line_id
    from {{ ref('stg_payment') }}
    where
        payment_type = 'refund'
        and invoice_line_id is not null
),

expected as (
    select
        lines.invoice_line_id,
        if(
            invoices.collection_outcome = 'collected' and refunded_lines.invoice_line_id is null,
            lines.amount,
            0
        ) as expected_amount
    from {{ ref('stg_invoice_line') }} as lines
    inner join {{ ref('fct_invoices') }} as invoices
        on lines.invoice_id = invoices.invoice_id
    left join refunded_lines
        on lines.invoice_line_id = refunded_lines.invoice_line_id
),

actual as (
    select
        invoice_line_id,
        sum(recognised_amount) as recognised_total
    from {{ ref('fct_revenue_recognised') }}
    group by invoice_line_id
)

select
    expected.expected_amount,
    actual.recognised_total,
    coalesce(expected.invoice_line_id, actual.invoice_line_id) as invoice_line_id
from expected
full outer join actual
    on expected.invoice_line_id = actual.invoice_line_id
where coalesce(expected.expected_amount, 0) != coalesce(actual.recognised_total, 0)
