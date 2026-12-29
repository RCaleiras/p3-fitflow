# Warehouse operations

Synthetic data: FitFlow is a fictional gym chain. Every table, label and figure below describes generated data, not real members or payments.

## 1. Purpose

How to run the FitFlow warehouse (Parquet load into BigQuery, then dbt) and what it costs and limits.

## 2. Environment

- A dedicated Google Cloud project with billing enabled (not the BigQuery sandbox). The project ID is never committed; it is read from the environment variable `FITFLOW_GCP_PROJECT`.
- Location: `EU` for every dataset.
- Five datasets: `fitflow_raw`, `fitflow_staging`, `fitflow_intermediate`, `fitflow_marts`, `fitflow_reconciliation`.
- Authentication: user Application Default Credentials (`gcloud auth application-default login`). No service-account key files.
- dbt profile: copy `warehouse/profiles.example.yml` to `~/.dbt/profiles.yml` (outside the repository). It uses `method: oauth`, `location: EU` and `maximum_bytes_billed: 10000000000` (10 GB).

## 3. Run sequence

```text
gcloud auth application-default login
# once: create the datasets (repeat for the five names)
bq --location=EU mk --dataset <project>:fitflow_raw
bq --location=EU mk --dataset <project>:fitflow_staging
bq --location=EU mk --dataset <project>:fitflow_intermediate
bq --location=EU mk --dataset <project>:fitflow_marts
bq --location=EU mk --dataset <project>:fitflow_reconciliation
python scripts/load_bigquery.py --dry-run     # local checks only, no cloud call
python scripts/load_bigquery.py --project <project>
dbt deps
dbt seed
dbt build
dbt docs generate
```

Run dbt from `warehouse/`. The load script accepts `--project` (default: `FITFLOW_GCP_PROJECT`), `--dataset` (default `fitflow_raw`), `--location` (default `EU`), `--data`, `--report` and `--dry-run`.

## 4. What the load verifies

Before any cloud call (also what `--dry-run` runs):

- the sha256 of every `data/raw/<table>.parquet` against the "Data inventory" table of `docs/validation/g3_report.md`;
- each Parquet schema against the explicit BigQuery schema in the script (`DATE`, `NUMERIC`, `DATETIME`, `INT64`, `BOOL`, `STRING`).

During and after the load:

- each table's row count in BigQuery against the G3 count;
- a round trip on `visit.check_in_at`: BigQuery `MIN` and `MAX` equal the Parquet wall-clock values;
- `fitflow_raw._load_manifest`: one row per table (sha256, row count, git commit, generator configuration sha256, load time);
- every loaded table carries the label `synthetic=true` and a description.

The load is idempotent: each table uses `WRITE_TRUNCATE`, so a re-run replaces the tables and the manifest.

## 5. Observed first load (2026-11-15)

| Table | Rows |
|---|---|
| club | 4 |
| plan | 4 |
| plan_price | 8 |
| member | 30,546 |
| membership | 33,618 |
| invoice | 298,735 |
| invoice_line | 319,268 |
| payment | 314,090 |
| visit | 3,404,318 |

All nine counts equal the G3 counts; the manifest has 9 rows; the load took about 1 minute. The datasets were created without a default table expiration.

## 6. Limitations and costs (billed mode)

Official sources, checked on 2026-11-15:

| Topic | Finding | Source |
|---|---|---|
| Free tier | Storage: "The first 10 GiB per month is free." Queries: "The first 1 TiB of query data processed per month is free." Free usage applies during and after the free trial. | https://cloud.google.com/bigquery/pricing (read 2026-11-15) |
| On-demand price | The on-demand table shows "$6.25 / 1 tebibyte" above the free 1 TiB per month. The page's rendered text lists "Europe (eu)" among the locations of that table, but the text extraction did not show which price row belongs to which location, so the EU-specific figure is not independently confirmed. Active logical storage on the same page: $0.000031507 per GiB-hour (about $0.023 per GiB-month, by arithmetic from the hourly rate), first 10 GiB free. | https://cloud.google.com/bigquery/pricing (read 2026-11-15) |
| Sandbox (background) | Sandbox: 10 GiB storage, 1 TiB queries per month, and tables, views and partitions "automatically expire after 60 days"; no streaming, DML or Data Transfer Service. After enabling billing, the default expiration times must be updated. | https://docs.cloud.google.com/bigquery/docs/sandbox (read 2026-11-15) |
| `maximum_bytes_billed` | The bytes are estimated before execution; if the estimate exceeds the limit, "the query fails without incurring a charge". Applies to on-demand pricing. Clustered tables can fail even if the actual bytes billed would be lower, because the estimate is an upper bound. | https://docs.cloud.google.com/bigquery/docs/best-practices-costs (read 2026-11-15) |
| Default expiration | With no dataset default and no table expiration set, "the table never expires"; likewise partitions never expire. | https://docs.cloud.google.com/bigquery/docs/updating-datasets (read 2026-11-15) |

