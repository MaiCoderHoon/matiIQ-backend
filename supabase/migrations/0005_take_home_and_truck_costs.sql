-- What the app needs to work out a farmer's take-home price at each mandi, the
-- government procurement option, and each farmer's share of a pool's truck.
-- See new_backend-requirements.md. Every column is optional for the app.

-- Mandis -------------------------------------------------------------------

alter table mandis
    -- "procurement" is a government centre paying the minimum support price.
    -- It is never ranked with the market quotes: the API sends it apart.
    add column if not exists kind text not null default 'market'
        check (kind in ('market', 'procurement')),
    -- Rupees to keep one quintal until it is sold there.
    add column if not exists storage_cost_per_quintal numeric(8, 2) not null default 0
        check (storage_cost_per_quintal >= 0),
    -- Commission and market fees, as a percent of the price.
    add column if not exists fee_percent numeric(5, 2) not null default 0
        check (fee_percent >= 0 and fee_percent < 100);

-- Minimum support prices, one per crop and season, rupees per quintal. The API
-- uses the newest season of a crop. A crop with no row has no procurement
-- option.
create table if not exists msp_prices (
    crop text not null,
    -- Such as '2026-27'. Sorted as text, so keep the same format.
    season text not null,
    price_per_quintal integer not null check (price_per_quintal > 0),
    primary key (crop, season)
);

alter table msp_prices enable row level security;

-- Pools --------------------------------------------------------------------

alter table pools
    -- Hire of the whole truck to the buyer, in rupees.
    add column if not exists truck_cost_rupees integer
        check (truck_cost_rupees > 0),
    -- What one farmer pays alone to carry a quintal to the nearest mandi.
    add column if not exists solo_rupees_per_quintal integer
        check (solo_rupees_per_quintal > 0);
