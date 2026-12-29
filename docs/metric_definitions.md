# FitFlow Metric Definitions

> **Synthetic data.** These metrics are calculated on generated data for a fictional gym chain.

Every dashboard figure and report finding uses exactly these definitions. Status follows [business_rules.md](business_rules.md): **Approved** (decided 2026-10-14) or **Proposed** (needs approval before the SQL that implements it).

Source table names refer to the planned raw tables (`club`, `plan`, `plan_price`, `member`, `membership`, `invoice`, `invoice_line`, `payment`, `visit`). Model names (`fct_…`) are planned and may change.

---

## 0. Shared conventions

| Convention | Rule | Status |
|---|---|---|
| Active on day *d* | The member has a membership with `start_date ≤ d ≤ end_date` (end date inclusive; open-ended if not yet ended). Access blocked by a failed payment that is later recovered still counts as active. | Approved |
| Club attribution: members, churn, revenue | The member's **home club** | Approved |
| Club attribution: visits, utilisation | The club **actually visited** | Approved |
| Data end | 2025-12-31. Figures that depend on events after this date are marked **provisional**. | Approved |
| Months | Calendar months, local Lisbon time | Approved |

---

## 1. Active members

- **Definition:** the number of distinct members active on the **last day** of the month.
- **Source:** `membership`.
- **Grain:** club × month (point in time).
- **Aggregation:** add across clubs within one month. **Do not add across months.** Over a period, use the period-end value or the average of month-end values.
- **Edge cases:** a member between a plan-change end and new start is active, because the new spell starts the next day. A member in a rejoin gap is not active.

## 2. New members and reactivations

- **New member:** a member whose **first ever** membership starts in the month. *(Approved)*
- **Reactivation:** a membership start that follows a gap of **more than 30 days** since the member's previous membership ended. *(Approved via the 30-day grace rule)*
- A start within 30 days of a previous end is neither: it continues the existing relationship.
- **Grain:** home club × month. Additive across clubs and months.

## 3. Cancellations (not a rate)

- **Definition:** the number of cancellation requests (`cancel_requested_date`) in the month. It measures **intent to leave**, before the notice period ends.
- **Source:** `membership`.
- **Includes:** monthly and annual cancellations, including annual cooling-off cancellations.
- **Excludes:** plan changes and payment failures (those have no cancellation request).
- **Grain:** home club × month. Additive.
- **Note:** a cancellation in month M usually becomes churn in month M+1 or M+2 because of the notice period. Cancellations and churn should never be compared month-for-month as if they were the same event.

## 4. Churn rate (monthly)

| Part | Rule | Status |
|---|---|---|
| Eligible members (denominator) | Members active on the **last day of month M−1** (i.e. at the start of M). Members whose first membership starts during M are excluded. | Approved |
| Churned members (numerator) | Members in the denominator whose last active membership **ends during M** (end reason `voluntary` or `payment_failure`) **and** who start no new membership within **30 days** after that end date | Approved |
| Formula | churned ÷ eligible | Approved |
| Split | Voluntary (`voluntary`) vs involuntary (`payment_failure`), from the end reason of the ending membership | Approved |
| Unit | Members, not memberships. Plan changes are never churn. | Approved |

- **Grain:** home club × month.
- **Aggregation:** counts (churned, eligible) are additive across clubs. **Rates are never averaged or added.** Chain-level and multi-month rates are recalculated from the summed counts.
- **Provisional:** a month is provisional when its last day + 30 days is after the data end. With data ending 2025-12-31, **December 2025** is provisional. *(Approved)*
- **Edge cases:**
  - A member who churns and rejoins after more than 30 days counts once as churned and later once as a reactivation.
  - Payment failure ends a membership retroactively (at the end of the last paid period). Churn is assigned to the month of that **end date**, not the month the third payment attempt failed. *(Approved)*
- **Business metric versus the G3 validator** *(Approved for planning 2026-11-11)*: the business metric follows this definition. The G3 validator (`scripts/validate_dataset.py`) follows only plan changes, so it differs in the case where a member eligible in M leaves, rejoins within 30 days, and that rejoin also ends in M with no further rejoin (for example an annual cooling-off cancellation): this definition counts it as churn in M, the validator never does. The validator's count (17,586) is the reference of the G3 algorithm and is used **only for reconciliation**, identified as such, and compared as member × month sets, not only as totals.

## 5. Trailing-12-month churn rate

- **Definition:** Σ churned members over the 12 months ending in month M ÷ the average of the 12 monthly eligible-member counts. *(Approved)*
- Shown only when 12 complete months exist, so from December 2023.
- **Grain:** home club × month (rolling window).
- **Limitation:** includes December 2025 as provisional when that month is in the window.

## 5a. Churn rate by driver (tenure, plan, recent attendance)

*Proposed 2026-12-19. Approved 2026-12-27 with calendar-month tenure.*

