# matiIQ backend

The API behind the [matiIQ app](https://github.com/MaiCoderHoon/matiIQ), a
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

`DEMO_DATA=real` does the same with the **real** Agmarknet prices in `data/`.
Pools and soil stay samples. Tomato and onion have recent prices; for a
crop whose last price is over 30 days old, chat says it has none. For paddy it
gives the government's rate instead, from `_SUPPORT` in `app/services/market.py`:
**update that every season**.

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
| `GET /mandis/prices?crop=` | Price history and nearby mandis for `paddy`, `wheat`, `maize`, `tomato` or `onion` | database |
| `GET /pools` | Every village pool with its members | database |
| `POST /pools/{id}/join` | Join a pool: `{"quantityKg": 200}` | database |
| `POST /pools` | Start a pool: `{"crop": "paddy", "quantityKg": 200}` | database |
| `GET /soil/profile?district=&state=` | pH, organic carbon and texture of any district | database |
| `GET /soil/advice?district=&state=&season=` | Crops that suit the soil, the season and the forecast | database |
| `GET /calendar?district=&state=` | Months to sow, care for and harvest paddy, wheat and maize | `app/crop_calendar.json` |
| `GET /schemes?state=` | Government schemes and who can get them | `app/scheme_catalogue.json` |
| `GET /weather?district=` | Weather now and for 7 days (or `?lat=&lon=`) | |
| `GET /weather/alerts?district=` | Rain and heat warnings only | |
| `GET /alerts?district=` | Rain, heat and price warnings in English and Hindi | |
| `POST /chat/text` | Answer a typed question | works without AI keys |
| `POST /chat/voice` | Transcribe a spoken question, then answer it | `GROQ_API_KEY` |
| `GET /whatsapp/webhook` | Meta's check when the webhook is registered | `WHATSAPP_VERIFY_TOKEN` |
| `POST /whatsapp/webhook` | Answer a WhatsApp text message like `/chat/text`; other message types are ignored for now | `WHATSAPP_APP_SECRET`, `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID` |
| `POST /telegram/webhook` | Answer a Telegram text message or voice note | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET`; `GROQ_API_KEY` for voice notes |
| `POST /voice/incoming` | Answer a phone call through Twilio, in English or Hindi. It leads on to `/voice/language` and `/voice/answer` | `TWILIO_AUTH_TOKEN` |
| `POST /diagnose?district=&state=` | Check a photo of a rice leaf, and name the district's KVK | `GEMINI_API_KEY` or `GROQ_API_KEY` |

The app sends a random id per phone as `X-User-Id`. It marks which pool member
is "you". It is not a login: there is no sign in yet.

Every error is `{"error": "<short code>", "message": "<plain text>"}` with the
right HTTP status. A refused join uses the app's own reasons as the code:
`notFound`, `full`, `alreadyJoined` or `invalidQuantity`.

Each IP address may make 60 requests a minute, and 6 a minute to each route that
uses AI (`/diagnose`, `/chat/voice` and `/chat/text`). Both can be changed with
`RATE_LIMIT_PER_MINUTE` and `AI_RATE_LIMIT_PER_MINUTE`. Telegram and Twilio
call for many people from a few addresses, so their calls do not count once the
secret or signature is checked. Each Telegram chat may ask 6 questions a minute instead.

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
  Below 60% confidence the answer is "not clear". The spray and the KVK number
  never come from the AI.
- **Crop suggestions** use no AI at all. The soil score uses the app's own rules,
  and a crop goes last when the week is too hot or cold for it (limits from FAO
  EcoCrop). Heavy rain on the way says to wait before sowing.

## Set up the real database

1. Make a project on [Supabase](https://supabase.com).
2. In its SQL editor run the files in `supabase/migrations/` in order, `0001` to
   `0007`. Run `supabase/seed.sql` too if you want the sample data, and then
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

## Village names

The village list in the app's profile comes from the government's Local
Government Directory on data.gov.in. After migration `0007`, run the "load
villages" action once, or `python -m scripts.load_villages`.

## Soil data

Soil comes from [ISRIC SoilGrids](https://soilgrids.org) (CC BY 4.0). A district
with a row in `soil_profiles` is read from the database; any other district is
asked of SoilGrids the first time and kept while the server runs. SoilGrids
allows about five requests a minute, so a new district can be unavailable for a
short while. It does not measure the nitrogen, phosphorus and potassium a plant
can use, so those are not reported or scored.

## District data

- `app/crop_calendar.json` holds the main season's sowing and harvest months
  from the government's
  [PMFBY crop calendar](https://pmfby.gov.in/pdf/New_Crop_Calendar_20.09.18.pdf)
  of 2018. It covers Bihar, Chhattisgarh, Gujarat, Himachal Pradesh, Jharkhand,
  Madhya Pradesh, Odisha, Rajasthan, Uttar Pradesh and Uttarakhand. Other states
  get an empty calendar.
- `app/kvk.json` holds each district's Krishi Vigyan Kendra and its phone number
  from the
  [ICAR telephone directory 2026](https://icar.org.in/sites/default/files/Circulars/ICAR-Telephone-Directory-2026_0.pdf).

## Telegram bot

1. Talk to [@BotFather](https://t.me/BotFather), send `/newbot` and copy the token.
2. Set `TELEGRAM_BOT_TOKEN` and `TELEGRAM_WEBHOOK_SECRET` (any string of letters,
   digits, `_` and `-`) on the server, and in `backend/.env` for the next step.
3. From `backend/`, tell Telegram where the server is:

   ```sh
   python -m scripts.set_telegram_webhook https://your-server
   ```

`/language en`, `hi` or `or` picks the language of a chat. It is kept in the
`telegram_chats` table (migration `0006`), or only until the next restart without
it. A voice note gets its words and the answer as text, and the answer read aloud
when `GEMINI_API_KEY` is set.

## Phone line

Works with a free [Twilio](https://www.twilio.com) trial account.

1. Set `TWILIO_AUTH_TOKEN` on the server, from the first page of the Twilio console.
2. In the settings of your Twilio number, under "A call comes in", choose Webhook
   and `POST`, with `https://your-server/voice/incoming`.
3. On a trial only numbers you have verified in Twilio can call.

A trial call ends after ten steps or ten minutes, so the line says goodbye after
eight questions. Twilio waits five seconds for an answer: after four, the caller
gets the fixed sentences instead of the AI's. Odia is left out because Twilio has
no Odia voice.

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
