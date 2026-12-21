-- Checks the costs the app does its take-home and truck sums with (migration
-- 0005). Run after the seed. Everything is rolled back.
begin;

do $$
begin
    assert (select count(*) from mandis where kind = 'procurement') = 1,
        'the sample procurement centre is missing';
    assert (select price_per_quintal from msp_prices where crop = 'paddy') = 2441,
        'the paddy MSP is not the 2026-27 one';
    assert (select bool_and(truck_cost_rupees > 0 and solo_rupees_per_quintal > 0) from pools),
        'a sample pool has no truck costs';

    begin
        update mandis set fee_percent = 100 where name = 'Bargarh';
        assert false, 'a fee of 100% was stored';
    exception when check_violation then null;
    end;

    begin
        update mandis set kind = 'warehouse' where name = 'Bargarh';
        assert false, 'an unknown kind of mandi was stored';
    exception when check_violation then null;
    end;

    begin
        update pools set truck_cost_rupees = 0;
        assert false, 'a free truck was stored';
    exception when check_violation then null;
    end;
end;
$$;

rollback;
