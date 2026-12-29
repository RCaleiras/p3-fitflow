select
    cast(invoice_id as string) as invoice_id,
    cast(member_id as string) as member_id,
    cast(membership_id as string) as membership_id,
    cast(invoice_date as date) as invoice_date
from {{ source('raw', 'invoice') }}
