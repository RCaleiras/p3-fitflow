select
    cast(visit_id as string) as visit_id,
    cast(member_id as string) as member_id,
    cast(club_id as string) as club_id,
    cast(check_in_at as datetime) as check_in_at,
    cast(check_out_at as datetime) as check_out_at,
    date(check_in_at) as check_in_date
from {{ source('raw', 'visit') }}
