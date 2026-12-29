select
    cast(plan_id as string) as plan_id,
    cast(valid_from as date) as valid_from,
    cast(valid_to as date) as valid_to,
    cast(list_price as numeric) as list_price
from {{ source('raw', 'plan_price') }}
