# Tableau workbook specification

How to build `tableau/fitflow.twb`, page by page, and how each page is checked. Synthetic data: FitFlow is a fictional gym chain.

Metric rules: `docs/metric_definitions.md`.

Build the pages in the order of section 4. A page is finished when its checks in section 6 are all yes; only then start the next one.

## 1. Data sources

Four data sources, one per mart. Run `python scripts/export_tableau.py` first (`warehouse/docs/operations.md` section 8) and connect to `exports/tableau/`.

| Data source name | CSV | Join `dim_club.csv` on | Data-source filter |
|---|---|---|---|
| Club month | `mart_club_month_kpis.csv` | `club_id` = `club_id` | none |
| Cohort retention | `mart_cohort_retention.csv` | `home_club_id` = `club_id` | `is_pre_2023_bucket` = False |
| Hour utilisation | `mart_club_hour_utilisation.csv` | `club_id` = `club_id` | none |
| Churn drivers | `mart_churn_drivers.csv` | `club_id` = `club_id` | none |

For each one:

1. **Connect → Text file**, and choose the CSV.
2. Open the menu of the file on the canvas, choose **Text File Properties**, and set field separator **Comma**, text qualifier **"**, character set **UTF-8** and locale **English (United States)**. On a Portuguese Windows the default locale reads the decimal point wrongly.
3. Double-click the table to open its physical layer, drag `dim_club.csv` in, and make an **inner join** on the columns above. `dim_club` has one row per club, so the join cannot multiply rows. Never join or relate two marts.
4. Set the field types:

| Type | Fields |
|---|---|
| String | `club_id`, `home_club_id`, `club_name`, `club_format`, `plan_id`, `attendance_band`, `tenure_band`, `cohort_label` |
| Date | `month_start`, `cohort_month`, `slot_date`, `open_date` |
| Date & Time | `slot_start` |
| Boolean | `is_churn_provisional`, `is_provisional`, `is_pre_2023_bucket`, `is_run_in` |
| Number (whole), as discrete dimension | `iso_weekday`, `slot_hour`, `cohort_age` |
| Number (decimal) | `eligible_avg_t12m`, `mrr_amount`, `recognised_revenue`, `billed_revenue`, `collected_revenue`, `written_off_amount` |
| Number (whole), as measure | every other count and every `_seconds` column |

   Check `tenure_band` and `cohort_label` by eye: Tableau can read `1-3`, `4-12` or `2023-01` as dates.
5. In Cohort retention, add the data-source filter, then hide `is_pre_2023_bucket`.
6. Row counts after the join must equal `manifest.csv`: 124, 2,242 (before the filter), 57,582 and 4,739.

## 2. Parameters

The club and period controls are parameters, because one parameter drives every data source on a page and keeps its value between pages.

| Parameter | Type | Values | Default |
|---|---|---|---|
| `p Club` | String list | `All clubs`, then the four values of `club_name` | `All clubs` |
| `p From` | Date list | the values of `month_start` in Club month, format `mmm yyyy` | 2023-01-01 |
| `p To` | Date list | as `p From` | 2025-12-01 |

Show `p Club` on every page. Show `p From` and `p To` on every page except Summary.

## 3. Calculated fields

Copy the formulas as they are. Every rate is a ratio of sums: never use AVG, never sum or average a rate, never wrap a rate in `ZN`.

### 3.1 In every data source

| Field | Formula |
|---|---|
| `Club selected` | `[p Club] = 'All clubs' OR [club_name] = [p Club]` |
| `Month in period` (not in Cohort retention) | `[month_start] >= MIN([p From], [p To]) AND [month_start] <= MAX([p From], [p To])` |
| `Cohort in period` (Cohort retention only) | `[cohort_month] >= MIN([p From], [p To]) AND [cohort_month] <= MAX([p From], [p To])` |

`Club selected` = True is a filter on **every** worksheet. The period field = True is a filter on every worksheet except those of Summary. `MIN` and `MAX` put the two dates in order, so a `p From` later than `p To` shows the months between them instead of empty charts.

### 3.2 Club month

