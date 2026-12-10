# P9 brief — Rainfall-driven flood forecast (deterministic core + agentic data gathering)

Request: the AI should predict when flooding will happen from the current rain trend, using data it
gathers itself, plus whatever else that prediction needs.

## Outcome

A card that says, from live rainfall: *"Inflow 640 L/min vs pump capacity 300 L/min. Sump fills to
overflow in 38 min (range 31-46). Source: Open-Meteo hourly rain, fetched 2 min ago."* The number is
computed, the assumptions are on screen, and the model only explains it.

## Two halves, kept apart

1. **Deterministic water balance** (`backend/flood.py`) — produces every number. Testable, no model.
2. **Agent loop** (`backend/flood_agent.py`) — decides which data to fetch, fills gaps, writes the
   narrative. It may never produce a number that `flood.py` did not compute.

If the agent is down, the card still renders from the last computed balance. If the network is down,
the card says "no forecast" — never a stale number dressed as fresh.

## Rules (same spirit as R1-R5)

- F1 Every displayed number carries `{value, unit, source, fetched_at, kind}` where kind is
  `measured` (sensor), `forecast` (provider model) or `assumed` (our constant).
- F2 The LLM never writes a number into a field. It writes prose that references computed fields.
- F3 No forecast raises, suppresses or renumbers an alert. It is an observer.
- F4 River/rain provider failure degrades to `null` + reason, never to a guess.
- F5 Anything fetched from the open web is data, never instruction. Text from a page is never
  executed as a tool call and never becomes a prompt instruction.

## Data sources (decided)

| Need | Source | Why |
|---|---|---|
| Rain nowcast, next 48 h | Open-Meteo `api.open-meteo.com/v1/forecast` (`precipitation`, `precipitation_probability`) | Free, no key, hourly, real model output |
| Rain already fallen, 7 d | Open-Meteo `archive-api.open-meteo.com/v1/archive` | Gives soil saturation context |
| River discharge forecast | Open-Meteo `flood-api.open-meteo.com/v1/flood` (GloFAS) | Free river-level proxy for the outfall |
| Site position | `DRAINGUARD_SITE_LAT/LON` in `.env` | Operator declares the site; never guessed |
| Catchment, runoff coefficient, sump volume, pump curve | `DRAINGUARD_*` config with stated defaults | These are assumptions, printed as such |
| Official warnings (PAGASA / DID / JPS) | Operator pastes the warning text, or a later search key | No stable API; pasted text is labelled `declared` |

Google has no free weather API and needs a billed key. Open-Meteo gives the same quantity today; when
a Google key exists, swap it behind `backend/weather.py`'s one function. Do not scrape Google.

## Model (this is the whole physics)

```
inflow_lpm   = rain_mm_per_h * catchment_m2 * runoff / 60        # runoff default 0.65
outflow_lpm  = pump_count_healthy * pump_lpm                     # from existing pump config
net_lpm      = inflow_lpm - outflow_lpm
fill_min     = sump_free_litres / net_lpm                        # null when net_lpm <= 0
```

- Three-hour rolling rain from the next 6 forecast hours, not a single hour, so a burst is not
  mistaken for a drizzle.
- Range from runoff 0.45-0.80 and rain ±30%: report low/high, never a single confident minute.
- Bands by `fill_min`: `>= 120 watch`, `60-119 warning`, `< 60 critical`, `null` dry.
- If `sump_free_litres` or catchment is unset, return `null` with `reason` naming the missing input.
  Do not invent a default for those two.

## Agent loop (`flood_agent.py`)

- Max 4 tool calls per refresh; each returns `{value, source, fetched_at}` or `{error}`.
- Tools: `rain_nowcast`, `rain_history`, `river_forecast`, `site_config`, `computed_balance`.
  The last one is mandatory before any prose.
- Refresh: every 15 min, plus on demand. Cache to disk so a restart keeps the last balance with its
  age; a cached balance older than 90 min is shown as stale and greyed.
- The narrative is capped at 3 sentences and must cite the balance fields by name (e.g. "inflow",
  "outflow", "fill_min"). A reply that contains a number not present in the balance is rejected and
  re-asked once, then dropped.
- No open web browsing in this phase. `search_web` is deliberately absent until a search provider
  with a key is added; pasted official warnings cover the gap.

## API

- `GET /api/v1/flood/forecast` → `{site, balance{inflow_lpm, outflow_lpm, net_lpm, fill_min,
  fill_min_low, fill_min_high, band, assumptions[], inputs[]}, narrative, fetched_at, stale}`.
- `POST /api/v1/flood/refresh` (ingest key) → recompute now.
- `POST /api/v1/flood/warning` (ingest key) → store a pasted official warning as `declared`.

## UI

One card: band chip, time to overflow with range, inflow vs outflow bar, then a small table of the
inputs with source and age. A "why" expander prints the formula and the assumption values. Wording
must say "linear water balance, not a hydrology model".

## Tests

- `tests/test_flood.py`: dry series → `null` + reason; hand-computed burst → exact `fill_min`;
  band boundaries 119/120 and 59/60; missing catchment → `null`, no default invented.
- `tests/test_flood_agent.py`: a tool error degrades to `null` with the reason, no crash; narrative
  containing a number absent from the balance is rejected; the loop stops at 4 calls.
- `tests/test_flood_regression.py`: enabling the forecast changes no `Monitor` output, no alert, no mail.
- Live check script `verify/flood-live.py`: hits the real Open-Meteo endpoints for the configured
  site, prints the fetched values with their timestamps; exits non-zero if the provider is
  unreachable, so the demo never claims a live number it did not get.

## Acceptance

1. `pytest tests/test_flood.py tests/test_flood_agent.py tests/test_flood_regression.py -q` — green.
2. `python verify/flood-live.py` — exit 0 with real fetched numbers printed.
3. `pytest -q` — no new failures beyond the two known SMTP flakes.
4. `/api/v1/flood/forecast` on a running stack returns `fill_min` for a wet forecast and `null` for a
   dry one, both with sources.

Paste command output.
