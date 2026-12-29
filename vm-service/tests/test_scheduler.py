from datetime import datetime, timezone
import pytest
from sqlalchemy import select

from nexora.models import VM, VMEvent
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
    assert db.scalar(
        select(VMEvent.event_type).where(
            VMEvent.vm_id == vm.id,
            VMEvent.event_type == "vm.storage.warning_80",
        ).order_by(VMEvent.created_at.desc())
    ) == "vm.storage.warning_80"
    assert len(list(db.scalars(
        select(VMEvent.id).where(
            VMEvent.vm_id == vm.id,
            VMEvent.event_type == "vm.storage.warning_80",
        )
    ))) == 2


def test_scheduler_is_disabled_without_a_real_remote_provider():
    result = sweep_once()
    assert result == {"measured": 0, "skipped": 0, "failed": 0, "disabled": True}
