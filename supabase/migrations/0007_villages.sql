-- India's villages from the government's Local Government Directory, for the
-- village list in the farmer's profile. Filled by scripts/load_villages.py.

create table if not exists villages (
    -- The directory's own number for the village.
    code bigint primary key,
    name text not null,
    -- The tehsil, block or police station, to tell two villages apart.
    block text not null default '',
    -- "bargarh" in Odisha, "pune, maharashtra" elsewhere, as in crop_prices.
    district text not null
);

create index if not exists idx_villages_district on villages (district);

-- Only the server's service_role key reads or writes it.
alter table villages enable row level security;
