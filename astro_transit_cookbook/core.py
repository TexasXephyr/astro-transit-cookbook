"""Grounded transit snapshot + cookbook builder.

Every interpretive phrase comes from the pre-written corpus in astro.db
(seed_corpus.py). If the corpus has no entry for a placement, the tool says
so explicitly — it never synthesizes or paraphrases. This is the
anti-hallucination contract for LLM consumers.
"""

from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from astro_api_client import AstroClient
from astro_analyze.scoring import (
    aspect_priority,
    compute_planetary_grid_weights,
    MAJOR_ASPECTS,
)
from astro_text.houses import find_house
from astro_text.luminaries import moon_phase

TZ = ZoneInfo("America/Los_Angeles")
DEFAULT_PERSON = "Xephyr"
CORPUS_DB = Path(
    os.environ.get("ASTRO_CORPUS_DB", str(Path.home() / "dev" / "Hg" / "data" / "astro.db"))
)

BODY_PRIORITY = [
    "Sun", "Moon", "Mercury", "Venus", "Mars",
    "Jupiter", "Saturn", "Uranus", "Neptune", "Pluto",
    "Chiron", "Mean Node",
]


# ---------------------------------------------------------------------------
# Corpus access (key builders must match seed_corpus.py exactly)
# ---------------------------------------------------------------------------

def _sign_key(body: str, sign: str) -> str:
    return f"{body}-{sign}"


def _house_key(body: str, house: int | str) -> str:
    return f"{body}-{house}"


def _aspect_key(body: str, aspect_name: str) -> str:
    return f"{body}-{aspect_name.lower()}"


def query_corpus(conn: sqlite3.Connection, domain: str, atom_key: str) -> str | None:
    """Fetch a single corpus atom. Returns None when the corpus lacks the entry."""
    cur = conn.execute(
        "SELECT text FROM corpus WHERE domain = ? AND atom_key = ? LIMIT 1",
        (domain, atom_key),
    )
    row = cur.fetchone()
    return row[0] if row else None


def open_corpus(path: Path | None = None) -> sqlite3.Connection:
    """Open the corpus DB read-only; raise a clear error if it is missing."""
    db_path = path or CORPUS_DB
    if not db_path.exists():
        raise FileNotFoundError(
            f"Corpus DB not found at {db_path}. Set ASTRO_CORPUS_DB to the "
            "astro.db containing the corpus table (e.g. ~/dev/Hg/data/astro.db)."
        )
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    return conn


# ---------------------------------------------------------------------------
# Snapshot
# ---------------------------------------------------------------------------

def _natal_chart_id(client: AstroClient, person: str) -> str:
    record = client.find_person(person)
    if not record:
        raise RuntimeError(f"Person '{person}' not found in astro library DB")
    chart_id = record.get("chart_id")
    if not chart_id:
        raise RuntimeError(f"Person '{person}' has no natal chart id")
    return chart_id


def _sign_to_name(sign: int | str) -> str:
    """Normalize sign to its name; accepts int index or already a name."""
    if isinstance(sign, str) and sign:
        return sign
    names = ["Aries", "Taurus", "Gemini", "Cancer", "Leo", "Virgo",
             "Libra", "Scorpio", "Sagittarius", "Capricorn", "Aquarius", "Pisces"]
    try:
        return names[int(sign) % 12]
    except (TypeError, ValueError):
        return ""


@dataclass
class TransitSnapshot:
    person: str
    observed_at: str
    chart_id: str
    natal: dict = field(default_factory=dict)
    transit: dict = field(default_factory=dict)
    impact: dict = field(default_factory=dict)
    bodies: list = field(default_factory=list)
    active_transits: list = field(default_factory=list)
    moon: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "person": self.person,
            "observed_at": self.observed_at,
            "chart_id": self.chart_id,
            "bodies": self.bodies,
            "active_transits": self.active_transits,
            "moon": self.moon,
        }


def _cap_transits(active: list, max_transits: int | None) -> list:
    if max_transits is None or max_transits <= 0:
        return active
    return active[:max_transits]


