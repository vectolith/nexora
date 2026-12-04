"""Real-host integration tests. Opt in only on a disposable, configured KVM host."""
import os
import uuid
from pathlib import Path
import pytest

pytestmark = pytest.mark.integration

ENABLED = os.getenv("NEXORA_RUN_FIRECRACKER_INTEGRATION") == "1"
pytestmark = [pytest.mark.integration, pytest.mark.skipif(not ENABLED, reason="requires explicit real-KVM integration opt-in")]


def test_real_firecracker_provision_start_stop_and_persistent_disk():
    from nexora.providers.firecracker import FirecrackerProvider
    provider = FirecrackerProvider()
    vm_id = str(uuid.uuid4())
    provider_id = provider.provision(vm_id, "ubuntu-26.10", 1, 1024, 32 * 1024**3)
    meta, paths = provider._read_meta(provider_id)
    disk_inode = paths["disk"].stat().st_ino
    assert paths["disk"].stat().st_size == 32 * 1024**3
    assert meta["kernel_sha256"] and meta["rootfs_sha256"]
    try:
        started = provider.start(provider_id, runtime_seconds=43200, runtime_day_utc=__import__("datetime").datetime.now(__import__("datetime").timezone.utc).date().isoformat(), command_id="integration-start-1")
        assert started["status"] == "running"
        stopped = provider.stop(provider_id)
        assert stopped["status"] == "stopped"
        replayed = provider.start(provider_id, runtime_seconds=43200, runtime_day_utc=__import__("datetime").datetime.now(__import__("datetime").timezone.utc).date().isoformat(), command_id="integration-start-1")
        assert replayed["status"] == "stopped"
        restarted = provider.start(provider_id, runtime_seconds=43200, runtime_day_utc=__import__("datetime").datetime.now(__import__("datetime").timezone.utc).date().isoformat(), command_id="integration-start-2")
        assert restarted["status"] == "running"
        provider.stop(provider_id)
        assert paths["disk"].stat().st_ino == disk_inode
    finally:
        try: provider.stop(provider_id)
        except Exception: pass