| Field | Formula |
|---|---|
| `Active members` | `IF MIN([month_start]) = MAX([month_start]) THEN SUM([active_members_month_end]) END` |
| `MRR` | `IF MIN([month_start]) = MAX([month_start]) THEN SUM([mrr_amount]) END` |
| `Churn rate` | `SUM([churned_members]) / SUM([eligible_members])` |
| `Churn rate, final months` | `IF MAX([month_start]) < #2025-12-01# THEN [Churn rate] END` |
| `Churn rate, provisional segment` | `IF MIN([month_start]) >= #2025-11-01# THEN [Churn rate] END` |
| `T12M churn rate` | `IF MIN([month_start]) = MAX([month_start]) THEN SUM([churned_t12m]) / SUM([eligible_avg_t12m]) END` |
| `T12M churn rate, final months` | `IF MAX([month_start]) < #2025-12-01# THEN [T12M churn rate] END` |
| `T12M churn rate, provisional segment` | `IF MIN([month_start]) >= #2025-11-01# THEN [T12M churn rate] END` |
| `First-attempt failure rate` | `SUM([first_attempt_failures]) / SUM([invoices_issued])` |
| `Recovery rate` | `SUM([recovered_invoices]) / (SUM([first_attempt_failures]) - SUM([provisional_failed_invoices]))` |
| `Recovery rate, final months` | `IF MAX([month_start]) < #2025-12-01# THEN [Recovery rate] END` |
| `Recovery rate, provisional segment` | `IF MIN([month_start]) >= #2025-11-01# THEN [Recovery rate] END` |
| `Visits per member per week — home club` | `SUM([home_club_visits]) / (SUM([home_club_active_member_days]) / 7)` |

- `Active members` and `MRR` are stocks: clubs add up within one month, months never add up. The formula returns blank when a mark covers more than one month.
- `T12M churn rate` is null when its denominator is 0 (C04 in September 2024) and before December 2023. Leave the gaps: do not show them as 0.
- `Visits per member per week — home club` is defined for completeness; no page needs it.

**December 2025 as a dashed segment.** Put the `final months` field and the `provisional segment` field on Rows, make a **dual axis**, choose **Synchronize Axis** and hide the second header. On the marks card of the provisional field, open **Path** and choose the dashed line. That line covers November to December. Add the label `Dec 2025: provisional`.

### 3.3 Churn drivers

| Field | Formula |
|---|---|
| `Driver churn rate` | `SUM([churned_members]) / SUM([eligible_members])` |
| `Attendance known` | `[month_start] >= #2023-02-01# AND [attendance_band] <> 'unknown'` |

`Attendance known` = True is a filter on every worksheet that uses `attendance_band`, and on no other worksheet.

Calculated field `Plan` (a `CASE` on `plan_id`): P01 `Monthly Standard`, P02 `Monthly Off-peak`, P03 `Annual Prepaid`, P04 `Premium (monthly)`. Calculated field `Recent attendance` (a `CASE` on `attendance_band`): `low` = `Low (under 3 visits in 30 days)`, `regular` = `Regular (3 or more)`. They replace aliases, which Tableau Public 2026.3 did not show in the generated file. Sort `tenure_band` by hand: 1-3, 4-12, 13+.

### 3.4 Cohort retention

| Field | Formula |
|---|---|
| `Retention rate` | `SUM([retained_members]) / SUM([cohort_size])` |
| `Provisional mark` | `IF MAX(DATEADD('month', [cohort_age], [cohort_month])) = #2025-12-01# THEN '*' ELSE '' END` |

Cells after the data end have no row in the CSV, so they stay blank by themselves. Do not turn on "Show missing values" and do not fill them with 0.

### 3.5 Hour utilisation

| Field | Formula |
|---|---|
| `Utilisation` | `SUM([overlap_seconds]) / SUM([capacity_seconds])` |
| `Slot in 2025` | `YEAR([month_start]) = 2025` |
| `Cell rank` | `RANK_UNIQUE([Utilisation], 'asc')` |
| `Cell count` | `SIZE()` |
| `Is P90 cell` | `[Cell rank] = INT((9 * [Cell count] + 9) / 10)` |

`Weekday` below means the field `iso_weekday` with the aliases `Mon` to `Sun` for 1 to 7. It is not a calculated field, and it sorts Monday first. `INT((9 * N + 9) / 10)` is the nearest rank ⌈0.9 × N⌉ of `metric_definitions.md` §9.

