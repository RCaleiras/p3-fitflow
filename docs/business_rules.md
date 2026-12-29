# FitFlow Business Rules and Generator Assumptions

> **Synthetic data.** These rules define a fictional gym chain. The data generator implements them; it does not describe a real business.

Every rule has a status:

- **Approved**: decided by Rui (project owner). See the approval log at the end. The generator and SQL models must follow it.
- **Proposed**: a starting value suggested during design and not yet explicitly approved. It must be approved, or changed, before the task that implements it.

Numeric values marked *calibration* are starting values in `config/generator.yaml`. They will be reviewed against the first full generated dataset before being frozen.

---

## 1. Scope

| Rule | Value | Status |
|---|---|---|
| Data period | 2023-01-01 to 2025-12-31 (inclusive) | Approved |
| Currency | EUR, two decimal places | Approved |
| Time zone | All timestamps are local Lisbon time; daylight-saving changes are ignored | Approved |
| Reproducibility | One `seed` in the config drives all randomness; same config + seed = identical dataset | Approved |
| Labelling | All outputs are marked as synthetic | Approved |

## 2. Clubs

| club_id | Name | Format | Opens | Max safe occupancy | Status |
|---|---|---|---|---|---|
| C01 | FitFlow Lisboa Baixa | flagship | 2018-04-01 | 220 | Approved |
| C02 | FitFlow Porto Boavista | standard | 2019-09-01 | 170 | Approved |
| C03 | FitFlow Lisboa Parque das Nações | standard | 2021-10-01 | 150 | Approved |
| C04 | FitFlow Margem Sul | compact | 2024-09-01 | 110 | Approved |

- Capacities are sized so that occupancy **never reaches** the maximum; the busiest hour of each club reaches 85–95% of it. *(Approved; final calibration 2026-11-10: reference peaks 88.4% / 87.8% / 89.9% / 89.7%, mostly at 19:00 on a weekend day, when the evening peak band meets the shorter weekend opening hours. See `docs/validation/g3_report.md`.)*

### Run-in before 2023 (Approved)

- Each club is simulated **from its own opening date**, with the same rules as 2023–2025. Only members still active on 2023-01-01 are kept, with their real join dates. Nothing else from before 2023 (invoices, visits) is output.
- Cohorts that joined before 2023 have no observed history before that date; retention labels them "pre-2023".
- For these members, only memberships active on or after 2023-01-01 are output. Their real first start date is kept in `member.first_join_date`. *(Approved)*
- The run-in uses the **2023 prices**; no earlier price history exists.
- **COVID-19 is not modelled.** The fictional chain did not close in 2020–2021. This is a deliberate simplification.
- No club closes during the period. *(Approved)*

## 3. Calendar and opening hours (Approved)

| Day | C01–C03 | C04 (compact) |
|---|---|---|
| Monday–Friday | 06:00–23:00 | 06:00–22:00 |
| Saturday–Sunday | 08:00–20:00 | 08:00–20:00 |

- **Closed** on 25 December, 1 January and 1 May.
- Other public holidays use weekend hours. The national holidays are listed in `config/generator.yaml` (no municipal holidays, no Carnival).
- **Off-peak window**: weekdays 10:00–16:00, plus all weekend hours. A national holiday counts as a weekend day: off-peak all day.

## 4. Plans and pricing (Approved)

| plan_id | Plan | Billing | Access | Price 2023–2024 | Price from 2025-01-01 (+8%) |
|---|---|---|---|---|---|
| P01 | Monthly Standard | monthly | home club, all hours | €59.90 / month | €64.70 / month |
| P02 | Monthly Off-peak | monthly | home club, off-peak window only | €39.90 / month | €43.10 / month |
| P03 | Annual Prepaid | annual, paid upfront | home club, all hours | €599.00 / year | €646.90 / year |
| P04 | Premium | monthly | all clubs open at the time, all hours | €69.90 / month | €75.50 / month |