def build_snapshot(
    person: str = DEFAULT_PERSON,
    when: datetime | None = None,
    max_transits: int | None = None,
) -> TransitSnapshot:
    """Compute a transit snapshot for `person` at `when` (default now, America/Los_Angeles).

    Returns a TransitSnapshot containing only mechanical ephemeris facts:
    body positions, active transits (major aspects, priority-scored, capped to
    `max_transits` when given), and the moon phase. No interpretation.
    """
    if when is None:
        when = datetime.now(TZ)
    client = AstroClient()  # library backend
    chart_id = _natal_chart_id(client, person)
    natal = client.get_chart(chart_id)

    date_str = when.strftime("%Y-%m-%d")
    time_str = when.strftime("%H:%M:%S")
    transit = client.transit(chart_id, date_str, time_str)
    impact = client.period_impact(chart_id, date_str, orb_days=7)

    natal_houses = natal.get("houses", [])
    natal_bodies = {b["name"]: b for b in natal.get("bodies", [])}
    transit_bodies = {b["name"]: b for b in transit.get("bodies", [])}

    bodies = []
    for name in BODY_PRIORITY:
        tb = transit_bodies.get(name)
        if not tb:
            continue
        try:
            house = find_house(tb.get("longitude", 0), natal_houses)
        except Exception:
            house = None
        bodies.append({
            "name": name,
            "sign": tb.get("sign_name", ""),
            "sign_degree": round(tb.get("sign_degree", 0.0), 2),
            "longitude": round(tb.get("longitude", 0.0), 3),
            "retrograde": bool(tb.get("retrograde", False)),
            "speed": round(tb.get("speed", 0.0), 4),
            "natal_house": house,
        })

    # Moon phase from sun/moon longitudes
    sun = transit_bodies.get("Sun", {})
    moon = transit_bodies.get("Moon", {})
    if sun and moon:
        mp = moon_phase(sun.get("longitude", 0), moon.get("longitude", 0))
        moon_info = {
            "phase": mp.get("name", "?"),
            "illumination": mp.get("percentage", None),
        }
    else:
        moon_info = {}

    # Active transits (period impact): keep majors, priority-score, cap.
    # The priority formula mirrors the proven producer
    # (morning_brief_producer.aspect_priority): aspect weight + luminary bonus +
    # applying bonus, decayed by orb and distance to exact.
    raw = impact.get("impact", {}).get("active_transits", [])
    active = []
    for t in raw:
        aspect = (t.get("aspect") or "").lower()
        if aspect not in MAJOR_ASPECTS:
            continue
        tb = t.get("transiting_body", "")
        nb = t.get("natal_body", "")
        orb = float(t.get("orb", 999.0))
        days = int(t.get("days_to_exact", 0))
        active.append({
            "transiting_body": tb,
            "natal_body": nb,
            "aspect": aspect,
            "orb": round(orb, 2),
            "exact_date": t.get("exact_date"),
            "days_to_exact": days,
            "in_effect": t.get("in_effect", True),
            "priority": _aspect_priority(tb, nb, aspect, orb, days),
        })
    active.sort(key=lambda a: (-a["priority"], a["orb"]))

    return TransitSnapshot(
        person=person,
        observed_at=when.isoformat(),
        chart_id=chart_id,
        natal=natal,
        transit=transit,
        impact=impact,
        bodies=bodies,
        active_transits=_cap_transits(active, max_transits),
        moon=moon_info,
    )


def _aspect_priority(t_body: str, n_body: str, aspect: str, orb: float, days: int) -> float:
    """Composite priority score for a transit aspect. Higher = more significant.

    Delegates to the centralized astro_analyze.scoring module (single source
    of truth for the formula and weights). Sign lookups are unavailable here
    (the snapshot builder passes only body names), so dignity/rulership terms
    are omitted — matching the original cookbook behavior.
    """
    return aspect_priority(
        t_body, "", n_body, "", orb, days, aspect, grid_weight=1.0
    )


# ---------------------------------------------------------------------------
# Natal snapshot
# ---------------------------------------------------------------------------

@dataclass
class NatalSnapshot:
    person: str
    chart_id: str
    bodies: list = field(default_factory=list)
    aspects: list = field(default_factory=list)
    moon: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "person": self.person,
            "chart_id": self.chart_id,
            "bodies": self.bodies,
            "aspects": self.aspects,
            "moon": self.moon,
        }


