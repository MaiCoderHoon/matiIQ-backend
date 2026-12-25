-- Today's mandi prices as data.gov.in reports them, for the "Today's mandi
-- prices" screen. Filled by the daily import (scripts/import_prices.py).

create table if not exists live_prices (
    id uuid primary key default gen_random_uuid(),
    state text not null,
    district text not null default '',
    market text not null,
    commodity text not null,
    variety text not null default '',
    arrival_date date not null,
    min_price integer,
    max_price integer,
    modal_price integer
);

-- One line per market, commodity, variety and day, so the import can run twice.
create unique index if not exists uq_live_prices_line
    on live_prices (market, commodity, variety, arrival_date);

create index if not exists idx_live_prices_state_date
    on live_prices (state, arrival_date desc);

-- Only the server's service_role key reads or writes it.
alter table live_prices enable row level security;
