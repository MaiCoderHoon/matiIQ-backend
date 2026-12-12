create extension if not exists pgcrypto;

create table if not exists users (
    id uuid primary key default gen_random_uuid(),
    phone text not null unique,
    district text not null,
    created_at timestamptz not null default now()
);

create table if not exists mandis (
    id uuid primary key default gen_random_uuid(),
    name text not null,
    district text not null
);

create table if not exists crop_prices (
    id uuid primary key default gen_random_uuid(),
    crop text not null,
    mandi text not null,
    district text not null,
    price_per_quintal numeric(10, 2) not null,
    date date not null
);

create index if not exists idx_crop_prices_crop_date
    on crop_prices (crop, date);

create table if not exists pools (
    id uuid primary key default gen_random_uuid(),
    crop text not null,
    quantity_kg numeric(12, 2) not null default 0,
    status text not null default 'open',
    created_at timestamptz not null default now()
);

create table if not exists pool_members (
    id uuid primary key default gen_random_uuid(),
    pool_id uuid not null references pools (id) on delete cascade,
    user_id uuid not null references users (id) on delete cascade,
    quantity_kg numeric(12, 2) not null,
    unique (pool_id, user_id)
);