def build_natal_snapshot(person: str = DEFAULT_PERSON) -> NatalSnapshot:
    """Compute a mechanical natal snapshot for `person`.

    Bodies carry name, sign, sign_degree, longitude, retrograde, house.
    Aspects come from the stored chart's aspect list (body_a, body_b,
    aspect, orb, applying). No interpretation — the cookbook layer adds
    corpus phrases.
    """
    client = AstroClient()  # library backend
    chart_id = _natal_chart_id(client, person)
    chart = client.get_chart(chart_id)

    bodies = []
    for b in chart.get("bodies", []):
        bodies.append({
            "name": b.get("name", ""),
            "sign": b.get("sign_name", ""),
            "sign_degree": round(b.get("sign_degree", 0.0), 2),
            "longitude": round(b.get("longitude", 0.0), 3),
            "retrograde": bool(b.get("retrograde", False)),
            "house": b.get("house"),
        })

    aspects = []
    for a in chart.get("aspects", []):
        aspects.append({
            "body_a": a.get("body_a", ""),
            "body_b": a.get("body_b", ""),
            "aspect": (a.get("aspect_name") or a.get("aspect", "")).lower(),
            "orb": round(float(a.get("orb", 0.0)), 2),
            "applying": bool(a.get("applying", False)),
        })

    moon = {}
    sun = next((b for b in chart.get("bodies", []) if b.get("name") == "Sun"), None)
    moon_body = next((b for b in chart.get("bodies", []) if b.get("name") == "Moon"), None)
    if sun and moon_body:
        mp = moon_phase(sun.get("longitude", 0), moon_body.get("longitude", 0))
        moon = {
            "phase": mp.get("name", "?"),
            "illumination": mp.get("percentage", None),
        }

    return NatalSnapshot(
        person=person,
        chart_id=chart_id,
        bodies=bodies,
        aspects=aspects,
        moon=moon,
    )


# ---------------------------------------------------------------------------
# Synastry snapshot
# ---------------------------------------------------------------------------

@dataclass
class SynastrySnapshot:
    person_a: str
    person_b: str
    chart_id_a: str
    chart_id_b: str
    bodies: list = field(default_factory=list)   # A's bodies with B's house
    aspects: list = field(default_factory=list)  # A body aspecting B body
    moon: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "person_a": self.person_a,
            "person_b": self.person_b,
            "chart_id_a": self.chart_id_a,
            "chart_id_b": self.chart_id_b,
            "bodies": self.bodies,
            "aspects": self.aspects,
            "moon": self.moon,
        }


def build_synastry_snapshot(person_a: str = DEFAULT_PERSON,
                            person_b: str = "Rainy") -> SynastrySnapshot:
    """Compute a mechanical synastry snapshot: A's bodies over B's houses,
    plus all cross aspects within orb (the 'active' set — synastry is
    static, there is no time dimension to range over).

    No interpretation — the cookbook layer adds corpus phrases.
    """
    client = AstroClient()  # library backend
    chart_id_a = _natal_chart_id(client, person_a)
    chart_id_b = _natal_chart_id(client, person_b)
    chart_a = client.get_chart(chart_id_a)
    chart_b = client.get_chart(chart_id_b)
    result = client.synastry(chart_id_a, chart_id_b)

    houses_b = chart_b.get("houses", [])
    bodies = []
    for b in chart_a.get("bodies", []):
        house = None
        try:
            house = find_house(b.get("longitude", 0), houses_b)
        except Exception:
            house = None
        bodies.append({
            "name": b.get("name", ""),
            "sign": b.get("sign_name", ""),
            "sign_degree": round(b.get("sign_degree", 0.0), 2),
            "longitude": round(b.get("longitude", 0.0), 3),
            "retrograde": bool(b.get("retrograde", False)),
            "house_b": house,
        })

    aspects = []
    for a in result.get("cross_aspects", []):
        aspects.append({
            "body_a": a.get("body_a", ""),
            "body_b": a.get("body_b", ""),
            "aspect": (a.get("aspect_name") or a.get("aspect", "")).lower(),
            "orb": round(float(a.get("orb", 0.0)), 2),
            "applying": bool(a.get("applying", False)),
        })

    moon = {}
    sun = next((b for b in chart_a.get("bodies", []) if b.get("name") == "Sun"), None)
    moon_body = next((b for b in chart_a.get("bodies", []) if b.get("name") == "Moon"), None)
    if sun and moon_body:
        mp = moon_phase(sun.get("longitude", 0), moon_body.get("longitude", 0))
        moon = {
            "phase": mp.get("name", "?"),
            "illumination": mp.get("percentage", None),
        }

    return SynastrySnapshot(
        person_a=person_a,
        person_b=person_b,
        chart_id_a=chart_id_a,
        chart_id_b=chart_id_b,
        bodies=bodies,
        aspects=aspects,
        moon=moon,
    )