- **Price increase**: +8% on all list prices from 2025-01-01, rounded to the nearest €0.10 (values above).
  - New members from 2025-01-01 pay the new price.
  - Existing monthly members pay the new price from their first invoice issued at least 30 days after 2025-01-01 (the notice period).
  - Existing annual members pay the new price at their next renewal on or after 2025-01-01.
- **Joining fee**: €29.00, never refundable, never charged on a plan change.
  - Charged on a member's **first** membership.
  - Charged again on a rejoin only when the new membership starts **more than 90 days** after the previous membership's end date. A rejoin within 90 days pays no fee.
- **Initial plan mix** for new memberships: Standard 55%, Off-peak 15%, Annual 20%, Premium 10%. *(calibration)*

## 5. Members

| Attribute | Values | Status |
|---|---|---|
| `member_id` | Surrogate identifier; no names or contact details, even fake ones | Approved |
| Home club | Set at first sign-up; **never changes** | Approved |
| Age band | 18–24, 25–34, 35–44, 45–54, 55+ | Approved |
| Gender | female, male, undisclosed | Approved |
| Acquisition channel | walk-in, referral, online, corporate | Approved |

- **Gender mix** is not fixed. It is drawn at random from the seed, and may vary slightly by club. Each of female and male stays within 40–60% and undisclosed within 2–6%. *(Approved)*
- **Gender has no built-in effect on behaviour.** It is a segmentation attribute only. *(Approved)*
- **Age band has mild built-in effects**: younger members visit more in the evening and churn somewhat more; members aged 55+ prefer mornings and off-peak hours. *(Approved; visit-timing effect sizes Proposed, calibration)*
  - Churn multipliers on voluntary cancellation: 18–24 ×1.3, 25–34 ×1.1, 35–44 ×1.0, 45–54 ×0.9, 55+ ×0.85. *(Approved, calibration)*
- **Age mix is a fixed profile per club**, reflecting each location. *(Approved, calibration)*

  | Age band | C01 Baixa (city centre) | C02 Boavista (broad) | C03 Parque das Nações (professionals) | C04 Margem Sul (suburban) |
  |---|---|---|---|---|
  | 18–24 | 22% | 13% | 12% | 12% |
  | 25–34 | 36% | 27% | 38% | 25% |
  | 35–44 | 22% | 26% | 30% | 30% |
  | 45–54 | 12% | 19% | 13% | 20% |
  | 55+ | 8% | 15% | 7% | 13% |

- **Channel mix is random per club**: each club draws one share per channel from these ranges, then scales them to 100% (a share can end up about 1 point outside its range). Differences between clubs have no business meaning. *(Approved)*

  | Channel | Range |
  |---|---|
  | online | 35–45% |
  | walk-in | 25–35% |
  | referral | 15–25% |
  | corporate | 5–15% |

- **Gender draw per club**: undisclosed 2–6% of members; female 45–55% of the remainder; male takes the rest. *(Approved)*

## 6. Membership lifecycle (Approved)

- A **membership** is one continuous contract on one plan. It has a start date, an optional cancellation request date, an end date (last day of access, inclusive) and an end reason.
- A member has **at most one active membership at a time**. Multi-club access comes only from the Premium plan.
- **No freezes or pauses.**
- **End reasons**: `voluntary`, `payment_failure`, `plan_change`.
- **Monthly plans (P01, P02, P04)**: a cancellation request takes effect after a **30-day notice period**. Any invoice due during the notice period is still issued and paid. Because there are no partial-period charges, the end date is the **last day of the billing period in which the notice period ends**, so notice is never shorter than 30 days.
- **Annual plan (P03)** renews automatically on the same plan. A cancellation request takes effect at the **end of the paid term**; no further annual invoice is issued.
- **Plan changes** are allowed in both directions (upgrade and downgrade). They take effect on the next billing date, with no partial-period charges or credits. The old membership ends (reason `plan_change`) the day before, and the new one starts on that billing date. A plan change is **not churn**.
- **Rejoining** is allowed for any former member, including those who left because of payment failure. A rejoin creates a new membership; the joining fee follows §4.

