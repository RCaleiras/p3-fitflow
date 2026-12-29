-- Returns every published G3 value the warehouse does not reproduce, and a row when recon_g3 and the seed disagree
-- on their number of rows (a published value silently dropped or duplicated).
with seed_counts as (
    select count(*) as seed_rows
    from {{ ref('g3_expected') }}
),

recon_counts as (
    select count(*) as recon_rows
    from {{ ref('recon_g3') }}
),

row_counts as (
    select
        seed_counts.seed_rows,
        recon_counts.recon_rows
    from seed_counts
    cross join recon_counts
)

select
    metric,
    scope,
    period,
    published_value,
    dbt_value,
    comparison,
    passed
from {{ ref('recon_g3') }}
where not passed

union all

select
    'row_count_mismatch' as metric,
    'chain' as scope,
    'all' as period,
    cast(seed_rows as numeric) as published_value,
    cast(recon_rows as numeric) as dbt_value,
    'exact' as comparison,
    false as passed
from row_counts
where seed_rows != recon_rows
