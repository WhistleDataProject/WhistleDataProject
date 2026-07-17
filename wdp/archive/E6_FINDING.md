# E6 — sub-minute lineup / substitution timing on the free tiers

**Question (E6):** does the football-data.org free tier expose lineup and
substitution timing, or is the API-Football fallback needed?

**Answer:** the apifootball fallback is needed. football-data.org's free tier
does **not** provide lineups or substitutions at all. (And note the caveat
below: API-Football's *free* plan cannot reach WC-2026 either.)

Verified live on **2026-07-17** against real FIFA World Cup 2026 (`WC`) matches.

## football-data.org (fdorg) — free tier

`GET /v4/competitions/WC/matches?status=FINISHED` → 102 finished matches (works).

`GET /v4/matches/{id}` for finished WC matches (e.g. `537388` England vs
Argentina, `537327`, `537386`) returns:

- **Populated:** `area`, `competition`, `season`, `utcDate`, `status`, `stage`,
  `score`, and `referees` — but the crew is the **main `REFEREE` only** (one
  entry, no AR/4th/VAR/AVAR).
- **Empty / null:** `homeTeam.lineup` and `awayTeam.lineup` are `[]`; `goals`,
  `bookings`, and `substitutions` are `null`.

So fdorg free tier gives the spine (fixture framing, result, main referee name)
but **no lineups and no substitution minutes**. Lineups/events are paid-tier
features on football-data.org.

## API-Football (apifootball) — as the E6 fallback

API-Football *does* carry the needed data:

- `GET /fixtures/lineups?fixture={id}` → `startXI` (11), `substitutes` (bench),
  `coach`, `formation` per team.
- `GET /fixtures/events?fixture={id}` → substitution events (`type == "subst"`,
  `player` = incoming, `assist` = outgoing) with the minute in `time.elapsed`
  (+ `time.extra` for stoppage time).

Confirmed against a real 2022 World Cup fixture (`979138` Croatia vs Morocco):
startXI = 11, bench = 15, 9 substitution events with minutes.

**Caveat (important):** the API-Football **Free** plan only covers seasons
**2022–2024** — `GET /fixtures?league=1&season=2026` returns
`"Free plans do not have access to this season, try from 2022 to 2024."` So on
the free plan the fallback shape is correct but cannot reach the 2026 tournament.
Covering WC-2026 substitution/lineup timing requires a paid API-Football plan (or
an alternate sub-minute source). `apifootball.extract_lineups` /
`extract_substitutions` are written to work on any accessible season.

## Consequence for the pipeline

- fdorg remains the spine (assigns `match_id`, gives fixture/result/main referee).
- Substitution minutes + full lineups come from the apifootball fallback
  (`wdp/archive/apifootball.py`), subject to the plan-coverage caveat above.
- `Spine.lineups_available` flags whether fdorg supplied lineups (free tier: no),
  signalling when the fallback must be consulted.