### Lifecycle simulation details (Approved 2026-10-15, calibration where marked)

- **Decision points**: every lifecycle decision is made at a billing date (each monthly anniversary, or the annual renewal). There is no daily simulation.
- **Monthly cancellation timing**: the request day is uniform within the billing period. The end date follows the 30-day notice rule above.
- **Annual cancellation timing**: the decision is made at renewal. The request date is uniform within the last 90 days of the term, and the membership ends at term end.
- **Annual cooling-off**: 3% of first annual terms are cancelled on a day uniform in days 1–14. The end date is the cancellation date, the reason is `voluntary`, and it counts as churn. *(calibration)*
- **Payment failure during notice**: an invoice issued during a notice period can still fail. If all three attempts fail, the membership ends with `payment_failure`, backdated to the end of the last paid period (earlier than the scheduled voluntary end). The `cancel_requested_date` is kept.
- **Plan changes**: decided at billing dates, about 0.43% per monthly billing date. Annual members can change only at renewal. Direction (from row to column, calibration):

  | From \ To | P01 | P02 | P03 | P04 |
  |---|---|---|---|---|
  | P01 Standard | – | 35% | 35% | 30% |
  | P02 Off-peak | 70% | – | 15% | 15% |
  | P03 Annual | 60% | 20% | – | 20% |
  | P04 Premium | 80% | 10% | 10% | – |

  The new plan is charged at the current list price, and the payment method carries over. A pending cancellation takes priority: there is no plan change in a billing period with a cancellation request.
- **Rejoins**: 10% of members who leave (voluntary or payment failure) eventually rejoin. 20% of rejoins come within 30 days (not churn). For the rest, the gap is lognormal with a median of 5 months. A rejoin is at the home club, its plan is drawn from the initial plan mix, and its payment method is drawn fresh. Rejoins after the data end are not output. *(calibration)*
  - Gaps within the grace period are uniform over 1–30 days. Longer gaps are lognormal with median 5 months (152 days) and sigma 1.0, redrawn until longer than 30 days. A rejoin date on a closed day moves to the next open day.
  - Every rejoin restarts the engagement decline. Churn tenure restarts only after a gap of more than 30 days.
- **Engine conventions** (approved 2026-10-15):
  - A membership's **first invoice** never produces a payment-failure ending (there is no earlier paid period to backdate to). Recovered failures on it are possible (Task 5).
  - **Cooling-off** applies only to annual memberships started by a join or a rejoin, not by a plan change.
  - **Order at a billing date**: payment-failure ending, then plan change (only with no cancellation pending), then the cancellation draw for the new period.
  - **Monthly price-rise window**: the request day is drawn first, and the probability is evaluated on that day.
  - **Annual cancellation in term k** is evaluated at the renewal that would follow (tenure and price window), with the request in that term's last 90 days.
  - **Tenure** is counted in completed whole months since the start of the relationship.
  - **Random streams**: stream 3 draws baseline engagement per club (so the attendance step can recreate it); stream 4 drives lifecycle decisions per club.

## 7. Billing, payments and refunds (Approved)

### Invoices are product-agnostic

- An **invoice** has one or more **invoice lines**. Each line has a product type: `joining_fee`, `subscription` or (later phase, §13) `pt_pack`.
- Example: a new member's first invoice has a `joining_fee` line and a `subscription` line.
- Revenue is recognised per line, because each product type has its own recognition rule (see [metric_definitions.md](metric_definitions.md)).

### Billing schedule

- **Monthly plans** are invoiced on the membership start day each month (the anniversary day). If that day does not exist in a month, the last day of that month is used, and the original day returns in later months (31 Jan → 28 Feb → 31 Mar). *(Approved)*
- **Annual plan** is invoiced in full at the start of each 12-month term. Terms use the same fallback (a term starting 29 Feb 2024 renews on 28 Feb 2025). *(Approved)*

