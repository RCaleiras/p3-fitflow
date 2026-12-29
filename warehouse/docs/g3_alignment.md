# G3 alignment

The G3 reference algorithm (`scripts/validate_dataset.py`, read-only) clarifies omissions in `docs/metric_definitions.md`
but never overrides an explicit rule. This file lists the choices the warehouse copies from it and the conflicts where
the warehouse follows the definition instead. Line numbers refer to `scripts/validate_dataset.py` at the commit this
file was written.

## Choices copied from the G3 algorithm

| Choice | G3 reference | Warehouse model |
|---|---|---|
| Duplicate scan: a scan 120 seconds or less after the **previous raw scan** of the same member and club is dropped. The previous scan is the raw one, duplicates included, so a chain 0 / 100 / 200 s keeps only the first. | `deduplicate`, lines 177-191 (`gap > DEDUPE_WINDOW_SECONDS` keeps; `previous = row` is set for every raw row, line 190; `DEDUPE_WINDOW_SECONDS = 120`, line 65). | `int_visits__deduplicated` (`lag` over raw scans, `is_duplicate = gap <= 120`). |
| Median duration over **kept complete** visits per club, over the whole period. Duplicates and visits without a check-out do not enter it. | `reference_occupancy`, lines 233-237 (durations collected from `originals` with a check-out). | `int_visits__durations` (`percentile_cont ... over (partition by club_id)` on kept visits with a check-out). |
| Median is `PERCENTILE_CONT(0.5)` floored to whole seconds. | `reference_occupancy`, line 241. | `int_visits__durations` (`floor`, cast to `int64`). |
| Imputed check-out is capped at closing: `min(check_in + median, closing of that day)`. | `reference_occupancy`, lines 246-249. | `int_visits__durations` (`least` with the closing `DATETIME` from `int_club__calendar`). |
| Durations in whole seconds. | `reference_occupancy`, lines 236 and 249. | `int_visits__durations` (`datetime_diff ... second`). |
| Member-days are clipped to the data period (a membership spell counts only from `period_start` to `period_end`). | `check_attendance`, lines 265-269. | Applies to the member-day denominator in `fct_member_month`, reproduced by `recon_g3`. |
| Tie-break: the G3 sort key is `(member_id, club_id, check_in_at)` (line 179), so two scans with the same `check_in_at` keep file order. The warehouse orders by `(check_in_at, visit_id)`. Counts are unaffected: scans with equal `check_in_at` are 0 seconds apart, so exactly one of them is kept in either order; only which `visit_id` is the kept one can differ. | `deduplicate`, line 179. | `int_visits__deduplicated` (window `order by check_in_at, visit_id`). |

Totals reproduced from the cloud build and compared with G3 in the reconciliation: 3,370,433 kept visits,
33,885 duplicate scans, 67,654 imputed check-outs.

## Conflicts with the definitions

### Churn

`metric_definitions.md` section 4 (Churn rate) counts a member eligible in month M whose relationship ends in M with
reason `voluntary` or `payment_failure` and who starts no new membership within 30 days. The G3 algorithm
(`check_members`, lines 340-356) follows only `plan_change` spells: it walks from the spell active on the last day of
M-1 through consecutive `plan_change` ends and then checks the 30-day grace against the next spell. They differ in one
case: a member eligible in M leaves, rejoins within 30 days, and that rejoin also ends in M with no further rejoin (for
example an annual cooling-off cancellation). Section 4 counts churn in M; the G3 algorithm never does.

Resolution (approved 2026-11-11): the business
metric follows section 4. A separate flag `is_churned_g3_algorithm` exists for reconciliation only, is named and
documented as such, and is never exposed in the business marts. The reconciliation compares member x month sets: the
G3-compatible churn count is 17,586 exactly, and every member-month in the symmetric difference between the two sets
must be an instance of the case above.

### Occupancy unit: no difference

`docs/metric_definitions.md` section 9 and the G3 algorithm agree: occupancy is the sum of whole seconds of overlap
with the hour slot divided by 3600, the imputed check-out uses the club median over the whole period
(`PERCENTILE_CONT` 0.5, floored to seconds) and is capped at closing time. The warehouse stores durations and occupancy
in whole seconds and converts to hours only after summing (seconds divided by 3600).

## Choices copied from the G3 algorithm: membership

| Choice | G3 reference | Warehouse model |
|---|---|---|
| Eligible = a membership active on the last day of M-1 (`start_date <= day` and `end_date` null or `>= day`). | `_active`, lines 325-326; `check_members`, line 344. | `fct_member_month` (`is_eligible`). |
| Plan changes are followed forward to the membership that really ends; the next start is then checked against the 30-day grace (`GRACE_DAYS`). Used for `is_churned_g3_algorithm` only. | `check_members`, lines 345-356. | `fct_member_month` (`is_churned_g3_algorithm`). The business flag `is_churned` uses `int_membership__relationships` instead (spec 6.2). |
| December 2025 is excluded from the G3 churn sample. | `check_members`, line 342. | `fct_member_month` keeps the December 2025 row and flags it `is_provisional`. |
| Member-days are clipped to the data period; a null `end_date` counts to 2025-12-31. | `check_attendance`, lines 265-269. | `fct_member_month` (`active_member_days`). |