The sandbox limits are the reason billed mode was chosen: sandbox tables expire after 60 days, and the project had to stay available.

Consequences for this project:

- **Free tier versus data size.** The raw data is far below 10 GiB of storage (visit, the largest table, has 3.4 million rows), and a full `dbt build` is expected to process well under 1 TiB per month. The expected cost is about zero. Measured read-only from `INFORMATION_SCHEMA.JOBS_BY_USER`: all 642 query jobs by this user created between 09:55 and 10:21 UTC on 2026-12-17, excluding the four clustering check jobs below, processed 4,844,357,190 bytes and billed 9,061,793,792 bytes (about 9.06 GB, roughly 0.8% of the free 1 TiB per month). That window included the seeds, the full `dbt build` and the `fct_visits` rebuild, and may include other queries run by the same user in the window; the filter is user and time, not job label. On-demand billing applies a 10 MB minimum per referenced table. This is one window, not a monthly average, so keep checking the job history before relying on it.
- **Clustering check (2026-12-17).** Four read-only query jobs measured `fct_visits` before and after clustering by `visited_club_id` and `member_id`. Visits per month at one club (`t14_before_q1`, `t14_after_q1`): 43,815,629 bytes processed and 44,040,192 billed before, 16,049,475 and 16,777,216 after. The visits of one member at one club (`t14_before_q2`, `t14_after_q2`): 74,149,526 processed and 74,448,896 billed before, 44,444,700 and 45,088,768 after. The clustering is kept; the model description of `fct_visits` repeats the figures.
- **Query cap.** `maximum_bytes_billed` is 10 GB per query in the profile example. A query that would read more fails and is not billed. Raise it deliberately if a legitimate query needs more.
- **Budget alert.** A budget alert (for example EUR 5 per month) is recommended, to be created in the Cloud console. It is not confirmed as created. A budget alert notifies; it does not stop spending.
- **No table expiry by default.** Tables persist until deleted. Delete the datasets when the project is retired.
- **No date partitioning.** Justified by the small data volume (3.4 million rows in the largest table), not by partition expiry.
- **No incremental models or snapshots.** The data is static and regenerated deterministically.
- **True occupancy is not computable.** True check-outs are never published; only the reference occupancy exists.

## 7. Known operational caveats

- **Partial load.** Tables load one at a time. A failure mid-load leaves some tables new and others old, next to the previous manifest. Re-run the load; it is idempotent.
- **Manifest commit.** The manifest records `git rev-parse HEAD`. Run the load from a clean, committed tree, otherwise the recorded commit does not describe the code that ran.
- **`loaded_at` is UTC.** It is stored as a naive `DATETIME` holding UTC. Elsewhere in this project a `DATETIME` means Lisbon wall-clock time; do not compare `loaded_at` with visit timestamps.
- **Export while a CSV is open.** On Windows an open CSV can block the move into `exports/tableau/`. The export then fails and puts the previous files back. Close the file and run the export again.

## 8. Export for Tableau

Tableau Public has no BigQuery connector, so the dashboard reads CSV files. Run the export after a `dbt build`, from the repository root, in the `.venv-dbt` environment:

```text
python scripts/export_tableau.py
```

Options: `--project` (default: `FITFLOW_GCP_PROJECT`), `--dataset` (default `fitflow_marts`) and `--out` (default `exports/tableau`).

Output, one CSV per table with every column of the dbt contract, plus the manifest:

| File | Rows ordered by |
|---|---|
| `mart_club_month_kpis.csv` | club, month |
| `mart_cohort_retention.csv` | cohort, home club, age |
| `mart_club_hour_utilisation.csv` | club, slot start |
| `mart_churn_drivers.csv` | club, month, tenure band, plan, attendance band, run-in flag |
| `dim_club.csv` | club |
| `manifest.csv` | table, rows, sha256 of the CSV, export time (UTC), `git rev-parse HEAD` |

- **Checks before any file is written:** the columns of every table equal the list in the script, order included, and the rows read equal `COUNT(*)`. If one check fails, nothing is written, the previous export stays as it was and the exit code is 1.
- **Format:** UTF-8, comma separated, header row, `YYYY-MM-DD` dates, `YYYY-MM-DD HH:MM:SS` date-times, decimal point, empty field for null, `true` and `false`.
- **Same data, same files:** rows are ordered by the grain of each table, so exporting unchanged marts again gives the same sha256 for every CSV. Only `exported_at` and `commit` in the manifest change.
- **Not committed:** `exports/` is in `.gitignore`, like `data/raw`. The files can be rebuilt at any time.
- **Commit in the manifest:** export from a clean, committed tree, otherwise the recorded commit does not describe the code that ran.
