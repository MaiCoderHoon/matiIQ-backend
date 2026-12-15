create table if not exists schemes (
    id uuid primary key default gen_random_uuid(),
    name text not null,
    description text not null,
    benefit text not null,
    eligibility text not null,
    state text not null default 'all',
    url text,
    created_at timestamptz not null default now()
);
