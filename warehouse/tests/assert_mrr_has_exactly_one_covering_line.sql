-- Returns every membership and month end whose number of covering subscription lines is not exactly 1. Computed from
-- staging alone, not from fct_mrr: the membership must be active on the month end and the line's service period
-- (inclusive) must contain it.
select
    memberships.membership_id,
    dim_date.month_end,
    count(lines.invoice_line_id) as covering_lines
from {{ ref('stg_membership') }} as memberships
inner join {{ ref('dim_date') }} as dim_date
    on
        dim_date.date_day = dim_date.month_end
        and dim_date.month_end between date '{{ var("calendar_start") }}' and date '{{ var("calendar_end") }}'
        and memberships.start_date <= dim_date.month_end
        and coalesce(memberships.end_date, date '9999-12-31') >= dim_date.month_end
left join {{ ref('stg_invoice') }} as invoices
    on memberships.membership_id = invoices.membership_id
left join {{ ref('stg_invoice_line') }} as lines
    on
        invoices.invoice_id = lines.invoice_id
        and lines.product_type = 'subscription'
        and dim_date.month_end between lines.period_start and lines.period_end
group by
    memberships.membership_id,
    dim_date.month_end
having count(lines.invoice_line_id) != 1
