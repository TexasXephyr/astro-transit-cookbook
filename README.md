# astro-transit-cookbook

Grounded transit interpretation for LLM agents (Zen-Sensei and friends).

The problem: an LLM asked "what transits are hitting my chart today?" will
happily invent planets, signs, orbs, and meanings. This tool does the
mechanical work and supplies **pre-written interpretive phrases** from the
astro corpus (`seed_corpus.py` → `corpus` table in `~/dev/Hg/data/astro.db`),
so the agent only ever says what the data and the corpus say.

## What it does

1. **Snapshot** — computes the mechanical facts against the natal chart via
   `astro_api_client` (library backend, no server):
   - Transiting body positions (sign, degree, retrograde, speed)
   - Which **natal house** each transiting body is in (`find_house`)
   - Active transits vs natal (major aspects, `period_impact` orb_days=7)
   - Moon phase
2. **Cookbook** — looks up pre-written interpretive phrases by exact key:
   - `transit-sign` → `{body}-{sign}` (e.g. `Saturn-Pisces`)
   - `transit-house` → `{body}-{house}` (e.g. `Saturn-4`)
   - `transit-aspect` → `{body}-{aspect}` (e.g. `Saturn-conjunction`)
   - Missing keys are **reported as missing**, never invented.
3. **Text renderer** — a plain-English block where every sentence traces to a
   corpus phrase.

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
