from datetime import datetime, timezone
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker
import pytest

from nexora.models import Host, VM, VMEvent
from nexora.scheduler import (
    _record_measurement,
    _validate_measurement,
    sweep_once,
)


def test_scheduler_module_exposes_durable_sweep():
    assert callable(sweep_once)


def test_scheduler_fails_closed_when_host_measurement_is_not_ext4():
    with pytest.raises(RuntimeError, match="verified ext4"):
        _validate_measurement(
            {
                "measurement": "guest_reported",
                "storage_used_bytes": 80,
                "storage_limit_bytes": 100,
                "storage_percent": 80,
            },
            100,
        )


def test_scheduler_rejects_measurement_for_wrong_disk_allocation():
    with pytest.raises(RuntimeError, match="does not match"):
        _validate_measurement(
            {
                "measurement": "host_ext4_superblock",
                "storage_used_bytes": 80,
                "storage_limit_bytes": 200,
                "storage_percent": 40,
            },
            100,
        )


def test_scheduler_persists_threshold_crossings_and_rearms_after_recovery(db, tenant_key):
    tenant, _ = tenant_key
    vm = VM(tenant_id=tenant.id, disk_bytes=1000, storage_warning_level=0)
    db.add(vm)
    db.flush()
    measured_at = datetime(2026, 12, 29, tzinfo=timezone.utc)

    _record_measurement(db, vm, 800, 80.0, measured_at)
    db.flush()
    _record_measurement(db, vm, 950, 95.0, measured_at)
    db.flush()
    _record_measurement(db, vm, 1000, 100.0, measured_at)
    db.flush()

    kinds = list(db.scalars(
        select(VMEvent.event_type).where(VMEvent.vm_id == vm.id).order_by(VMEvent.event_type)
    ))
    assert kinds == [
        "vm.storage.full",
        "vm.storage.warning_80",
        "vm.storage.warning_95",
    ]
    assert vm.disk_used_bytes == 1000
    assert vm.disk_usage_measured_at == measured_at
    assert vm.storage_warning_level == 100

    _record_measurement(db, vm, 700, 70.0, measured_at)
    db.flush()
    _record_measurement(db, vm, 800, 80.0, measured_at)
    db.flush()
    assert len(list(db.scalars(
        select(VMEvent.id).where(
            VMEvent.vm_id == vm.id,
            VMEvent.event_type == "vm.storage.warning_80",
        )
    ))) == 2


def test_scheduler_sweeps_online_host_and_persists_real_provider_measurement(db, tenant_key):
    tenant, _ = tenant_key
    now = datetime(2026, 12, 29, 12, tzinfo=timezone.utc)
    host = Host(
        name="scheduler-test-host",
        status="online",
        cpu_total=4,
        memory_total_mib=8192,
        memory_available_mib=4096,
        disk_total_bytes=64 * 1024**3,
        disk_available_bytes=48 * 1024**3,
        last_seen_at=now,
    )
    db.add(host)
    db.flush()
    vm = VM(
        tenant_id=tenant.id,
        host_id=host.id,
        provider_id=host.id + ":87654321-4321-8765-4321-876543218765",
        disk_bytes=1000,
    )
    db.add(vm)
    db.commit()
    factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False)

    class HostMeasurement:
        def storage_usage(self, provider_id):
            assert provider_id == vm.provider_id
            return {
                "measurement": "host_ext4_superblock",
                "storage_used_bytes": 800,
                "storage_limit_bytes": 1000,
                "storage_percent": 80.0,
            }

    result = sweep_once(factory, provider=HostMeasurement(), now=now)
    assert result == {"measured": 1, "skipped": 0, "failed": 0, "disabled": False}
    db.refresh(vm)
    assert vm.disk_used_bytes == 800
    assert vm.storage_warning_level == 80
    assert db.scalar(
        select(VMEvent.event_type).where(VMEvent.vm_id == vm.id)
    ) == "vm.storage.warning_80"


def test_scheduler_is_disabled_without_a_real_remote_provider():
    result = sweep_once()
    assert result == {"measured": 0, "skipped": 0, "failed": 0, "disabled": True}


def test_scheduler_rejects_percent_that_does_not_match_usage():
    with pytest.raises(RuntimeError, match="does not match"):
        _validate_measurement(
            {
                "measurement": "host_ext4_superblock",
                "storage_used_bytes": 500,
                "storage_limit_bytes": 1000,
                "storage_percent": 90.0,
            },
            1000,
        )
