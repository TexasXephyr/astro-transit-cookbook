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
MAJOR_ASPECTS = {"conjunction", "opposition", "trine", "square", "sextile", "quincunx"}
ASPECT_WEIGHTS = {"conjunction": 36, "opposition": 30, "trine": 24, "square": 18, "sextile": 12, "quincunx": 10}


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

    Mirrors morning_brief_producer.aspect_priority: aspect weight decayed by
    orb, luminary bonus for Sun/Moon, applying bonus, and distance-to-exact
    penalty.
    """
    import math

    weight = ASPECT_WEIGHTS.get(aspect.lower(), 10)
    orb_decay = 2.0 * math.exp(0.347 * orb - 0.15 * orb * orb)
    base = weight * orb_decay
    luminary = 10 if t_body in ("Sun", "Moon") or n_body in ("Sun", "Moon") else 0
    applying = 15 if days >= 0 else 0
    contact = base + luminary + applying
    return contact / (1 + 0.2 * abs(days) + 0.15 * abs(days) ** 2)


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


# ---------------------------------------------------------------------------
# Text renderer (agent-facing plain English, fully grounded)
# ---------------------------------------------------------------------------

def render_text(snapshot: SnapshotSnapshot, cookbook: dict) -> str:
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