| Part | Rule | Status |
|---|---|---|
| Population | The eligible member-months of §4: eligible and churned members are exactly those of §4, so every driver cut of a club and month adds up to the §4 counts | Approved |
| Measurement day | Every band is measured on the **last day of month M−1**, the day eligibility is measured | Approved |
| Tenure month | Calendar months from the month in which the member's continuous relationship started to month M (plan changes and gaps of 30 days or less do not restart it). A relationship that started on any day of M−1 is in tenure month 1; one that started in M−2 is in tenure month 2 | Approved |
| Tenure band | `1-3`, `4-12`, `13+` tenure months. Every eligible member-month has a band | Approved |
| Run-in members | The relationship start of a run-in member may follow an unobservable earlier membership, so the tenure month is a **lower bound**; the member is banded on it (most fall in `13+`) and flagged `is_run_in`. A sensitivity query compares the tenure-band churn rates with and without run-in members | Approved |
| Plan | The plan of the membership active on the measurement day | Approved |
| Recent attendance band | Visits (§8: duplicates removed) at any club in the 30 days ending on the measurement day: `low` = fewer than 3, `regular` = 3 or more. For M = January 2023 the window is before the first published visit, so the band is `unknown`; attendance views and figures start in February 2023 | Approved |
| Formula | churned ÷ eligible over the selected cells, from summed counts | Approved |

- **Grain:** home club × month × tenure band × plan × attendance band × run-in flag.
- **Aggregation:** as §4: counts are additive across every dimension; rates are never averaged or added.
- **Provisional:** December 2025, as §4.
- **Disclosure:** the generator builds in higher churn in tenure months 1–3, lower churn on the annual plan and higher churn with low engagement (`business_rules.md` §11). These cuts measure those effects; they are not discoveries.

## 6. Cohort retention (logo retention)

| Part | Rule | Status |
|---|---|---|
| Cohort | Calendar month of the member's **first ever** membership start | Approved |
| Cohort age *k* | Months since the cohort month; *k* = 0 is the cohort month itself | Approved |
| Retained at age *k* | The member is active on the **last day** of cohort month + *k*, **or** is in a gap of 30 days or less between two memberships on that day (previous end to next start ≤ 30 days). This keeps retention consistent with churn, which treats such gaps as continuous. | Approved |
| Retention rate | Retained members ÷ cohort size | Approved |
| Immature cells | Cells after the data end are left **blank**, not shown as 0 | Approved |

- **Grain:** cohort month × age × home club.
- **Aggregation:** add the retained and cohort-size counts, then divide. Never average rates across cohorts.
- **Edge cases:**
  - Members who churned and later rejoined count as retained again once active.
  - A gap that spans the data end (membership ended within the last 30 days, no rejoin yet) cannot be resolved; those cells are provisional.
  - The **active members** count (§1) is a point-in-time headcount and does not include members in a gap. A small difference between active members and retained members on the same day is expected.
- **Limitation:** cohorts from late 2025 have very few ages; C04 cohorts start in September 2024.

## 7. Revenue

Three views of revenue are always kept separate and never added together.

### 7.1 Recognised revenue (headline): accrual

Recognition is calculated per **invoice line**, by product type. *(Approved)*

- **`subscription` lines:** the line amount is spread across its service period (`period_start` to `period_end`) in proportion to the days falling in each calendar month. Annual lines are therefore spread over 12 months. *(Approved)*
- **`joining_fee` lines:** recognised in full in the month of the membership start. *(Approved)*
- **`pt_pack` lines (later phase):** recognised per session delivered, with unused sessions recognised at pack expiry. Exact rule to be defined in the PT design round. *(Approved in principle)*
- **Written-off invoices** (three failed payment attempts): all lines recognise **€0**. *(Approved)*
- **Refunded annual subscription lines:** any amount recognised before the refund is reversed in the **refund month** (the month of the effective refund payment date), so the line's net recognised total is €0. The membership ends on the cancellation date, so no later months are recognised. The `joining_fee` line on the same invoice is not refunded and stays recognised. *(Approved: refunds reverse in their month; netting to €0 Approved for planning 2026-11-11.)* Two cases are explicit: the reversal uses the **effective refund payment date**, which can be later than the cancellation date when the charge is collected later; recognition and refund in the **same month** net to €0. The €0 net total of the line holds over the line's **whole history**.
- **Price changes and plan changes** need no special handling: each line already carries the price actually charged.
- **Source:** `invoice`, `invoice_line`, `payment`. Planned model `fct_revenue_recognised` at grain **invoice line × service month**, fully additive.
- **Edge case:** an invoice issued in late December 2025 whose payment retries are still pending at the data end is treated as **unpaid and provisional**: it is billed but not yet recognised.

### 7.2 Billed revenue

- Sum of invoice amounts by **invoice date**. Includes invoices later written off or refunded.
- **Grain:** invoice. Additive.

### 7.3 Collected revenue (cash)

- Successful payments minus refunds, by **payment or refund date**.
- Failed attempts carry no amount.
- **Grain:** payment event. Additive.

### 7.4 Failed-payment metrics

