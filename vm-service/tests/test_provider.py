import pytest
from nexora.providers import get_provider
from nexora.config import Settings


def test_development_provider_is_disabled_by_default():
    assert get_provider(Settings(environment="development", provider="disabled")) is None


def test_production_rejects_disabled_provider():
    with pytest.raises(RuntimeError, match="cannot start"):
        get_provider(Settings(environment="production", provider="disabled"))


def test_production_rejects_unrecognized_provider_name():
    with pytest.raises(RuntimeError, match="Unsupported provider"):
        get_provider(Settings(environment="production", provider="unknown-provider"))


def test_firecracker_is_not_available_in_development():
    with pytest.raises(RuntimeError, match="Unsupported provider"):
        get_provider(Settings(environment="development", provider="firecracker"))


def test_persistent_disk_is_inside_the_jailer_root(tmp_path):
    from nexora.providers.firecracker import FirecrackerProvider
    provider = FirecrackerProvider.__new__(FirecrackerProvider)
    provider.root = tmp_path / "state"
    provider.jailer_root = tmp_path / "jailer"
    paths = provider._paths("12345678-1234-5678-1234-567812345678")
    assert paths["disk"].name == "rootfs.ext4"
    assert paths["disk"].parent == paths["jailer"] / "root"
    assert paths["socket"].parent == paths["jailer"] / "root" / "run"


def test_remote_provider_reference_is_host_scoped():
    from nexora.providers.remote import RemoteHostProvider
    host_id = "12345678-1234-5678-1234-567812345678"
    vm_id = "87654321-4321-8765-4321-876543218765"
    assert RemoteHostProvider._split(host_id + ":" + vm_id) == (host_id, vm_id)
    with pytest.raises(RuntimeError, match="Invalid remote"):
        RemoteHostProvider._split("not-a-host-ref")


def test_production_selects_remote_host_provider_without_local_kvm():
    from nexora.providers.remote import RemoteHostProvider
    provider = get_provider(Settings(environment="production", provider="remote"))
    assert isinstance(provider, RemoteHostProvider)


def test_firecracker_image_manifest_requires_matching_sha256(tmp_path):
    import hashlib
    import json
    import struct

    from nexora.providers.firecracker import FirecrackerProvider

    kernel = tmp_path / "vmlinux"
    kernel.write_bytes(b"verified-kernel-fixture")
    rootfs = tmp_path / "rootfs.ext4"
    superblock = bytearray(1024)
    struct.pack_into("<I", superblock, 4, 8)
    struct.pack_into("<I", superblock, 12, 2)
    struct.pack_into("<I", superblock, 24, 0)
    struct.pack_into("<H", superblock, 56, 0xEF53)
    rootfs.write_bytes(b"\0" * 1024 + superblock)

    manifest = tmp_path / "images.json"
    entry = {
        "kernel": str(kernel),
        "kernel_sha256": hashlib.sha256(kernel.read_bytes()).hexdigest(),
        "rootfs": str(rootfs),
        "rootfs_sha256": hashlib.sha256(rootfs.read_bytes()).hexdigest(),
    }
    manifest.write_text(json.dumps({"schema_version": 1, "images": {"ubuntu-test": entry}}))
    provider = FirecrackerProvider.__new__(FirecrackerProvider)
    provider.image_manifest = manifest

    verified = provider._load_image("ubuntu-test")
    assert verified["kernel_sha256"] == entry["kernel_sha256"]
    assert verified["rootfs_sha256"] == entry["rootfs_sha256"]

    entry["kernel_sha256"] = "0" * 64
    manifest.write_text(json.dumps({"schema_version": 1, "images": {"ubuntu-test": entry}}))
    with pytest.raises(RuntimeError, match="SHA-256 mismatch"):
        provider._load_image("ubuntu-test")


def test_firecracker_delete_tears_down_runtime_and_unlinks_volume(tmp_path):
    import json
    import uuid

    from nexora.providers.firecracker import FirecrackerProvider

    provider = FirecrackerProvider.__new__(FirecrackerProvider)
    provider.root = tmp_path / "state"
    provider.jailer_root = tmp_path / "jailer"
    vm_id = str(uuid.uuid4())
    paths = provider._paths(vm_id)
    paths["root"].mkdir(parents=True)
    paths["disk"].parent.mkdir(parents=True)
    paths["disk"].write_bytes(b"disk")
    paths["meta"].write_text(json.dumps({
        "vm_id": vm_id,
        "status": "stopped",
        "network_attached": False,
        "pid": None,
        "stopped_at_epoch": None,
        "start_commands": {},
        "active_start_command_id": None,
    }))

    result = provider.delete(vm_id)

    assert result["deleted"] is True
    assert result["volume_removed"] is True
    assert result["secure_erasure"] is False
    assert not paths["jailer"].exists()
    assert not paths["root"].exists()
    assert provider.delete(vm_id)["already_deleted"] is True
    with pytest.raises(RuntimeError, match="Secure volume deletion is unavailable"):
        provider.delete(vm_id, True)


def test_firecracker_delete_refuses_incomplete_state_without_metadata(tmp_path):
    import uuid

    from nexora.providers.firecracker import FirecrackerProvider

    provider = FirecrackerProvider.__new__(FirecrackerProvider)
    provider.root = tmp_path / "state"
    provider.jailer_root = tmp_path / "jailer"
    vm_id = str(uuid.uuid4())
    paths = provider._paths(vm_id)
    paths["root"].mkdir(parents=True)
    with pytest.raises(RuntimeError, match="Incomplete VM runtime state"):
        provider.delete(vm_id)


def test_remote_delete_reuses_succeeded_delete_command(monkeypatch):
    import uuid
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from nexora.db import Base
    from nexora.models import Host, HostCommand
    from nexora.providers import remote

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(remote, "SessionLocal", factory)
    host_id, vm_id = str(uuid.uuid4()), str(uuid.uuid4())
    session = factory()
    session.add(Host(id=host_id, name="remote-delete-host"))
    session.add(HostCommand(
        host_id=host_id,
        vm_id=vm_id,
        action="delete",
        status="succeeded",
        result='{"deleted":true,"volume_removed":true,"secure_erasure":false}',
    ))
    session.commit()
    session.close()

    provider = remote.RemoteHostProvider(timeout_seconds=1)
    result = provider.delete(f"{host_id}:{vm_id}")
    assert result["deleted"] is True
    with pytest.raises(RuntimeError, match="Secure volume deletion is unavailable"):
        provider.delete(f"{host_id}:{vm_id}", True)
