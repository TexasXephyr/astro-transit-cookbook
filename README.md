# astro-transit-cookbook

Grounded transit/natal/synastry interpretation for LLM agents (Zen-Sensei
and friends).

The problem: an LLM asked "what transits are hitting my chart today?" will
happily invent planets, signs, orbs, and meanings. This tool does the
mechanical work and supplies **pre-written interpretive phrases** from the
astro corpus (`seed_corpus.py` → `corpus` table in `~/dev/Hg/data/astro.db`),
so the agent only ever says what the data and the corpus say.

## What it does

1. **Snapshots** — computes the mechanical facts via `astro_api_client`
   (library backend, no server):
   - **Transit** (`build_snapshot`): transiting body positions, which
     **natal house** each transiting body is in (`find_house`), active
     transits vs natal (major aspects, `period_impact` orb_days=7,
     priority-scored), moon phase.
   - **Natal** (`build_natal_snapshot`): body positions (sign, degree,
     house, retrograde), natal aspects from the stored chart, moon phase.
   - **Synastry** (`build_synastry_snapshot`): person A's bodies over
     person B's houses, plus all cross aspects within orb (the "active"
     set — synastry is static, no time dimension).
2. **Cookbook** — looks up pre-written interpretive phrases by exact key:
   - Transit: `transit-sign` → `{body}-{sign}`, `transit-house` →
     `{body}-{house}`, `transit-aspect` → `{body}-{aspect}`
   - Natal: `natal-sign`, `natal-house`, `aspect` (the corpus's natal
     aspect domain)
   - Synastry: `synastry-house` → `{body}-{house}` (A's body in B's
     house), `synastry-aspect` → `{body}-{aspect}`
   - Missing keys are **reported as missing**, never invented.
3. **Text renderers** — plain-English blocks where every sentence traces
   to a corpus phrase (`render_text`, `render_natal_text`,
   `render_synastry_text`).

## Install

```bash
pip install -e ~/dev/astro-transit-cookbook
```

The `astro_api_client` / `astro_text` packages are already installed in the
Hermes venv via the editable `~/astro` install.

## CLI

```bash
# Plain-English grounded block (default)
astro-transit-cookbook text

# JSON snapshot of mechanical facts (no interpretation)
astro-transit-cookbook snapshot --json

# JSON snapshot + cookbook
astro-transit-cookbook text --json

# Specific person / date
astro-transit-cookbook text --person Xephyr --date 2026-08-20 --time 07:00:00

# Include Moon transits in the cookbook (off by default)
astro-transit-cookbook text --include-moon-transits

# Point at a different corpus DB
astro-transit-cookbook text --corpus-db /path/to/astro.db

# Natal snapshot + grounded phrases (JSON or text)
astro-transit-cookbook natal --person Xephyr
astro-transit-cookbook natal --person Xephyr --json

# Synastry snapshot + grounded phrases (Person B defaults to Rainy)
astro-transit-cookbook synastry --person Xephyr --person-b Rainy
astro-transit-cookbook synastry --person Xephyr --person-b Rainy --json
```

Env var: `ASTRO_CORPUS_DB` (default `~/dev/Hg/data/astro.db`).

## Anti-hallucination contract (for skills that call this)

- Every interpretive phrase in the output comes from the corpus. If a key is
  absent, the tool lists it under `missing` — **do not paraphrase or guess it**.
- The snapshot numbers are computed, not guessed: sign, degree, natal house,
  orb, and `days_to_exact` come from Swiss Ephemeris via `astro_api_client`.
- Moon transits are excluded by default (they churn daily and dominate the
  list); pass `--include-moon-transits` when you want them.
- If the tool errors (missing corpus DB, missing person), report the error —
  do not fabricate a transit report.

## Tests

```bash
cd ~/dev/astro-transit-cookbook && python -m pytest tests/ -v
```

## Prior usage / provenance

- `~/.hermes/scripts/morning_brief_producer.py` (v3) — the original cookbook
  block builder: `AstroClient(backend="library")` + `find_person("Xephyr")`
  + `client.transit()` + `client.period_impact(orb_days=7)` + corpus atom
  lookups. This package extracts that proven pattern into a single-topic,
  pip-installable tool.
- `~/dev/self-care/self_care/transits.py` — same client pattern used for
  observation snapshots in the self-care soak.
- `astro_analyze/cookbook.py` — the library's cookbook enrichment module
  (`enrich_chart` / `enrich_transit` / `enrich_synastry`). Its
  `transit-house` lookup keys off the transit body's *own* house field, which
  is unreliable; this package keys off `find_house(transit_longitude,
  natal_houses)` like the proven producer.
