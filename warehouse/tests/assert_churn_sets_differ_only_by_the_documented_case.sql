-- Returns member-months where the business churn flag and the G3 churn flag differ for a reason other than the one
-- case documented in warehouse/docs/g3_alignment.md.
select
    member_id,
    month_start,
    is_churned,
    is_churned_g3_algorithm
from {{ ref('recon_churn_sets') }}
where not is_documented_case