### Invoices and lines (Approved 2026-10-15, Task 5)

- **One invoice per billing date**, from the membership start up to its end date (inclusive). Invoices during a notice period are issued. None is issued after the end date, with one exception: the **failing invoice of a payment-failure ending** is dated the day after the backdated end date (§6, below). No invoice is dated after the data end (2025-12-31).
- **Service period of a `subscription` line**: a monthly line runs from the billing date to the day before the next billing date; an annual line runs for the 12-month term. A cooling-off cancellation keeps its full-term line; the refund is a separate ledger row.
- **`joining_fee` line**: sits on the membership's first invoice. Its service period is the membership start day (`period_start` = `period_end`), so it is recognised in the start month. It is charged per §4, using the member's **full simulated history**, including memberships before 2023 that are not output, so a rejoin after a gap of more than 90 days pays it and a plan change never does.
- **Price on a line** is the list price under §4 and is set by the membership's **own start date**:
  - A membership that starts on or after a price rise pays the new price from its first invoice. This includes a plan change or rejoin after the rise.
  - A monthly membership started before the rise pays the new price from the first invoice dated on or after the rise date plus the 30-day notice (2025-01-31).
  - An annual membership started before the rise pays the new price at its first renewal on or after the rise date.
- **Run-in invoices**: an invoice wholly before 2023 is not output. An invoice whose service period reaches 2023 or later is output **in full**, with its original `period_start`, so 2023 recognised revenue and MRR are complete for run-in members. `joining_fee` lines are output only for memberships starting on or after 2023-01-01. 2022 billed and collected totals are therefore partial. *(Approved, Task 5 Q1 option A)*
- **Table columns** are listed in §11a.

### Payments: one ledger of all money movements

- The **payment** table is the single register of money movements for every product: successful payments, failed attempts and refunds. No separate register exists.
- Each payment has a **payment method**: `direct_debit` (SEPA), `card` or `mb_way`. The method is chosen when a membership starts and stays the same for that membership. *(Approved)*

  | Method | Share of memberships | First-attempt failure rate |
  |---|---|---|
  | direct_debit | 55% | 2% |
  | card | 30% | 5% |
  | mb_way | 15% | 3% |

  Recovery on a retry is 50% for every method (weighted first-attempt failure ≈ 3.05%; changed from 60% in Task 4b so payment failures are about 20% of churn). *(Approved, calibration)*
- **Generation order**: the lifecycle step (Task 4) draws only the failures that **end** a membership, at each billing date (first attempt fails and both retries fail). The billing step (Task 5) builds the matching invoices and payments and draws the recovered failures, which never change membership dates. *(Approved)*
- **Payment attempts**: the first attempt is on the invoice date. If it fails, retries happen on day +3 and day +7.
  - About **3%** of first attempts fail, and about **50%** of those are recovered on a retry. *(calibration)*
  - Access is blocked from the first failure until a retry succeeds. A successful retry restores the membership with no gap.
  - After **three failed attempts** the membership ends with reason `payment_failure`. Its end date is backdated to the **last day of the last paid period**. The unpaid invoice is written off.
- **Recovered failures** *(Approved 2026-10-15, Task 5; built in Task 5b)*:
  - Invoices that are not terminal draw a recovered failure at q = p × r / (1 − t), where p is the first-attempt rate, r = 0.5 the recovery rate and t = p × (1 − r) the terminal rate. The overall first-attempt rate then stays p.
  - A recovery succeeds on day +3 or day +7 with equal probability (25% of failed invoices each).
  - The **first invoice** of a membership can never be terminal (§6), so every first-invoice failure recovers on a retry.
  - A written-off invoice has three failed rows and **no status field**. It keeps its normal lines and service period, is dated on its billing date (the day after the backdated end date) and recognises €0.
