# FitFlow warehouse (BigQuery and dbt)

> **Synthetic data.** FitFlow is a fictional gym chain. Every table, figure and label in this warehouse describes generated data, not real members or payments.

dbt Core models on BigQuery that turn the nine generated Parquet tables into tested facts, dimensions and marts for churn, retention, revenue and utilisation. Metric rules: `docs/metric_definitions.md`.

## Run sequence

```text
gcloud auth application-default login
python scripts/load_bigquery.py --project <project>     # from the repository root
cd warehouse
dbt deps
dbt seed
dbt build
dbt docs generate
```

The five datasets must exist before the load, the project ID comes from `FITFLOW_GCP_PROJECT` (never committed) and the profile is `profiles.example.yml` copied outside the repository. [docs/operations.md](docs/operations.md) has the dataset commands, what the load verifies, costs and caveats. If the datasets are ever deleted, the same sequence rebuilds everything in minutes.

Last full run (2026-12-27, `dbt build`): 598 of 598 PASS, 0 WARN, 0 ERROR, 0 SKIP. The project holds 39 models (19 tables, 20 views), 5 seeds, 493 data tests (16 singular), 61 unit tests and 12 analyses; `dbt docs generate` was last run in the warehouse stage, before the churn-driver models. `target/` is not tracked.

## Layer map

| Layer | Folder | Models | Materialisation |
|---|---|---|---|
| Sources | `models/staging/_sources.yml` | the nine raw tables in `fitflow_raw` | not models; source tests on keys, relationships and accepted values |
| Seeds | `seeds/` | 4 calendar seeds (public holidays, closed days, opening hours, off-peak window) and the `g3_expected` values of the G3 report | tables in `fitflow_staging` |
| Staging | `models/staging/` | 9 `stg_*` models, one per raw table: explicit casts, no business rules | views |
| Intermediate | `models/intermediate/` | 12 models in 5 groups: calendar and hour slots, visit deduplication and durations, membership relationships and effective price, invoice outcomes and revenue recognition schedule, club-month membership aggregate and churn drivers per member and month (`int_member_month__drivers`) | views, except the four reused heavy ones (`int_club__calendar`, `int_club__hour_slots`, `int_visits__deduplicated`, `int_visits__durations`), which are tables |
| Marts | `models/marts/` | 15 models: 4 dimensions (`dim_date`, `dim_club`, `dim_plan`, `dim_member`); facts `fct_visits`, `fct_club_hour_occupancy`, `fct_member_month`, `fct_invoices`, `fct_payments`, `fct_revenue_recognised`, `fct_mrr`; marts `mart_club_month_kpis`, `mart_cohort_retention`, `mart_club_hour_utilisation`, `mart_churn_drivers` | tables, contracts enforced |
| Reconciliation | `models/reconciliation/` | `recon_g3`, `recon_churn_sets`, `recon_finance` | views |

Schemas: `fitflow_staging` (staging and seeds), `fitflow_intermediate`, `fitflow_marts`, `fitflow_reconciliation`. Every model description states its grain, the `docs/metric_definitions.md` section it implements (or the governing document when none applies), why it is a view or a table, and its limitations; `dbt docs generate` publishes them.

## Tests

- **Generic tests** on every key, relationship, accepted-value set and not-null column (sources, staging and models), with `dbt_utils.unique_combination_of_columns` for composite grains.
- **Unit tests** (61): rule fixtures for churn, churn drivers (tenure, plan, recent attendance), retention, gaps, deduplication, imputation, recognition, MRR and the trailing-12-month window. The membership ones are in `models/marts/membership/_membership.yml`.
- **Singular tests** (16, in `tests/`): `assert_churn_sets_differ_only_by_the_documented_case`, `assert_g3_reconciles`, `assert_finance_reconciles`, `assert_recognised_revenue_conserves_each_line`, `assert_occupancy_conserves_visit_seconds`, `assert_no_slot_at_or_above_capacity`, `assert_slot_count_matches_opening_hours`, `assert_every_club_has_complete_visits`, `assert_mrr_has_exactly_one_covering_line`, `assert_frequency_attributions_agree_at_chain_level`, `assert_no_rate_columns_in_aggregates`, `assert_no_visit_outside_an_active_membership`, `assert_collected_invoices_collect_exactly_billed`, `assert_provisional_invoices_only_at_the_data_end`, `assert_driver_rows_match_eligible_member_months` and `assert_churn_drivers_reconcile_with_club_month_kpis`.
- **Reconciliation** (`models/reconciliation/`): `recon_g3` compares 36 warehouse values with the published G3 report (36 of 36 pass); `recon_churn_sets` lists the 4 member-months where the business churn and the G3 algorithm differ, all the documented case; `recon_finance` checks the finance identities (difference 0; recognised revenue over all history is 27,891,468.90 EUR). See [docs/g3_alignment.md](docs/g3_alignment.md).
- **Python tests** (`tests/warehouse`, run by the cloud-free CI): the calendar seed generator, the load script, the Tableau export and the check that the committed workbook holds no local path. CI also runs `dbt deps`, `dbt parse --target ci` and `sqlfluff lint` on `warehouse/models`, `warehouse/tests` and `warehouse/analyses`.

