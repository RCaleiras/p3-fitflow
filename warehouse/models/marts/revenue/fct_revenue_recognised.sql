select
    invoice_line_id,
    invoice_id,
    member_id,
    home_club_id,
    product_type,
    service_month,
    recognised_amount,
    recognition_kind
from {{ ref('int_revenue__recognition_schedule') }}