# ---------------------------------------------------------------------------
# Cookbook
# ---------------------------------------------------------------------------

def build_cookbook(
    snapshot: SnapshotSnapshot,
    conn: sqlite3.Connection | None = None,
    *,
    include_moon: bool = False,
) -> dict:
    """Build the interpretation cookbook: pre-written phrases keyed by placement.

    The result contains only corpus text. Keys that have no corpus entry are
    reported as absent rather than invented. Structure:

    {
      "transit_signs":   [{"body","sign","text"}...],
      "transit_houses":  [{"body","house","text"}...],
      "transit_aspects": [{"transit_body","natal_body","aspect","orb","text"}...],
      "missing":         [keys without corpus text...]
    }
    """
    conn = conn or open_corpus()
    missing = []
    transit_signs = []
    transit_houses = []

    for b in snapshot.bodies:
        name = b["name"]
        sign = b.get("sign") or ""
        sign_name = _sign_to_name(sign)
        if sign_name:
            text = query_corpus(conn, "transit-sign", _sign_key(name, sign_name))
            if text:
                transit_signs.append({"body": name, "sign": sign_name, "text": text})
            else:
                missing.append(f"transit-sign:{name}-{sign_name}")

        house = b.get("natal_house")
        if house:
            key = _house_key(name, house)
            text = query_corpus(conn, "transit-house", key)
            if text:
                transit_houses.append({"body": name, "house": house, "text": text})
            else:
                missing.append(f"transit-house:{key}")

    transit_aspects = []
    for t in snapshot.active_transits:
        tb = t["transiting_body"]
        if tb == "Moon" and not include_moon:
            continue
        key = _aspect_key(tb, t["aspect"])
        text = query_corpus(conn, "transit-aspect", key)
        entry = {
            "transit_body": tb,
            "natal_body": t["natal_body"],
            "aspect": t["aspect"],
            "orb": t["orb"],
            "days_to_exact": t["days_to_exact"],
        }
        if text:
            entry["text"] = text
            transit_aspects.append(entry)
        else:
            missing.append(f"transit-aspect:{key}")

    cookbook = {}
    if transit_signs:
        cookbook["transit_signs"] = transit_signs
    if transit_houses:
        cookbook["transit_houses"] = transit_houses
    if transit_aspects:
        cookbook["transit_aspects"] = transit_aspects
    if missing:
        cookbook["missing"] = missing
    return cookbook


def build_natal_cookbook(
    snapshot: NatalSnapshot,
    conn: sqlite3.Connection | None = None,
) -> dict:
    """Build the natal interpretation cookbook: pre-written corpus phrases.

    Domains: natal-sign ({body}-{sign}), natal-house ({body}-{house}),
    and aspect ({body}-{aspect}) — the corpus's natal aspect domain.
    Missing keys are reported, never invented. Structure:

    {
      "natal_signs":   [{"body","sign","text"}...],
      "natal_houses":  [{"body","house","text"}...],
      "natal_aspects": [{"body_a","body_b","aspect","orb","text"}...],
      "missing":       [keys without corpus text...]
    }
    """
    conn = conn or open_corpus()
    missing = []
    natal_signs = []
    natal_houses = []

    for b in snapshot.bodies:
        name = b["name"]
        sign = b.get("sign") or ""
        sign_name = _sign_to_name(sign)
        if sign_name:
            text = query_corpus(conn, "natal-sign", _sign_key(name, sign_name))
            if text:
                natal_signs.append({"body": name, "sign": sign_name, "text": text})
            else:
                missing.append(f"natal-sign:{name}-{sign_name}")

        house = b.get("house")
        if house:
            key = _house_key(name, house)
            text = query_corpus(conn, "natal-house", key)
            if text:
                natal_houses.append({"body": name, "house": house, "text": text})
            else:
                missing.append(f"natal-house:{key}")

    natal_aspects = []
    for a in snapshot.aspects:
        key = _aspect_key(a["body_a"], a["aspect"])
        text = query_corpus(conn, "aspect", key)
        entry = {
            "body_a": a["body_a"],
            "body_b": a["body_b"],
            "aspect": a["aspect"],
            "orb": a["orb"],
        }
        if text:
            entry["text"] = text
            natal_aspects.append(entry)
        else:
            missing.append(f"aspect:{key}")

    cookbook = {}
    if natal_signs:
        cookbook["natal_signs"] = natal_signs
    if natal_houses:
        cookbook["natal_houses"] = natal_houses
    if natal_aspects:
        cookbook["natal_aspects"] = natal_aspects
    if missing:
        cookbook["missing"] = missing
    return cookbook


