-- Provisional invoices (first attempt failed, retries still pending at the data end) are the denominator correction
-- of the recovery rate (metric_definitions.md section 7.4). Retries fall on day +3 and day +7, so a provisional
-- invoice is dated from 2025-12-25 to 2025-12-31, is never recovered, and only December 2025 can count any.
-- 47 = provisional invoices dated 2023-2025 at the end of the warehouse stage (Task 10 verification).
-- Returns one row per violation.
with invoices as (
    select
        invoice_id,
        invoice_date,
        collection_outcome,
        is_first_attempt_failed,
        is_recovered
    from {{ ref('fct_invoices') }}
),

misdated_provisional as (
    select
        'provisional invoice outside 2025-12-25..2025-12-31' as violation,
        invoice_id as subject
    from invoices
    where
        collection_outcome = 'provisional'
        and (invoice_date < date '2025-12-25' or invoice_date > date '2025-12-31')
),

inconsistent_provisional as (
    select
        'provisional invoice recovered or without a first-attempt failure' as violation,
        invoice_id as subject
    from invoices
    where
        collection_outcome = 'provisional'
        and (is_recovered or not is_first_attempt_failed)
),

provisional_outside_december as (
    select
        'provisional_failed_invoices outside 2025-12' as violation,
        concat(club_id, ' ', cast(month_start as string)) as subject
    from {{ ref('mart_club_month_kpis') }}
    where
        provisional_failed_invoices > 0
        and month_start != date '2025-12-01'
),

chain_total as (
    select
        'chain provisional_failed_invoices is not 47' as violation,
        cast(sum(provisional_failed_invoices) as string) as subject
    from {{ ref('mart_club_month_kpis') }}
    having sum(provisional_failed_invoices) != 47
)

select * from misdated_provisional
union all
select * from inconsistent_provisional
union all
select * from provisional_outside_december
union all
select * from chain_total
