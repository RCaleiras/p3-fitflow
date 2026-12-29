-- int_member_month__drivers must hold exactly the eligible member-months of fct_member_month, each once. Returns one
-- row per key missing on either side, one per key repeated in the intermediate, and one when the row counts differ,
-- so a join that drops or multiplies member-months is caught before the mart aggregates it.
with eligible as (
    select
        member_id,
        month_start
    from {{ ref('fct_member_month') }}
    where is_eligible
),

drivers as (
    select
        member_id,
        month_start,
        count(*) as row_count
    from {{ ref('int_member_month__drivers') }}
    group by member_id, month_start
),

missing_keys as (
    select
        if(drivers.member_id is null, 'missing in drivers', 'not an eligible member-month') as violation,
        coalesce(eligible.member_id, drivers.member_id) as member_id,
        coalesce(eligible.month_start, drivers.month_start) as month_start
    from eligible
    full outer join drivers
        on
            eligible.member_id = drivers.member_id
            and eligible.month_start = drivers.month_start
    where eligible.member_id is null or drivers.member_id is null
),

repeated_keys as (
    select
        'repeated in drivers' as violation,
        member_id,
        month_start
    from drivers
    where row_count > 1
),

eligible_total as (
    select count(*) as eligible_rows
    from eligible
),

driver_total as (
    select coalesce(sum(row_count), 0) as driver_rows
    from drivers
),

different_totals as (
    select
        'row counts differ' as violation,
        cast(null as string) as member_id,
        cast(null as date) as month_start
    from eligible_total
    cross join driver_total
    where eligible_total.eligible_rows != driver_total.driver_rows
)

select * from missing_keys
union all
select * from repeated_keys
union all
select * from different_totals
