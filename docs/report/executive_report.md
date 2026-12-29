<!-- PDF: python-markdown to HTML, printed to A4 with headless Google Chrome. Figures: warehouse/analyses/. -->

# FitFlow: four decisions for the Operations Director

**Synthetic data.** FitFlow is a fictional gym chain. The effects below were built into the data by its generator, so this report shows a method, not market findings. Figures cover all four clubs in 2025 unless stated. A *scenario* is a projection under one assumption chosen for illustration, not a forecast.

**2025 at a glance:** 13,535 active members on 31 December, 4.4% average monthly churn, €9.48 million of recognised revenue.

## 1. Churn: put keeping members before payment recovery, starting with monthly plans

- **Evidence.** 80% of the 6,985 exits were voluntary; 20% followed a failed payment. Monthly plans lost 5.8% to 6.2% of their members a month, the annual plan 1.5%.
- **Where.** Every club. Margem Sul has the highest rate (4.9%), but it opened in September 2024 and has more new members, who leave more often. The data does not show that it is run worse.
- **Scenario.** If voluntary exits on monthly plans fell by 10%, 2025 would have had 469 fewer exits, and monthly churn of 4.1% instead of 4.4%.

## 2. Retention: start onboarding in the first month

- **Evidence.** On monthly plans, 7.8% of members ask to cancel in the first month after joining and 7.5% in the second, against 3.9% in the fourth (January 2023 to November 2025). Because of the notice period, they leave one or two months later, so the exits show up mostly in months 2 to 4.
- **Result today.** 84% of a joining group is still active after 3 months and 55% after 12 (2023 to 2025).
- **Scenario.** If onboarding prevented a quarter of the voluntary exits in months 2 to 4, about 390 of the 1,566 such exits of 2025 would have been avoided.

## 3. Revenue: keep the automatic retries, and contact the member before the last one

- **Evidence.** Retries on day 3 and day 7 recovered 54.3% of payments that failed at the first attempt. €114,808 was written off, 1.2% of recognised revenue, and 1,404 members left after a failed payment.
- **Scenario.** If the recovery rate rose by 10 points, about €25,100 less would have been written off in 2025.

## 4. Utilisation: do not add capacity yet; move demand to the quiet hours

- **Evidence.** The fullest hour, 19:00 at weekends, averaged 66% of the maximum safe occupancy. Weekdays at 17:00 averaged 20%, between two busy periods (60% at 13:00, 58% at 20:00).
- **Caution.** These are hourly averages. Peaks within an hour are higher, so check the floor before changing the timetable.
- **Scenario.** With 10% more members and the same habits, the fullest hour would average 72%.

<div class="page-break"></div>

## Context and method

FitFlow runs four clubs in Portugal: Lisboa Baixa, Porto Boavista, Lisboa Parque das Nações and Margem Sul. The analysis covers January 2023 to December 2025.

A seeded Python program generates the data, which is loaded into BigQuery and modelled and tested with dbt. Every figure in this report comes from a query in the project repository, and the dashboard reads the same tables.

## What to do first

| Order | Action | Measure to follow |
|---|---|---|
| 1 | Contact every new monthly member in the first month | Cancellation requests in the first three months |
| 2 | Ask leaving members for the reason, and act on it by plan | Voluntary churn on monthly plans |
| 3 | Send a message before the day 7 payment retry | Recovery rate and amount written off |
| 4 | Promote the quiet afternoon hours | Utilisation at 17:00 and at 19:00 |

Test actions 1 and 3 on part of the members first. This data describes groups; it cannot prove that an action would work.

## Limitations

- **Built-in effects.** Higher churn in the first three months, lower churn on the annual plan and the opening of Margem Sul were set in the generator. The analysis measures these effects; it did not discover them.
- **2025 is not a typical year.** It includes the temporary rise in churn after the price increase of 1 January 2025, which was also built in.
- **December 2025 is provisional.** Members who left in the last 30 days may still return, and 47 failed invoices were still being retried. Those invoices are left out of the recovery rate.
- **Groups, not causes.** Annual members are committed for a year, so their lower churn does not mean that moving members to annual plans would lower churn by the same amount.
- **Members who joined before 2023** are left out of the retention figures and of the early cancellation figures, because only those who stayed are visible. The 1,566 exits of scenario 2 are not filtered this way and may include some of them.
- **Requests in the joining month** are not in the 7.8%, which starts with the calendar month after joining.
- **Occupancy is estimated** from check-ins and check-outs; about 2% of the check-outs are imputed.
- **The scenarios overlap.** The early exits of decision 2 are part of the exits of decision 1. Do not add them together.

## Sources

| Decision | Queries in `warehouse/analyses/` |
|---|---|
| At a glance | `summary_tiles_2025` |
| 1. Churn | `payment_failures_2025`, `churn_drivers_2025`, `summary_tiles_2025` |
| 2. Retention | `churn_by_tenure_month_and_billing`, `cohort_retention_curve` |
| 3. Revenue | `payment_failures_2025` |
| 4. Utilisation | `utilisation_by_hour_2025` |
| Scenarios | `report_scenarios` |

Metric definitions: `docs/metric_definitions.md`. Repository: https://github.com/RCaleiras/p3-fitflow. Dashboard: <https://public.tableau.com/app/profile/rui.caleiras/viz/FitFlow/Summary>.