- **Data end** *(Approved 2026-10-15, Task 5)*:
  - Payment attempts dated after 2025-12-31 are not output. An invoice whose retries are still pending keeps only its rows up to that date and is unpaid and provisional.
  - A terminal failure whose third attempt falls after the data end does not end the membership. The invoice stays provisional and no write-off is shown.
  - A cooling-off cancellation dated after the data end is not shown: no refund row, and the membership shows as active.
- **Blocked intervals** *(Approved 2026-10-15, Task 5b; in-memory handoff, never published)*: the billing step returns, for the attendance step, one interval per invoice that has at least one failed attempt. Columns: `membership_id`, `invoice_id`, `blocked_from`, `blocked_until` (all dates, non-null, **both ends inclusive**).
  - `blocked_from` is the date of the **first failed attempt**.
  - **Recovered**: `blocked_until` is the day **before** the retry that succeeds. The retry day is not blocked (3 days for a day +3 recovery, 7 days for day +7).
  - **Written off**: `blocked_until` is the membership `end_date`. The invoice is dated the day after that backdated end, so `blocked_until < blocked_from`: the interval is **empty**, because access had already ended. It must **not** be normalised, swapped or extended.
  - **Unresolved** (third attempt after the data end), and a **recovery dated after the data end** (no collection is output): `blocked_until` is the data end, 2025-12-31.
  - Written-off and unresolved invoices are identified from the lifecycle outcomes (a `payment_failure` ending, or `unresolved_failure_date`), never from a missing successful payment.
  - **Task 6 must intersect every blocked interval with the membership's active days** and must never count blocked days outside the membership-active period. An empty interval blocks nothing.
  - The intervals are kept out of every published table and parquet file.

### Refunds

- Refunds exist only for the annual plan. A cancellation within **14 days** of the start of the **first** annual term gets a full refund of that term's `subscription` line, and the membership ends on the cancellation date.
- The 14-day window does **not** apply to automatic renewals.
- No other refunds exist. The joining fee is never refunded.
- **In the ledger** *(Approved 2026-10-15, Task 5; built in Task 5b)*: a refund is a `payment` row with `payment_type = refund`, `status = succeeded` and a **negative** amount. It is dated on the cancellation date and its `invoice_line_id` is the refunded `subscription` line. Collected revenue is the sum of `amount` over succeeded rows.
  - **Exception: collection after the cancellation** *(Approved 2026-10-15, Task 5b)*: the refund date is the cancellation date **unless the invoice's charge is collected later** (the first attempt failed and a retry succeeded after the cancellation). Then the refund is dated on the **collection date**, so a refund never precedes the collection it reverses. Only the `subscription` line is refunded either way, and the joining fee stays.
  - If that collection would fall after the data end (2025-12-31), neither the collection nor the refund is output.

## 8. Acquisition and churn behaviour

| Rule | Starting value | Status |
|---|---|---|
| Steady-state active members | C01 4,520; C02 3,450; C03 3,336; C04 2,270 (final calibration 2026-11-10; the starting values were 1,600 / 1,200 / 1,200 / 800) | Approved (calibration) |
| C04 ramp-up | Reaches steady state ~12 months after opening | Approved (calibration) |
| Joins per month | Random (Poisson) around: steady-state members × target churn (4%) × seasonality × opening boost | Approved |
| Opening boost | ×4 joins in a club's first month, falling evenly to ×1 by month 12; applies to every club at opening | Approved (calibration) |
| Join day | Spread evenly over the club's open days in the month | Approved |
| New joins seasonality | January ×1.6, September ×1.3, June–August ×0.7, other months ×1.0 | Approved (calibration) |
| Average monthly churn | 3.5–4.5% across the chain | Approved (calibration) |
| Churn multiplier, tenure months 1–3 | ×2.0 | Approved (calibration) |
| Churn multiplier, annual plan | ×0.4 (applies at renewal) | Approved (calibration) |
| Churn multiplier, low engagement (few visits in last 30 days) | ×1.8 | Approved (calibration) |
| Churn multiplier, January–February 2025 (price increase) | ×1.4 | Approved (calibration) |
| Plan changes | ~5% of active members per year | Approved (calibration) |
| Rejoin probability | 10% of leavers; details in §6 | Approved (calibration) |