## Analyses

SQL in `analyses/`, compiled with `dbt compile` and run by hand:

- `churn_by_club_and_type.sql`: members who left each club in 2025, voluntary versus payment failure, from `mart_club_month_kpis`.
- `cohort_retention_curve.sql`: retention by cohort age from `mart_cohort_retention`, without the pre-2023 bucket and provisional cells.
- `busiest_hours_by_club.sql`: utilisation by club, weekday and hour from `mart_club_hour_utilisation`.
- `summary_tiles_2025.sql` and `peak_utilisation_2025.sql`: the figures of the Summary page.
- `churn_drivers_2025.sql`: churn by tenure, plan and recent attendance, from `mart_churn_drivers`.
- `churn_by_tenure_month_and_billing.sql`: when members ask to leave and when they leave, monthly against annual plans.
- `churn_by_tenure_run_in_sensitivity.sql`: churn by tenure with and without the members who joined before 2023.
- `payment_failures_2025.sql` and `recovery_rate_reconciliation.sql`: what failed payments cost and what the retries recover.
- `utilisation_by_hour_2025.sql`: full and empty hours, weekdays against weekends.
- `report_scenarios.sql`: the scenarios of the executive report, with each assumption as a parameter.

## Export for Tableau

`python scripts/export_tableau.py`, run from the repository root after a build, writes the four aggregate marts and `dim_club` to `exports/tableau` as checked CSV files. See [docs/operations.md](docs/operations.md) section 8. The dbt exposure `fitflow_operations_dashboard` (`models/exposures.yml`) ties the [published dashboard](https://public.tableau.com/app/profile/rui.caleiras/viz/FitFlow/Summary) to these five models.

Regenerate the calendar seeds from `config/generator.yaml` with `PYTHONPATH=src python scripts/build_calendar_seeds.py` (add `--check` to fail when a seed is stale).

## Operational limitations

- **Billed mode.** The warehouse runs in a dedicated Google Cloud project with billing enabled, so tables do not expire. The cost is expected to be near zero (far below the free tier): all query jobs by this user between 09:55 and 10:21 UTC on 2026-12-17 (the seeds, the full `dbt build` and the `fct_visits` rebuild, possibly with other queries from the same user), excluding the four clustering check jobs, billed about 9.06 GB in total, roughly 0.8% of the free 1 TiB of queries per month (see [docs/operations.md](docs/operations.md)). No longer-term average is measured. `maximum_bytes_billed` is 10 GB per query. A budget alert is recommended and is not confirmed as created.
- **No date partitioning.** The data volume is small. `fct_visits` is clustered by `visited_club_id` and `member_id` because a measured query read fewer bytes (16.0 MB against 43.8 MB processed for one club's visits per month); `fct_club_hour_occupancy` is too small to measure (about 3 MB, below the 10 MB per-table billing minimum). Both byte counts are in the `fct_visits` description.
- **True occupancy is not computable.** True check-outs are never published; only the reference occupancy exists, an estimate in which about 2% of visits have an imputed check-out.
- **Pre-2023 cohort bucket.** Members who joined before 2023 are survivors only; their retention curve is biased upwards. They stay in `mart_cohort_retention`, flagged by `is_pre_2023_bucket`; filter `is_pre_2023_bucket = false` for the retention curve (`analyses/cohort_retention_curve.sql` and the Tableau data source do it).
- **December 2025 churn is provisional.** The month is within 30 days of the data end, so rejoin gaps are unresolved.
- **Recognised revenue after 2025.** Annual lines keep service months in 2026 in `fct_revenue_recognised`; the club-month mart stops at 2025-12.
- **G3 churn flag.** `is_churned_g3_algorithm` is for reconciliation only and never feeds a business mart.
- **CI is cloud-free.** It parses and lints the project and runs the Python tests; BigQuery builds run locally only.
- **No incremental models or snapshots.** The data is static and regenerated deterministically.

## Related documents

- [docs/operations.md](docs/operations.md): environment, load, costs and caveats.
- [docs/g3_alignment.md](docs/g3_alignment.md): choices copied from the G3 algorithm, the churn difference and the reconciliation table.
- [../docs/metric_definitions.md](../docs/metric_definitions.md): the metric rules every model implements.
- [../README.md](../README.md): project overview and the demo path (which club loses the most members, and why).
