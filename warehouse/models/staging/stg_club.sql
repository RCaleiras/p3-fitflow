select
    cast(club_id as string) as club_id,
    cast(club_name as string) as club_name,
    cast(club_format as string) as club_format,
    cast(open_date as date) as open_date,
    cast(max_safe_occupancy as int64) as max_safe_occupancy
from {{ source('raw', 'club') }}