## 4. Pages

Every page is a dashboard of fixed size, 1200 × 900, with:

- the page title, written as the question it answers;
- navigation buttons to the five pages;
- the parameter controls of section 2;
- a yellow **Decision** banner (not on Summary, which has the cards), with the figure behind it (section 5.6);
- the footer: `Synthetic data. Effects are built in by the data generator. Metric definitions: https://github.com/RCaleiras/p3-fitflow/blob/main/docs/metric_definitions.md`.

The pages use a dark grey background (`#2b2b2f`) with white titles (`#ffffff`) and light grey secondary text (`#c6c6ce`), matching the animated summary. Decision boxes stay cream (`#fff3cd`) with dark text. On both heatmaps, a lighter blue means a higher value.

Use one colour per club, the same on every page. Do not use red against green to carry meaning. Do not rely on colour alone for December 2025: it also has the label.

**Tooltips.** Every worksheet has its own tooltip, in English, with a readable label for each value and no field name such as `tenure_band`. Months read `Jul 2024`. The dashed segments add `December 2025 is provisional`.

**Month axes.** The labels show the month and the year (`mmm yyyy`), every 6 months from January 2023; every 12 months in `Unclassified starts`, which is narrow.

### 4.1 Summary: how is the chain doing, and what should we do?

All tiles are fixed to calendar year 2025 and react only to `p Club`.

| Worksheet | Data source | Fields | Fixed filter | Label |
|---|---|---|---|---|
| `Tile active members` | Club month | `Active members` | `month_start` = #2025-12-01# | `Active members, 31 Dec 2025` |
| `Tile churn` | Club month | `Churn rate` | `month_start` from #2025-01-01# to #2025-12-01# | `Average monthly churn, 2025 (December provisional)` |
| `Tile revenue` | Club month | `SUM([recognised_revenue])` | as above | `Recognised revenue, 2025` |
| `Tile peak` | Hour utilisation | `Utilisation`, with the cell | `Slot in 2025` = True | `Peak utilisation`, subtitle `2025. 90th percentile, not the single fullest hour` |

**`Tile peak`, step by step**

1. Put `iso_weekday` and `slot_hour` on Detail, both discrete. Add the two filters (`Club selected`, `Slot in 2025`).
2. Put `Is P90 cell` on Detail. Open **Edit Table Calculation**: for each nested calculation (`Cell rank` and `Cell count`) choose **Specific Dimensions** and tick both `iso_weekday` and `slot_hour`.
3. Move `Is P90 cell` to Filters and keep True. One mark is left.
4. Put `Utilisation`, `Weekday`, `slot_hour` and `Cell count` on Text: `57% · Wed 20:00 (90th percentile of 109 weekday-hour cells)`. Put `SUM([overlap_seconds])` and `SUM([capacity_seconds])` on Tooltip.

Check that `Cell count` is 109 for the chain.

Below the tiles are four decision cards, one per page. Each has the decision and its figure (section 5.6); the navigation buttons lead to the pages.

### 4.2 Churn: who is leaving, and who do we act on first?

| Worksheet | Data source | View |
|---|---|---|
| `Churn by club` | Club month | Line: `month_start` (exact month, continuous) × `Churn rate`, colour `club_name`, December dashed |
| `Churn T12M` | Club month | Line: the same with `T12M churn rate` |
| `Churn reasons` | Club month | Stacked bars by month: `SUM([churned_voluntary])` and `SUM([churned_payment_failure])`, December labelled provisional |
| `Starts` | Club month | Bars by month: `SUM([new_members])` and `SUM([reactivations])`. `SUM([unclassified_starts])` in a separate row, titled `Unclassified starts (2023 only)` |
| `Churn by tenure` | Churn drivers | Bars: `tenure_band` × `Driver churn rate`, with the note below |
| `Churn by plan` | Churn drivers | Bars: `plan_id` × `Driver churn rate` |
| `Churn by attendance` | Churn drivers | Bars: `attendance_band` × `Driver churn rate`, filter `Attendance known` |

Put `SUM([eligible_members])` in the tooltip of the three driver views.

