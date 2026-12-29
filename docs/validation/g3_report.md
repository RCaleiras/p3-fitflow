# FitFlow dataset validation report

> **Synthetic data.** FitFlow is a fictional gym chain. Produced by `scripts/validate_dataset.py`
> from the published Parquet files only; rerun it to reproduce every number below.

- Configuration: `config/generator.yaml` (sha256 `ad71ecbbb1698feaa04da8fcb7c82587119bbe96adba18d687b85dff255e85a6`), seed `20260115`
- Result: **PASS** (37 of 37 checks passed)

## Checks

| Check | Expected | Observed | Result |
|---|---|---|---|
| Nine Parquet files | club, invoice, invoice_line, member, membership, payment, plan, plan_price, visit | club, invoice, invoice_line, member, membership, payment, plan, plan_price, visit | PASS |
| Every file is labelled synthetic | none unlabelled | none | PASS |
| No nulls outside the permitted columns | none | none | PASS |
| Primary keys are unique | none repeated | none | PASS |
| Every foreign key has a parent row | none orphaned | none | PASS |
| No overlapping memberships for a member | 0 | 0 | PASS |
| No membership ends before it starts | 0 | 0 | PASS |
| end_date and end_reason are set together | 0 mismatches | 0 | PASS |
| No membership starts before its home club opens | 0 | 0 | PASS |
| Invoice member matches its membership's member | 0 mismatches | 0 | PASS |
| Every invoice has at least one line | 0 without | 0 | PASS |
| Invoice lines have valid periods and non-negative amounts | 0 | 0 | PASS |
| Failed attempts carry 0 and refunds are negative with a line | 0 violations | 0 | PASS |
| At most three charge attempts per invoice | 0 above | 0 | PASS |
| A collected invoice is collected for exactly its billed amount | 0 mismatches | 0 | PASS |
| Active members C01 (month-end average, 2023-2025) | 4520 +/- 10% | 4,497.7 (ratio 0.9951) | PASS |
| Active members C02 (month-end average, 2023-2025) | 3450 +/- 10% | 3,610.3 (ratio 1.0465) | PASS |
| Active members C03 (month-end average, 2023-2025) | 3336 +/- 10% | 3,134.7 (ratio 0.9397) | PASS |
| Active members C04 (month-end average, Jul-Dec 2025) | 2270 +/- 15% | 2,033.3 (ratio 0.8957) | PASS |
| Chain monthly churn (member level, 30-day grace, Jan 2023 to Nov 2025) | 3.5% to 4.5% | 4.2316% (17,586 of 415,584 member-months) | PASS |
| Weekly frequency (deduplicated visits / active member-days x 7) | 1.78 to 1.82 inclusive | 1.8005 (3,370,433 visits, 13,103,952 member-days) | PASS |
| Visits fall inside an active membership | 0 outside | 0 | PASS |
| No visit on a closed day or before the club opened (C04: 2024-09-01) | 0 | 0 | PASS |
| Check-in and check-out are inside opening hours | 0 outside | 0 | PASS |
| No check-out before its check-in | 0 | 0 | PASS |
| Only Premium (all_clubs) members visit another club | 0 violations | 0 | PASS |
| Off-peak plans check in inside the off-peak window on weekdays | 0 violations | 0 | PASS |
| Duplicate scans (dropped by the 120 s rule), about 1% of original visits | |count - 33,704| <= 731 (4 sd; the test suite applies the exact eligible-population bound) | 33,885 (1.0054%) | PASS |
| Duplicate offsets | 1 to 120 seconds | 1 to 120 | PASS |
| A duplicate carries the check-out of its original | 0 differing | 0 | PASS |
| Missing check-outs among original visits, probability 2% | |count - 67,409| <= 1,028 (4 sd) | 67,654 (2.0073%) | PASS |
| Imputed check-outs equal the missing ones | 67,654 | 67,654 | PASS |
| Reference occupancy hours at or above capacity | 0 | 0 | PASS |
| Reference peak occupancy C01 | 85% to 95% inclusive | 88.42% at 2023-01-15 19:00 (median duration 3617 s) | PASS |
| Reference peak occupancy C02 | 85% to 95% inclusive | 87.78% at 2024-01-31 13:00 (median duration 3619 s) | PASS |
| Reference peak occupancy C03 | 85% to 95% inclusive | 89.88% at 2023-05-07 19:00 (median duration 3618 s) | PASS |
| Reference peak occupancy C04 | 85% to 95% inclusive | 89.68% at 2025-05-24 19:00 (median duration 3616 s) | PASS |

## Visit counts

Published scans 3,404,318; original visits after deduplication 3,370,433; duplicate scans 33,885; original visits without a check-out 67,654.

## Data inventory

| Table | Rows | sha256 of the Parquet file |
|---|---|---|
| `club` | 4 | `57f5a2a9b89203d405c34ae97277e0cdc265f1e422b708550437f4b963fbfa64` |
| `plan` | 4 | `1092a3cb616cb9eb13834221770eedbca70621b6f7651a8a633db399e27d054a` |
| `plan_price` | 8 | `44badef6990e9e70e8cb1e4df8916ca5def48ccfffdb8ef3c183240dbe1078f4` |
| `member` | 30,546 | `c1642f76864a8b3006752b77261d968113d2999ab0e914cfc2b4dc69ac99e4b0` |
| `membership` | 33,618 | `ebe7e62462745858a9b0d1179831001c104a8768bcb5ca5314646188fb6493a4` |
| `invoice` | 298,735 | `c28905c3e213c3297cd78e87a4afdba343d8009f2254caca951dd4d8143dffbf` |
| `invoice_line` | 319,268 | `3a674497dcb783cd084a08e81b362704555ed55bbb8c311cfe72e27ddb33929a` |
| `payment` | 314,090 | `f2a81ac2c02b714d934083a06bd9b33d547fc30fecdea9eb1587192dd1b404f1` |
| `visit` | 3,404,318 | `6fbcd045dffe29b1c9ba3988e5c5f2aade15308300ae69a2355ef7c3c32dbe84` |