def build_synastry_cookbook(
    snapshot: SynastrySnapshot,
    conn: sqlite3.Connection | None = None,
) -> dict:
    """Build the synastry interpretation cookbook: pre-written corpus phrases.

    Domains: synastry-house ({body}-{house}, A's body in B's house) and
    synastry-aspect ({body}-{aspect}, A's body aspecting B's planet).
    Missing keys are reported, never invented. Structure:

    {
      "synastry_houses":  [{"body","house","text"}...],
      "synastry_aspects": [{"body_a","body_b","aspect","orb","text"}...],
      "missing":          [keys without corpus text...]
    }
    """
    conn = conn or open_corpus()
    missing = []
    synastry_houses = []

    for b in snapshot.bodies:
        name = b["name"]
        house = b.get("house_b")
        if house:
            key = _house_key(name, house)
            text = query_corpus(conn, "synastry-house", key)
            if text:
                synastry_houses.append({"body": name, "house": house, "text": text})
            else:
                missing.append(f"synastry-house:{key}")

    synastry_aspects = []
    for a in snapshot.aspects:
        key = _aspect_key(a["body_a"], a["aspect"])
        text = query_corpus(conn, "synastry-aspect", key)
        entry = {
            "body_a": a["body_a"],
            "body_b": a["body_b"],
            "aspect": a["aspect"],
            "orb": a["orb"],
        }
        if text:
            entry["text"] = text
            synastry_aspects.append(entry)
        else:
            missing.append(f"synastry-aspect:{key}")

    cookbook = {}
    if synastry_houses:
        cookbook["synastry_houses"] = synastry_houses
    if synastry_aspects:
        cookbook["synastry_aspects"] = synastry_aspects
    if missing:
        cookbook["missing"] = missing
    return cookbook


# ---------------------------------------------------------------------------
# Text renderer (agent-facing plain English, fully grounded)
# ---------------------------------------------------------------------------

def render_text(snapshot: TransitSnapshot, cookbook: dict) -> str:
    """Render a plain-English block. Every sentence maps to a corpus phrase.

    Missing corpus entries are stated as absent — never paraphrased.
    """
    lines = []
    lines.append(f"TRANSIT SNAPSHOT — {snapshot.person}, {snapshot.observed_at}")
    lines.append("")

    if snapshot.moon:
        m = snapshot.moon
        lines.append(f"Moon: {m.get('phase', '?')} ({m.get('illumination', '?')} illuminated)")
    lines.append("")

    lines.append("Bodies (transiting positions over natal houses):")
    for b in snapshot.bodies:
        retro = " (retrograde)" if b.get("retrograde") else ""
        lines.append(
            f"  {b['name']} {b.get('sign_degree', '')}° {b.get('sign', '')} "
            f"in natal house {b.get('natal_house')}{retro}"
        )
    lines.append("")

    by_body = {e["body"]: e for e in cookbook.get("transit_signs", [])}
    by_house = {e["body"]: e for e in cookbook.get("transit_houses", [])}

    lines.append("Interpretation phrases (grounded in corpus):")
    for b in snapshot.bodies:
        name = b["name"]
        sign = by_body.get(name)
        house = by_house.get(name)
        if not sign and not house:
            continue
        parts = []
        if sign:
            parts.append(f"{name} in {sign['sign']}: {sign['text']}")
        if house:
            parts.append(f"over natal house {house['house']}: {house['text']}")
        lines.append("  " + " ".join(parts))

    aspects = cookbook.get("transit_aspects", [])
    lines.append("")
    lines.append("Active transits (with grounded phrases):")
    if not aspects:
        lines.append("  (none within corpus coverage)")
    for a in aspects:
        timing = ""
        d = a.get("days_to_exact")
        if d is not None:
            if d == 0:
                timing = "exact today"
            elif d > 0:
                timing = f"exact in {int(round(d))}d"
            else:
                timing = f"exact {abs(int(round(d)))}d ago"
        lines.append(
            f"  {a['transit_body']} {a['aspect']} {a['natal_body']} "
            f"(orb {a['orb']}°, {timing}): {a['text']}"
        )

    missing = cookbook.get("missing", [])
    if missing:
        lines.append("")
        lines.append(f"Missing corpus entries (do NOT guess these): {', '.join(missing)}")

    return "\n".join(lines)


