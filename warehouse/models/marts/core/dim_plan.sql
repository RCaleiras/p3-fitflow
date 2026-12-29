select
    plan_id,
    plan_name,
    billing_period,
    access_scope,
    off_peak_only,
    base_price
from {{ ref('stg_plan') }}