### How the churn multipliers combine (Approved 2026-10-15)

- **Voluntary cancellation probability** per billing period = base rate × tenure × engagement × age × price-rise window. Payment-failure endings (§7) never use these multipliers.
- **Tenure** is counted from the start of the member's continuous relationship. Plan changes and gaps of 30 days or less do not restart it.
- **Annual plan**: decided once per term at renewal, with yearly probability 1 − (1 − 0.4 × monthly rate)^12.
- **Price-rise window (×1.4)**: applies to cancellation requests dated January–February 2025, and to annual renewals falling in those months.
- **Base rate**: found by a one-off calibration script so that active members of C01–C03 stay within ±10% of target in 2023–2025, then fixed in `config/generator.yaml` (0.0336 in Task 4b; **0.032** in the final calibration of 2026-11-10, which gives C03 and C04 more margin). At steady state, churn ≈ joins (4% of target) + reactivations, so measured churn is expected at about 4.3–4.5%.

## 9. Attendance

| Rule | Starting value | Status |
|---|---|---|
| Average visits per active member | ~1.8 per week, widely spread (many members rarely visit). Realised frequency = original visits ÷ (active member-days ÷ 7) must be 1.78–1.82; `frequency_scale` 1.208 (final calibration 2026-11-10) gives 1.8005 | Approved (calibration) |
| Engagement | Each member has a hidden engagement level: expected visits per week, gamma-distributed with mean 1.8 and shape 1.5. It falls by 2% of the starting level per month of membership, down to a floor of 70% (reached at 15 months). "Low engagement" (churn ×1.8) = fewer than 3 expected visits in 30 days. A plan change keeps the level; a rejoin keeps the starting level and restarts the decline. The lifecycle step uses it for churn, and the attendance step generates visits from the same level. | Approved (calibration) |
| Day of week | Weekdays weigh 1 and weekend days 0.7, rescaled by the fixed 7/6.4; a national holiday weighs like a weekend day and holiday weeks are not renormalised | Approved |
| Time-of-day profile | Check-in weight ×3 inside the peak bands 07:00–09:00, 12:00–13:00 and 18:00–21:00, on every open day and only inside opening hours and the plan's access window | Approved |
| Age and time of day | 55+: ×1.4 in the morning (opening to 12:00) and in off-peak hours, applied once where they overlap, and ×0.7 from 18:00. 18–24: ×1.3 from 18:00. Other bands ×1 | Approved |
| Seasonality | Monthly multiplier of the daily visit probability: Jan 1.20, Feb 1.10, May and Jun 1.15, Jul 0.90, Aug 0.75, Dec 0.90, other months 1.00 | Approved |
| Visit duration | Lognormal, mean ~60–75 minutes; always ends by closing time | Approved (calibration) |
| Access rules | Visits only while a membership is active and access is not blocked, only during opening hours, only at clubs and hours the plan allows. **Never violated.** | Approved |
| Club of a visit | Standard, Off-peak and Annual members visit their home club. Premium members visit another open club on 15% of their visits | Approved |

## 10. Deliberate data defects (Approved)

Defects exist **only in visit data**, so the cleaning step can be shown. Revenue and membership data stay clean so they reconcile to the cent.

