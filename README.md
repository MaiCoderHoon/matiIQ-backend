# BhoomiIQ backend

The API behind the [BhoomiIQ app](https://github.com/MaiCoderHoon/matiIQ), a
voice-first helper for small farmers in India. FastAPI, with Supabase for data,
Groq and Gemini for AI, and Open-Meteo for weather.

What is done and what is left is in [Progress.md](Progress.md).

## Run it in two minutes

No accounts or keys are needed: `DEMO_DATA=true` serves built-in sample data.

```sh
cd backend
python -m venv .venv
.venv/Scripts/activate          # Windows; on Mac or Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload
```

Open <http://127.0.0.1:8000/docs> to try every endpoint.

Then start the app against it, from the app's `app/` folder:

```sh
flutter run --dart-define=API_BASE_URL=http://10.0.2.2:8000
```

`10.0.2.2` is how the Android emulator reaches your computer. For a real phone
on the same Wi-Fi, start uvicorn with `--host 0.0.0.0` and use your computer's
own address instead.

## Endpoints

| Endpoint | What it does | Needs |
| --- | --- | --- |
| `GET /health` | Liveness check | |
| `GET /status` | Where the data comes from, and which AI keys are set | |
| `GET /mandis/prices?crop=` | Price history, nearby mandis with their storage and fees, the MSP procurement centre, and a 7-day forecast, for `paddy`, `wheat` or `maize` | database |
| `GET /pools` | Every village pool with its members and truck costs | database |
| `POST /pools/{id}/join` | Join a pool: `{"quantityKg": 200}` | database |
| `POST /pools` | Start a pool: `{"crop": "paddy", "quantityKg": 200}` | database |
| `GET /soil/profile?district=` | Soil of `bargarh`, `sambalpur` or `koraput` | database |
| `GET /soil/advice?district=&season=` | Crops that suit the soil, the season and the forecast | database |
| `GET /schemes?state=` | Government schemes and who can get them | database |
| `GET /weather?district=` | Weather now and for 7 days (or `?lat=&lon=`) | |
| `GET /weather/alerts?district=` | Rain and heat warnings only | |
| `GET /alerts?district=` | Rain, heat and price warnings in English and Hindi | |
| `POST /chat/text` | Answer a typed question | works without AI keys |
| `POST /chat/voice` | Transcribe a spoken question, then answer it | `GROQ_API_KEY` |
| `GET /whatsapp/webhook` | Meta's check when the webhook is registered | `WHATSAPP_VERIFY_TOKEN` |
| `POST /whatsapp/webhook` | Answer a WhatsApp text message like `/chat/text`; other message types are ignored for now | `WHATSAPP_APP_SECRET`, `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID` |
| `POST /diagnose` | Check a photo of a rice leaf | `GEMINI_API_KEY` or `GROQ_API_KEY` |

The app sends a random id per phone as `X-User-Id`. It marks which pool member
is "you". It is not a login: there is no sign in yet.

Every error is `{"error": "<short code>", "message": "<plain text>"}` with the
right HTTP status. A refused join uses the app's own reasons as the code:
`notFound`, `full`, `alreadyJoined` or `invalidQuantity`.

The app saves the last good answer of `/mandis/prices`, `/pools` and `/schemes`
and shows it when the server cannot be reached. So "no data yet" is never an
error: `/pools` and `/schemes` answer an empty list, and `/mandis/prices`
answers 404 only for a crop with no prices at all.

### Take-home price, procurement and forecast

Every mandi has `kind` (`market` or `procurement`), `storageCostPerQuintal` and
`feePercent`. The app works out take-home as price - distanceKm x
transportCostPerKm - storageCostPerQuintal - price x feePercent / 100, and the
chat uses the same sum. `procurement` is the nearest government centre paying
the minimum support price (from the `msp_prices` table; only paddy has one in
the sample data), or `null`. `forecast` is `{expected, low, high, horizonDays}`
at the reference mandi, a 90% range worked out exactly as the app's own
`forecastFromHistory`, or `null` with fewer than 8 days of prices.

Each pool has `truckCostRupees` and `soloRupeesPerQuintal`, or `null` when they
are not known; the app then hides its transport card. A new pool starts with
the Bheden truck's costs.

Each IP address may make 60 requests a minute, and 6 a minute to each route that
uses AI (`/diagnose`, `/chat/voice` and `/chat/text`). Both can be changed with
`RATE_LIMIT_PER_MINUTE` and `AI_RATE_LIMIT_PER_MINUTE`.

On Render the address is read from `CF-Connecting-IP`. Behind another proxy, set
`CLIENT_IP_HEADER` to a header that proxy sets itself. With neither, the address
of the connection is used.

Chat takes the app's six languages: `en`, `hi`, `or`, `bn`, `te` and `mr`. The
answer's `language` says what it is written in, because without AI the last four
are answered in English.

## How it keeps answers safe

A farmer may act on what this says, so:

- **Chat** first reads today's prices, weather, soil or schemes, and the AI may
  only use those facts. An answer with a rupee amount that is not in the facts,
  or with a spray dose, is thrown away. The same facts are then said in fixed
  sentences, which is also what happens when no AI can be reached.
- **Crop Doctor** lets the AI pick from a short list of results and nothing else.
  The AI scores every result and rates the photo; the score is then calibrated
  (`app/services/calibration.py`), so the confidence is a real probability, not
  the AI's own number. A blurred photo is held under 60%. Below 60% the answer
  is "not clear". The spray and the KVK number come from this code, never from
  the AI, and the KVK comes with every answer.
- **Crop suggestions** use no AI at all. The soil score uses the app's own rules,
  and a crop goes last when the week is too hot or cold for it (limits from FAO
  EcoCrop). Heavy rain on the way says to wait before sowing.

## Set up the real database

1. Make a project on [Supabase](https://supabase.com).
2. In its SQL editor run the files in `supabase/migrations/` in order, `0001` to
   `0005`. Run `supabase/seed.sql` too if you want the sample data, and then
   `supabase/soilgrids.sql` for real soil pH, carbon and texture.
3. In `backend/.env` set `SUPABASE_URL` and `SUPABASE_KEY`, and delete the
   `DEMO_DATA` line. Use the **service_role** (secret) key: every table is
   closed to the public anon key. Never put this key in the app or in git.

The seed is made from the same rows as the demo. After changing
`backend/app/demo_data.py`, run `python -m scripts.make_seed`; a test fails
until you do.

## Real mandi prices

`python -m scripts.import_prices` copies today's Odisha prices from
[data.gov.in](https://www.data.gov.in/resource/current-daily-price-various-commodities-various-markets-mandi)
into the database. It needs a free `DATA_GOV_API_KEY`. The source only holds the
current day, so it has to run daily: `.github/workflows/import-prices.yml` does
that once the repository has the secrets `SUPABASE_URL`, `SUPABASE_KEY` and
`DATA_GOV_API_KEY`.

A mandi is ranked in the app only when it has a row in `mandis` with its
distance and transport cost, because those decide where a farmer keeps the most.
Its `storage_cost_per_quintal` and `fee_percent` start at 0: fill them in for a
true take-home. Mark a government purchase centre with `kind = 'procurement'`
and put the season's MSP in `msp_prices`.

## Calibrate Crop Doctor

The confidence starts from a cautious guess (`DIAGNOSIS_TEMPERATURE_*` = 1.25).
To measure it, put photos whose disease is known in one folder per result
(`riceBlast`, `brownSpot`, `bacterialLeafBlight`, `healthy`, `unknown`; the
folder names of the public rice leaf datasets work too), then run, from
`backend/`:

    python -m scripts.calibrate_diagnosis photos --provider gemini
    python -m scripts.calibrate_diagnosis photos --provider groq

It prints how often the model is right, the calibration error before and after,
and the `DIAGNOSIS_TEMPERATURE_...` line to set in `.env` and on Render. Answers
are saved next to the photos, so a stopped run carries on and a rerun is free.

## Soil data

`supabase/soilgrids.sql` holds values taken once from
[ISRIC SoilGrids](https://soilgrids.org) (CC BY 4.0). The server never calls
SoilGrids. After adding a district in `backend/app/districts.py` and a row for it
in `soil_profiles`, run `python -m scripts.extract_soilgrids` again. SoilGrids
does not measure the nitrogen, phosphorus and potassium a plant can use, so those
stay sample values.

## Deploy

`render.yaml` sets up a free [Render](https://render.com) service. Render asks
for the keys; they are never stored in this repository. A free service sleeps
when unused, and the first request then takes up to a minute.

## Tests

```sh
cd backend
python -m pytest -q
```

No test uses the network. GitHub Actions runs them on every push, and
also runs the migrations and the pool rules on a real Postgres.

After changing what an endpoint returns, save new sample answers for the app's
tests, with the app cloned next to this repository:

```sh
python -m scripts.make_app_fixtures ../../matiIQ/app/test/fixtures/backend
```
