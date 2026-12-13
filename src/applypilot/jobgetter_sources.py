"""Local source management CLI. Does not apply to jobs or call an LLM."""
import argparse
import json
from pathlib import Path

from applypilot.config import load_env, load_search_config
from applypilot.database import init_db
from applypilot.discovery import registry
from applypilot.discovery.board_adapters import available_boards
from applypilot.discovery.scheduler import import_listings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status")
    commands.add_parser("seed")
    urls = commands.add_parser("import-urls", help="Import a local text file of employer career URLs, one per line")
    urls.add_argument("file", type=Path)
    listings = commands.add_parser("import-jobs", help="Import user-supplied JSON job listings without visiting the source")
    listings.add_argument("provider", choices=sorted(registry.CATALOG))
    listings.add_argument("file", type=Path)
    args = parser.parse_args()
    load_env()
    cfg = load_search_config()
    conn = init_db()
    registry.initialize(conn)
    if args.command == "seed":
        print(json.dumps({"new_sources": registry.seed(conn,cfg)}))
    elif args.command == "import-urls":
        count = 0
        for url in args.file.read_text(encoding="utf-8-sig").splitlines():
            count += registry.register_url(conn, url.strip(), "local URL import")
        conn.commit()
        print(json.dumps({"new_sources": count}))
    elif args.command == "import-jobs":
        print(json.dumps(import_listings(conn, args.file, args.provider)))
    else:
        opts = cfg.get("jobgetter", {})
        report = registry.coverage(conn, opts.get("approved_ats", []))
        report["configured_board_adapters"] = sorted(available_boards(cfg))
        last = conn.execute("SELECT report FROM discovery_runs WHERE ended IS NOT NULL ORDER BY id DESC LIMIT 1").fetchone()
        report["last_run"] = json.loads(last[0]) if last else None
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
