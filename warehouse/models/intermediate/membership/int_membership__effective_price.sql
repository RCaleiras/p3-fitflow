-- Exactly one subscription line must cover each membership and month end. No line is chosen silently: a second
-- covering line stays as a duplicate row for the tests to catch.
select
    memberships.membership_id,
    memberships.member_id,
    members.home_club_id,
    memberships.plan_id,
    dim_date.month_end,
    lines.invoice_line_id,
    lines.amount as line_amount,
    if(plans.billing_period = 'annual', lines.amount / 12, lines.amount) as mrr_amount
from {{ ref('stg_membership') }} as memberships
inner join {{ ref('dim_date') }} as dim_date
    on
        dim_date.date_day = dim_date.month_end
        and dim_date.month_end between date '{{ var("calendar_start") }}' and date '{{ var("calendar_end") }}'
        and memberships.start_date <= dim_date.month_end
        and coalesce(memberships.end_date, date '9999-12-31') >= dim_date.month_end
inner join {{ ref('stg_member') }} as members
    on memberships.member_id = members.member_id
inner join {{ ref('stg_plan') }} as plans
    on memberships.plan_id = plans.plan_id
inner join {{ ref('stg_invoice') }} as invoices
    on memberships.membership_id = invoices.membership_id
inner join {{ ref('stg_invoice_line') }} as lines
    on
        invoices.invoice_id = lines.invoice_id
        and lines.product_type = 'subscription'
        and dim_date.month_end between lines.period_start and lines.period_end