| Defect | Rate | Expected handling in SQL |
|---|---|---|
| Missing check-out time | ~2% of visits | Impute the median duration of complete visits at the same club; flag the visit |
| Duplicate check-in (double scan) | About 1% of visits; second scan 1–120 seconds after the first, same member and club, with the same check-out as the original (also missing when the original's is) | Keep the first scan only |

## 11. Designed effects (disclosure)

The generator **builds in** these relationships. The executive report must say so openly. The analysis shows that the method recovers them and measures their size; they are not presented as discoveries. *(Approved)*

1. Higher churn in the first three months of membership.
2. Lower churn on the annual plan.
3. Higher churn among members with low recent attendance.
4. A temporary churn rise after the 2025-01-01 price increase.
5. C04 ramp-up after opening on 2024-09-01.
6. Seasonal joins (January, September) and seasonal attendance.
7. Mild age-band differences in visit timing and churn.
8. Different age profiles per club (§5).
9. Higher joins in each club's first year (opening boost), including the C03 opening in 2021, before the reported period.

## 11a. Generator output (Approved 2026-10-15)

- The generator writes **normalised source-system tables** with clean keys: single-column primary keys, foreign keys that always match, `DATE` types and no derived fields. The **star schema is built in the dbt marts**; its design gets its own round before the dbt work.
- `member`: `member_id, home_club_id, age_band, gender, acquisition_channel, first_join_date`.
- `membership`: `membership_id, member_id, plan_id, start_date, cancel_requested_date, end_date, end_reason`.
- **IDs**: `member_id` = `M000001…` in first-join-date order (ties: club, then draw order). `membership_id` = `MS0000001…` in (start date, member_id) order. Both are assigned after the run-in filter.
- `invoice`: `invoice_id, member_id, membership_id, invoice_date`. No stored total (it is the sum of its lines) and no status (paid or written off is derived from payments). Built in Task 5a.
- `invoice_line`: `invoice_line_id, invoice_id, product_type, amount, period_start, period_end`. `product_type` is `joining_fee` or `subscription`. Amounts are EUR with two decimals. Built in Task 5a.
- `payment`: `payment_id, invoice_id, invoice_line_id, attempt_number, attempt_date, payment_method, payment_type, status, amount`. `invoice_line_id` is set only on refunds. `payment_type` is `charge` or `refund`; `status` is `succeeded` or `failed`; a failed attempt has amount 0 and a refund a negative amount. Built in Task 5b.
- **Billing IDs**: `invoice_id` = `INV0000001…` in (invoice date, membership ID) order; `invoice_line_id` = `INL0000001…` in invoice order, with the fee line before the subscription line; `payment_id` = `PAY0000001…` in (attempt date, invoice ID, payment type, attempt number) order, with `charge` before `refund`, so a refund always follows the charges of its invoice on the same day, including the retry that collects what it reverses. All are assigned after the run-in filter. `member_id` keeps the `M000001` format.
- `visit`: `visit_id, member_id, club_id, check_in_at, check_out_at`. One row per scan: every admitted visit plus the duplicate scans. `check_out_at` is null for a missing check-out. `visit_id` = `VIS00000001…` in (check-in, member ID) order. No internal field (true check-out, duplicate flag, membership) is published. Built in Task 6.
- **Data end**: if a cancellation was requested on or before 2025-12-31, the scheduled `end_date` and `end_reason` are shown, even when the end date is after the data end. Every other membership still running at the data end has null `end_date` and `end_reason`. A payment failure whose third attempt falls after 2025-12-31 is not shown.

## 12. Out of scope for version 1 (Approved)

Membership freezes, home-club changes, group classes, staff, equipment, front-desk retail and day passes, marketing spend and acquisition cost.

## 13. Personal training packs: later phase of version 1 (Approved)

Personal training (PT) is **in scope**, but is designed and built **after** the membership, billing and visit generators work. Decided now, so the billing design is ready for it:

- PT packs are sold through the same invoice and payment tables (`pt_pack` invoice line; payments in the single ledger, §7).
- PT revenue is recognised **per session delivered**, with unused sessions recognised when the pack expires. This is different from subscriptions and is the reason invoices have product-typed lines.

To be decided in a dedicated design round before implementation: pack sizes, prices and expiry; who can buy (members only?); the session data (`pt_purchase`, `pt_session`); whether trainers are modelled; and any built-in effect (e.g. lower churn among PT buyers, which would be added to §11).

## Approval log

| Date | Decision | By |
|---|---|---|
| 2026-10-14 | All rules marked Approved in design review rounds 1–4 | Rui |
| 2026-10-15 | Plan prices; 30-day notice to end of billing period; cooling-off first term only; joining fee on rejoin after more than 3 months; churn month = backdated end date; retention gap rule (metric_definitions OQ1); calibration values for join seasonality, plan mix, time-of-day profile, visit duration, same-club median imputation; single payment ledger with payment method; product-agnostic invoice lines; PT packs as a later v1 phase | Rui |
| 2026-10-15 | Joining fee rejoin window = 90 days; club capacities 220/170/150/110; Python 3.13 | Rui |
| 2026-10-15 | Opening dates C01–C03; run-in from each club's opening; no COVID; 2023 prices in run-in; per-club age profiles; random channel ranges; gender draw; join-rate formula; opening boost; evenly spread join days; member IDs in join order | Rui |
| 2026-10-15 | Task 4 round: lifecycle split into 4a (engine) and 4b (filter, IDs, output, acceptance checks); hidden engagement level and its parameters; lifecycle draws only payment failures that end a membership; decisions at billing dates; age-band churn multipliers; combined churn multipliers and base-rate calibration; cancellation timing and 3% cooling-off; payment-method mix and failure rates; plan-change rate and direction matrix; rejoin rate and gap; anniversary-day fallback for monthly and annual; source-system output with the star schema in dbt; member and membership columns, IDs, data-end handling, post-2023 memberships only; payment failure overrides notice; Task 4 acceptance checks | Rui |
| 2026-10-15 | Task 4a engine conventions E1-E9: no payment-failure ending on a first invoice; cooling-off only for joins and rejoins; rejoin gap details (uniform 1-30 days; lognormal median 152 days, sigma 1.0); closed-day rejoins move to the next open day; decision order at a billing date; monthly price window evaluated on the request date; annual cancellation evaluated at the following renewal; tenure in whole months; random streams 3 and 4 | Rui |
| 2026-10-15 | Task 4b calibration: payment recovery rate 60% → 50%; C04 steady-state check widened to ±15% (a young club's early-tenure churn holds it about 10% under target in 2025); calibrated base monthly cancellation rate recorded in generator.yaml | Rui |
| 2026-10-15 | Task 5 design review rounds 1–2 (approved as proposed): pre-2023 invoices output when their service period reaches 2023 (option A); invoice, invoice-line and payment schemas with IDs INV/INL/PAY (no stored totals or status); price by membership start date; joining fee from full history in memory; retry split equal between +3 and +7; first invoices always recover (E1); payment-failure write-off on the billing date after backdated end, exempt from coverage; refunds as negative succeeded payments linked to the subscription line; 5a/5b split; data end 2025-12-31 for invoices and attempts; provisional invoices for unfinished retries; cooling-off after data end not recorded; 7 acceptance checks; rate checks at three standard errors | Rui |
| 2026-10-15 | Task 5b refund date: the cancellation date, unless the charge is collected later, in which case the collection date (option C); no refund or collection output when collection falls after the data end | Rui |
| 2026-10-15 | Task 5b payment ID order: (attempt date, invoice ID, payment type, attempt number) with charge before refund, so a refund never sorts before its collecting charge | Rui |
| 2026-10-15 | Task 5b blocked intervals: in-memory schema (membership_id, invoice_id, blocked_from, blocked_until, inclusive); written-off interval ends on the membership end date and may be empty (until < from); unresolved and post-cutoff recoveries end on the data end; Task 6 intersects with membership-active days | Rui |
| 2026-10-15 to 2026-10-17 | Task 6 attendance rules: holidays as weekend days for hours, off-peak and day weight; peak weight 3 on every open day; age and time-of-day multipliers; monthly visit seasonality; Premium other-club share 15%; duplicate and missing-check-out rules; occupancy band on the reference occupancy. | Rui |
| 2026-11-10 | Final calibration: member targets 4,520 / 3,450 / 3,336 / 2,270; `frequency_scale` 1.208; base monthly cancellation rate 0.032 (Q-8) | Rui |
