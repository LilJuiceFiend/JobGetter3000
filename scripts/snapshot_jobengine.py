"""Stopped-runtime upgrade snapshot and trial schema validation.

Never modifies active data. The caller holds the shared launcher lock.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import shutil
import stat
import tempfile

# Support both source tree tests and installed release helper filenames.
helper = Path(__file__).with_name("migrate.py")
if not helper.is_file():
    helper = Path(__file__).with_name("migrate_jobgetter_pass65.py")
spec = importlib.util.spec_from_file_location("migration_helper", helper)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def snapshot(data, destination):
    data, destination = Path(data).absolute(), Path(destination).absolute()
    for p in (data, destination):
        m.reject_links(p)
    data, destination = data.resolve(), destination.resolve()
    m.separate(data, destination)
    if destination.exists():
        raise FileExistsError("Snapshot already exists")
    if not (data / "applypilot.db").is_file():
        raise FileNotFoundError("Working database missing")
    before = m.inventory(data)
    destination.mkdir(parents=True)
    raw = destination / "raw"
    shutil.copytree(data, raw, copy_function=shutil.copyfile)
    if m.inventory(raw) != before or m.inventory(data) != before:
        raise ValueError("Data changed during snapshot; close all running processes")
    (destination / "raw-manifest.json").write_text(json.dumps(before, indent=2), encoding="utf-8")

    # Recover and inspect only copies; do not open the active SQLite files.
    with tempfile.TemporaryDirectory(prefix="trial-", dir=destination) as scratch:
        work = Path(scratch)
        for name in before:
            if Path(name).suffix.lower() not in {".db", ".sqlite", ".sqlite3"}:
                continue
            source = raw / name
            trial = work / name
            trial.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, trial)
            for suffix in ("-wal", "-shm", "-journal"):
                sidecar = Path(str(source) + suffix)
                if sidecar.is_file():
                    shutil.copyfile(sidecar, Path(str(trial) + suffix))
            m.normalize(trial, destination / "sqlite" / name)
        from applypilot.database import init_db, close_connection
        db = work / "applypilot.db"
        try:
            init_db(db)
        finally:
            close_connection(db)
        m.verify_schema_upgrade(destination / "sqlite" / "applypilot.db", db)
    if m.inventory(data) != before or m.inventory(raw) != before:
        raise ValueError("Source changed; update not published")
    (destination / "backup-manifest.json").write_text(
        json.dumps(m.inventory(destination), indent=2), encoding="utf-8")
    for p in destination.rglob("*"):
        if p.is_file():
            p.chmod(stat.S_IREAD)
    m.verify_backup(destination)
    print("Current data backed up and trial schema upgrade verified.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    snapshot(args.data, args.destination)
