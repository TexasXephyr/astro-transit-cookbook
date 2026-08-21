"""Unit tests for astro_transit_cookbook — no ephemeris needed."""

import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from astro_transit_cookbook.core import (
    TransitSnapshot,
    build_cookbook,
    open_corpus,
    query_corpus,
    render_text,
    _sign_to_name,
)


@pytest.fixture
def db(tmp_path):
    """Build a small in-memory corpus matching seed_corpus keys."""
    conn = sqlite3.connect(tmp_path / "astro.db")
    conn.execute(
        """
        CREATE TABLE corpus (
            domain TEXT, atom_key TEXT, text TEXT,
            tags TEXT, source TEXT, model TEXT, created_at TEXT,
            PRIMARY KEY (domain, atom_key)
        )
        """
    )
    rows = [
        ("transit-sign", "Saturn-Pisces", "Saturn in Pisces grounds intuition."),
        ("transit-house", "Saturn-4", "Work on the home foundation."),
        ("transit-aspect", "Saturn-conjunction", "A steady, grounding pressure."),
        ("transit-sign", "Mars-Aries", "Action is direct and quick."),
    ]
    for domain, atom_key, text in rows:
        conn.execute(
            "INSERT INTO corpus (domain, atom_key, text) VALUES (?, ?, ?)",
            (domain, atom_key, text),
        )
    conn.commit()
    return conn


def _snapshot():
    return TransitSnapshot(
        person="Test",
        observed_at="2026-08-20T12:00:00-07:00",
        chart_id="00000000-0000-0000-0000-000000000000",
        bodies=[
            {"name": "Saturn", "sign": "Pisces", "sign_degree": 3.5,
             "longitude": 333.5, "retrograde": False, "speed": 0.1,
             "natal_house": 4},
            {"name": "Mars", "sign": "Aries", "sign_degree": 12.0,
             "longitude": 12.0, "retrograde": False, "speed": 0.7,
             "natal_house": 9},
        ],
        active_transits=[
            {"transiting_body": "Saturn", "natal_body": "Sun",
             "aspect": "conjunction", "orb": 0.5, "days_to_exact": 2},
            {"transiting_body": "Moon", "natal_body": "Venus",
             "aspect": "square", "orb": 1.2, "days_to_exact": 0},
        ],
        moon={"phase": "Waxing Gibbous", "illumination": 0.8},
    )


def test_sign_to_name():
    assert _sign_to_name("Pisces") == "Pisces"
    assert _sign_to_name(11) == "Pisces"
    assert _sign_to_name("") == ""


def test_query_corpus(db):
    assert query_corpus(db, "transit-sign", "Saturn-Pisces") == "Saturn in Pisces grounds intuition."
    assert query_corpus(db, "transit-sign", "Nope-X") is None


def test_build_cookbook(db):
    snap = _snapshot()
    cookbook = build_cookbook(snap, db)

    # Saturn: sign + house + aspect all grounded
    signs = {e["body"]: e for e in cookbook["transit_signs"]}
    assert signs["Saturn"]["text"] == "Saturn in Pisces grounds intuition."
    houses = {e["body"]: e for e in cookbook["transit_houses"]}
    assert houses["Saturn"]["house"] == 4
    aspects = cookbook["transit_aspects"]
    assert any(a["transit_body"] == "Saturn" and a["aspect"] == "conjunction" for a in aspects)

    # Moon transit excluded by default
    assert not any(a["transit_body"] == "Moon" for a in aspects)

    # Mars has a corpus entry for sign, but not for house 9 -> missing reported
    assert "transit-house:Mars-9" in cookbook.get("missing", [])
    assert "transit-sign:Mars-Aries" not in cookbook.get("missing", [])


def test_build_cookbook_include_moon(db):
    snap = _snapshot()
    cookbook = build_cookbook(snap, db, include_moon=True)
    aspects = cookbook["transit_aspects"]
    moon = [a for a in aspects if a["transit_body"] == "Moon"]
    # Moon-square has no corpus entry -> absent, not fabricated
    assert moon == []
    assert "transit-aspect:Moon-square" in cookbook.get("missing", [])


def test_open_corpus_missing():
    with pytest.raises(FileNotFoundError):
        open_corpus(Path("/nonexistent/astro.db"))


def test_render_text_grounded():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE corpus (domain TEXT, atom_key TEXT, text TEXT)")
    snap = _snapshot()
    cookbook = build_cookbook(snap, conn)
    out = render_text(snap, cookbook)
    assert "TRANSIT SNAPSHOT" in out
    assert "Missing corpus entries" in out or "do NOT guess" in out
    conn.close()