Note beside `Churn by tenure`: `Tenure is a lower bound for members who joined before 2023. Without them the bands read 5.4%, 4.9% and 3.9% instead of 5.5%, 4.8% and 3.6% (February 2023 to November 2025, all clubs): same order.` To check it, set `p From` to February 2023 and `p To` to November 2025.

**What the tenure bands hide.** They mix monthly and annual plans, and a cancellation on a monthly plan takes effect one or two months after the request. Section 5.3 has the figures by tenure month. They can go in the decision text; the exported data has bands only, so they cannot be a chart.

### 4.3 Retention: what happens in the first months?

| Worksheet | Data source | View |
|---|---|---|
| `Retention curve` | Cohort retention | Line: `cohort_age` 0 to 24 × `Retention rate`, all cohorts pooled, filter `is_provisional` = False |
| `Retention heatmap` | Cohort retention | Highlight table: `cohort_label` on Rows, `cohort_age` on Columns, `Retention rate` on Colour and Label, `Provisional mark` after the value. Note: `* December 2025: provisional` |

- The curve leaves out the December 2025 cells, like `cohort_retention_curve`; the heatmap shows them with `*`.
- On this page the period selects cohorts by joining month.
- The curve stops at age 24 because later ages rest on few cohorts. The heatmap shows every age.
- Each point of the curve pools only the cohorts old enough to have that age, so the mix of cohorts changes along the curve. Say so in the caption.

### 4.4 Revenue: what do failed payments cost?

| Worksheet | Data source | View |
|---|---|---|
| `Revenue by month` | Club month | Three lines: `SUM([recognised_revenue])`, `SUM([billed_revenue])`, `SUM([collected_revenue])` |
| `MRR by month` | Club month | Line: `month_start` × `MRR` |
| `Failure rate` | Club month | Line: `month_start` × `First-attempt failure rate` |
| `Recovery rate` | Club month | Line: `month_start` × `Recovery rate`, December dashed |
| `Written off` | Club month | Bars: `month_start` × `SUM([written_off_amount])`, by the month of the final failed attempt |

Note beside `Recovery rate`: `Recovered ÷ first-attempt failures, without the 47 invoices of 25–31 December 2025 whose retries were still pending at the data end.`

### 4.5 Utilisation: which hours are full, and which are empty?

| Worksheet | Data source | View |
|---|---|---|
| `Utilisation heatmap` | Hour utilisation | Highlight table: `slot_hour` on Rows, `club_name` then `Weekday` on Columns, `Utilisation` on Colour. Closed hours stay blank |
| `Utilisation by month` | Hour utilisation | Line: `month_start` × `Utilisation`, colour `club_name` |

Use one sequential colour scale from 0% to 100% for the four clubs. Caption: `Average share of the maximum safe occupancy, estimated from check-ins and check-outs. Peaks within an hour are higher.`

## 5. Reference values

The workbook must show these values. Rates are compared at two decimals; money and counts exactly.

### 5.1 Summary tiles, 2025

Queries: `summary_tiles_2025` and `peak_utilisation_2025`.

| `p Club` | Active members | Churn rate | Recognised revenue (€) | Peak utilisation | Cell | N |
|---|---|---|---|---|---|---|
| All clubs | 13,535 | 4.38% | 9,482,134.08 | 57.45% | Wed 20:00 | 109 |
| C01 Lisboa Baixa | 4,546 | 4.36% | 3,180,001.58 | 57.58% | Thu 20:00 | 109 |
| C02 Porto Boavista | 3,701 | 4.05% | 2,600,168.21 | 59.30% | Tue 08:00 | 109 |
| C03 Lisboa Parque das Nações | 3,216 | 4.50% | 2,283,815.07 | 59.21% | Tue 20:00 | 109 |
| C04 Margem Sul | 2,072 | 4.89% | 1,418,149.22 | 54.47% | Thu 08:00 | 104 |

### 5.2 Decision figures by page