No conflict beyond the churn case above was found while writing `fct_member_month`.

## Reconciliation

`recon_g3` compares every value published in `docs/validation/g3_report.md` (seed `g3_expected`) with the warehouse; `assert_g3_reconciles` fails on any row that does not pass. `recon_churn_sets` compares the business and G3 churn flags member x month; `assert_churn_sets_differ_only_by_the_documented_case` fails on any other difference. `recon_finance` and `assert_finance_reconciles` cover the billing identities.

Documented churn cases (member-months in the symmetric difference, 2023-01..2025-11): 4. Each is a member eligible in the month who leaves, rejoins within 30 days, and whose rejoin also ends in the same month with no further rejoin.

| Member | Month |
|---|---|
| M004334 | 2023-04 |
| M011127 | 2024-01 |
| M003684 | 2024-06 |
| M003620 | 2025-07 |

Result of `recon_g3` (dbt value shown as computed in NUMERIC, unrounded; peak_slot is 1 when the published slot is among the club's maximum slots):

| Metric | Scope | Period | Published | dbt value | Comparison | Passed |
|---|---|---|---|---|---|---|
| active_member_days | chain | 2023-01..2025-12 | 13103952 | 13103952 | exact | true |
| active_members_month_end_average | C01 | 2023-01..2025-12 | 4497.7 | 4497.722222222 | half_unit | true |
| active_members_month_end_average | C02 | 2023-01..2025-12 | 3610.3 | 3610.277777778 | half_unit | true |
| active_members_month_end_average | C03 | 2023-01..2025-12 | 3134.7 | 3134.694444444 | half_unit | true |
| active_members_month_end_average | C04 | 2025-07..2025-12 | 2033.3 | 2033.333333333 | half_unit | true |
| churn_rate | chain | 2023-01..2025-11 | 4.2316 | 4.2316355 | half_unit | true |
| churned_member_months | chain | 2023-01..2025-11 | 17586 | 17586 | exact | true |
| duplicate_scans | chain | all | 33885 | 33885 | exact | true |
| eligible_member_months | chain | 2023-01..2025-11 | 415584 | 415584 | exact | true |
| imputed_checkouts | chain | all | 67654 | 67654 | exact | true |
| kept_visits | chain | all | 3370433 | 3370433 | exact | true |
| median_duration_seconds | C01 | all | 3617 | 3617 | exact | true |
| median_duration_seconds | C02 | all | 3619 | 3619 | exact | true |
| median_duration_seconds | C03 | all | 3618 | 3618 | exact | true |
| median_duration_seconds | C04 | all | 3616 | 3616 | exact | true |
| missing_checkouts | chain | all | 67654 | 67654 | exact | true |
| peak_occupancy | C01 | all | 88.42 | 88.415404 | half_unit | true |
| peak_occupancy | C02 | all | 87.78 | 87.7820261 | half_unit | true |
| peak_occupancy | C03 | all | 89.88 | 89.8825926 | half_unit | true |
| peak_occupancy | C04 | all | 89.68 | 89.6792929 | half_unit | true |
| peak_slot | C01 | 2023-01-15 19:00 | 1 | 1 | exact | true |
| peak_slot | C02 | 2024-01-31 13:00 | 1 | 1 | exact | true |
| peak_slot | C03 | 2023-05-07 19:00 | 1 | 1 | exact | true |
| peak_slot | C04 | 2025-05-24 19:00 | 1 | 1 | exact | true |
| row_count_club | chain | all | 4 | 4 | exact | true |
| row_count_invoice | chain | all | 298735 | 298735 | exact | true |
| row_count_invoice_line | chain | all | 319268 | 319268 | exact | true |
| row_count_member | chain | all | 30546 | 30546 | exact | true |
| row_count_membership | chain | all | 33618 | 33618 | exact | true |
| row_count_payment | chain | all | 314090 | 314090 | exact | true |
| row_count_plan | chain | all | 4 | 4 | exact | true |
| row_count_plan_price | chain | all | 8 | 8 | exact | true |
| row_count_visit | chain | all | 3404318 | 3404318 | exact | true |
| scans | chain | all | 3404318 | 3404318 | exact | true |
| slots_at_or_above_capacity | chain | all | 0 | 0 | exact | true |
| weekly_frequency | chain | 2023-01..2025-12 | 1.8005 | 1.800451576 | half_unit | true |
