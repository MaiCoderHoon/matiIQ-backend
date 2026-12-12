create table if not exists soil_profiles (
    id uuid primary key default gen_random_uuid(),
    district text not null unique,
    ph numeric(4, 2) not null check (ph >= 0 and ph <= 14),
    organic_carbon_percent numeric(5, 2) not null check (organic_carbon_percent >= 0),
    texture text not null check (texture in ('sandy', 'loam', 'clay')),
    nitrogen_kg_ha numeric(7, 2) not null check (nitrogen_kg_ha >= 0),
    phosphorus_kg_ha numeric(7, 2) not null check (phosphorus_kg_ha >= 0),
    potassium_kg_ha numeric(7, 2) not null check (potassium_kg_ha >= 0),
    updated_at timestamptz not null default now()
);