def render_natal_text(snapshot: NatalSnapshot, cookbook: dict) -> str:
    """Render a plain-English natal block. Every sentence maps to a corpus phrase.

    Missing corpus entries are stated as absent — never paraphrased.
    """
    lines = []
    lines.append(f"NATAL CHART — {snapshot.person}")
    lines.append("")

    if snapshot.moon:
        m = snapshot.moon
        lines.append(f"Moon: {m.get('phase', '?')} ({m.get('illumination', '?')} illuminated)")
    lines.append("")

    lines.append("Bodies (natal positions):")
    for b in snapshot.bodies:
        retro = " (retrograde)" if b.get("retrograde") else ""
        lines.append(
            f"  {b['name']} {b.get('sign_degree', '')}° {b.get('sign', '')} "
            f"in house {b.get('house')}{retro}"
        )
    lines.append("")

    by_sign = {e["body"]: e for e in cookbook.get("natal_signs", [])}
    by_house = {e["body"]: e for e in cookbook.get("natal_houses", [])}

    lines.append("Interpretation phrases (grounded in corpus):")
    for b in snapshot.bodies:
        name = b["name"]
        sign = by_sign.get(name)
        house = by_house.get(name)
        if not sign and not house:
            continue
        parts = []
        if sign:
            parts.append(f"{name} in {sign['sign']}: {sign['text']}")
        if house:
            parts.append(f"in house {house['house']}: {house['text']}")
        lines.append("  " + " ".join(parts))

    aspects = cookbook.get("natal_aspects", [])
    lines.append("")
    lines.append("Natal aspects (with grounded phrases):")
    if not aspects:
        lines.append("  (none within corpus coverage)")
    for a in aspects:
        lines.append(
            f"  {a['body_a']} {a['aspect']} {a['body_b']} "
            f"(orb {a['orb']}°): {a['text']}"
        )

    missing = cookbook.get("missing", [])
    if missing:
        lines.append("")
        lines.append(f"Missing corpus entries (do NOT guess these): {', '.join(missing)}")

    return "\n".join(lines)


def render_synastry_text(snapshot: SynastrySnapshot, cookbook: dict) -> str:
    """Render a plain-English synastry block. Every sentence maps to a corpus phrase.

    Missing corpus entries are stated as absent — never paraphrased.
    """
    lines = []
    lines.append(f"SYNASTRY — {snapshot.person_a} vs {snapshot.person_b}")
    lines.append("")

    lines.append(f"{snapshot.person_a}'s bodies over {snapshot.person_b}'s houses:")
    for b in snapshot.bodies:
        lines.append(
            f"  {b['name']} {b.get('sign_degree', '')}° {b.get('sign', '')} "
            f"in {snapshot.person_b}'s house {b.get('house_b')}"
        )
    lines.append("")

    by_house = {e["body"]: e for e in cookbook.get("synastry_houses", [])}
    lines.append("Interpretation phrases (grounded in corpus):")
    for b in snapshot.bodies:
        name = b["name"]
        house = by_house.get(name)
        if not house:
            continue
        lines.append(
            f"  {name} in {snapshot.person_b}'s house {house['house']}: {house['text']}"
        )

    aspects = cookbook.get("synastry_aspects", [])
    lines.append("")
    lines.append("Cross aspects (with grounded phrases):")
    if not aspects:
        lines.append("  (none within corpus coverage)")
    for a in aspects:
        lines.append(
            f"  {a['body_a']} {a['aspect']} {a['body_b']} "
            f"(orb {a['orb']}°): {a['text']}"
        )

    missing = cookbook.get("missing", [])
    if missing:
        lines.append("")
        lines.append(f"Missing corpus entries (do NOT guess these): {', '.join(missing)}")

    return "\n".join(lines)
