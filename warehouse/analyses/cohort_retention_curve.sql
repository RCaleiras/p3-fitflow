-- Question: what share of each age's cohort members is still retained, across all real cohorts and clubs?
-- The pre-2023 bucket is excluded (survivors only); provisional December 2025 cells are left out of the curve.
-- Retention is recomputed from summed retained members over summed cohort size, never an average of cell rates.
select
    cohort_age,
    sum(retained_members) as retained_members,
    sum(cohort_size) as cohort_size,
    safe_divide(sum(retained_members), sum(cohort_size)) as retention
from {{ ref('mart_cohort_retention') }}
where
    not is_pre_2023_bucket
    and not is_provisional
group by cohort_age
order by cohort_age
