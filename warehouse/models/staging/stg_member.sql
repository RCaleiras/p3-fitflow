select
    cast(member_id as string) as member_id,
    cast(home_club_id as string) as home_club_id,
    cast(age_band as string) as age_band,
    cast(gender as string) as gender,
    cast(acquisition_channel as string) as acquisition_channel,
    cast(first_join_date as date) as first_join_date
from {{ source('raw', 'member') }}
