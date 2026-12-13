# Progress: backend

Last updated: 13 December 2026. Please update this file with every change you push.

## Where we are

Every endpoint the app needs works, and the app is connected to them. Anyone can run
the whole thing on a laptop with sample data and no keys (see
[README.md](README.md)). **It has not yet run with a real Supabase project or
real AI keys**, because we don't have them.

| Issue | State |
| --- | --- |
| #1 Supabase schema | Done. Migration `0004` adds what the app needed, and the pool rules |
| #2 Mandi prices | Done. Sample prices, plus a daily import of real ones that needs a key |
| #3 Village pools | Done. The database itself stops overfilling and joining twice |
| #4 Crop diagnosis | Done. Needs an AI key to run |
| #5 Soil | Done for 3 districts, with crop suggestions |
| #6 AI layer and voice chat | Done. Text works without a key, voice needs Groq |
| #7 Weather and schemes | Done. The weather is live from Open-Meteo |
| #8 Rate limit and tests | Done. Every route is tested, and GitHub Actions runs the tests |

## Against the "Backend requirements" document

| Requirement | State |
| --- | --- |
| All listed endpoints, with the app's field names | Done |
| `GET /weather/alerts` | Done. Rain from 15.6 mm, heavy rain from 64.5 mm (India Meteorological Department classes), heat from 40°C |
| Rule-based crop suggestions from soil, season, forecast and crop ranges | Done: `GET /soil/advice`, and the chat uses it |
| Soil taken from SoilGrids beforehand | Done for pH, carbon and texture. SoilGrids has no usable N, P or K |
| `error` and `message` on every error | Done |
| Lower rate limits for AI routes | Done. 6 a minute each, 60 for the app as a whole |
| Time limits, then the next AI provider | Done |
| pytest on every push | Done, in GitHub Actions |
| Daily prices from data.gov.in | Built. Needs the key and secrets |
| Mandis ranked after transport | Done, from a stored distance table |
| Price forecast field | Not needed: the app's `CropMarket` has none |
| `/health` on Render, migrations on Supabase | **Not done.** Needs the team's accounts |

Choices to confirm:

- **Rate limit.** The document proposes 6 requests a minute in total. Opening the
  app and looking at a few screens takes more than that, so 6 is used for the AI
  routes only.
- **AI model.** The document says Groq with Llama. Groq has shut down the Llama
  models this project used, so it is `openai/gpt-oss-120b`, still on Groq.
- **Crop Doctor:** Gemini first, then Groq's `qwen/qwen3.8-27b`, which reads images.
- **Login:** none for now. The app sends a random id per phone.
- **Sarvam and WhatsApp:** not started, as the document says. Whisper does not
  know Odia, so Odia speech is the best reason to look at Sarvam.

## Added beyond the issues

- **Chat that uses facts.** It reads today's prices, weather, soil and schemes
  before it answers. Answers with a made-up price or any spray dose are rejected.
- **`GET /alerts`**: rain, heat and price warnings in Hindi and English.
- **Chat in the app's four draft languages** (Odia, Bengali, Telugu, Marathi),
  when an AI key is set. Every number in those answers has to be in the facts.
- **Sample data mode** (`DEMO_DATA=true`) and `GET /status`, which the app uses
  to label sample data as sample.
- **Safer Crop Doctor.** Before, an unclear photo was still called rice blast,
  with a spray. Now it says "not clear" and sends the farmer to the KVK.

## What the team needs to do

1. **Supabase:** create a project, run migrations `0001` to `0004` and then
   `seed.sql` and `soilgrids.sql`, and set the **service_role** key. The README has the steps.
2. **AI keys:** a Groq key (voice, chat) and a Gemini key (photos). Then try real
   Hindi questions and real leaf photos. The Groq and Gemini models from the
   first version have been shut down, so the names in `config.py` are new and
   have not been called yet.
3. **Real prices:** get a free key from data.gov.in and add `SUPABASE_URL`,
   `SUPABASE_KEY` and `DATA_GOV_API_KEY` as GitHub repository secrets.
4. **Deploy** with `render.yaml`, then build the app with that address.
5. **Have an expert check the spray table and the KVK phone number** in
   `backend/app/routers/diagnose.py`, and the crop ranges in
   `backend/app/services/crops.py`, before a farmer uses them. With the real soil
   values Koraput gets no winter or summer crop, because the app's sample ranges
   count its high organic carbon as a fault.
6. **GitHub:** the default branch is still `feat/backend-skeleton`. Change it to
   `main` in the repository settings.

## Known limits

- There is no sign in. The app sends a random id per phone, so anyone who learns
  an id could act as that phone.
- A pool started in the app has no buyer offers, nobody can leave a pool, and
  farmers who join from a phone show no name.
- Schemes, transport costs, pools and the soil's N, P and K are sample data.
- The rate limit is kept in memory, so it restarts with the server, and it
  trusts the `X-Forwarded-For` header. That is enough for a demo, not for abuse.

## Checked on 13 December 2026

- All 182 backend tests pass.
- All migrations, the seed and the pool rules pass on a real Postgres engine
  (PGlite), and on Postgres 17 in GitHub Actions. The daily price import has not
  run yet.
- The Android app was used against this server on an emulator: prices, live
  weather, alerts, joining a pool, typed chat, schemes and soil.
- The microphone recording and the leaf photo reached the server in the right
  format. The AI answers in that check were stand-ins.
