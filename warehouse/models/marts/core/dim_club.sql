select
    club_id,
    club_name,
    club_format,
    open_date,
    max_safe_occupancy,
    max_safe_occupancy * 3600 as capacity_seconds_per_hour
from {{ ref('stg_club') }}