| Page | Query | Setting | Values |
|---|---|---|---|
| Churn | `churn_drivers_2025` | Jan–Dec 2025, all clubs | Tenure 1-3 5.80%, 4-12 4.93%, 13+ 3.65%. Plan P01 6.17%, P02 6.07%, P03 1.55%, P04 5.85%. Attendance low 5.00%, regular 4.22% |
| Churn | `churn_by_tenure_run_in_sensitivity` | Feb 2023–Nov 2025, all clubs | With run-in members 5.49%, 4.85%, 3.57%. Without 5.43%, 4.86%, 3.90% |
| Churn | `churn_by_club_and_type` † | Jan–Dec 2025 | Payment failure share of churn: C01 19.9%, C02 21.2%, C03 19.3%, C04 19.9% |
| Retention | `cohort_retention_curve` † | all cohorts, all clubs, without provisional cells | Age 1 98.25%, 3 83.88%, 6 72.21%, 12 54.92%, 24 35.53% |
| Churn, Retention | `churn_by_tenure_month_and_billing` | text only | Section 5.3 |
| Revenue | `recovery_rate_reconciliation` | Jan 2023–Dec 2025, all clubs | 4,718 recovered ÷ (8,673 − 47) = 54.70% |
| Utilisation | `peak_utilisation_2025` | 2025 | Section 5.1 |
| Utilisation | `busiest_hours_by_club` † | Jan 2023–Dec 2025 | Busiest cell: C01 Sat 19:00 66.24%, C02 Sun 19:00 64.66%, C03 Sun 19:00 65.58%, C04 Sat 19:00 52.31% |

† A query from the warehouse stage, run again on 2026-12-27: its results equal the values above.

### 5.3 When members decide and when they leave

Query: `churn_by_tenure_month_and_billing`. January 2023 to November 2025, without run-in members.

| Monthly plans, tenure month | 1 | 2 | 3 | 4 | 5 | 6 |
|---|---|---|---|---|---|---|
| Requested a cancellation | 7.78% | 7.49% | 5.32% | 3.86% | 3.92% | 3.85% |
| Left voluntarily | 0.41% | 8.29% | 8.44% | 8.03% | 4.16% | 3.91% |
| Left for payment failure | 1.34% | 1.23% | 1.28% | 1.28% | 1.62% | 1.64% |

Annual plan: 0.59% leave voluntarily in tenure month 1 (cooling-off), almost nobody until month 11, and 18.19% in month 12, at the renewal. Annual members who will not renew give notice in tenure months 9 to 12.

Tenure month 1 is the calendar month after joining. Requests made in the joining month itself are not in the table.

### 5.4 Control values for the other views

These were computed from the exported CSV files, not by a committed query. Use them to check the views. **Do not quote them on a decision card or in the report**: a figure used there needs a query in `warehouse/analyses/` first.

| View | Setting | Value |
|---|---|---|
| `T12M churn rate` | December 2025 | All 52.58%, C01 52.29%, C02 48.60%, C03 53.98%, C04 58.67% |
| `Churn rate` | December 2025, all clubs | 3.54% (provisional) |
| `MRR` | December 2025 | All 796,616.14, C01 266,029.93, C02 217,208.47, C03 190,006.08, C04 123,371.66 |
| Billed, collected revenue | 2025, all clubs | 9,914,908.10 and 9,771,288.10 |
| `First-attempt failure rate` | 2025, all clubs | 3,206 ÷ 106,169 = 3.02% |
| `Recovery rate` | 2025, all clubs | 1,715 ÷ (3,206 − 47) = 54.29% |
| Written-off amount | 2025, all clubs | 114,808.40 |
| Unclassified starts | 2023, all clubs | 50; 0 in 2024 and 2025 |
| `Utilisation` | 2025 | All 37.01%, C01 36.57%, C02 37.77%, C03 37.86%, C04 35.51% |

### 5.5 Limits of the decision texts

- Every effect was built into the data (`docs/business_rules.md` §11). Write "the data shows" or "we measure", never "we discovered".
- 2025 churn includes the temporary rise after the price increase of 1 January 2025, also built in.
- C04 opened in September 2024, so more of its members are new, and new members leave more. Its higher churn is not proof of a worse club; no query separates the two.
- The bands describe groups. They do not prove that low attendance or tenure causes the exit.

### 5.6 Decision texts

The Summary card and the banner of the page carry the same text. The figures are for all clubs and do not react to the filters.

