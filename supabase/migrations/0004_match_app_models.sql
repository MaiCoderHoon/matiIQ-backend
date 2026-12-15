-- Brings the tables in line with the app's CropMarket, Pool and Scheme models,
-- lets farmers use pools without signing in, and locks the tables down.

-- A farmer who has not signed in has an id but no phone or district yet.
alter table users alter column phone drop not null;
alter table users alter column district drop not null;

-- CropMarket ---------------------------------------------------------------

alter table mandis
    add column if not exists names jsonb,
    -- Road distance from the demo's home village, Bheden. Null when it is not
    -- known: such a mandi is left out of the ranking, because a distance of 0
    -- would make a far mandi look like the best place to sell.
    add column if not exists distance_km integer check (distance_km >= 0),
    -- Rupees to carry one quintal one kilometre.
    add column if not exists transport_cost_per_km numeric(6, 2) not null default 1.0
        check (transport_cost_per_km >= 0);

create unique index if not exists uq_mandis_name on mandis (name);

-- One price per crop, mandi and day, so the daily import can run twice safely.
create unique index if not exists uq_crop_prices_crop_mandi_date
    on crop_prices (crop, mandi, date);

-- Pool ---------------------------------------------------------------------

alter table pools
    add column if not exists target_kg integer not null default 10000
        check (target_kg > 0),
    add column if not exists village_names jsonb,
    -- Money is in paise per kilogram, so shares stay in whole numbers.
    add column if not exists offer_paise_per_kg integer check (offer_paise_per_kg > 0),
    add column if not exists mandi_paise_per_kg integer check (mandi_paise_per_kg > 0),
    add column if not exists buyer_count integer not null default 0
        check (buyer_count >= 0),
    add column if not exists distance_km integer not null default 0
        check (distance_km >= 0);

alter table pool_members
    add column if not exists names jsonb not null default '{}'::jsonb;

alter table pool_members drop constraint if exists pool_members_quantity_positive;
alter table pool_members
    add constraint pool_members_quantity_positive check (quantity_kg > 0);

-- Two farmers can join the same pool at the same moment. Locking the pool row
-- makes them take turns, so a truck is never overfilled and the total on the
-- pool is always the sum of its members. It runs after the insert, so a row that
-- "on conflict do nothing" skips is not counted. "no key update" does not clash
-- with the foreign key check's own lock, which would let two joins deadlock.
create or replace function add_pool_member() returns trigger
language plpgsql
set search_path = public
as $$
declare
    target integer;
    total numeric;
begin
    select target_kg into target from pools where id = new.pool_id for no key update;

    select sum(quantity_kg) into total
    from pool_members where pool_id = new.pool_id;

    if total > target then
        raise exception 'pool is full' using errcode = 'PFULL';
    end if;

    update pools
    set quantity_kg = total,
        status = case when total >= target then 'full' else 'open' end
    where id = new.pool_id;
    return new;
end;
$$;

drop trigger if exists trg_add_pool_member on pool_members;
create trigger trg_add_pool_member
    after insert on pool_members
    for each row execute function add_pool_member();

-- Scheme -------------------------------------------------------------------

-- The app words each scheme in the farmer's language by its code, and filters
-- with the same rules it shows: state, crops and land size.
alter table schemes
    add column if not exists code text unique,
    add column if not exists crops text[] not null default '{}',
    add column if not exists max_land_hectares numeric(8, 2)
        check (max_land_hectares > 0);

-- Access -------------------------------------------------------------------

-- Supabase exposes every public table to anyone holding the anon key. With row
-- level security on and no policies, only the backend's service_role key can
-- read or write, so farmers' phone numbers stay private.
alter table users enable row level security;
alter table mandis enable row level security;
alter table crop_prices enable row level security;
alter table pools enable row level security;
alter table pool_members enable row level security;
alter table soil_profiles enable row level security;
alter table schemes enable row level security;
