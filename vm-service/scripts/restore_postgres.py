#!/usr/bin/env python3
"""Restore a verified control-plane dump; explicit confirmation is mandatory."""
import hashlib
import os
import subprocess
import sys
from pathlib import Path
from sqlalchemy.engine import make_url
try:
    from .backup_postgres import connection_args
except ImportError:
    from backup_postgres import connection_args


def restore(backup_path, database_url=None, confirmation=None):
    if (confirmation or os.getenv("NEXORA_CONFIRM_RESTORE")) != "YES":
        raise RuntimeError("Set NEXORA_CONFIRM_RESTORE=YES after verifying the target database")
    database_url = database_url or os.getenv("DATABASE_URL", "")
    if not database_url: raise RuntimeError("DATABASE_URL is required")
    path = Path(backup_path).resolve(strict=True)
    sidecar = path.with_suffix(path.suffix + ".sha256")
    expected = sidecar.read_text().split()[0]
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""): hasher.update(block)
    digest = hasher.hexdigest()
    if not expected or digest != expected: raise RuntimeError("Backup SHA-256 verification failed")
    args, env = connection_args(database_url)
    subprocess.run(["pg_restore", "--clean", "--if-exists", "--no-owner", "--no-privileges",
                    "--exit-on-error", "--single-transaction", *args, str(path)], check=True, env=env, timeout=3600)
    return {"restored_from": str(path), "sha256": digest}


if __name__ == "__main__":
    if len(sys.argv) != 2: raise SystemExit("usage: restore_postgres.py /path/to/nexora.dump")
    print(restore(sys.argv[1]))
