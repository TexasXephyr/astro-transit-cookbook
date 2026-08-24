"""Unit tests for astro_transit_cookbook — no ephemeris needed."""

import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from astro_transit_cookbook.core import (
    TransitSnapshot,
    NatalSnapshot,
    SynastrySnapshot,
    build_cookbook,
    build_natal_cookbook,
    build_synastry_cookbook,
    open_corpus,
    query_corpus,
    render_text,
    render_natal_text,
    render_synastry_text,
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
        ("natal-sign", "Sun-Aries", "The Sun in Aries is direct and self-starting."),
        ("natal-house", "Sun-10", "The Sun in the 10th house seeks recognition."),
        ("aspect", "Sun-square", "A square to the Sun creates friction in identity."),
        ("synastry-house", "Venus-7", "Venus in the partner's 7th house favors partnership."),
        ("synastry-aspect", "Moon-trine", "A trine from the Moon eases emotional contact."),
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


def _natal_snapshot():
    return NatalSnapshot(
        person="Test",
        chart_id="00000000-0000-0000-0000-000000000000",
        bodies=[
            {"name": "Sun", "sign": "Aries", "sign_degree": 15.5,
             "longitude": 15.5, "retrograde": False, "house": 10},
            {"name": "Moon", "sign": "Taurus", "sign_degree": 3.0,
             "longitude": 33.0, "retrograde": False, "house": 11},
        ],
        aspects=[
            {"body_a": "Sun", "body_b": "Mars", "aspect": "square",
             "orb": 4.5, "applying": False},
            {"body_a": "Moon", "body_b": "Venus", "aspect": "trine",
             "orb": 1.0, "applying": True},
        ],
        moon={"phase": "Waxing Gibbous", "illumination": 0.8},
    )


def test_build_natal_cookbook(db):
    snap = _natal_snapshot()
    cookbook = build_natal_cookbook(snap, db)

    signs = {e["body"]: e for e in cookbook["natal_signs"]}
    assert signs["Sun"]["text"] == "The Sun in Aries is direct and self-starting."
    houses = {e["body"]: e for e in cookbook["natal_houses"]}
    assert houses["Sun"]["house"] == 10
    aspects = cookbook["natal_aspects"]
    assert any(a["body_a"] == "Sun" and a["aspect"] == "square" for a in aspects)

    # Moon has no corpus entries -> missing reported, never invented
    assert "natal-sign:Moon-Taurus" in cookbook.get("missing", [])
    assert "natal-house:Moon-11" in cookbook.get("missing", [])
    assert "aspect:Moon-trine" in cookbook.get("missing", [])


def test_render_natal_text_grounded():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE corpus (domain TEXT, atom_key TEXT, text TEXT)")
    snap = _natal_snapshot()
    cookbook = build_natal_cookbook(snap, conn)
    out = render_natal_text(snap, cookbook)
    assert "NATAL CHART" in out
    assert "Missing corpus entries" in out or "do NOT guess" in out
    conn.close()


def _synastry_snapshot():
    return SynastrySnapshot(
        person_a="TestA",
        person_b="TestB",
        chart_id_a="00000000-0000-0000-0000-000000000000",
        chart_id_b="11111111-1111-1111-1111-111111111111",
        bodies=[
            {"name": "Venus", "sign": "Gemini", "sign_degree": 10.0,
             "longitude": 70.0, "retrograde": False, "house_b": 7},
            {"name": "Moon", "sign": "Cancer", "sign_degree": 5.0,
             "longitude": 95.0, "retrograde": False, "house_b": 8},
        ],
        aspects=[
            {"body_a": "Moon", "body_b": "Sun", "aspect": "trine",
             "orb": 1.5, "applying": False},
            {"body_a": "Mars", "body_b": "Venus", "aspect": "square",
             "orb": 2.0, "applying": True},
        ],
        moon={"phase": "New Moon", "illumination": 0.0},
    )


def test_build_synastry_cookbook(db):
    snap = _synastry_snapshot()
    cookbook = build_synastry_cookbook(snap, db)

    houses = {e["body"]: e for e in cookbook["synastry_houses"]}
    assert houses["Venus"]["house"] == 7
    assert houses["Venus"]["text"] == "Venus in the partner's 7th house favors partnership."
    aspects = cookbook["synastry_aspects"]
    assert any(a["body_a"] == "Moon" and a["aspect"] == "trine" for a in aspects)

    # Moon-8 house and Mars-square have no corpus entries -> missing
    assert "synastry-house:Moon-8" in cookbook.get("missing", [])
    assert "synastry-aspect:Mars-square" in cookbook.get("missing", [])


def test_render_synastry_text_grounded():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE corpus (domain TEXT, atom_key TEXT, text TEXT)")
    snap = _synastry_snapshot()
    cookbook = build_synastry_cookbook(snap, conn)
    out = render_synastry_text(snap, cookbook)
    assert "SYNASTRY" in out
    assert "Missing corpus entries" in out or "do NOT guess" in out
    conn.close()


def test_snapshot_to_dict_roundtrip():
    snap = _natal_snapshot()
    d = snap.to_dict()
    assert d["person"] == "Test"
    assert len(d["bodies"]) == 2
    assert len(d["aspects"]) == 2
    syn = _synastry_snapshot()
    sd = syn.to_dict()
    assert sd["person_a"] == "TestA"
    assert sd["person_b"] == "TestB"
    assert sd["bodies"][0]["house_b"] == 7
