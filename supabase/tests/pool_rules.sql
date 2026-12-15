-- Checks the rules the backend leaves to the database. Run after the seed.
-- Everything is rolled back.
begin;

do $$
declare
    me uuid := '11111111-1111-4111-8111-111111111111';
    pool uuid;
begin
    select id into pool from pools where village_names ->> 'english' = 'Attabira';

    assert (select bool_and(p.quantity_kg = m.total)
            from pools p
            join (select pool_id, sum(quantity_kg) total from pool_members group by 1) m
              on m.pool_id = p.id), 'a pool total is not the sum of its members';

    insert into users (id) values (me);

    begin
        insert into pool_members (pool_id, user_id, quantity_kg) values (pool, me, 201);
        assert false, 'a truck was overfilled';
    exception when sqlstate 'PFULL' then null;
    end;

    insert into pool_members (pool_id, user_id, quantity_kg) values (pool, me, 200);
    assert (select status from pools where id = pool) = 'full', 'a full pool is not marked full';

    assert (select bool_and(relrowsecurity) from pg_class
            where relnamespace = 'public'::regnamespace and relkind = 'r'),
        'a table is open to the anon key';
end;
$$;

rollback;
