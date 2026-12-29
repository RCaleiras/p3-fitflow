-- Question: how much of the recovery rate depends on the invoices still being retried at the data end?
-- Design section 7.2 (Correction 1); feeds the recovery rate on the Revenue page.
-- Invoices dated 2023-2025. The rule of metric_definitions.md section 7.4 takes provisional invoices out of the
-- denominator. Expected: 8,673 failures, 4,718 recovered, 47 provisional, 54.4% before the rule and 54.7% with it.
-- The warehouse stage counts (8,880 and 4,925) also include 207 failed and recovered invoices dated 2022.
with params as (
    select
        date '2023-01-01' as period_start,
        date '2025-12-31' as period_end
),

counts as (
    select
        countif(invoices.is_first_attempt_failed) as first_attempt_failures,
        countif(invoices.is_recovered) as recovered_invoices,
        countif(
            invoices.is_first_attempt_failed and invoices.collection_outcome = 'provisional'
        ) as provisional_failed_invoices
    from {{ ref('fct_invoices') }} as invoices
    cross join params
    where invoices.invoice_date between params.period_start and params.period_end
)

select
    *,
    safe_divide(recovered_invoices, first_attempt_failures) as recovery_rate_before_rule,
    safe_divide(recovered_invoices, first_attempt_failures - provisional_failed_invoices) as recovery_rate
from counts