- **First-attempt failure rate:** invoices whose first attempt failed ÷ invoices issued.
- **Recovery rate:** failed invoices later paid on a retry ÷ invoices whose first attempt failed.
- **Written-off amount:** total of written-off invoices, by the month of the final failed attempt.
- All three can be split by **payment method** (`direct_debit`, `card`, `mb_way`), taken from the first attempt of each invoice. *(Approved)*
- **Recovery rate at the data end** *(Proposed 2026-12-19; Approved 2026-12-27)*: an invoice whose first attempt failed and whose retries are still pending on 2025-12-31 is **provisional**. It leaves the denominator and cannot be in the numerator: recovery rate = recovered ÷ (first-attempt failures − provisional failures). Retries fall on day +3 and day +7, so provisional invoices are dated 2025-12-25 to 2025-12-31. December 2025 otherwise stays in the rate, and its monthly value is labelled provisional. Reference for invoices dated 2023–2025: 4,718 recovered of 8,673 first-attempt failures = 54.4% before the rule; 4,718 ÷ (8,673 − 47) = 54.7% with it. The difference is exactly the 47 provisional invoices. The warehouse stage counts (Task 10: 4,925 of 8,880) cover every invoice in the data, including 207 dated 2022, all of them recovered; no dashboard figure uses them.

### 7.5 MRR (monthly recurring revenue)

- **Definition:** the sum of the monthly-equivalent price of every membership active on the **last day** of the month. Monthly plans use their current monthly price; annual uses its annual price ÷ 12. Joining fees are excluded. *(Approved)*
- The price is the one the member is actually paying (after the price-increase notice), not the list price.
- **Aggregation:** add across clubs and plans within one month. **Do not add across months.**
- **Note:** MRR is a forward-looking snapshot and will not equal recognised revenue for the month.

### Double-counting rules

- Revenue is always summed from **one** revenue fact (recognised, billed or collected) and never joined to visits or member-month rows before aggregation.
- Membership counts and revenue are combined only after **both** are aggregated to the same grain (e.g. club × month).

## 8. Attendance

- **Visits:** the number of distinct check-ins after removing duplicate scans (same member and club, within 2 minutes of the previous check-in; keep the first). *(Approved)*
- **Visits per active member per week:** visits ÷ (active member-days ÷ 7) for the period. Duplicate scans are not visits; days on which the club is closed or the member's access is blocked stay in the denominator. *(Approved)*
- **Grain:** visited club × day (and hour for profiles). Additive counts.
- **Club-level attribution** *(Approved for planning 2026-11-11)*: at club level, numerator (visits) and denominator (active member-days) are both attributed to the member's **home club**. Display name: "Visits per member per week — home club" (dashboard, pt-PT: "Visitas por sócio por semana — clube de origem"). Visits by the club actually visited are kept separately for operational analysis. The chain totals of both attributions must reconcile.
- **Limitation:** visits are **recorded check-ins**, not people present. Use occupancy for "how full".

## 9. Occupancy and utilisation

| Part | Rule | Status |
|---|---|---|
| Visit duration | Check-out − check-in. Missing check-out: impute the **median duration of complete visits at the same club**, and flag the visit. | Approved |
| Occupancy (club-hour) | Σ seconds that visits overlap the hour slot [h:00, h+1:00) ÷ 3600 = average number of people present during that hour. Counted in whole seconds. An imputed check-out uses the club's median duration over the whole period (PERCENTILE_CONT 0.5, floored to seconds) and is capped at closing time | Approved |
| Capacity-hours | Max safe occupancy × open hours in the slot (open slots only) | Approved |
| Utilisation | Σ occupancy-hours ÷ Σ capacity-hours over the selected slots | Approved |

- **Grain:** club × hour slot during opening hours. Planned model `fct_club_hour_occupancy`.
- **Aggregation:** occupancy-hours and capacity-hours are additive. **Utilisation is never averaged**; it is recalculated from the summed parts.
- **Peak utilisation** *(Proposed 2026-12-19; Approved 2026-12-27)*: for a period (the dashboard uses calendar year 2025), group the open slots into weekday × hour cells. Each cell's utilisation = Σ occupancy-hours ÷ Σ capacity-hours over its slots in the period; for the chain, a cell sums the clubs first. Peak utilisation is the **90th percentile of the cell utilisations, nearest-rank method**: sort the N cells by utilisation in ascending order and take the cell at rank ⌈0.9 × N⌉. Nearest rank always picks a real cell, so the figure is always shown with that cell (weekday and hour), its occupancy and capacity seconds, and N. It replaces a single-cell maximum, which is sensitive to outliers and to small-capacity cells (notably C04).
- **Edge cases:** closed days (25 Dec, 1 Jan, 1 May) have no slots. C04 has no slots before 2024-09-01.
- **Limitations:**
  - Occupancy is **estimated** from check-in and check-out times. Imputed durations make it less precise for flagged visits.
  - Hourly averages hide peaks within the hour, so the real busiest moment is higher than the hourly figure.
  - Capacity is the maximum **safe** occupancy, not the physical maximum.

---

## Open questions

| ID | Question | Status |
|---|---|---|
| OQ1 | Retention for members in a ≤ 30-day gap (§6) | Resolved 2026-10-15: counted as retained |
| — | Every item still marked *Proposed* above | Approve or change before the SQL task that implements it |
