-- Returns every column of the four aggregate tables whose name ends in _rate or _pct. Rates are never stored:
-- aggregates expose numerators and denominators. Each table is looked up in the project and dataset of its own
-- ref(), so nothing is hard-coded and the tables need not share a dataset. A table with no columns in the catalog
-- (wrong dataset, renamed table) would make the check pass vacuously, so it is returned too, with a null column_name.
{% set relation_0 = ref('mart_club_month_kpis') %}
{% set relation_1 = ref('mart_cohort_retention') %}
{% set relation_2 = ref('mart_club_hour_utilisation') %}
{% set relation_3 = ref('mart_churn_drivers') %}

with catalog as (
    select
        table_name,
        column_name
    from `{{ relation_0.database }}.{{ relation_0.schema }}.INFORMATION_SCHEMA.COLUMNS`
    where table_name = '{{ relation_0.identifier }}'
    union all
    select
        table_name,
        column_name
    from `{{ relation_1.database }}.{{ relation_1.schema }}.INFORMATION_SCHEMA.COLUMNS`
    where table_name = '{{ relation_1.identifier }}'
    union all
    select
        table_name,
        column_name
    from `{{ relation_2.database }}.{{ relation_2.schema }}.INFORMATION_SCHEMA.COLUMNS`
    where table_name = '{{ relation_2.identifier }}'
    union all
    select
        table_name,
        column_name
    from `{{ relation_3.database }}.{{ relation_3.schema }}.INFORMATION_SCHEMA.COLUMNS`
    where table_name = '{{ relation_3.identifier }}'
),

expected as (
    select table_name
    from unnest([
        '{{ relation_0.identifier }}',
        '{{ relation_1.identifier }}',
        '{{ relation_2.identifier }}',
        '{{ relation_3.identifier }}'
    ]) as table_name
),

rate_columns as (
    select
        table_name,
        column_name
    from catalog
    where ends_with(column_name, '_rate') or ends_with(column_name, '_pct')
),

empty_tables as (
    select
        expected.table_name,
        cast(null as string) as column_name
    from expected
    left join catalog
        on expected.table_name = catalog.table_name
    group by expected.table_name
    having countif(catalog.column_name is not null) = 0
)

select * from rate_columns
union all
select * from empty_tables
