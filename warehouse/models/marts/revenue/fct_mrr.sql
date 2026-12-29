select
    membership_id,
    member_id,
    home_club_id,
    plan_id,
    month_end,
    invoice_line_id,
    line_amount,
    mrr_amount
from {{ ref('int_membership__effective_price') }}
