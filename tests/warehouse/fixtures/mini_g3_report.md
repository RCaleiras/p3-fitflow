# Mini G3 report (test fixture)

> Synthetic. A miniature of docs/validation/g3_report.md used to test the report parser.
> The hashes below are arbitrary and do not belong to any file.

- Configuration: `config/generator.yaml` (sha256 `0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef`), seed `20260115`
- Result: **PASS** (1 of 1 checks passed)

## Data inventory

| Table | Rows | sha256 of the Parquet file |
|---|---|---|
| `club` | 4 | `aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa` |
| `plan_price` | 2 | `bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb` |
| `visit` | 3,404,318 | `cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc` |

## Notes

Rows after this table must not be read as inventory.

| Check | Value |
|---|---|
| `not_a_table` | 99 |
