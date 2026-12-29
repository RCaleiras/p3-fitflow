-- Returns every billing identity whose two sides differ.
select
    check_name,
    left_value,
    right_value,
    difference
from {{ ref('recon_finance') }}
where difference != 0
