"""CLI for astro-transit-cookbook.

Commands:
  snapshot   -- mechanical transit snapshot (JSON)
  rows       -- position, glyph, priority and phrase in one array (JSON)
  cookbook   -- grounded interpretation phrases (JSON)
  text       -- plain-English grounded block (default)
  natal      -- natal snapshot + grounded phrases (JSON or text)
  synastry   -- synastry snapshot + grounded phrases (JSON or text)

All commands accept --person (default Xephyr), --date YYYY-MM-DD (default now,
America/Los_Angeles), and --time HH:MM:SS. Synastry takes --person-b
(default Rainy).
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

from .core import (
    DEFAULT_PERSON,
    DEFAULT_TOP,
    build_cookbook,
    build_rows,
    build_natal_cookbook,
    build_natal_snapshot,
    build_snapshot,
    build_synastry_cookbook,
    build_synastry_snapshot,
    open_corpus,
    render_natal_text,
    render_synastry_text,
    render_text,
)

TZ = ZoneInfo("America/Los_Angeles")


def _parse_when(args) -> datetime:
    if args.date:
        return datetime.fromisoformat(args.date).replace(tzinfo=TZ)
    return datetime.now(TZ)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="astro-transit-cookbook")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--person", default=DEFAULT_PERSON, help="Name in the astro library DB (default: Xephyr)")
    common.add_argument("--date", default=None, help="ISO date (YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS) in America/Los_Angeles; default: now")
    common.add_argument("--corpus-db", default=None, help="path to astro.db with the corpus table (default: ~/dev/Hg/data/astro.db)")
    common.add_argument("--json", action="store_true", help="emit JSON instead of plain text")
    common.add_argument("--include-moon-transits", action="store_true", help="include Moon transits in cookbook")
    common.add_argument("--max-transits", type=int, default=8,
                        help="cap the active-transit list to the top N by priority (default: 8; 0 = unlimited)")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("snapshot", parents=[common], help="mechanical transit snapshot (JSON)")
    sub.add_parser("text", parents=[common], help="plain-English grounded snapshot + cookbook phrases")

    # `rows` carries both halves — priority from the snapshot, phrase from the
    # corpus — so a page can rank and explain in one read. It is always JSON,
    # and its cap is --top; --max-transits belongs to snapshot and text and is
    # not consulted here.
    rows = sub.add_parser("rows", parents=[common],
                          help="position, glyph, priority and phrase in one JSON array")
    rows.add_argument("--top", type=int, default=DEFAULT_TOP,
                      help=f"highest-priority N transits (default: {DEFAULT_TOP}; 0 = all)")

    natal = sub.add_parser("natal", parents=[common], help="natal snapshot + grounded phrases")
    syn = sub.add_parser("synastry", parents=[common], help="synastry snapshot + grounded phrases")
    syn.add_argument("--person-b", default="Rainy", help="Person B for synastry (default: Rainy)")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    when = _parse_when(args)

    if args.command == "natal":
        snapshot = build_natal_snapshot(person=args.person)
        conn = open_corpus(args.corpus_db)
        try:
            cookbook = build_natal_cookbook(snapshot, conn)
        finally:
            conn.close()
        if args.json:
            print(json.dumps({"snapshot": snapshot.to_dict(), "cookbook": cookbook},
                             indent=2, default=str))
            return 0
        print(render_natal_text(snapshot, cookbook))
        return 0

    if args.command == "synastry":
        snapshot = build_synastry_snapshot(person_a=args.person, person_b=args.person_b)
        conn = open_corpus(args.corpus_db)
        try:
            cookbook = build_synastry_cookbook(snapshot, conn)
        finally:
            conn.close()
        if args.json:
            print(json.dumps({"snapshot": snapshot.to_dict(), "cookbook": cookbook},
                             indent=2, default=str))
            return 0
        print(render_synastry_text(snapshot, cookbook))
        return 0

    snapshot = build_snapshot(
        person=args.person,
        when=when,
        # rows is capped by --top, not by snapshot/text's --max-transits; a page
        # that asked for twenty rows must not be handed the CLI's default eight.
        max_transits=(None if args.command == "rows"
                      else (args.max_transits if args.max_transits else None)),
    )

    if args.command == "snapshot":
        print(json.dumps(snapshot.to_dict(), indent=2, default=str))
        return 0

    if args.command == "rows":
        conn = open_corpus(args.corpus_db)
        try:
            payload = build_rows(snapshot, conn, top=args.top)
        finally:
            conn.close()
        print(json.dumps(payload, indent=2, default=str))
        return 0

    # text: snapshot + cookbook + rendered block
    conn = open_corpus(args.corpus_db)
    try:
        cookbook = build_cookbook(snapshot, conn, include_moon=args.include_moon_transits)
    finally:
        conn.close()

    if args.json:
        out = {
            "snapshot": snapshot.to_dict(),
            "cookbook": cookbook,
        }
        print(json.dumps(out, indent=2, default=str))
        return 0

    print(render_text(snapshot, cookbook))
    return 0


if __name__ == "__main__":
    sys.exit(main())
