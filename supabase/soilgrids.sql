-- Soil pH, organic carbon and texture of the top 30 cm, from ISRIC SoilGrids 2.0
-- (CC BY 4.0, https://soilgrids.org), extracted on 2026-12-13.
-- Written by backend/scripts/extract_soilgrids.py: do not edit.
-- Run after seed.sql. Nitrogen, phosphorus and potassium stay sample values.

update soil_profiles
set ph = 7.1, organic_carbon_percent = 1.29, texture = 'clay', updated_at = now()
where district = 'bargarh';

update soil_profiles
set ph = 6.8, organic_carbon_percent = 1.14, texture = 'clay', updated_at = now()
where district = 'sambalpur';

update soil_profiles
set ph = 6.0, organic_carbon_percent = 1.94, texture = 'loam', updated_at = now()
where district = 'koraput';
