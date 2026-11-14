"""ANVIL-0039 — the `rows` command: criteria 1-5 and the absence contract.

Run with the hermes venv's python (the one that resolves astro_api_client):

    ~/.hermes/hermes-agent/venv/bin/python -m pytest tests/test_rows.py -q

The live half of these tests reads the real corpus and the real ephemeris, so
the counts are measurements, not fixtures: every assertion prints the number it
measured, and the numbers move with the date. The absence half uses a synthetic
corpus because on 2026-11-13 the corpus covered 47 of 47 transits — `text`'s
three missing rows are the Moon filter, not a silence in the corpus.
"""

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from astro_transit_cookbook.core import (  # noqa: E402
    HOUSE_ABSENT,
    PHRASE_ABSENT,
    TransitSnapshot,
    build_rows,
)

DATE = "2026-11-13"
PY = sys.executable


def cli(*args: str) -> str:
    proc = subprocess.run(
        [PY, "-m", "astro_transit_cookbook", *args],
        capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    return proc.stdout


def cli_json(*args: str) -> dict:
    return json.loads(cli(*args))


def corpus(tmp_path: Path, atoms) -> sqlite3.Connection:
    """A corpus with seed_corpus.py's schema (domain, atom_key, text)."""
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
    conn.executemany("INSERT INTO corpus (domain, atom_key, text) VALUES (?,?,?)", atoms)
    conn.commit()
    return conn


def one_snapshot(bodies=None, active_transits=None) -> TransitSnapshot:
    return TransitSnapshot(
        person="Tester",
        observed_at="2026-11-13T00:00:00-08:00",
        chart_id="chart-under-test",
        bodies=bodies if bodies is not None else [{
            "name": "Sun", "sign": "Scorpio", "sign_degree": 20.87,
            "longitude": 230.869, "retrograde": False, "speed": 1.0064,
            "natal_house": 4,
        }],
        active_transits=active_transits if active_transits is not None else [{
            "transiting_body": "Mars", "natal_body": "Venus", "aspect": "square",
            "orb": 1.0, "exact_date": "2026-11-13", "days_to_exact": 0,
            "in_effect": True, "priority": 10,
        }],
        moon={},
    )


# --- criterion 1 -----------------------------------------------------------
def test_c1_one_command_returns_both_halves():
    """The base's two zeros are the criterion; the third line is its own total."""
    snap = cli_json("snapshot", "--json", "--max-transits", "0", "--date", DATE)
    text = cli_json("text", "--json", "--max-transits", "0", "--date", DATE)
    rows = cli_json("rows", "--json", "--top", "0", "--date", DATE)

    snap_both = len([t for t in snap["active_transits"]
                     if "priority" in t and t.get("phrase")])
    text_both = len([t for t in text["cookbook"]["transit_aspects"]
                     if "priority" in t and t.get("text")])
    rows_both = len([t for t in rows["transits"]
                     if "priority" in t and t.get("phrase")])

    print(f"\nsnapshot --json   → rows carrying both priority and phrase: {snap_both}")
    print(f"text --json       → rows carrying both priority and phrase: {text_both}")
    print(f"rows --json       → rows carrying both priority and phrase: "
          f"{rows_both} of {len(rows['transits'])}")

    assert snap_both == 0
    assert text_both == 0
    assert rows_both == len(rows["transits"]) > 0


# --- criterion 2 -----------------------------------------------------------
def test_c2_no_row_dropped_and_none_silently_empty():
    rows = cli_json("rows", "--json", "--top", "0", "--date", DATE)
    snap = cli_json("snapshot", "--json", "--max-transits", "0", "--date", DATE)
    transits = rows["transits"]

    carried = [r for r in transits if r["phrase"] or r.get("phrase_absent")]
    print(f"\n{len(carried)} of {len(transits)} rows carry a phrase or a named "
          f"absence; the snapshot holds {len(snap['active_transits'])}")

    assert len(transits) == len(snap["active_transits"]), "a row was dropped"
    assert len(carried) == len(transits)
    for row in transits:
        if not row["phrase"]:
            assert row["phrase_absent"] == PHRASE_ABSENT, row


def test_c2_absence_is_a_value_not_an_omission(tmp_path):
    """With no corpus at all every phrase is absent — and still a present key."""
    conn = corpus(tmp_path, [])
    rows = build_rows(one_snapshot(), conn, top=0)
    transit = rows["transits"][0]
    body = rows["bodies"][0]

    assert transit["phrase"] == ""
    assert transit["phrase_absent"] == PHRASE_ABSENT
    assert body["sign_phrase"] == "" and body["sign_absent"] == PHRASE_ABSENT
    assert body["house_phrase"] == "" and body["house_absent"] == PHRASE_ABSENT
    # The row is still there: an unphrased transit is shown, not omitted.
    assert len(rows["transits"]) == 1
    print(f"\nno corpus: 1 row, phrase_absent={transit['phrase_absent']}")


def test_c2_the_closed_set_is_closed(tmp_path):
    conn = corpus(tmp_path, [("transit-aspect", "Mars-square", "Mars squares Venus.")])
    rows = build_rows(one_snapshot(), conn, top=0)
    reasons = {r["phrase_absent"] for r in rows["transits"] if r.get("phrase_absent")}
    assert reasons <= {PHRASE_ABSENT}
    assert rows["transits"][0]["phrase"] == "Mars squares Venus."


# --- criterion 3 -----------------------------------------------------------
def test_c3_positions_carry_both_phrases():
    rows = cli_json("rows", "--json", "--date", DATE)
    bodies = rows["bodies"]
    both = [b for b in bodies if b["sign_phrase"] and b["house_phrase"]]
    print(f"\nbodies with both phrases: {len(both)} of {len(bodies)}")

    assert len(bodies) == 12
    assert len(both) == len(bodies)
    for body in bodies:
        for key in ("sign", "sign_degree", "natal_house", "retrograde",
                    "sign_phrase", "house_phrase"):
            assert key in body, f"{body['name']} has no {key}"


def test_c3_a_null_house_is_named_not_empty(tmp_path):
    conn = corpus(tmp_path, [("transit-sign", "Sun-Scorpio", "Sun in Scorpio.")])
    snap = one_snapshot(bodies=[{
        "name": "Sun", "sign": "Scorpio", "sign_degree": 20.87,
        "longitude": 230.869, "retrograde": False, "speed": 1.0064,
        "natal_house": None,
    }])
    body = build_rows(snap, conn, top=0)["bodies"][0]
    assert body["natal_house"] is None
    assert body["house_phrase"] == ""
    assert body["house_absent"] == HOUSE_ABSENT


# --- criterion 4 -----------------------------------------------------------
def test_c4_top_n_order_and_determinism():
    everything = cli_json("rows", "--json", "--top", "0", "--date", DATE)
    available = len(everything["transits"])

    for n in (20, 5, available + 10):
        out = cli_json("rows", "--json", "--top", str(n), "--date", DATE)
        got = out["transits"]
        assert len(got) == min(n, available), (
            f"--top {n} returned {len(got)} of {available}")
        for left, right in zip(got, got[1:]):
            assert (right["priority"] < left["priority"]
                    or (right["priority"] == left["priority"]
                        and right["orb"] >= left["orb"])), (left, right)
        print(f"--top {n} → {len(got)} of {available}")

    first = cli("rows", "--json", "--top", "20", "--date", DATE)
    second = cli("rows", "--json", "--top", "20", "--date", DATE)
    assert first == second, "two runs at the same --date differed"


def test_c4_top_zero_is_the_whole_set():
    everything = cli_json("rows", "--json", "--top", "0", "--date", DATE)
    snap = cli_json("snapshot", "--json", "--max-transits", "0", "--date", DATE)
    assert len(everything["transits"]) == len(snap["active_transits"])


def test_c4_rows_is_capped_by_top_not_max_transits():
    out = cli_json("rows", "--json", "--top", "5", "--max-transits", "2", "--date", DATE)
    assert len(out["transits"]) == 5, "--max-transits leaked into rows"


# --- criterion 5 -----------------------------------------------------------
def test_c5_same_membership_and_top_five_across_the_day():
    am = cli_json("rows", "--json", "--top", "0", "--date", f"{DATE}T00:00:00")
    pm = cli_json("rows", "--json", "--top", "0", "--date", f"{DATE}T23:59:00")

    def key(row):
        return (row["transiting_body"], row["natal_body"], row["aspect"])

    assert {key(r) for r in am["transits"]} == {key(r) for r in pm["transits"]}
    assert [key(r) for r in am["transits"][:5]] == [key(r) for r in pm["transits"][:5]]
    print(f"\n{len(am['transits'])} rows at 00:00 and at 23:59; "
          f"first five identical: {[key(r) for r in am['transits'][:5]]}")


# --- criterion 10 (the CLI half) -------------------------------------------
def test_c10_existing_commands_keep_their_shape():
    """`snapshot` and `text` are consumed by other callers; their keys may not move."""
    snap = cli_json("snapshot", "--json", "--date", DATE)
    assert list(snap) == ["person", "observed_at", "chart_id", "bodies",
                          "active_transits", "moon"]
    assert "phrase" not in snap["active_transits"][0]

    text = cli_json("text", "--json", "--max-transits", "0", "--date", DATE)
    assert list(text) == ["snapshot", "cookbook"]
    assert set(text["cookbook"]) <= {"transit_signs", "transit_houses",
                                     "transit_aspects", "missing"}
    for row in text["cookbook"]["transit_aspects"]:
        assert "priority" not in row
    assert len(text["cookbook"]["transit_aspects"]) == 44, (
        "text's default moon filter changed: its callers see a different list")
