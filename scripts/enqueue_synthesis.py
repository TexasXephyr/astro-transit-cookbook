#!/usr/bin/env python3
"""enqueue_synthesis.py — operator side of the chart-synthesis handoff.

Requests a `today` synthesis by ADDING one row to the existing `syntheses`
queue in the astro library DB. There is no second queue, no second table
and no second worker: `synthesis_queue.py` on the zen-sensei profile
already picks up every 'pending' row, writes its payload into the
synthesis inbox, the agent writes report_<id>.txt, and that same script
marks the row 'done' with the report stored.

The payload is produced by the installed CLI (`astro-transit-cookbook
text --json`), which emits exactly the {"snapshot": ..., "cookbook": ...}
shape rows 1-7 already carry. This script never hand-assembles JSON: a
synthesis built from figures typed here would not be the grounded
snapshot the agent is supposed to read.

Idempotent per day: if a `today` row already exists whose creation date
(local) is the requested day, nothing is inserted and the existing row is
printed instead.

Usage:
    enqueue_synthesis.py --person Xephyr --dry-run
    enqueue_synthesis.py --person Xephyr
    enqueue_synthesis.py --person Xephyr --date 2026-11-14
"""
from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime
from pathlib import Path

LIBRARY_DB = Path.home() / ".cache" / "astro" / "library.db"
BACKUP_DIR = Path.home() / ".hermes" / "state" / "backups"
INBOX = Path.home() / ".hermes" / "profiles" / "zen-sensei" / "synthesis_inbox"
CLI = "astro-transit-cookbook"

_INSERT = (
    "INSERT INTO syntheses (chart_id, mode, label, cookbook_json, status) "
    "VALUES (?, 'today', ?, ?, 'pending')"
)

# created_at is written by sqlite's datetime('now') in UTC; convert back to
# local before comparing to the day the operator asked for.
_EXISTING = (
    "SELECT id, chart_id, label, status, created_at, completed_at, "
    "length(report) AS report_len, length(cookbook_json) AS payload_len "
    "FROM syntheses WHERE mode = 'today' "
    "AND substr(datetime(created_at, 'localtime'), 1, 10) = ? "
    "ORDER BY id"
)


def _cli() -> str:
    path = shutil.which(CLI)
    if path is None:
        raise SystemExit(f"{CLI} is not on PATH; install it editable from this repo")
    return path


def build_payload(person: str, day: str) -> dict:
    """The snapshot+cookbook payload, exactly as the CLI emits it."""
    result = subprocess.run(
        [_cli(), "text", "--person", person, "--date", day, "--json"],
        capture_output=True, text=True, timeout=180,
    )
    if result.returncode != 0:
        raise SystemExit(f"{CLI} text failed ({result.returncode}): "
                         f"{result.stderr.strip()[:400]}")
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"{CLI} text did not emit JSON: {exc}") from exc
    for key in ("snapshot", "cookbook"):
        if key not in payload:
            raise SystemExit(f"{CLI} text payload has no {key!r} key")
    return payload


def existing_rows(conn: sqlite3.Connection, day: str) -> list[tuple]:
    return conn.execute(_EXISTING, (day,)).fetchall()


def next_id(conn: sqlite3.Connection) -> int:
    return conn.execute(
        "SELECT COALESCE(MAX(id), 0) + 1 FROM syntheses").fetchone()[0]


def backup_path() -> Path:
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    return BACKUP_DIR / f"library.db.{stamp}.bak"


def take_backup(dest: Path) -> None:
    """Copy the live DB with sqlite's own backup API, then check it opens."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(LIBRARY_DB)) as src, \
            sqlite3.connect(str(dest)) as out:
        src.backup(out)
    with sqlite3.connect(f"file:{dest}?mode=ro", uri=True) as check:
        count = check.execute("SELECT count(*) FROM syntheses").fetchone()[0]
    print(f"backup: {dest} ({count} syntheses rows)")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Add one 'today' row to the existing chart-synthesis queue.")
    parser.add_argument("--person", default="Xephyr",
                        help="name in the astro library DB (default: Xephyr)")
    parser.add_argument("--date", default=None,
                        help="day to synthesise, YYYY-MM-DD (default: today)")
    parser.add_argument("--db", default=str(LIBRARY_DB),
                        help=f"library DB (default: {LIBRARY_DB})")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the paths and the SQL, write nothing")
    args = parser.parse_args()

    day = args.date or datetime.now().strftime("%Y-%m-%d")
    db_path = Path(args.db).expanduser()

    payload = build_payload(args.person, day)
    chart_id = payload["snapshot"].get("chart_id", "")
    if not chart_id:
        raise SystemExit("the CLI payload carries no snapshot.chart_id")
    label = f"{args.person} on {day}"
    cookbook_json = json.dumps(payload, default=str)

    conn = sqlite3.connect(str(db_path))
    try:
        rows = existing_rows(conn, day)
        if rows:
            print(f"nothing to do: {len(rows)} `today` row(s) already exist "
                  f"for {day}")
            for r in rows:
                print(f"  id={r[0]} chart_id={r[1]} label={r[2]!r} "
                      f"status={r[3]} created={r[4]} completed={r[5]} "
                      f"report_len={r[6]} payload_len={r[7]}")
            return 0

        row_id = next_id(conn)
        backup = backup_path()

        if args.dry_run:
            print("DRY RUN — nothing has been written.\n")
            print("Database (one row appended; no existing row is modified):")
            print(f"  {db_path}   table `syntheses`   INSERT")
            print("\nBackup taken before the first real write:")
            print(f"  {backup}")
            print("\nFiles this script would create or replace: none.")
            print("  It writes one database row only and opens no file for writing.")
            print("\nSQL:")
            print(f"  {_INSERT}")
            print("  -- bindings, in order:")
            print(f"  --  1 chart_id      = {chart_id!r}")
            print(f"  --  2 label         = {label!r}")
            print(f"  --  3 cookbook_json = <{len(cookbook_json)} bytes, "
                  f"{len(payload['snapshot'].get('bodies', []))} bodies, "
                  f"{len(payload['snapshot'].get('active_transits', []))} transits>")
            print("\nDownstream, created later by the live zen-sensei worker "
                  "(not by this script):")
            print(f"  {INBOX / f'synthesis_{row_id}.json'}")
            print(f"  {INBOX / f'report_{row_id}.txt'}   (then deleted with the above)")
            return 0

        take_backup(backup)
        cur = conn.execute(_INSERT, (chart_id, label, cookbook_json))
        conn.commit()
        row_id = cur.lastrowid

        state = conn.execute(
            "SELECT id, mode, status, created_at, completed_at "
            "FROM syntheses WHERE id = ?", (row_id,)).fetchone()
        print(f"enqueued id={state[0]} mode={state[1]} status={state[2]} "
              f"created_at={state[3]} chart_id={chart_id}")
        print(f"payload {len(cookbook_json)} bytes written to {db_path}")
        print(f"the zen-sensei worker (every 2 min) will write "
              f"{INBOX / f'synthesis_{row_id}.json'} and wait for a report")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
