"""Offline, copy-only migration for a stopped JobEngine installation.

No source database is opened by SQLite; all recovery and schema work is on copies.
The raw snapshot and normalized SQLite backups are separate from working data.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
from contextlib import closing


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def reject_links(path):
    for p in (path, *path.parents):
        if not p.exists() and not p.is_symlink():
            continue
        st = p.lstat()
        if p.is_symlink() or getattr(st, "st_file_attributes", 0) & 0x400:
            raise ValueError("Symbolic links and reparse points are not supported: " + str(p))


def inventory(root):
    result = {}
    for p in sorted(root.rglob("*")):
        reject_links(p)
        if p.is_file():
            result[p.relative_to(root).as_posix()] = digest(p)
        elif not p.is_dir():
            raise ValueError("Unsupported filesystem object")
    return result


def separate(a, b):
    if a == b or a in b.parents or b in a.parents:
        raise ValueError("Source, backup and destination must not overlap")


def check(db):
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("SQLite integrity check failed")


def fingerprint(db):
    # Independent logical comparison, including every existing table and row.
    return hashlib.sha256("\n".join(db.iterdump()).encode()).hexdigest()


def normalize(working, saved):
    saved.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(working, timeout=10)) as src:
        check(src)
        expected = fingerprint(src)
        with closing(sqlite3.connect(saved)) as dst:
            src.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")
            check(dst)
            if fingerprint(dst) != expected:
                raise ValueError("SQLite backup does not match original logical content")
    for suffix in ("-wal", "-shm", "-journal"):
        sidecar = Path(str(working) + suffix)
        if sidecar.exists():
            # SQLite has closed and the independently checked standalone copy exists.
            sidecar.unlink()
    shutil.copyfile(saved, working)


def rows(db, table, columns):
    quote = lambda s: '"' + s.replace('"', '""') + '"'
    query = "SELECT " + ",".join(map(quote, columns)) + " FROM " + quote(table)
    # repr preserves distinctions such as NULL, empty string, bytes and numbers.
    return sorted(hashlib.sha256(repr(row).encode()).digest() for row in db.execute(query))


def verify_schema_upgrade(baseline, working):
    with closing(sqlite3.connect(baseline.as_uri() + "?mode=ro", uri=True)) as old:
        with closing(sqlite3.connect(working.as_uri() + "?mode=ro", uri=True)) as new:
            check(new)
            for (table,) in old.execute("SELECT name FROM sqlite_master WHERE type='table'"):
                columns = [row[0] for row in old.execute("SELECT name FROM pragma_table_info(?)", (table,))]
                if columns and rows(old, table, columns) != rows(new, table, columns):
                    raise ValueError("Existing table content changed during migration: " + table)


def migrate(source, data, backup, initialize=True):
    source, data, backup = (Path(p).absolute() for p in (source, data, backup))
    for p in (source, data, backup):
        reject_links(p)
    source, data, backup = (p.resolve() for p in (source, data, backup))
    for a, b in ((source, data), (source, backup), (backup, data)):
        separate(a, b)
    staging = data.with_name(data.name + ".partial")
    reject_links(staging)
    separate(source, staging)
    separate(backup, staging)
    if any(p.exists() for p in (data, backup, staging)):
        raise FileExistsError("Migration never overwrites an existing directory")
    for name in ("applypilot.db", "profile.json", "resume.txt", "resume.pdf", "searches.yaml"):
        if not (source / name).is_file():
            raise FileNotFoundError("Required legacy file missing: " + name)

    before = inventory(source)
    backup.mkdir(parents=True)
    raw = backup / "raw"
    shutil.copytree(source, raw, copy_function=shutil.copyfile)
    if inventory(raw) != before or inventory(source) != before:
        raise ValueError("Source changed or snapshot differed; close all old processes and retry in a fresh directory")
    (backup / "raw-manifest.json").write_text(json.dumps(before, indent=2), encoding="utf-8")
    staging.mkdir(parents=True)
    # Raw retains everything. Active data excludes executable browser/session
    # caches and all dotenv files; no cloud secrets or approval path is imported.
    excluded = {"chrome-workers", "apply-workers", "cloud-summary.txt"}
    for p in raw.iterdir():
        if p.name in excluded or p.name == ".env" or p.name.startswith(".env."):
            continue
        if p.is_dir():
            shutil.copytree(p, staging / p.name, copy_function=shutil.copyfile,
                            ignore=lambda _, names: [n for n in names if n == ".env" or n.startswith(".env.")])
        else:
            shutil.copyfile(p, staging / p.name)
    # Normalize all recognized database files, including quota and ledger stores.
    dbs = [p for p in staging.rglob("*") if p.is_file()
           and p.suffix.lower() in {".db", ".sqlite", ".sqlite3"}]
    for p in dbs:
        normalize(p, backup / "sqlite" / p.relative_to(staging))
    import yaml
    path = staging / "searches.yaml"
    cfg = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    if not isinstance(cfg, dict):
        raise ValueError("Invalid searches.yaml")
    cfg.setdefault("jobgetter", {}).setdefault("operations", {})["application_attempts"] = 0
    path.write_text(yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True), encoding="utf-8")
    if initialize:
        os.environ["APPLYPILOT_DIR"] = str(staging)
        from applypilot.database import init_db, close_connection
        init_db(staging / "applypilot.db")
        close_connection(staging / "applypilot.db")
        verify_schema_upgrade(backup / "sqlite" / "applypilot.db", staging / "applypilot.db")
    if inventory(source) != before or inventory(raw) != before:
        raise ValueError("Source or raw snapshot changed; migration not published")
    hashes = inventory(backup)
    (backup / "backup-manifest.json").write_text(json.dumps(hashes, indent=2), encoding="utf-8")
    # Read-only is accidental-write protection, not cryptographic immutability.
    for p in backup.rglob("*"):
        if p.is_file():
            p.chmod(stat.S_IREAD)
    staging.rename(data)
    print("Migration verified: raw file hashes, standalone SQLite backups, existing rows.")
    print("Application attempt allowance is zero; original installation was not modified.")


def verify_backup(backup):
    backup = Path(backup).absolute()
    reject_links(backup)
    manifest = backup / "backup-manifest.json"
    expected = json.loads(manifest.read_text(encoding="utf-8"))
    actual = inventory(backup)
    actual.pop(manifest.name)
    if actual != expected:
        raise ValueError("Backup manifest verification failed")
    return True


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "data", "backup"):
        p.add_argument("--" + name, type=Path)
    p.add_argument("--confirm-closed", action="store_true")
    p.add_argument("--verify-backup", action="store_true")
    args = p.parse_args()
    if args.verify_backup and args.backup:
        verify_backup(args.backup)
        print("Backup manifest verified.")
        return
    if not all((args.source, args.data, args.backup, args.confirm_closed)):
        p.error("Migration requires source, data, backup and --confirm-closed")
    migrate(args.source, args.data, args.backup)


if __name__ == "__main__":
    main()
