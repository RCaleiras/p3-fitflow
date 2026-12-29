-- Returns clubs that have kept visits but none with a check-out, so no club median exists and none is invented.
select
    club_id,
    count(*) as kept_visits
from {{ ref('int_visits__deduplicated') }}
where not is_duplicate
group by club_id
having countif(check_out_at is not null) = 0
