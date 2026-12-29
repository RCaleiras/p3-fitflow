select
    cast(plan_id as string) as plan_id,
    cast(plan_name as string) as plan_name,
    cast(billing_period as string) as billing_period,
    cast(access_scope as string) as access_scope,
    cast(off_peak_only as bool) as off_peak_only,
    cast(base_price as numeric) as base_price
from {{ source('raw', 'plan') }}