| Page | Decision | Figures | Query |
|---|---|---|---|
| Churn | Put keeping members before payment recovery, and start with monthly plans, in every club. | 2025: 5,581 of 6,985 exits voluntary (79.9%) | `payment_failures_2025` |
| | | 2025: monthly plans 5.85% to 6.17% a month, annual 1.55% | `churn_drivers_2025` |
| Retention | Start onboarding in the first month, before members ask to leave. | Cancellation requests on monthly plans: 7.78%, 7.49% and 3.86% in tenure months 1, 2 and 4 | `churn_by_tenure_month_and_billing` |
| Revenue | Keep the automatic retries, and contact the member before the last one. | 2025: 54.29% recovered; €114,808.40 written off | `payment_failures_2025` |
| Utilisation | Do not add capacity yet. Move demand to the quiet hours. | 2025: weekends at 19:00 65.60%; weekdays at 17:00 19.58% | `utilisation_by_hour_2025` |

Limits: the annual plan binds members for a year, so its low churn does not prove that moving members to it would help. Utilisation is an hourly average; check the peaks within the hour before changing the timetable.

## 6. Review checklist

Every line must be yes. The page column says when it is checked.

| # | Check | Page |
|---|---|---|
| 1 | Four data sources, each joined only to `dim_club`; no mart joined, related or blended to another | Data |
| 2 | Row counts equal the manifest; `tenure_band` and `cohort_label` are strings; `mrr_amount` shows cents | Data |
| 3 | `is_pre_2023_bucket` is filtered to False in the data source and hidden | Data, Retention |
| 4 | The formulas equal section 3; no `ZN`, no `AVG` of a rate, no sum of a rate | All |
| 5 | `Active members` and `MRR` are blank when a mark covers several months, also with `All clubs` | Summary, Revenue |
| 6 | The active members tile is fixed to `month_start` = 2025-12-01; the other tiles are fixed to 2025 | Summary |
| 7 | Every tile equals section 5.1, for the chain and for each club | Summary |
| 8 | The peak tile shows its weekday, hour, seconds and N, and N is 109 (104 for C04) | Summary |
| 9 | `p From` and `p To` do not change Summary | Summary |
| 10 | T12M is blank for C04 in September 2024 and before December 2023; it is never summed across months | Churn |
| 11 | `unclassified_starts` is shown apart from new members and reactivations | Churn |
| 12 | Attendance views start in February 2023 and have no `unknown` band; other views are not cut | Churn |
| 13 | The run-in note is beside the tenure view | Churn |
| 14 | December 2025 is dashed or labelled provisional in every monthly churn and recovery view and in the heatmap; the retention curve leaves it out | Churn, Retention, Revenue |
| 15 | Cells after the data end are blank, not 0 | Retention |
| 16 | The recovery note is beside the recovery rate | Revenue |
| 17 | Closed hours are blank; the four clubs share one colour scale | Utilisation |
| 18 | The views equal sections 5.2 and 5.4 | All |
| 19 | Every figure in a decision text names a query of section 5.1, 5.2 or 5.3 | All |
| 20 | No decision text presents a built-in effect as a discovery | All |
| 21 | Navigation buttons work; the footer is on every page; the text is in English | All |
| 22 | No personal path in the `.twb`; no `.twbx` or CSV file in Git | Whole workbook |
| 23 | Every tooltip is in English and shows no field name; month axes show the year | All |
| 24 | With `p From` later than `p To`, the charts show the months between the two dates | Churn, Retention, Revenue, Utilisation |

## 7. Saving

Use Tableau Public 2026.3.3 or later: earlier versions cannot save on this computer.

1. Open `tableau/fitflow.twbx`. It holds the workbook and its data extracts, and Git ignores it.
2. Save with **File → Save** (`Arquivo → Salvar`) or **Save As** (`Salvar como`), as `.twbx`. **Do not press Ctrl+S**: in this edition it is the shortcut of **Save to Tableau Public**. Publication is a separate, authorised step.
3. The `.twb` inside the `.twbx` (a zip file) is copied to `tableau/fitflow.twb` for the commit, after `scripts/check_twb_paths.py` reports no local path. The committed `.twb` has no data and does not open alone.

State on 2026-12-29: the workbook opens in version 2026.3.3, its navigation buttons and filters work, and it is published on Tableau Public. The committed file has no local path. Tableau Public 2026.1 refused a workbook whose data sources are not extracts, so the draft uses one extract per data source, built from the CSV files. After new CSV files the extracts must be made again; refreshing them inside Tableau has not been tested.
