-- One row per club and month from the club's opening month to the data end. Each measure family is aggregated to
-- club x month on its own (membership, MRR, recognised revenue, invoices, written-off, cash, visits, occupancy) and
-- only then left-joined onto the spine, so no revenue row is ever joined to a visit or member-month row.
with spine as (
    select
        membership.*,
        date_trunc(clubs.open_date, month) as open_month
    from {{ ref('int_club_month__membership') }} as membership
    inner join {{ ref('dim_club') }} as clubs
        on membership.club_id = clubs.club_id
),

mrr as (
    select
        home_club_id as club_id,
        date_trunc(month_end, month) as month_start,
        sum(mrr_amount) as mrr_amount
    from {{ ref('fct_mrr') }}
    group by home_club_id, month_start
),

recognised as (
    select
        home_club_id as club_id,
        service_month as month_start,
        sum(recognised_amount) as recognised_revenue
    from {{ ref('fct_revenue_recognised') }}
    group by home_club_id, service_month
),

invoice_club as (
    select
        invoices.*,
        members.home_club_id
    from {{ ref('fct_invoices') }} as invoices
    inner join {{ ref('dim_member') }} as members
        on invoices.member_id = members.member_id
),

billed as (
    select
        home_club_id as club_id,
        date_trunc(invoice_date, month) as month_start,
        sum(billed_amount) as billed_revenue,
        count(*) as invoices_issued,
        countif(is_first_attempt_failed) as first_attempt_failures,
        countif(is_recovered) as recovered_invoices,
        countif(is_first_attempt_failed and collection_outcome = 'provisional') as provisional_failed_invoices
    from invoice_club
    group by home_club_id, month_start
),

written_off as (
    select
        home_club_id as club_id,
        date_trunc(written_off_date, month) as month_start,
        sum(billed_amount) as written_off_amount
    from invoice_club
    where collection_outcome = 'written_off'
    group by home_club_id, month_start
),

collected as (
    select
        invoice_club.home_club_id as club_id,
        date_trunc(payments.attempt_date, month) as month_start,
        sum(payments.amount) as collected_revenue
    from {{ ref('fct_payments') }} as payments
    inner join invoice_club
        on payments.invoice_id = invoice_club.invoice_id
    where (payments.payment_type = 'charge' and payments.status = 'succeeded') or payments.payment_type = 'refund'
    group by club_id, month_start
),

home_visits as (
    select
        home_club_id as club_id,
        date_trunc(check_in_date, month) as month_start,
        count(*) as home_club_visits
    from {{ ref('fct_visits') }}
    group by home_club_id, month_start
),

visited_visits as (
    select
        visited_club_id as club_id,
        date_trunc(check_in_date, month) as month_start,
        count(*) as visited_club_visits
    from {{ ref('fct_visits') }}
    group by visited_club_id, month_start
),

occupancy as (
    select
        club_id,
        date_trunc(slot_date, month) as month_start,
        sum(overlap_seconds) as visited_club_overlap_seconds,
        sum(capacity_seconds) as visited_club_capacity_seconds
    from {{ ref('fct_club_hour_occupancy') }}
    group by club_id, month_start
)

select
    spine.club_id,
    spine.month_start,
    spine.active_members_month_end,
    spine.new_members,
    spine.reactivations,
    spine.unclassified_starts,
    spine.cancellation_requests,
    spine.eligible_members,
    spine.churned_members,
    spine.churned_voluntary,
    spine.churned_payment_failure,
    spine.churned_t12m,
    spine.eligible_avg_t12m,
    spine.month_start = date_trunc(date '{{ var("calendar_end") }}', month) as is_churn_provisional,
    coalesce(mrr.mrr_amount, 0) as mrr_amount,
    coalesce(recognised.recognised_revenue, 0) as recognised_revenue,
    coalesce(billed.billed_revenue, 0) as billed_revenue,
    coalesce(collected.collected_revenue, 0) as collected_revenue,
    coalesce(billed.invoices_issued, 0) as invoices_issued,
    coalesce(billed.first_attempt_failures, 0) as first_attempt_failures,
    coalesce(billed.recovered_invoices, 0) as recovered_invoices,
    coalesce(billed.provisional_failed_invoices, 0) as provisional_failed_invoices,
    coalesce(written_off.written_off_amount, 0) as written_off_amount,
    coalesce(home_visits.home_club_visits, 0) as home_club_visits,
    spine.home_club_active_member_days,
    coalesce(visited_visits.visited_club_visits, 0) as visited_club_visits,
    coalesce(occupancy.visited_club_overlap_seconds, 0) as visited_club_overlap_seconds,
    coalesce(occupancy.visited_club_capacity_seconds, 0) as visited_club_capacity_seconds
from spine
left join mrr
    on spine.club_id = mrr.club_id and spine.month_start = mrr.month_start
left join recognised
    on spine.club_id = recognised.club_id and spine.month_start = recognised.month_start
left join billed
    on spine.club_id = billed.club_id and spine.month_start = billed.month_start
left join written_off
    on spine.club_id = written_off.club_id and spine.month_start = written_off.month_start
left join collected
    on spine.club_id = collected.club_id and spine.month_start = collected.month_start
left join home_visits
    on spine.club_id = home_visits.club_id and spine.month_start = home_visits.month_start
left join visited_visits
    on spine.club_id = visited_visits.club_id and spine.month_start = visited_visits.month_start
left join occupancy
    on spine.club_id = occupancy.club_id and spine.month_start = occupancy.month_start
where spine.month_start >= spine.open_month
