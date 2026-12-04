#!/usr/bin/env python3
"""Create verified, permission-restricted PostgreSQL control-plane backups."""
import hashlib
import os
import subprocess
import tempfile
from datetime import datetime, timezone, timedelta
from pathlib import Path
from sqlalchemy.engine import make_url


def connection_args(database_url):
    url = make_url(database_url)
    if not url.drivername.startswith("postgresql"):
        raise RuntimeError("Automated production backups require PostgreSQL")
    env = os.environ.copy()
    if url.password is not None: env["PGPASSWORD"] = url.password
    for key in ("sslmode", "sslrootcert", "sslcert", "sslkey", "target_session_attrs"):
        if url.query.get(key): env["PG" + key.upper()] = str(url.query[key])
    args = []
    if url.host: args += ["--host", url.host]
    if url.port: args += ["--port", str(url.port)]
    if url.username: args += ["--username", url.username]
    if url.database: args += ["--dbname", url.database]
    return args, env


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""): digest.update(block)
    return digest.hexdigest()


def backup(database_url=None, directory=None, retention_days=None):
    database_url = database_url or os.getenv("DATABASE_URL", "")
    if not database_url: raise RuntimeError("DATABASE_URL is required")
    directory = Path(directory or os.getenv("NEXORA_BACKUP_DIR", "/var/backups/nexora/postgres"))
    retention_days = int(retention_days if retention_days is not None else os.getenv("NEXORA_BACKUP_RETENTION_DAYS", "14"))
    if retention_days < 1: raise RuntimeError("Backup retention must be at least one day")
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(directory, 0o700)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    destination = directory / f"nexora-{stamp}.dump"
    fd, temp_name = tempfile.mkstemp(prefix=".nexora-", suffix=".partial", dir=directory)
    os.close(fd); temporary = Path(temp_name); os.chmod(temporary, 0o600)
    args, env = connection_args(database_url)
    try:
        subprocess.run(["pg_dump", "--format=custom", "--no-owner", "--no-privileges", *args, "--file", str(temporary)],
                       check=True, env=env, timeout=3600)
        with temporary.open("rb+") as stream: stream.flush(); os.fsync(stream.fileno())
        digest = sha256(temporary)
        os.replace(temporary, destination); os.chmod(destination, 0o600)
        sidecar = destination.with_suffix(destination.suffix + ".sha256")
        side_tmp = sidecar.with_suffix(sidecar.suffix + ".partial")
        side_tmp.write_text(f"{digest}  {destination.name}\n"); os.chmod(side_tmp, 0o600); os.replace(side_tmp, sidecar)
        directory_fd = os.open(directory, os.O_RDONLY)
        try: os.fsync(directory_fd)
        finally: os.close(directory_fd)
        cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)
        for old in directory.glob("nexora-*.dump"):
            if old != destination and datetime.fromtimestamp(old.stat().st_mtime, timezone.utc) < cutoff:
                old.unlink(missing_ok=True); old.with_suffix(old.suffix + ".sha256").unlink(missing_ok=True)
        return {"backup": str(destination), "sha256": digest}
    finally:
        temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    print(backup())
