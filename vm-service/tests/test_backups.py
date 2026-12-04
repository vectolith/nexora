import hashlib
import pytest
from scripts import backup_postgres, restore_postgres


def test_postgres_backup_is_atomic_checksum_verified_and_keeps_password_out_of_argv(tmp_path, monkeypatch):
    captured = {}
    def fake_run(args, check, env, timeout):
        captured.update(args=args, env=env)
        output = args[args.index("--file") + 1]
        with open(output, "wb") as stream: stream.write(b"verified postgres custom dump")
    monkeypatch.setattr(backup_postgres.subprocess, "run", fake_run)
    result = backup_postgres.backup("postgresql+psycopg://agent:secret%40pass@db.example:5432/nexora?sslmode=require", tmp_path, 2)
    path = __import__("pathlib").Path(result["backup"])
    assert path.is_file()
    assert path.stat().st_mode & 0o777 == 0o600
    assert result["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert captured["env"]["PGPASSWORD"] == "secret@pass"
    assert captured["env"]["PGSSLMODE"] == "require"
    assert all("secret" not in str(arg) for arg in captured["args"])
    assert path.with_suffix(path.suffix + ".sha256").read_text().split()[0] == result["sha256"]


def test_backup_refuses_non_postgresql_database():
    with pytest.raises(RuntimeError, match="require PostgreSQL"):
        backup_postgres.backup("sqlite:///local.db", "/tmp/nexora-test-backup", 1)


def test_restore_requires_confirmation_and_verifies_checksum(tmp_path, monkeypatch):
    dump = tmp_path / "nexora.dump"; dump.write_bytes(b"dump contents")
    digest = hashlib.sha256(dump.read_bytes()).hexdigest()
    dump.with_suffix(".dump.sha256").write_text(f"{digest}  {dump.name}\n")
    captured = {}
    monkeypatch.setattr(restore_postgres.subprocess, "run", lambda args, check, env, timeout: captured.update(args=args, env=env))
    with pytest.raises(RuntimeError, match="CONFIRM_RESTORE"):
        restore_postgres.restore(dump, "postgresql://agent:secret@localhost/nexora")
    result = restore_postgres.restore(dump, "postgresql://agent:secret@localhost/nexora", "YES")
    assert result["sha256"] == digest
    assert captured["args"][0] == "pg_restore"
    assert all("secret" not in str(arg) for arg in captured["args"])
    dump.with_suffix(".dump.sha256").write_text("bad  nexora.dump\n")
    with pytest.raises(RuntimeError, match="SHA-256"):
        restore_postgres.restore(dump, "postgresql://agent:secret@localhost/nexora", "YES")
