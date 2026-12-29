select
    cast(membership_id as string) as membership_id,
    cast(member_id as string) as member_id,
    cast(plan_id as string) as plan_id,
    cast(start_date as date) as start_date,
    cast(cancel_requested_date as date) as cancel_requested_date,
    cast(end_date as date) as end_date,
    cast(end_reason as string) as end_reason
from {{ source('raw', 'membership') }}
