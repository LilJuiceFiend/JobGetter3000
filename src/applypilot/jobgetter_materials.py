"""Local-only material approval, assembly and verification CLI."""
import argparse
import json
from pathlib import Path

from applypilot.config import load_env, RESUME_PATH, RESUME_PDF_PATH
from applypilot.database import init_db
from applypilot.materials_claims import atomic_write, draft_claims, canonical, snapshot, load_approval
from applypilot.materials import root_path, run_materials, audit_materials, initialize, latest_valid


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    draft = sub.add_parser("draft", help="Extract exact candidate bullet runs for manual review")
    draft.add_argument("--text", type=Path, default=RESUME_PATH)
    approve = sub.add_parser("approve", help="Explicitly attest that source text/PDF and optional claims are accurate")
    approve.add_argument("--text", type=Path, default=RESUME_PATH)
    approve.add_argument("--pdf", type=Path, default=RESUME_PDF_PATH)
    approve.add_argument("--claims", type=Path)
    approve.add_argument("--cover-style", choices=("direct","hello","formal","brief"))
    approve.add_argument("--confirm", action="store_true", help="I reviewed and approve these exact files")
    prepare = sub.add_parser("prepare", help="Build materials without making applications")
    prepare.add_argument("--min-score", type=int, default=8, choices=range(1,11))
    prepare.add_argument("--limit", type=int, default=20)
    status = sub.add_parser("status")
    status.add_argument("--min-score", type=int, default=8, choices=range(1,11))
    verify = sub.add_parser("verify")
    verify.add_argument("--url", required=True)
    args = parser.parse_args()
    load_env()
    root = root_path()
    if args.command == "draft":
        text = args.text.read_text(encoding="utf-8-sig")
        library = draft_claims(text)
        out = root / "draft-claims.json"
        if out.exists():
            parser.error("Draft already exists; review or rename it before creating another")
        atomic_write(out, canonical(library))
        print(json.dumps({"draft": str(out), "groups": len(library["groups"]),
                          "claims": sum(len(g["claims"]) for g in library["groups"]),
                          "approved": False}, indent=2))
    elif args.command == "approve":
        if not args.confirm:
            parser.error("Review both original files and any claims; pass --confirm only when accurate")
        aid = snapshot(root, args.text, args.pdf, args.claims, args.cover_style)
        print(json.dumps({"approval_id": aid, "mode": "claim_reordering" if args.claims else "original_only"}))
    elif args.command == "prepare":
        if not 1 <= args.limit <= 500:
            parser.error("--limit must be between 1 and 500")
        result = run_materials(args.min_score, args.limit)
        print(json.dumps(result, indent=2))
        return int(result["errors"] > 0)
    elif args.command == "status":
        conn = init_db()
        initialize(conn)
        try:
            approval = load_approval(root)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            print(json.dumps({"approval": "missing_or_invalid", "error_type": type(exc).__name__}))
            return 1
        print(json.dumps({"approval_id": approval[0], **audit_materials(conn, root, args.min_score),
                          "application_execution": "separate_reviewed_application_workflow"}, indent=2))
    else:
        conn = init_db()
        initialize(conn)
        row = conn.execute("SELECT * FROM jobs WHERE url=?", (args.url,)).fetchone()
        if row is None:
            parser.error("Unknown exact job URL")
        bundle = latest_valid(conn, root, dict(row))
        if not bundle:
            parser.error("No current verified material bundle")
        print(json.dumps({"bundle_id": bundle["bundle_id"], "manifest": bundle["manifest"],
                          "paths": {k: str(v) for k,v in bundle["paths"].items()},
                          "application_execution": "separate_reviewed_application_workflow"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
