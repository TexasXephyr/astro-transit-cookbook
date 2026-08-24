#!/usr/bin/env python3
"""synthesis_queue.py — zen-sensei side of the chart-synthesis handoff.

Runs as a cron *script* on the zen-sensei profile (every ~15 min). It
owns ALL database interaction; the agent only reads JSON payload files
and writes a text report.

Flow per tick:
  1. Consume any report_<id>.txt written by the agent -> mark the
     synthesis row 'done' (report stored in library.db), delete both
     files.
  2. For each 'pending' row in the `syntheses` table (in the astro
     library DB), write its payload to INBOX/synthesis_<id>.json —
     idempotent (only when the file does not already exist).
  3. Print a stable prompt line naming the inbox files when there is
     work for the agent, or print NOTHING when there is none.

Stdout is injected into the cron agent's prompt (script mode), so an
empty stdout keeps the run trivial when the queue is empty.
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

LIBRARY_DB = Path.home() / ".cache" / "astro" / "library.db"
INBOX = Path.home() / ".hermes" / "profiles" / "zen-sensei" / "synthesis_inbox"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS syntheses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chart_id TEXT NOT NULL,
    mode TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    cookbook_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    report TEXT,
    error TEXT,
    created_at TEXT DEFAULT (datetime('now')),
    completed_at TEXT
)
"""


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(LIBRARY_DB))
    conn.execute(_SCHEMA)
    conn.commit()
    return conn


def _pending_rows(conn: sqlite3.Connection) -> list[tuple]:
    return conn.execute(
        "SELECT id, chart_id, mode, label, cookbook_json "
        "FROM syntheses WHERE status = 'pending' ORDER BY id"
    ).fetchall()


def consume_reports(conn: sqlite3.Connection) -> None:
    """Move report_<id>.txt files into the DB and mark rows done."""
    if not INBOX.is_dir():
        return
    for f in sorted(INBOX.glob("report_*.txt")):
        try:
            synth_id = int(f.name[len("report_"):-len(".txt")])
        except ValueError:
            continue
        text = f.read_text(encoding="utf-8")
        cur = conn.execute(
            "UPDATE syntheses SET status = 'done', report = ?, "
            "completed_at = datetime('now') WHERE id = ?",
            (text, synth_id),
        )
        conn.commit()
        if cur.rowcount:
            f.unlink()
            payload = INBOX / f"synthesis_{synth_id}.json"
            if payload.exists():
                payload.unlink()


def write_payloads(conn: sqlite3.Connection, rows: list[tuple]) -> None:
    INBOX.mkdir(parents=True, exist_ok=True)
    for row_id, chart_id, mode, label, cookbook_json in rows:
        target = INBOX / f"synthesis_{row_id}.json"
        if target.exists():
            continue
        try:
            payload = json.loads(cookbook_json)
        except json.JSONDecodeError:
            payload = {"cookbook_json": cookbook_json}
        target.write_text(
            json.dumps(
                {"synthesis_id": row_id, "chart_id": chart_id, "mode": mode,
                 "label": label, **payload},
                indent=2, default=str,
            ),
            encoding="utf-8",
        )


def main() -> int:
    conn = _connect()
    try:
        consume_reports(conn)
        rows = _pending_rows(conn)
        write_payloads(conn, rows)
    finally:
        conn.close()

    files = sorted(INBOX.glob("synthesis_*.json")) if INBOX.is_dir() else []
    if not files:
        return 0  # silent tick — nothing for the agent to do

    lines = [
        f"{len(files)} chart synthesis request(s) are ready in {INBOX}.",
        "For EACH file synthesis_<id>.json: read it, write a coherent chart "
        "synthesis report (a few paragraphs, grounded ONLY in the snapshot and "
        "cookbook data; never invent placements or aspects), and save it as "
        f"report_<id>.txt in the same folder.",
        "After writing all reports, reply with a one-line summary of what you "
        "produced (the reports are consumed automatically).",
        "",
        "Files: " + ", ".join(f.name for f in files),
    ]
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
