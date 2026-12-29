"""Durable host-side storage accounting and threshold event scheduler.

The scheduler only measures VMs whose assigned KVM host has a fresh heartbeat.
It does not synthesize usage when a host is offline or a measurement fails.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from .config import settings
from .db import SessionLocal
from .models import Host, VM, VMEvent
from .runtime import utcnow

# Retry failed host measurements with bounded exponential backoff. This is an
# optimization only; durable VM state and measurements remain in PostgreSQL.
_retry_after: dict[str, datetime] = {}
_retry_attempts: dict[str, int] = {}

_HOST_FRESHNESS = timedelta(seconds=30)
_MAX_BACKOFF_SECONDS = 300


def _warning_level(used_bytes: int, limit_bytes: int, percent: float) -> int:
    if used_bytes >= limit_bytes or percent >= 100:
        return 100
    if percent >= 95:
        return 95
    if percent >= 80:
        return 80
    return 0


def _validate_measurement(result: dict, expected_limit: int) -> tuple[int, float]:
    if result.get("measurement") != "host_ext4_superblock":
        raise RuntimeError("Host did not return a verified ext4 superblock measurement")
    used = result.get("storage_used_bytes")
    limit = result.get("storage_limit_bytes")
    percent = result.get("storage_percent")
    if isinstance(used, bool) or not isinstance(used, int) or used < 0:
        raise RuntimeError("Host returned an invalid storage_used_bytes value")
    if isinstance(limit, bool) or not isinstance(limit, int) or limit != expected_limit:
        raise RuntimeError("Host storage limit does not match the VM allocation")
    if isinstance(percent, bool) or not isinstance(percent, (int, float)) or not 0 <= percent <= 100:
        raise RuntimeError("Host returned an invalid storage_percent value")
    if used > limit:
        raise RuntimeError("Host-reported filesystem usage exceeds the VM disk allocation")
    expected_percent = (used / limit) * 100 if limit else 0.0
    if abs(float(percent) - expected_percent) > 1.0:
        raise RuntimeError("Host storage_percent does not match storage_used_bytes and limit")
    return used, float(percent)


def _record_measurement(db, vm: VM, used: int, percent: float, measured_at: datetime) -> None:
    level = _warning_level(used, vm.disk_bytes, percent)
    previous = vm.storage_warning_level
    thresholds = (
        (80, "vm.storage.warning_80"),
        (95, "vm.storage.warning_95"),
        (100, "vm.storage.full"),
    )
    if level > previous:
        for threshold, event_type in thresholds:
            if previous < threshold <= level:
                db.add(VMEvent(
                    tenant_id=vm.tenant_id,
                    vm_id=vm.id,
                    event_type=event_type,
                    detail=json.dumps({
                        "used_bytes": used,
                        "limit_bytes": vm.disk_bytes,
                        "percent": percent,
                        "measurement": "host_ext4_superblock",
                    }, separators=(",", ":")),
                ))
    vm.disk_used_bytes = used
    vm.disk_usage_measured_at = measured_at
    # Reset when usage falls below a previous warning so a later threshold
    # crossing is recorded again.
    vm.storage_warning_level = level


def sweep_once(session_factory=SessionLocal, provider=None, now: datetime | None = None) -> dict:
    """Measure eligible VM disks once and persist usage/threshold events.

    The provider is injectable for unit tests; production defaults to the real
    remote-host adapter. No test double is selected by application settings.
    """
    now = now or utcnow()
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    if settings.provider != "remote" and provider is None:
        return {"measured": 0, "skipped": 0, "failed": 0, "disabled": True}

    if provider is None:
        from .providers.remote import RemoteHostProvider
        provider = RemoteHostProvider(timeout_seconds=20)

    db = session_factory()
    counts = {"measured": 0, "skipped": 0, "failed": 0, "disabled": False}
    try:
        eligible = db.execute(
            select(VM.id, VM.provider_id, VM.disk_bytes)
            .join(Host, Host.id == VM.host_id)
            .where(
                VM.deleted_at.is_(None),
                VM.provider_id.is_not(None),
                VM.host_id.is_not(None),
                Host.status == "online",
                Host.last_seen_at >= now - _HOST_FRESHNESS,
            )
            .order_by(VM.created_at)
        ).all()
        # Release the read transaction before issuing remote host commands.
        # A host may take several seconds to respond; do not hold DB locks for it.
        db.commit()

        for vm_id, provider_id, disk_bytes in eligible:
            retry_at = _retry_after.get(vm_id)
            if retry_at is not None and now < retry_at:
                counts["skipped"] += 1
                continue
            try:
                result = provider.storage_usage(provider_id)
                used, percent = _validate_measurement(result, disk_bytes)
                current = db.scalar(
                    select(VM).where(VM.id == vm_id, VM.deleted_at.is_(None)).with_for_update()
                )
                if current is None:
                    counts["skipped"] += 1
                    continue
                _record_measurement(db, current, used, percent, now)
                db.commit()
                _retry_after.pop(vm_id, None)
                _retry_attempts.pop(vm_id, None)
                counts["measured"] += 1
            except Exception:
                db.rollback()
                attempts = _retry_attempts.get(vm_id, 0) + 1
                _retry_attempts[vm_id] = attempts
                delay = min(_MAX_BACKOFF_SECONDS, 2 ** min(attempts, 8))
                _retry_after[vm_id] = now + timedelta(seconds=delay)
                counts["failed"] += 1
    finally:
        db.close()
    return counts


def run() -> None:
    interval = max(5, int(os.getenv("NEXORA_SCHEDULER_INTERVAL_SECONDS", "60")))
    while True:
        try:
            print(json.dumps({"event": "storage_sweep", **sweep_once()}, separators=(",", ":")), flush=True)
        except Exception as exc:
            print(json.dumps({"event": "storage_sweep_failed", "error": str(exc)}, separators=(",", ":")), flush=True)
        time.sleep(interval)


if __name__ == "__main__":
    run()
